"""Unified media delete (Phase 14.5).

Single source of truth for removing a media record AND its on-disk artefacts:

- SQLite row (cascades frames/tags/transcripts via db.delete_media)
- Chroma vectors (vectordb.delete_media)
- derivatives: thumbnails, proxy, waveform cache
- the original source file: moved into the recycle bin (.arkiv/trash) instead of
  unlinked, so a mistaken delete is recoverable for ARKIV_TRASH_TTL_DAYS days.

External paths (offload cold storage / absolute paths outside PROJECT_ROOT /
federated libraries) are metadata-only: we refuse to physically remove a file
arkiv does not own, and record a warning in the audit log.

Reused by:
- DELETE /api/media/{id} and POST /api/media/bulk-delete (routers/media.py)
- POST /api/media/prune-missing (routers/media.py) with allow_file_delete=False
- routers/sample.py remove (so sample cleanup also nukes proxies/waveforms)
"""
import json
import logging
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

import config
import db


def _within_allowed_roots(resolved: str) -> bool:
    """True if `resolved` lives under PROJECT_ROOT or one of ARKIV_MEDIA_ROOTS.

    Uses a separator-joined prefix check rather than Path.is_relative_to so the
    behaviour is identical on 3.9 across platforms (is_relative_to is 3.9 but has
    edge cases); the trailing os.sep guards against /Volumes/foo being treated as
    a parent of /Volumes/foobar."""
    resolved = Path(resolved).resolve()
    roots = [Path(config.PROJECT_ROOT).resolve()]
    roots += [Path(r).resolve() for r in config.MEDIA_ROOTS]
    s = str(resolved)
    for r in roots:
        rs = str(r)
        if s == rs or s.startswith(rs + os.sep):
            return True
    return False


def _unlink_rel(stored_path: str) -> None:
    """Unlink a PROJECT_ROOT-relative (or absolute) stored path, best-effort."""
    try:
        p = Path(stored_path)
        target = p if p.is_absolute() else (config.PROJECT_ROOT / p)
        target.unlink(missing_ok=True)
    except Exception:
        pass


def _other_rows_on_same_file(media_id, stored_path, resolved):
    """Ids of OTHER media rows that point at the same file, in any stored form
    (abs / forward-rel / backslash-rel — db.dedup_path_variants)."""
    variants = set()
    if stored_path:
        variants.add(stored_path)
    if resolved:
        variants.update(db.dedup_path_variants(str(resolved)))
    if not variants:
        return []
    vs = sorted(variants)
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT id FROM media WHERE id <> ? AND path IN ({0}) ORDER BY id".format(
                ",".join("?" * len(vs))),
            [media_id] + vs,
        ).fetchall()
    return [r[0] for r in rows]


def _join_warning(existing, extra):
    """Two things can go wrong in one delete (the file move AND the bins cleanup)
    and `warning` is a single slot. Keep both rather than letting the later one
    overwrite the earlier."""
    if not existing:
        return extra
    if not extra:
        return existing
    return "{0}; {1}".format(existing, extra)


def _file_stamp(path):
    """size:mtime of an original, to tell it from a file put at the same path later."""
    st = os.stat(path)
    return "{0}:{1}".format(st.st_size, int(st.st_mtime))


def _is_original(path, stamp):
    if not os.path.exists(path):
        return False
    (size, mtime), (old_size, old_mtime) = _file_stamp(path).split(":"), stamp.split(":")
    return size == old_size and abs(int(mtime) - int(old_mtime)) <= 2


def _trash_destination(media_id, filename, resolved):
    stem = "%d__%s" % (media_id, filename or Path(resolved).name)
    dest = config.TRASH_DIR / stem
    # Ids are reused, so an unfinished delete can be about to take this very name.
    if dest.exists() or str(dest) in {p["trash_path"] for p in db.list_pending_deletes()}:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest = config.TRASH_DIR / ("%s__%s" % (stamp, stem))
    return dest


def _move_to_trash(src, dest, stamp, in_use=False):
    """Move an original into the recycle bin → True when it is there afterwards.

    May be cut short anywhere and run again. Between volumes the move is a copy, so the file
    gets its final name last: `dest` is always whole, and a .partial counts as whole only at
    its full size with the original gone. A file that is `in_use` again, or is not the one
    that was deleted, stays where it is."""
    dest = Path(dest)
    partial = dest.with_name(dest.name + ".partial")
    if dest.exists():
        return True
    if _is_original(src, stamp):
        if in_use:
            partial.unlink(missing_ok=True)
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(src), str(partial))
        except Exception:
            if os.path.exists(src):
                partial.unlink(missing_ok=True)  # the original is intact: drop the half copy
            raise
    elif not partial.exists() or str(partial.stat().st_size) != stamp.split(":")[0]:
        return False
    os.replace(partial, dest)
    return True


def _audit(media_id, filename, file_deleted, warning, token_info):
    try:
        actor = "unknown"
        if isinstance(token_info, dict):
            actor = token_info.get("name") or token_info.get("id") or "unknown"
        log_dir = config.PROJECT_ROOT / ".arkiv" / "audit"
        log_dir.mkdir(parents=True, exist_ok=True)
        line = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "action": "media_delete",
            "media_id": media_id,
            "filename": filename,
            "file_deleted": file_deleted,
            "warning": warning,
            "actor": actor,
        }
        with (log_dir / "delete.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")
    except Exception:
        pass


def delete_media_full(media_id, allow_file_delete=True, token_info=None):
    """Delete one media record and all its artefacts.

    Returns a result dict, or None if the media row does not exist (so the
    caller can answer 404). `allow_file_delete=False` skips the physical move
    (used by prune-missing where the file is already gone)."""
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT id, path, filename FROM media WHERE id=?", (media_id,)
        ).fetchone()
    if row is None:
        return None

    path = row["path"]
    filename = row["filename"] or ""

    resolved = ""
    try:
        if path:
            resolved = db.resolve_path(path)
    except ValueError:
        resolved = ""

    # A legacy library can hold two rows for ONE file (abs + rel form — ingest.py
    # H5 "observed in prod"). The user sees two identical clips and deletes one:
    # that must not move the original out from under the row they kept, nor unlink
    # the thumbnails, which are named by the source path and so are shared too.
    others = _other_rows_on_same_file(media_id, path, resolved)

    file_deleted = False
    warning = None
    dest = stamp = None
    if others:
        warning = "其他素材列仍引用同一個檔案（id {0}）：只移除這一列，原檔保留".format(
            ", ".join(str(i) for i in others))
    elif resolved and allow_file_delete:
        if _within_allowed_roots(resolved):
            try:
                stamp = _file_stamp(resolved)
                dest = _trash_destination(media_id, filename, resolved)
            except OSError:
                warning = "file move to trash failed; metadata removed"
        else:
            warning = "external path outside allowed roots: metadata-only, original kept"

    pending = None
    if dest:
        # One transaction: there is no moment at which the row is gone and nothing knows
        # that its file still has to go to the recycle bin.
        with db.get_conn() as conn:
            thumbs = db.delete_media(media_id, _conn=conn)
            if thumbs is not None:
                pending = db.add_pending_delete(
                    media_id, filename, path or "", str(dest), stamp, thumbs, _conn=conn)
    else:
        thumbs = db.delete_media(media_id)
    if thumbs is None:
        return None  # another request deleted it first
    if others:
        thumbs = []

    if pending:
        try:
            file_deleted = _move_to_trash(resolved, dest, stamp)
        except Exception:
            pass
        if not file_deleted:
            warning = "file move to trash failed; metadata removed"
    warning = _join_warning(warning, _clean_up(media_id, resolved, thumbs))
    # Only a moved file gets a recycle-bin entry (it is the only thing recoverable).
    # Metadata-only deletes are still captured by the audit log below.
    if pending:
        db.close_pending_delete(pending, file_deleted, config.TRASH_TTL_DAYS)
    _audit(media_id, filename, file_deleted, warning, token_info)

    return {
        "ok": True,
        "media_id": media_id,
        "file_deleted": file_deleted,
        "warning": warning,
    }


def finish_interrupted_deletes():
    """Finish the deletes that were cut short: a crash, a power cut, a forced quit while a
    large original was being copied into the recycle bin. Run at startup, safe to repeat.
    → how many were finished; one whose volume is away or whose move fails is kept for the
    next start."""
    finished = 0
    for p in db.list_pending_deletes():
        path, dest = p["original_path"], p["trash_path"]
        if not os.path.isdir(os.path.dirname(dest)):  # the library folder was moved since
            dest = p["trash_path"] = str(config.TRASH_DIR / Path(dest).name)
        try:
            resolved = db.resolve_path(path)
            in_use = bool(_other_rows_on_same_file(-1, path, resolved))
            if not os.path.exists(dest) and not db.storage_status(resolved)["available"]:
                continue
            moved = _move_to_trash(resolved, dest, p["file_stamp"], in_use=in_use)
            with db.get_conn() as conn:
                id_reused = conn.execute(
                    "SELECT 1 FROM media WHERE id=?", (p["media_id"],)).fetchone() is not None
            warning = _clean_up(p["media_id"], resolved, [] if in_use else p["thumbs"], id_reused)
            db.close_pending_delete(p, moved, config.TRASH_TTL_DAYS)
        except Exception as exc:
            logging.getLogger("arkiv.delete").warning(
                "an interrupted delete is still unfinished (%s): %s", p["filename"], exc)
            continue
        _audit(p["media_id"], p["filename"], moved,
               _join_warning("finished at startup after an interruption", warning), None)
        finished += 1
    return finished


def _clean_up(media_id, resolved, thumbs, id_reused=False):
    """Remove what was derived from a deleted clip → warning or None. With `id_reused` the
    id already belongs to another clip, and everything filed under it is that clip's."""
    warning = None
    # derivatives (best-effort, run even when the original was already gone)
    for rel in thumbs:
        _unlink_rel(rel)
    if id_reused:
        return warning
    if resolved:
        try:
            config.proxy_path_for(media_id, str(resolved)).unlink(missing_ok=True)
        except Exception:
            pass
    try:
        for f in config.WAVEFORMS_DIR.glob("%d_*" % media_id):
            f.unlink(missing_ok=True)
    except Exception:
        pass

    # vectors
    try:
        import vectordb
        col = vectordb.get_collection()
        if col is not None:
            vectordb.delete_media(col, media_id)
    except Exception:
        pass

    # Cross-library 精選集 hold clips by (registry name, media_id). That pair is
    # gone the moment the row is: restoring from the recycle bin re-INGESTS the
    # file and mints a new id, so the old entry can never resolve again.
    #
    # 🔴 And it does not merely sit there. `media.id` is INTEGER PRIMARY KEY with
    # no AUTOINCREMENT, so SQLite hands this id to the next clip ingested. The
    # stale entry then resolves — with status ok — to footage the user never put
    # in that bin, and 精選集 feeds the cross-project copy. So this cleanup is
    # not cosmetic, and a silent failure here is not a papercut.
    #
    # Still best-effort on the delete's own outcome: the row, files and vectors
    # are already gone, and reporting failure for work that actually happened
    # helps nobody. But the failure has to be VISIBLE — it goes into `warning`,
    # which reaches both the API response and the audit log.
    #
    # Narrow on purpose: only the bins call is guarded. An import error or a
    # broken registry lookup is a bug in arkiv, not a runtime condition, and the
    # previous blanket try/except turned exactly that into a silent no-op.
    import bins as bins_store
    import projects as project_registry

    registry_name = project_registry.current_registry_name()
    if registry_name:
        try:
            bins_store.remove_media_everywhere(registry_name, media_id)
        except Exception as exc:
            warning = _join_warning(
                warning,
                "精選集未能清除此素材（{0}）：該編號會被下一支匯入的素材重用".format(
                    type(exc).__name__),
            )
    return warning
