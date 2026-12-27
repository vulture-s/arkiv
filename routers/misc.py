"""Leftover singleton routes (R5-25 / round-5 #51 router split).

The handlers that don't form a larger group but still leave server.py as a pure
app shell: /api/stream (range-friendly playback, serves the H.264 proxy when the
source codec is browser-incompatible), /api/media/{id}/original (the camera file,
never a proxy), /api/embed/rebuild (single-flight semantic
index rebuild), /api/open-file (OS-level open/reveal — videos_write gated), and
the unauthenticated /api/client-log diagnostics sink (+ its _log_safe sanitiser).

_proxy_ready + _resolve_media_path come from pathres; the embed single-flight
guard + _rebuild_embeddings worker from state (the ONE shared instance);
_assert_same_site from webguard. No server import, no cycle.
"""
import hashlib
import mimetypes
import os
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Request
from apimsg import ApiError, api_msg
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

import codec
import config
import db
import mediatypes
from auth import require_scopes
from pathres import _proxy_ready, _resolve_media_path, editor_proxy_for
from state import _rebuild_embeddings, embed_rebuild as _embed_guard
from webguard import _assert_same_site

router = APIRouter()


def _log_safe(text: str, limit: int) -> str:
    """Strip control chars (newlines, ANSI/terminal escapes) and truncate, so a
    value printed to the server terminal/log can't forge lines or fill disk."""
    if not text:
        return ""
    cleaned = "".join(c for c in text if c == " " or (0x20 <= ord(c) < 0x7F) or ord(c) >= 0x80)
    return cleaned[:limit]


class OpenFileRequest(BaseModel):  # audit M22: malformed JSON → clean 422, not a raw 500
    # `path` alone cannot identify a clip from a library indexed before the
    # relative-path migration: `_display_path` reduces an absolute path outside
    # PROJECT_ROOT to its basename so the response can't leak the operator's
    # directory tree, the UI hands that basename back, and `is_processed
    # ("clip.mp4")` matches nothing — every "Show in Finder" on such a library is
    # a 403. `media_id` names the row directly and closes that gap.
    path: str = ""
    media_id: Optional[int] = None
    reveal: bool = False


class ClientLogRequest(BaseModel):
    # audit M22: the model's job is turning malformed JSON into a 422 instead of
    # a raw 500. Fields stay Any (the WebView occasionally logs non-string
    # payloads); the handler stringifies + sanitizes as before.
    level: Any = "info"
    msg: Any = ""


# Issue #558: the words a `never` library's 409 carries. Kept as constants so the
# tests and the frontend agree on the code without either re-typing the prose.
PROXIES_DISABLED_CODE = "proxies_disabled"
PROXIES_DISABLED_MESSAGE = (
    "此素材庫已停用 proxy（ingest.proxies = never），因此此素材沒有可在瀏覽器播放的版本。"
    "請改用能直接播放原始檔的 macOS App 或 Safari，或只為此素材建立 proxy；"
    "若要為整個素材庫建立，請執行 `ingest.py --regenerate-proxies`。"
)


def _need_proxy_response(media_id: int, rec: dict, reason: str) -> JSONResponse:
    """The 409 half of the build_proxies() ↔ /api/stream pair.

    In an `auto` library the body is byte-for-byte what it always was: the next
    ingest's Phase 3 will build this proxy, so "build a proxy" is the whole story.
    In a `never` library that story is false — Phase 3 will skip this clip on
    every run — so the body says so (`code`, `message`, a hint naming the command
    that does build it). `need_proxy` stays true: the file does need one, and the
    per-clip build endpoint still builds it on an explicit click."""
    content = {
        "need_proxy": True,
        "media_id": media_id,
        "filename": rec.get("filename"),
        "reason": reason,
        "hint": "POST /api/proxy/build to queue proxy generation",
    }
    try:
        import settings
        mode = settings.ingest_proxies()
    except Exception:  # noqa: BLE001 — a settings read must not turn a 409 into a 500
        mode = config.PROXIES_MODE
    if mode == "never":
        content["code"] = PROXIES_DISABLED_CODE
        content["proxies"] = "never"
        content["message"] = PROXIES_DISABLED_MESSAGE
        content["hint"] = ("proxies are disabled for this library: play the original in a "
                           "player that decodes it, POST /api/proxy/build/{id} for this clip, "
                           "or run `ingest.py --regenerate-proxies`")
    return JSONResponse(status_code=409, content=content)


def _source_headers(source: str) -> dict:
    """For a client that keeps the file: whether it got the original or a proxy, and which
    library it came from. Ids start over in every library, so an id alone does not name a
    clip. The library's name is opaque; no path leaves the server."""
    library = hashlib.sha256(str(Path(db.get_db_path()).resolve()).encode("utf-8")).hexdigest()[:16]
    return {"X-Arkiv-Source": source, "X-Arkiv-Library": library}


@router.get("/api/media/{media_id}/original")
def original_media(media_id: int, _tok: dict = Depends(require_scopes("videos_read"))):
    """The original file and nothing else, whatever its codec.

    /api/stream answers "what can a browser play" and may hand over a low-resolution proxy.
    A client that edits with the file needs this one, and a 404 when the original is out of
    reach — then it can fall back knowingly instead of cutting with a proxy."""
    rec = db.get_record_by_id(media_id)
    if not rec:
        raise HTTPException(404, "找不到素材")
    file_path = Path(_resolve_media_path(rec["path"]))
    if not file_path.is_file():
        raise HTTPException(404, "找不到檔案")
    if file_path.suffix.lower() not in mediatypes.MEDIA_EXT:
        raise HTTPException(403, "不是媒體檔案")
    return FileResponse(
        path=str(file_path),
        media_type=mimetypes.guess_type(str(file_path))[0] or "application/octet-stream",
        filename=file_path.name,
        headers=_source_headers("original"),
    )


@router.get("/api/stream/{media_id}")
def stream_media(media_id: int, _tok: dict = Depends(require_scopes("videos_read"))):
    """Stream a media file with range request support for seeking.
    Serves H.264 proxy if available (for browser-incompatible codecs like ProRes/HEVC).
    """
    rec = db.get_record_by_id(media_id)
    if not rec:
        raise HTTPException(404, "找不到素材")
    # Proxy filename is hash-scoped by absolute source path so that a
    # proxies/ directory copied between installations cannot serve another
    # user's content under the same media_id.
    resolved_src = _resolve_media_path(rec["path"])

    # Pick a candidate first, then put EVERY candidate through the same gate.
    # The old shape returned arkiv's proxy early, which was fine while ours was
    # the only alternative — it is H.264 by construction. It stops being fine the
    # moment a second candidate exists: a ProRes original sitting next to a ProRes
    # sidecar proxy would have been declared playable purely because a file was
    # found, and the browser would show "cannot play" with no explanation.
    arkiv_proxy = config.proxy_path_for(media_id, resolved_src)
    if _proxy_ready(arkiv_proxy):
        # Ours is H.264 by construction — the one candidate that needs no probe.
        return FileResponse(
            path=str(arkiv_proxy),
            media_type="video/mp4",
            filename=Path(resolved_src).stem + "_proxy.mp4",
            headers=_source_headers("proxy"),
        )

    # A cutting-room sidecar. `.mxf` is excluded on purpose: a browser cannot demux
    # it whatever the codec inside, so serving one is a guaranteed black player.
    file_path = editor_proxy_for(resolved_src, rec.get("duration_s"), rec.get("fps"),
                                 exts=(".mp4", ".mov"))
    serving_editor_proxy = file_path is not None
    if file_path is None:
        file_path = Path(resolved_src)
    if not file_path.exists():
        raise HTTPException(404, "找不到檔案")
    # Only serve known media extensions
    if file_path.suffix.lower() not in mediatypes.MEDIA_EXT:
        raise HTTPException(403, "不是媒體檔案")

    # Phase 7.7g: HEVC/ProRes 沒對應 proxy 時不要 silently 送原檔（Chrome/WKWebView
    # 都播不出來，使用者只看到「無法播放」），改回 409 + JSON，前端可 surface
    # 「需先建 proxy」的引導 + POST /api/proxy/build 觸發背景生成。
    # tri-state: NEEDED → 409；NOT_NEEDED / UNKNOWN（ffprobe 失敗、binary 缺、
    # NAS unreachable）→ fall through，維持送原檔的舊 fallback 行為。
    # audit M24: use the codec persisted at ingest instead of re-running ffprobe
    # on EVERY playback; only probe when the column is NULL (legacy rows) and
    # backfill so the next play is probe-free. None (probe failed / audio-only)
    # keeps the UNKNOWN fall-through behavior.
    # The container decides first, and without a probe: an AVCHD .mts holds plain
    # H.264, so the codec check says "playable" and we hand over bytes the browser
    # cannot demux. That is a black player with no error rather than a 409 the UI
    # can turn into "build a proxy".
    if codec.container_needs_remux(str(file_path)):
        return _need_proxy_response(
            media_id, rec,
            "container cannot be demuxed in a browser ({0}); proxy required".format(
                file_path.suffix.lower()),
        )

    if serving_editor_proxy:
        # Probe the CANDIDATE, never the record: `media.codec` describes the
        # original, and a sidecar is frequently a different codec (that is the
        # point of it). And do NOT write the answer back — backfilling
        # `media.codec` from a proxy would make the library claim the camera
        # original is H.264, which every later decision then acts on.
        stored_codec = codec.probe_codec(str(file_path))
    else:
        stored_codec = (rec.get("codec") or "").strip().lower() or None
        # Issue #521: an audio file has no video codec to backfill. Probing it
        # used to answer with its cover art (`mjpeg`) and write that into
        # `media.codec`; the codec gate below never applies to audio anyway.
        if stored_codec is None and file_path.suffix.lower() not in mediatypes.AUDIO_EXT:
            stored_codec = codec.probe_codec(str(file_path))
            if stored_codec:
                try:
                    with db.get_conn() as conn:
                        conn.execute("UPDATE media SET codec=? WHERE id=?", (stored_codec, media_id))
                except Exception:
                    pass  # backfill is best-effort; playback must not fail on it
    # 🔴 Only video files get the codec gate (issue #420). The question "can a
    # browser play this codec" is meaningless for the other two kinds and
    # actively harmful to ask:
    #   a JPEG still probes as `mjpeg`  → a 409 would break every image preview
    #   an MP3 probes as `mp3`          → a 409 would break every audio preview
    # Gating on VIDEO_EXT rather than on "not an image" covers both; the audio
    # half is easy to miss because images are the case people remember.
    if file_path.suffix.lower() in mediatypes.VIDEO_EXT and stored_codec:
        playable = codec.is_browser_playable_video(stored_codec)
        # None = ffprobe could not tell us. Fall through and let the browser try,
        # exactly as before — a 409 there would blame the codec for a probe that
        # never ran.
        if playable is False:
            in_proxy_set = stored_codec in codec.PROXY_CODECS
            return _need_proxy_response(
                media_id, rec,
                "browser-incompatible codec (HEVC/ProRes); proxy required for playback"
                if in_proxy_set else
                "browser cannot decode this codec ({0}); proxy required for playback".format(
                    stored_codec),
            )

    mime, _ = mimetypes.guess_type(str(file_path))
    if not mime:
        mime = "video/mp4"
    return FileResponse(
        path=str(file_path),
        media_type=mime,
        filename=file_path.name,
        headers=_source_headers("proxy" if serving_editor_proxy else "original"),
    )


@router.post("/api/embed/rebuild")
def embed_rebuild(request: Request, background_tasks: BackgroundTasks, _tok: dict = Depends(require_scopes("ingest_write"))):
    """Drop + rebuild the ChromaDB semantic index from all media.
    Wired to 進階設定 → 搜尋引擎 → 「重建向量索引」button."""
    _assert_same_site(request)  # audit M14
    with db.get_conn() as conn:
        total = conn.execute("SELECT count(*) FROM media").fetchone()[0]
    if not total:
        return {"message": "尚無素材可建立索引", "queued": 0}
    if not _embed_guard.acquire():  # audit M8: refuse concurrent rebuilds
        raise HTTPException(409, "語意搜尋索引正在重建，請在完成後再試")
    background_tasks.add_task(_rebuild_embeddings)
    return {**api_msg("已開始重建語意搜尋索引（{n} 支素材，在背景執行）", n=total), "queued": total}


@router.get("/api/embed/status")
def embed_status(_tok: dict = Depends(require_scopes("videos_read"))):
    """How many clips the semantic index has gone stale on.

    /api/health's `embeddings.coverage` counts rows with an embed_hash, so a clip
    whose tags or description changed after it was embedded still counts as
    indexed — e.g. a tag edit whose reindex failed. This compares each row's
    stored embed_hash with the hash of its CURRENT source text (the same check
    embed.run_embed uses to pick what to re-embed), so `stale_media` is what the
    next incremental embed would actually fix.

    Kept off /api/health on purpose: that route is unauthenticated and polled at
    startup, and this one hashes every row's text.
    """
    import embed

    stale = unindexed = 0
    signatures = embed.get_content_signatures()
    for stored, current in signatures.values():
        if stored is None:
            unindexed += 1
        elif stored != current:
            stale += 1
    total = len(signatures)
    return {
        "total_media": total,
        "fresh_media": total - stale - unindexed,
        "stale_media": stale,
        "unindexed_media": unindexed,
        "rebuild_running": _embed_guard.active,
    }


@router.post("/api/open-file")
def open_file(
    body: OpenFileRequest,
    _tok: dict = Depends(require_scopes("videos_write")),
):
    """Open file in OS default app or reveal in file manager. Only allows known media files from DB.

    Requires videos_write: launching an OS app / revealing a file is a privileged
    side effect on the host. Loopback is token-free (full scope); a remote
    read-only browse token is correctly refused.
    """
    import subprocess, platform
    reveal = body.reveal
    # Prefer the id. Note the security direction is CONVERGENT, not relaxed: an id
    # can only ever name a row that already exists, and the path it yields is the
    # library's own stored path — there is no attacker-controlled path in this
    # branch at all, which is strictly less than the `path` branch allows.
    if body.media_id is not None:
        rec = db.get_record_by_id(body.media_id)
        if not rec or not rec.get("path"):
            raise HTTPException(403, "僅能開啟素材庫中的素材檔案")
        resolved_path = _resolve_media_path(rec["path"])
    else:
        file_path = body.path
        # Validate: only allow paths that exist in our database
        if not file_path or not db.is_processed(file_path):
            raise HTTPException(403, "僅能開啟素材庫中的素材檔案")
        resolved_path = _resolve_media_path(file_path)
    if not Path(resolved_path).exists():
        raise HTTPException(404, "找不到檔案")
    system = platform.system()
    if reveal:
        if system == "Darwin":
            subprocess.Popen(["open", "-R", resolved_path])
        elif system == "Windows":
            subprocess.Popen(["explorer", "/select,", resolved_path])
        else:
            subprocess.Popen(["xdg-open", str(Path(resolved_path).parent)])
    else:
        if system == "Darwin":
            subprocess.Popen(["open", resolved_path])
        elif system == "Windows":
            os.startfile(resolved_path)
        else:
            subprocess.Popen(["xdg-open", resolved_path])
    return {"ok": True}


@router.post("/api/client-log")
def client_log(body: ClientLogRequest):
    """Receive client-side logs (errors, info) and print to server terminal.

    Stays unauthenticated (the WebView logs diagnostics, sometimes before a token
    is wired), but the attacker-controlled fields are sanitized + truncated:
    control chars (newlines / ANSI terminal escapes) are stripped so a remote
    caller can't forge log lines or corrupt the operator's terminal, and lengths
    are capped so it can't be used to fill a redirected logfile.
    """
    level = _log_safe(str(body.level if body.level is not None else "info").upper(), 16)
    msg = _log_safe(str(body.msg if body.msg is not None else ""), 2000)
    print(f"[WebView {level}] {msg}", flush=True)
    return {"ok": True}


@router.get("/api/version")
def api_version():
    """Unauthenticated: identify the build. `curl <host>/api/version`."""
    return {"version": config.VERSION}


@router.get("/api/update-check")
def api_update_check(_tok: dict = Depends(require_scopes("projects_read"))):
    """Is there a newer release? Answers from this machine unless the user turned
    the check on (Settings → System) and the last answer is a day old; only then
    does it ask GitHub. See update_check.py for what is sent."""
    import update_check

    return update_check.refresh()


class UpdateCheckBody(BaseModel):
    enabled: bool


@router.post("/api/update-check")
def api_update_check_set(
    request: Request,
    body: UpdateCheckBody,
    _tok: dict = Depends(require_scopes("projects_write")),
):
    """Turn the check on or off. Turning it on (or on again) asks right away."""
    _assert_same_site(request)
    import update_check

    try:
        update_check.set_enabled(body.enabled)
    except OSError as e:
        raise ApiError(500, "無法儲存設定：{reason}", reason=e.strerror or str(e))
    return update_check.refresh(force=True)


@router.get("/api/entitlements")
def api_entitlements(_tok: dict = Depends(require_scopes("projects_read"))):
    """What this installation is allowed to do, in one probe.

    Lives with /api/version rather than under /api/projects: it describes the
    build and its licence, and the projects router owns the /api/projects group
    (a route-ownership invariant the R5-25 split pinned with a test).

    The UI needs the tier in order to label the Pro features honestly, and it
    must read it from the code that ENFORCES the tier rather than keeping a
    second copy of the rules in the frontend. Two copies drift, and the way that
    drift shows up is a user being promised one thing and refused another.

    Imported lazily: the registry drags the health/probe chain, and misc.py is
    also the module serving the unauthenticated /api/health and /api/version.

    A registry it cannot read degrades to zero projects rather than 500 — this
    endpoint answers "what may I do", and a broken registry file is a separate
    problem that GET /api/projects already reports properly.
    """
    import entitlements
    import projects as project_registry

    try:
        used = len(project_registry.list_registry_projects())
    except project_registry.RegistryError:
        used = 0
    return entitlements.status(used, db_paths=project_registry.known_project_dbs())


@router.post("/api/licence")
def api_licence_install(
    record: Any = Body(...),
    _tok: dict = Depends(require_scopes("projects_write")),
):
    """Install a Pro licence from the file the buyer received (Settings → 授權).

    Body = the licence JSON exactly as issued. Verified offline before anything
    is written; a record that does not verify is a 400 carrying the reason and
    leaves the current licence file alone. Returns the fresh entitlement state
    so the UI shows the new tier without a second round-trip.
    """
    import entitlements

    ok, reason, _info = entitlements.install_licence(record)
    if not ok:
        raise HTTPException(status_code=400, detail={"code": "licence_rejected", "message": reason})
    return api_entitlements(_tok)


@router.get("/api/health")
def api_health():
    """Unauthenticated self-diagnostic — a user (or support) curls this ONE URL to
    see if the runtime deps are present, without a terminal or a token. Returns
    booleans + model names only (NO absolute paths) so it's safe to expose. Mirrors
    the checks in python health.py. The desktop app / a helper can hit it directly."""
    import shutil

    out = {"version": config.VERSION, "ready": True, "checks": {}}

    def _mark(name, ok, detail=""):
        out["checks"][name] = {"ok": bool(ok), "detail": detail}
        if not ok:
            out["ready"] = False

    # external binaries (ffmpeg/ffprobe required; exiftool optional)
    _mark("ffmpeg", shutil.which(config.FFMPEG_PATH) is not None)
    _mark("ffprobe", shutil.which(config.FFPROBE_PATH) is not None)
    exif = getattr(config, "EXIFTOOL_PATH", "") or "exiftool"
    out["checks"]["exiftool"] = {  # optional — doesn't flip ready
        "ok": shutil.which(exif) is not None,
        "detail": "optional",
    }

    # ollama reachable + the three configured models pulled
    try:
        import requests

        r = requests.get(f"{config.OLLAMA_URL}/api/tags", timeout=3)
        r.raise_for_status()
        models = [m.get("name", "") for m in r.json().get("models", [])]
        _mark("ollama", True, f"{len(models)} models")
        for label, want in (
            ("embed", config.OLLAMA_EMBED_MODEL),
            ("vision", config.OLLAMA_VISION_MODEL),
            ("chat", config.OLLAMA_CHAT_MODEL),
        ):
            base = want.split(":")[0]
            present = any(base in m for m in models)
            _mark(f"model:{want}", present, "" if present else f"ollama pull {want}")
    except Exception:
        _mark("ollama", False, "unreachable — is `ollama serve` running?")

    # embeddings coverage: how much of the library has been vector-indexed. A low
    # number means `python embed.py --rebuild` hasn't been run (or stopped partway),
    # so semantic search silently returns weaker / fewer hits. Surfaces the gap
    # that a literal-only query can paper over (Direction 1 of the search-fix).
    try:
        import db as dbmod

        with dbmod.get_conn() as conn:
            total_media = conn.execute("SELECT COUNT(*) FROM media").fetchone()[0]
            embedded_media = conn.execute(
                "SELECT COUNT(*) FROM media WHERE embed_hash IS NOT NULL"
            ).fetchone()[0]
        coverage = (embedded_media / total_media) if total_media else 1.0
        out["embeddings"] = {
            "total_media": total_media,
            "embedded_media": embedded_media,
            "coverage": round(coverage, 3),
        }
    except Exception as exc:  # noqa: BLE001
        out["embeddings"] = {"error": type(exc).__name__}

    return JSONResponse(out, status_code=200 if out["ready"] else 503)


@router.get("/api/logs/tail")
def logs_tail(n: int = 200, _tok: dict = Depends(require_scopes("projects_read"))):
    """Last `n` lines of the backend log (the Tauri sidecar writes it) for the in-app
    "Report a problem". AUTHED — the log can carry absolute paths / tracebacks, so it
    is NOT open like /api/health; loopback trust lets the local WebView reach it
    token-free. Each line is control-char sanitized. Missing file → 200 with
    available:false (a bare-uvicorn dev run has no such log)."""
    n = max(1, min(int(n or 200), 2000))
    log_path = config.LOGS_DIR / "backend.log"
    try:
        if not log_path.exists():
            return {"lines": [], "available": False, "detail": "no log file (bare uvicorn?)"}
        # bounded tail read: only the last ~256 KB, so a huge log can't blow memory
        size = log_path.stat().st_size
        with open(log_path, "rb") as fh:
            if size > 262144:
                fh.seek(-262144, 2)
            raw = fh.read()
        # Redact ?token= on the way out too (audit 2026-10-09): lines written before
        # the uvicorn.error filter existed — or by any other writer — must not hand
        # a raw token to whoever can call this endpoint.
        import re as _re
        _tok_re = _re.compile(r"(token=)[^&\s\"']+")
        lines = [_tok_re.sub(r"\1REDACTED", _log_safe(ln, 2000))
                 for ln in raw.decode("utf-8", "replace").splitlines()[-n:]]
        return {"lines": lines, "available": True}
    except Exception as e:  # noqa: BLE001
        return {"lines": [], "available": False, "detail": "log read error: {0}".format(type(e).__name__)}
