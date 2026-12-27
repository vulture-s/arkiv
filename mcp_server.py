"""arkiv MCP server (Phase 14).

Exposes arkiv's local media knowledge layer — semantic search, metadata,
transcripts, stats — to MCP clients (Claude, OpenClaw) over stdio.

Design contract:
- **Read-only.** No ingest, no delete, no mutation. The server only reads the
  existing DB / vector index.
- **No absolute-path leak.** Every filesystem path in a response is
  PROJECT_ROOT-relative, with a basename fallback for out-of-root legacy rows
  (`db.to_relative` passes those through as absolute). Mirrors the Phase 16.2
  path-leak hardening on the HTTP API — a red line for this server. The one way
  past it is the user's own decision: the library setting `mcp.full_paths` (off
  by default) adds `full_path` beside `path`, over stdio only (see `_full_paths`).
- **Reuse, don't fork.** Backed by `db` + `vectordb` + `search_match` (the app's
  own answer to "which sentence, at what second"); deliberately does NOT import
  `server` (that would pull in the whole FastAPI app + its startup cost).

Run:  python mcp_server.py            # stdio MCP server
"""
from __future__ import annotations

import json
import logging
import os
import site
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

# Inside the desktop app this file is <app>/backend/src/mcp_server.py and the libraries
# are in the folder next to `src`. Taking them from there means an AI client has to name
# only the program and this file. On Windows it is also what makes `mcp` importable: it
# needs pywin32, which Python finds through a .pth file, and those are not read from
# PYTHONPATH.
_HERE = Path(__file__).resolve().parent
if _HERE.name == "src" and (_HERE.parent / "site-packages").is_dir():
    site.addsitedir(str(_HERE.parent / "site-packages"))

import db
import exposure_report as exposure_report_mod
import scenes
import search_match
import search_syntax
import settings
from mcp.server.fastmcp import FastMCP
from pathres import _display_path, _resolve_media_path

# Logging goes to stderr (never stdout — stdout is the MCP stdio channel).
LOGGER = logging.getLogger(__name__)

#: Sent to MCP clients at initialize, ahead of any tool description. It carries
#: what no single tool can: what this server may do, and where each kind of
#: field comes from — the layers differ a lot in how far they can be trusted.
INSTRUCTIONS = (
    "arkiv is the user's local media library (video, audio, images). This server "
    "is read-only: it searches and reads the library, it never ingests, edits or "
    "deletes. `path` is relative to the project root. `full_path`, where the file is "
    "on this computer, comes with it only if the user turned that on in arkiv's "
    "settings; an editor such as DaVinci Resolve needs it to import a clip.\n"
    "Say where a claim comes from, because the fields have different sources:\n"
    "- Transcripts are machine speech-to-text (Whisper by default, or another "
    "configured ASR engine), not human captions. Names and jargon can be "
    "misheard; a correction dictionary may have rewritten known terms.\n"
    "- Scene descriptions, content_type, atmosphere, focus_score and the other "
    "vision fields are written by a local vision model from one keyframe per "
    "scene: present them as the model's reading, not as fact.\n"
    "- A search result's `excerpt` is one sentence from either of them; "
    "`excerpt_source` says which. Without `match_words` none of the query's words is "
    "in it: the clip was found by meaning, which is no proof that it shows or says "
    "what was asked.\n"
    "- `people` and `who:` filters are human-entered labels, never face "
    "recognition. `camera_motion` is measured from the frames.\n"
    "- Absent or null means not produced for that clip (not analysed, not "
    "measured), not that the clip lacks it. If search returns "
    "`search_degraded: true`, results came from a text fallback; say so."
)

mcp = FastMCP("arkiv", instructions=INSTRUCTIONS)

#: Upper bound for `media_ids` on the per-clip tools. Scenes and transcripts are
#: the heavy payloads here; a cap keeps one call from swamping the context.
_BATCH_MAX = 10


# ── readiness ───────────────────────────────────────────────────────────────
_DB_READY = False


def _require_ready() -> None:
    """Fail a tool call with a clear, actionable message when the project root
    has no initialised database — instead of leaking a raw `no such table: media`
    to a downstream agent.

    Deliberately does NOT create the schema: this server is read-only, and
    `db.init_db()` prints progress to stdout (db.py), which would corrupt the
    stdio JSON-RPC channel. Cached once ready — the table does not un-exist.
    """
    global _DB_READY
    if _DB_READY:
        return
    with db.get_conn() as conn:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='media'"
        ).fetchone()
    if not exists:
        raise RuntimeError(
            "arkiv project root has no 'media' table — it is not initialised. "
            "Point ARKIV_PROJECT_ROOT at an existing arkiv library, or run an "
            "ingest there first. (db: {0})".format(db.get_db_path())
        )
    _DB_READY = True


# ── path safety ───────────────────────────────────────────────────────────────
def _safe_path(p: Optional[str]) -> Optional[str]:
    """Return a PROJECT_ROOT-relative path, never an absolute one.

    Thin alias for the HTTP API's `pathres._display_path` — deliberately the SAME
    guard object, not a same-looking copy. Both do: `db.to_relative`, and if the
    result is still absolute (out-of-root legacy row) fall back to a
    separator-agnostic basename, so a response can never expose the operator's
    directory tree — POSIX, Windows **or** UNC. Red line for this server (see the
    module docstring).

    This module carried its own copy from 2026-06-08 (a9c0838) because the logic
    lived in `server.py`, and importing that here would drag in the whole FastAPI
    app — there was nowhere to share from. R5-25 / round-5 #51 extracted it to the
    `pathres` leaf (70490fa, 2026-07-13), which is what finally makes one guard
    possible. And the copy had already drifted: it kept Codex round-1's reading
    that `C:/x` is a POSIX relative path under a drive-letter-named dir, while
    round-2 (fc35b8f, four hours later the same day) overruled that — "a Unix
    media dir literally named 'C:' is pathological… no-leak wins" — and treated
    `C:/` as a Windows absolute. That correction landed in `server.py` only and
    never reached here, so `C:/Users/me/x.mov` leaked whole over MCP for 38 days:
    on the one surface whose stated red line is "no absolute-path leak", and the
    only one facing untrusted downstream agents.
    """
    return _display_path(p)


#: True in one place only, main(): an MCP client on this computer started this
#: process and talks to it over stdio. The LAN server (mcp_http_server) serves the
#: same tools without going through main(), so whatever the setting says it can never
#: answer another machine with a full path.
_STDIO = False


def _full_paths() -> bool:
    """Whether results may say where a file is on this computer: the setting
    `mcp.full_paths` of this library. Off when it cannot be read (a library made
    before there was a settings table)."""
    if not _STDIO:
        return False
    try:
        return settings.mcp_full_paths()
    except Exception as exc:
        LOGGER.warning("mcp.full_paths could not be read, taken as off: %s", exc)
        return False


def _put_paths(out: Dict[str, Any], rec: Dict[str, Any], full_paths: bool) -> None:
    """`path` as always; `full_path` beside it when the user allows it."""
    out["path"] = _safe_path(rec.get("path"))
    if full_paths and rec.get("path"):
        try:
            out["full_path"] = _resolve_media_path(rec["path"])
        except ValueError:      # a row that points outside the library: not served either
            pass


# ── shaping ───────────────────────────────────────────────────────────────────
_LIGHT_FIELDS = ("id", "filename", "lang", "duration_s", "size_mb", "rating", "created_at")


def _light(rec: Dict[str, Any], full_paths: bool = False) -> Dict[str, Any]:
    """Lightweight record for list/search results (no transcript / frame_tags)."""
    out = {k: rec.get(k) for k in _LIGHT_FIELDS if k in rec}
    if rec.get("path"):
        _put_paths(out, rec, full_paths)
    return out


def _full(rec: Dict[str, Any], full_paths: bool = False) -> Dict[str, Any]:
    """Full record with every path field sanitized."""
    out = dict(rec)
    _put_paths(out, rec, full_paths)
    if "thumbnail_path" in out:
        out["thumbnail_path"] = _safe_path(rec.get("thumbnail_path"))
    return out


def _tag_names(media_id: int) -> List[str]:
    return [t["name"] for t in db.get_tags(media_id) if t.get("name")]


# ── impl (unit-testable; no MCP/stdio coupling) ───────────────────────────────
#: How long one search may spend on finding the nearest sentence of clips that were
#: found by meaning alone. A sentence costs one embedding (about 0.03 s on an M2 Max),
#: a clip has five of them, a long talk over a hundred.
_NEAREST_SECONDS = 3.0
_LONG_CLIP = 40     # sentences


def _attach_matches(items: List[Dict[str, Any]], records: List[Dict[str, Any]],
                    hits: Dict[int, Dict[str, Any]], query: str) -> None:
    """Put on each result the sentence that matched and when it is, the way the app's
    search box does (search_match). The app asks for the nearest sentence of a result
    found by meaning when its row comes into view; an agent gets all rows at once, so
    they are looked up here, best results first and the long clips last, so that one
    talk cannot use up the time of all the others. A result that is not reached keeps
    a sentence about the clip, without a time.

    An extra: when any of it fails the results go out as the index gave them."""
    try:
        rows = [{
            "id": rec["id"], "filename": rec.get("filename"), "ext": rec.get("ext"),
            "duration_s": rec.get("duration_s"), "excerpt": item.get("excerpt") or "",
            "tags": [{"name": t["name"], "source": t.get("source")}
                     for t in db.get_tags(rec["id"]) if t.get("name")],
        } for item, rec in zip(items, records)]
        lines = search_match.attach_descriptions(rows)
        source = search_match.attach_matches(rows, lines, hits, query)
    except Exception as exc:
        LOGGER.warning("mcp match lookup failed: %s", exc)
        return
    pending = sorted((row for row in rows if row.get("match_pending")),
                     key=lambda row: len(lines[row["id"]]) > _LONG_CLIP)
    try:
        nearest = search_match.nearest_matches(
            pending, {row["id"]: lines[row["id"]] for row in pending}, query, _NEAREST_SECONDS)
    except Exception as exc:
        LOGGER.warning("mcp nearest sentence lookup failed: %s", exc)
        nearest = {}
    for item, row in zip(items, rows):
        row.update(nearest.get(row["id"], {}))
        found = {"excerpt": row["excerpt"], "excerpt_source": source.get(row["id"]),
                 "match_start_s": row.get("match_start_s"), "match_words": row.get("match_words")}
        item.update({k: v for k, v in found.items() if v not in (None, "")})


def search_media_impl(
    query: str,
    limit: int = 20,
    _warnings: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """Semantic search with SQL text fallback. Returns lightweight records.

    ``_warnings``: optional out-param list; degraded-search messages (e.g.
    embedding dimension mismatch) are appended so the tool layer can surface
    them without changing this function's list return contract (audit M17).
    """
    query = (query or "").strip()
    if not query:
        return []
    limit = max(1, min(100, limit))
    full_paths = _full_paths()

    # `camera:a7s3 tag:海邊 shot:2025-10 …` → typed filters; `query` keeps the
    # free text. Same parser and SQL as the app's search box (search_syntax).
    try:
        query, conditions = search_syntax.parse(query)
    except search_syntax.QueryError as exc:
        raise ValueError("search filter: {0}".format(exc))
    cond_ids: Optional[set] = None
    if conditions:
        with db.get_conn() as conn:
            cond_ids = search_syntax.matching_ids(conn, conditions)
        if not query:
            # Filters only: the matching set is the answer, newest first.
            out = []
            for mid in sorted(cond_ids, reverse=True)[:limit]:
                rec = db.get_record_by_id(mid)
                if rec:
                    item = _light(rec, full_paths)
                    item["tags"] = _tag_names(mid)
                    out.append(item)
            return out

    # With filters, candidates are cut down AFTER retrieval — so retrieve as wide
    # as the app's search box does (routers/media.py SEARCH_CAP), not limit*3.
    candidates = limit * 3 if cond_ids is None else 2000

    enriched: List[Dict[str, Any]] = []
    records: List[Dict[str, Any]] = []      # the full row behind each result
    hits: Dict[int, Dict[str, Any]] = {}    # what the vector index matched, by media id
    seen: set = set()

    # 1. Semantic (vector) search — preferred. vectordb (and its heavy chromadb
    # dependency) is imported lazily HERE, not at module scope: the other tools
    # never touch a vector index, so the server must boot and serve them on
    # a box with no vector backend — and so tests/test_mcp_e2e.py can run on CI,
    # which installs none. Bind vdb to the module *or* None BEFORE the try, so the
    # `except vdb.EmbeddingDimensionMismatch` clause below can never reference an
    # unbound name when the import itself is what failed.
    try:
        import vectordb as vdb
    except Exception:
        vdb = None

    if vdb is not None:
        try:
            for r in vdb.search(query, n_results=candidates):
                mid = int(r["media_id"])
                if mid in seen or (cond_ids is not None and mid not in cond_ids):
                    continue
                rec = db.get_record_by_id(mid)
                if not rec:
                    continue
                seen.add(mid)
                item = _light(rec, full_paths)
                item["score"] = round(float(r.get("score", 0)), 4)
                if r.get("excerpt"):
                    item["excerpt"] = r["excerpt"]
                item["tags"] = _tag_names(mid)
                enriched.append(item)
                records.append(rec)
                hits[mid] = r
                if len(enriched) >= limit:
                    break
        # audit M17: split the dim-mismatch branch out of the blanket except — log
        # it and surface a degraded hint (mirrors server.py's search_degraded fix)
        # instead of silently SQL-degrading. SQL fallback still runs below.
        except vdb.EmbeddingDimensionMismatch as exc:
            LOGGER.warning("mcp semantic search degraded: %s", exc)
            if _warnings is not None:
                _warnings.append(str(exc))
            enriched, records, hits, seen = [], [], {}, set()
        except Exception:
            # Vector index unavailable/empty — degrade to SQL.
            enriched, records, hits, seen = [], [], {}, set()

    # 2. SQL text fallback (filename / transcript) when semantic found nothing.
    #    Wrapped so a genuine DB fault here surfaces as a clear error, kept
    #    distinct from the "vector index unavailable" degrade above — and not
    #    leaking a raw sqlite driver string to the agent.
    if not enriched:
        like = f"%{query}%"
        try:
            with db.get_conn() as conn:
                rows = conn.execute(
                    "SELECT * FROM media WHERE filename LIKE ? OR transcript LIKE ? "
                    "ORDER BY id LIMIT ?",
                    (like, like, limit if cond_ids is None else candidates),
                ).fetchall()
                for row in rows:
                    rec = dict(row)
                    mid = rec["id"]
                    if mid in seen or (cond_ids is not None and mid not in cond_ids):
                        continue
                    seen.add(mid)
                    item = _light(rec, full_paths)
                    item["tags"] = _tag_names(mid)
                    enriched.append(item)
                    records.append(rec)
        except sqlite3.OperationalError as exc:
            raise RuntimeError("arkiv database error during search: {0}".format(exc))

    enriched = enriched[:limit]
    _attach_matches(enriched, records[:limit], hits, query)
    return enriched


# The media columns that make a get_media payload large: the flat transcript plus
# the raw segment / word / per-frame JSON blobs. On an interview clip they are
# tens to hundreds of KB, and get_transcript already serves the text in a
# projected, sliceable form — so `light` drops exactly these.
_HEAVY_MEDIA_FIELDS = ("transcript", "segments_json", "words_json", "frame_tags")


def get_media_impl(
    media_id: int,
    light: bool = False,
    fields: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Metadata for one media item (sanitized paths + tags), or None.

    Default (light=False, fields=None) is the full record, unchanged. `light`
    drops _HEAVY_MEDIA_FIELDS; `fields` keeps only the named keys (plus `id`).
    An unknown field name is an error rather than a silently missing key."""
    rec = db.get_record_by_id(int(media_id))
    if not rec:
        return None
    out = _full(rec, _full_paths())
    out["tags"] = _tag_names(int(media_id))
    if light:
        for key in _HEAVY_MEDIA_FIELDS:
            out.pop(key, None)
    if fields is not None:
        wanted = [str(f) for f in fields]
        unknown = [f for f in wanted if f not in out and f not in _HEAVY_MEDIA_FIELDS]
        if unknown:
            raise ValueError("unknown field(s) {0}; available: {1}".format(
                ", ".join(unknown), ", ".join(sorted(out))))
        out = {k: out[k] for k in ["id"] + wanted if k in out}
    return out


def get_scenes_impl(media_id: int) -> Optional[Dict[str, Any]]:
    """Per-scene breakdown for one media item, or None if the id is unknown.

    The rec lookup is not redundant with get_frames: db.get_frames on an unknown
    id returns [], which is indistinguishable from a real clip that has no vision
    analysis yet. Fetch the record first so "no such media" (None) and "no scenes"
    (total: 0) stay different answers — and it carries duration_s anyway.
    """
    rec = db.get_record_by_id(int(media_id))
    if not rec:
        return None
    frames = db.get_frames(int(media_id))
    return scenes._scenes_for_mcp(int(media_id), rec, frames,
                                  db.get_identities(int(media_id)))


# segments_json / words_json hold whatever the transcribe backend produced, and
# the three backends do NOT agree: faster-whisper appends
# {text,start,end,no_speech_prob,avg_logprob,compression_ratio}; mlx-whisper
# (Darwin/arm64, i.e. every Mac ingest) passes its native dict through untouched,
# which additionally carries `seek`, `temperature` and a full `tokens` list —
# hundreds of token ids per segment; whisperx builds a third shape. So a verbatim
# passthrough would hand agents a payload whose shape depends on which machine
# ingested the clip, padded with decoder internals. Project onto the stable
# subset instead — which is exactly what transcribe.py:223-224 documents as the
# contract, and all the consumers (export.py, remotion-props) already assume.
_SEGMENT_KEYS = ("start", "end", "text")
_WORD_KEYS = ("word", "start", "end", "score")


def _json_rows(raw: Optional[str]) -> List[Dict[str, Any]]:
    """Parse a TEXT column holding a JSON list of dicts. Never raises: a corrupt
    column degrades to [] rather than taking the tool down (mirrors the defensive
    parse in export.py:134-141)."""
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return []
    if not isinstance(parsed, list):
        return []
    return [row for row in parsed if isinstance(row, dict)]


def _project(rows: List[Dict[str, Any]], keys: tuple) -> List[Dict[str, Any]]:
    return [{k: row.get(k) for k in keys} for row in rows]


def _project_segments(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Project segments onto {start,end,text}, plus speaker_id ONLY when present
    (A4). Keeping speaker_id conditional means non-diarized clips return the exact
    pre-A4 shape, so existing get_transcript consumers are unaffected."""
    out = []
    for row in rows:
        seg = {k: row.get(k) for k in _SEGMENT_KEYS}
        sid = row.get("speaker_id")
        if sid:
            seg["speaker_id"] = sid
        out.append(seg)
    return out


def _overlaps(row: Dict[str, Any], start_s: Optional[float], end_s: Optional[float]) -> bool:
    """True when [row.start, row.end] overlaps the requested window by more than
    a point. A row whose timing is missing or non-numeric cannot be placed in
    time, so it is left out of a sliced read rather than guessed into it."""
    try:
        r_start = float(row.get("start"))
        r_end = float(row.get("end"))
    except (TypeError, ValueError):
        return False
    if start_s is not None and r_end <= start_s:
        return False
    if end_s is not None and r_start >= end_s:
        return False
    return True


def get_transcript_impl(
    media_id: int,
    include_words: bool = False,
    max_words: int = 5000,
    start_s: Optional[float] = None,
    end_s: Optional[float] = None,
    segments_only: bool = False,
) -> Optional[Dict[str, Any]]:
    """Transcript + timecodes for one media item, or None.

    start_s / end_s (either or both) keep only segments (and words) that overlap
    that window, and `transcript` becomes the text of just those segments.
    segments_only drops the flat `transcript` key. With neither, the shape is
    exactly the pre-existing one."""
    if start_s is not None:
        start_s = float(start_s)
    if end_s is not None:
        end_s = float(end_s)
    if start_s is not None and end_s is not None and end_s <= start_s:
        raise ValueError("end_s must be greater than start_s")
    ranged = start_s is not None or end_s is not None

    rec = db.get_record_by_id(int(media_id))
    if not rec:
        return None
    word_rows = _json_rows(rec.get("words_json"))
    all_segments = _project_segments(_json_rows(rec.get("segments_json")))
    segments = all_segments
    transcript = rec.get("transcript")
    if ranged:
        segments = [seg for seg in all_segments if _overlaps(seg, start_s, end_s)]
        # No segment timing (pre-9.4 clips) = the flat text cannot be cut by
        # time. Say so instead of handing back the whole text or a silent "".
        if all_segments:
            transcript = "\n".join(
                (seg.get("text") or "").strip() for seg in segments if seg.get("text"))
        else:
            transcript = None
    out = {
        # unchanged keys — pre-existing consumers keep working verbatim
        "id": rec.get("id"),
        "filename": rec.get("filename"),
        "lang": rec.get("lang"),
        "transcript": transcript,
        # new: the timecodes. `segments` is the point of this tool — an agent
        # that only gets flat text cannot cut on a quote.
        "duration_s": rec.get("duration_s"),
        "segments": segments,
        # advertise word-level availability without paying for it
        "has_words": bool(word_rows),
    }
    if segments_only:
        del out["transcript"]
    if ranged:
        out["range"] = {"start_s": start_s, "end_s": end_s}
        if not all_segments:
            out["range_unavailable"] = True
    if include_words:
        words = _project(word_rows, _WORD_KEYS)
        if ranged:
            words = [w for w in words if _overlaps(w, start_s, end_s)]
        out["words"] = words[:max_words]
        out["words_truncated"] = len(words) > max_words
    return out


def list_recent_impl(limit: int = 20) -> List[Dict[str, Any]]:
    """Most recent media (lightweight), newest first.

    `db.get_media_list` paginates by `id` ASC (oldest first), so reusing it would
    return the OLDEST ingests — the opposite of this tool's contract. Query
    descending instead.
    """
    limit = max(1, min(100, limit))
    with db.get_conn() as conn:
        rows = conn.execute(
            f"SELECT {db.LIGHT_COLS} FROM media ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    full_paths = _full_paths()
    return [_light(dict(r), full_paths) for r in rows]


def library_stats_impl() -> Dict[str, Any]:
    """Library aggregate stats."""
    return db.get_stats()


def list_tags_impl(limit: int = 30) -> List[Dict[str, Any]]:
    """Top tags by frequency."""
    limit = max(1, min(200, limit))
    return db.get_top_tags(limit)


# export_project: the whole library (or a filtered slice of it) in one pass —
# transcript segments + scene descriptions + timecodes per clip. The per-clip
# tools above answer "this clip"; planning a cut across a shoot needs "every
# clip", which before this meant reading the SQLite file directly (2026-10-14).
_EXPORT_SCENE_KEYS = ("start_s", "end_s", "description", "content_type")
EXPORT_MAX_LIMIT = 100
EXPORT_DEFAULT_MAX_CHARS = 30000


def _export_item(rec: Dict[str, Any], include_transcript: bool,
                 include_scenes: bool, full_paths: bool = False) -> Dict[str, Any]:
    mid = int(rec["id"])
    item: Dict[str, Any] = {"id": mid, "filename": rec.get("filename")}
    _put_paths(item, rec, full_paths)
    item.update({
        "duration_s": rec.get("duration_s"),
        "lang": rec.get("lang"),
        "rating": rec.get("rating"),
        "tags": _tag_names(mid),
    })
    if include_transcript:
        segments = _project_segments(_json_rows(rec.get("segments_json")))
        if segments:
            item["segments"] = segments
        else:
            # Clips transcribed before segment timing was stored: flat text only.
            item["transcript"] = rec.get("transcript") or ""
    if include_scenes:
        payload = scenes._scenes_core(mid, rec, db.get_frames(mid))
        idents = db.get_identities(mid)
        item["scenes"] = []
        for sc in payload["scenes"]:
            row = {k: sc.get(k) for k in _EXPORT_SCENE_KEYS}
            # same rule + same conditionality as get_scenes' `people`
            scenes._append_people(row, idents)
            item["scenes"].append(row)
    return item


def export_project_impl(
    filters: str = "",
    cursor: int = 0,
    limit: int = 20,
    include_transcript: bool = True,
    include_scenes: bool = True,
    max_chars: int = EXPORT_DEFAULT_MAX_CHARS,
) -> Dict[str, Any]:
    """One page of the library, oldest id first, resumable by `next_cursor`.

    Pages stop at `limit` clips OR when the serialized page would pass
    `max_chars`, whichever comes first — a shoot's worth of transcripts does not
    fit one response. A page always carries at least one clip (else a single
    oversized clip would stall the cursor forever); `oversized` flags that case.
    """
    text, conditions = search_syntax.parse(filters or "")
    if text.strip():
        raise ValueError(
            "export_project takes filters only (tag:/camera:/lang:/rating:/type:/shot:/who:); "
            "free text {0!r} is a search — use search_media for that".format(text))
    limit = max(1, min(EXPORT_MAX_LIMIT, int(limit)))
    max_chars = max(1000, int(max_chars))
    cursor = max(0, int(cursor))
    with db.get_conn() as conn:
        if conditions:
            ids = sorted(search_syntax.matching_ids(conn, conditions))
        else:
            ids = [r[0] for r in conn.execute("SELECT id FROM media ORDER BY id").fetchall()]
    remaining = [i for i in ids if i > cursor]

    full_paths = _full_paths()
    items: List[Dict[str, Any]] = []
    used = 0
    oversized = False
    for mid in remaining:
        if len(items) >= limit:
            break
        rec = db.get_record_by_id(mid)
        if not rec:
            continue  # deleted between the id scan and now
        item = _export_item(rec, include_transcript, include_scenes, full_paths)
        size = len(_j(item))
        if items and used + size > max_chars:
            break
        if not items and size > max_chars:
            oversized = True
        items.append(item)
        used += size
    last = items[-1]["id"] if items else cursor
    more = any(i > last for i in remaining)
    return {
        "filters": search_syntax.describe("", conditions)["filters"],
        "total_matching": len(ids),
        "returned": len(items),
        "next_cursor": last if more else None,
        "oversized": oversized,
        "items": items,
    }


def exposure_report_impl(terms: Any, filters: str = "", group_by: str = "",
                         limit: int = 50, offset: int = 0) -> Dict[str, Any]:
    if isinstance(terms, str):
        terms = [terms]
    limit = max(1, min(200, int(limit or 50)))
    return exposure_report_mod.build_exposure_report(
        list(terms or []), filters=(filters or None), group_by=(group_by or None),
        limit=limit, offset=offset)


# ── MCP tools ─────────────────────────────────────────────────────────────────
# Tools return JSON strings (ensure_ascii=False keeps Chinese readable, matching
# export.py) — an unambiguous, version-stable contract across MCP SDK releases.
def _one_or_many(impl, media_id: Optional[int], media_ids: Optional[List[int]], **kw) -> Any:
    """Single id -> the impl's own shape (object or null), unchanged for existing
    callers. media_ids -> {items, missing}: unknown ids are listed in `missing`
    instead of dropped, so "not found" stays distinguishable from "fewer clips"."""
    if (media_id is None) == (media_ids is None):
        raise ValueError("pass exactly one of media_id or media_ids")
    if media_ids is None:
        return impl(int(media_id), **kw)
    ids = [int(i) for i in media_ids]
    if not ids:
        raise ValueError("media_ids is empty")
    if len(ids) > _BATCH_MAX:
        raise ValueError("media_ids takes at most %d ids per call (got %d)" % (_BATCH_MAX, len(ids)))
    items: List[Any] = []
    missing: List[int] = []
    for mid in ids:
        rec = impl(mid, **kw)
        if rec is None:
            missing.append(mid)
        else:
            items.append(rec)
    return {"items": items, "missing": missing}


def _j(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


@mcp.tool()
def search_media(query: str, limit: int = 20) -> str:
    """Search the local media library by natural-language query, with optional filters.

    Semantic search over transcripts + vision tags, falling back to
    filename/transcript text match.

    Filters go in the same string as `key:value` (quote values with spaces):
      tag:海邊          clip has a tag containing this
      camera:a7s3       camera model contains this
      lang:zh           transcript language
      rating:good       good / review / ng / unrated
      type:video        video / audio / image
      shot:2025-10      the day the camera rolled: YYYY, YYYY-MM, YYYY-MM-DD,
                        or a range 2025-10-01..2025-10-15 (NOT the ingest date)
      who:小明          a person manually annotated on the clip (substring;
                        human-entered labels, not face recognition)
    e.g. `"格爾木氧氣" camera:a7s3 shot:2025-10`. Filters alone (no text) list
    every matching clip, newest first. An invalid filter value is an error, not
    silently ignored; any other `word:word` is treated as plain text.

    Returns a JSON list of lightweight records, best match first:
    {id, filename, path, score, excerpt, excerpt_source, match_start_s,
    match_words, tags, lang, duration_s}. What is not known is left out.
    - excerpt: the sentence that matched. excerpt_source says where it is from:
      "transcript" (speech-to-text) or "vision" (the vision model, about one frame).
    - match_start_s: when that is, in seconds from the start of the clip. A place to
      look, not an edit point: take in and out from get_scenes or get_transcript.
      Left out for a still, for a clip found by its name or by a tag somebody typed,
      and when the time is not known.
    - match_words: the query's words that are in the excerpt. Left out when there are
      none: the clip was found by meaning and this is its nearest sentence. The
      nearest clips come back for every query, so being listed, or a score, is no
      proof that a clip shows or says what was asked.
    - full_path: where the file is on this computer. Only there if the user turned it
      on in arkiv (Settings > Advanced).
    If semantic search is degraded (e.g. embedding index needs a rebuild), the
    response is instead {items, search_degraded: true, warning}.
    """
    _require_ready()
    # audit M17: surface degraded-search hint instead of silently falling back.
    warnings: List[str] = []
    items = search_media_impl(query, limit, _warnings=warnings)
    if warnings:
        return _j({"items": items, "search_degraded": True, "warning": warnings[0]})
    return _j(items)


@mcp.tool()
def get_media(
    media_id: int,
    light: bool = False,
    fields: Optional[List[str]] = None,
) -> str:
    """Metadata for one media item (relative paths, tags, vision fields).

    By default this is the FULL record, which includes the whole transcript and
    the raw segments_json / words_json / frame_tags blobs — on a long interview
    that is a very large payload. For the text, call get_transcript instead (it
    can return just a time range); for the visual side, get_scenes.

    light=true   drop transcript, segments_json, words_json and frame_tags
    fields=[...] return only these keys (plus id), e.g.
                 ["filename", "duration_s", "camera_model", "tags"]. An unknown
                 name is an error that lists the available ones.

    Returns a JSON object, or null if the id is unknown.
    """
    _require_ready()
    return _j(get_media_impl(media_id, light=light, fields=fields))


@mcp.tool()
def get_scenes(media_id: Optional[int] = None, media_ids: Optional[List[int]] = None) -> str:
    """Timecoded scene breakdown for one media item — what happens, and when.

    Pass `media_id` for one clip, or `media_ids` (up to 10) to compare several in
    one call — batch rather than calling once per clip. With `media_ids` the
    result is {items: [<object below>, ...], missing: [ids not found]}.

    Use this to decide WHICH PART of a clip to use: search_media/get_media answer
    "which clip", this answers "which seconds of it". Each scene starts at one
    analysed keyframe, with vision analysis of that keyframe. NOT every start_s
    is a shot change: clips under 60 s (and longer clips where no cut was
    found) are sampled at evenly spaced points instead — check
    `boundary_source` before treating start_s as an edit point.

    Returns a JSON object, or null if the id is unknown:
      {media_id, media_duration_s, total, scenes: [...]}

    Each scene:
      scene_index    int    0-based, in playback order
      start_s        float  scene start, seconds from clip start
      end_s          float  = next scene's start_s; the last scene ends at
                            media_duration_s
      duration_s     float  end_s - start_s
      description    str    what the keyframe shows (may be "" if not analysed)
      content_type   str    e.g. Establishing / B-Roll / A-Roll / Talking-Head
      focus_score    int    1-5, higher = sharper
      atmosphere     str
      energy         str
      edit_position  str    where this shot would sit in a cut
      edit_reason    str
      stability      str
      exposure       str
      audio_quality  str
      keyframe_path  str    PROJECT_ROOT-relative path to the keyframe JPEG.
                            Present only when a keyframe exists.
      boundary_source str   what placed start_s: "scene-detect" = a hard cut
                            was detected there; "dissolve" = the middle of a
                            gradual cross-fade / fade; "fixed-sample" = an
                            evenly spaced sample point, not a shot change.
                            Absent = ingested before this was recorded
                            (unknown) — re-ingest with --refresh to get it.
      camera_motion  obj    What the CAMERA does in this scene (pan / zoom /
                            shake). Present only when measured — the pass is
                            opt-in (`ingest.py --camera-motion`, backfill with
                            `--refresh-motion`); absent = not measured, NOT static.
                            Keys, in order:
          pan      float  horizontal travel, px/s in a 160-px-wide frame
          net      float  signed travel; > 0 = camera panned LEFT, < 0 = RIGHT
          jitter   float  mean change of direction between 0.5 s steps (shake)
          zoom     float  scale travel, %/s
          znet     float  signed; > 0 = zoom IN, < 0 = OUT
          zjitter  float  instability of the scale signal (trust check on znet)
          pan_dir  str|null  "left"/"right" when |net| >= 2.0 and jitter <= 6.0
          zoom_dir str|null  "in"/"out" when |znet| >= 3.0 and zjitter <= 4.0
                            e.g. "a clean left-right pan" = pan_dir not null;
                            "the shaky take" = higher jitter among siblings.
      people         list[str]  Names a person manually annotated as on screen
                            during any part of this scene (whole-clip
                            annotations apply to every scene). Present only
                            when the clip has at least one annotation — absent
                            = nobody annotated this clip, [] = annotated, but
                            no one marked in this range. Human-entered labels,
                            never face recognition. Always last.

    Every vision field is present on every scene, but is null when that clip has
    not been analysed — check for null rather than for the key. Values are in the
    library's own language (typically Chinese).
    """
    _require_ready()
    return _j(_one_or_many(get_scenes_impl, media_id, media_ids))


@mcp.tool()
def get_transcript(
    media_id: Optional[int] = None,
    include_words: bool = False,
    media_ids: Optional[List[int]] = None,
    start_s: Optional[float] = None,
    end_s: Optional[float] = None,
    segments_only: bool = False,
) -> str:
    """Speech transcript for one media item, with per-segment timecodes.

    Pass `media_id` for one clip, or `media_ids` (up to 10) for several in one
    call — batch rather than calling once per clip. With `media_ids` the result
    is {items: [<object below>, ...], missing: [ids not found]}.

    Use `segments` to locate a quote in time: the flat `transcript` string tells
    you WHAT was said, `segments` tells you WHEN — which is what you need in order
    to cut on it. Pair with get_scenes for the visual side.

    Returns a JSON object, or null if the id is unknown:
      id           int
      filename     str
      lang         str    detected language, e.g. "zh"
      transcript   str    the whole transcript as flat text
      duration_s   float  clip duration, bounding the timecodes below
      segments     list   [{start, end, text}] — seconds from clip start.
                          EMPTY for clips transcribed before segment timing was
                          stored; fall back to `transcript` in that case.
      has_words    bool   whether word-level timing exists for this clip

    With include_words=true, adds:
      words            list  [{word, start, end, score}] — score is 0-1 confidence
      words_truncated  bool  true if the list was capped (at 5000 words)

    Leave include_words FALSE unless you specifically need word-level timing (for
    caption building, say): a feature-length clip holds tens of thousands of words
    and that payload can swamp your context. Segment timing is enough to locate
    and cut a quote. Check has_words first — asking for words on a clip that has
    none just returns [].

    Read only the part you need:
      start_s / end_s  seconds; either or both. Keeps only segments (and words)
                       that overlap the window, and `transcript` becomes the text
                       of just those segments (newline-joined). Adds
                       range: {start_s, end_s}. A clip without segment timing
                       cannot be cut by time: it then returns transcript: null,
                       segments: [] and range_unavailable: true.
      segments_only    true = omit the flat `transcript` key (the same text is
                       in `segments`), halving the payload.
    Both apply to every clip when used with media_ids.
    """
    _require_ready()
    return _j(_one_or_many(get_transcript_impl, media_id, media_ids,
                           include_words=include_words, start_s=start_s,
                           end_s=end_s, segments_only=segments_only))


@mcp.tool()
def list_recent(limit: int = 20) -> str:
    """Most recently ingested media (lightweight). Returns a JSON list."""
    _require_ready()
    return _j(list_recent_impl(limit))


@mcp.tool()
def library_stats() -> str:
    """Library totals: count, transcribed, total duration/size, languages.

    Returns a JSON object.
    """
    _require_ready()
    return _j(library_stats_impl())


@mcp.tool()
def list_tags(limit: int = 30) -> str:
    """Top tags in the library by frequency. Returns a JSON list of {name, count}."""
    _require_ready()
    return _j(list_tags_impl(limit))


@mcp.tool()
def export_project(
    filters: str = "",
    cursor: int = 0,
    limit: int = 20,
    include_transcript: bool = True,
    include_scenes: bool = True,
    max_chars: int = EXPORT_DEFAULT_MAX_CHARS,
) -> str:
    """Bulk read of the whole library: every clip's transcript segments AND scene
    descriptions with timecodes, page by page. Use this to plan across a shoot
    ("which clips mention X and show Y") instead of calling get_transcript /
    get_scenes once per clip.

    filters  same filter syntax as search_media, filters only — e.g.
             "shot:2026-10 camera:fx3", "tag:訪談 rating:good", "who:小明". "" = everything.
             Free text is rejected: that is a search, use search_media.
    cursor   0 for the first page, then pass back `next_cursor`.
    limit    max clips per page (1-100).
    max_chars  soft cap on the page's JSON size; the page ends early to stay
             under it. Lower it if your context is tight.

    Returns a JSON object:
      filters         how the filters were understood
      total_matching  clips matching the filters (all pages)
      returned        clips in this page
      next_cursor     int to fetch the next page, or null when done
      oversized       true when this page's single clip alone exceeds max_chars
      items           [{id, filename, path, duration_s, lang, rating, tags,
                        segments: [{start, end, text}]   (or `transcript` str
                                                          when no timing exists),
                        scenes: [{start_s, end_s, description, content_type,
                                  [people]}]}]
                    `people` follows the get_scenes rule (present only on
                    clips with person annotations).
    Timecodes are seconds from clip start. Set include_transcript /
    include_scenes false to drop either half and fit more clips per page.
    """
    _require_ready()
    try:
        return _j(export_project_impl(filters, cursor, limit, include_transcript,
                                      include_scenes, max_chars))
    except search_syntax.QueryError as exc:
        raise ValueError("export_project filter: {0}".format(exc))


@mcp.tool()
def exposure_report(terms: List[str], filters: str = "", group_by: str = "",
                    limit: int = 50, offset: int = 0) -> str:
    """Brand / product / object exposure across the library: how many clips show
    it, for how many seconds in total, and in which scenes.

    A scene hits when ANY term appears in its keyframe's vision description or
    vision tags (case-, width- and Traditional/Simplified-insensitive). Exposure
    seconds = the full duration of each hit scene, using the same scene cut as
    get_scenes. This is matched against VLM descriptions, NOT frame-by-frame
    detection: it misses and mislabels, and a hit scene counts in full even if
    the object is only on screen for part of it. Always relay `method.note` to
    the person you are answering.

    Args:
      terms     one or more words, e.g. ["古河", "FURUTECH"]
      filters   optional search-box filters narrowing the clips considered,
                e.g. "shot:2026-10 camera:fx3" (key:value only, no free text)
      group_by  "" / "date" (shoot day) / "camera"
      limit, offset  page the per-clip `clips` list (limit 1-200); every total,
                `by_term` and `groups` always cover ALL hit clips

    Returns a JSON object: {terms, filters, method, clips_in_scope,
    clips_unanalysed, clips_hit, scenes_hit, exposure_s, by_term, [group_by,
    groups], clips_total, offset, clips: [{media_id, filename, path (relative),
    shot_date, camera, media_duration_s, hit_scenes, exposure_s, scenes: [
    {scene_index, start_s, end_s, duration_s, matched_terms, content_type,
    description (truncated), tags}]}]}
    """
    _require_ready()
    try:
        report = exposure_report_impl(terms, filters, group_by, limit, offset)
    except exposure_report_mod.ReportError as exc:
        raise ValueError(str(exc))
    return _j(report)


def _prewarm_vectordb() -> None:
    """Load vectordb (→ chromadb → numpy) BEFORE the stdio transport starts.

    F3 / AC2 (2026-07-28, Windows root cause). `search_media_impl` imports
    vectordb lazily, which is right for callers in general — but inside the stdio
    server that import happens while the transport is already running, and on
    Windows that deadlocks the process permanently:

      mcp.server.stdio parks a worker thread in a blocking `readline()` on the
      stdin PIPE (anyio's AsyncFile iteration). Importing numpy while a thread
      sits in that pipe read never returns — numpy's import stops at
      `numpy._core._multiarray_umath` (the OpenBLAS-linked extension) and the
      whole interpreter wedges. Reproduced without mcp at all: two idle threads
      + `import numpy` = 0.09s; one thread blocked on a stdin pipe read +
      `import numpy` = deadlock. Not version-driven — identical on mcp 1.2.1,
      1.27.0 and 1.28.1 (SDK × Windows matrix, 2026-07-28).

    Doing the import here — on the main thread, before `mcp.run()` spawns that
    reader — loads the DLLs while nothing is parked on the pipe, so the first
    `search_media` call is also fast instead of paying import cost mid-session.

    Deliberately silent on failure: a box with no vector backend must still boot
    and serve the tools that never touch an index (the lazy import in
    `search_media_impl` stays as the real fallback and degrades to SQL there).
    """
    try:
        import vectordb  # noqa: F401
    except Exception:
        pass


def main() -> None:
    global _STDIO
    _STDIO = True
    _prewarm_vectordb()
    mcp.run()


if __name__ == "__main__":
    main()
