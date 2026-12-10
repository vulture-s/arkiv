"""Scene-assembly service for the API + MCP layers.

The per-scene derivation (frames → scene boundaries with a computed end_s) is
needed by two consumers that must not import each other: the HTTP route in
routers/media.py, and mcp_server.py, which deliberately does NOT import `server`
— that would pull in the whole FastAPI app + its startup cost. Following the
R5-25 / round-5 #51 leaf pattern (pathres.py, mediarecords.py): extract the
shared, server-state-free logic into a leaf both import, so neither side forks
the shape.

Two divergent scene shapes across MCP and HTTP is precisely the failure mode
this exists to prevent — and not hypothetically. mcp_server carried its own copy
of the path-leak guard for exactly this reason (there was nowhere to share from)
and the copy silently missed a fix to the original for 38 days (#182). Same
trap, so: one derivation, two callers.

Depends only on `pathres` (itself db+stdlib), `camera_motion` (stdlib at import;
numpy only inside its measuring functions, never on this read path) and stdlib —
no server state, no
fastapi, no db — so it sits at the bottom of the import graph and is safe for
the stdio MCP server to import. Callers fetch their own rows and own their own
error surface: this module returns data and never raises HTTPException; the 404
stays in routers/media.py.
"""
from pathlib import Path
from typing import Any, Dict, List, Optional

import camera_motion
from pathres import _display_path, _resolve_media_path


def _build_scenes(frames: List[Dict[str, Any]], media_duration_s: float) -> List[Dict[str, Any]]:
    """Frames → per-scene dicts. The shared core; carries NO path/URL field.

    Per-scene shape (breaking change 2026-06-29): each scene = one frame
    persisted in the frames table — a scene-detect cut OR an evenly spaced
    sample (clips under 60 s, or no cut found; see frames.boundary_source), with end_s computed from the next
    frame's start (or media.duration_s for the last). Consumers (smart-edit,
    OpenMontage arkiv_clip_search, Vyra, Palmier) expect start/end/duration +
    vision metadata per scene, not a per-frame flat list.

    Key insertion order is contract — the HTTP body is byte-frozen by
    tests/test_scenes_contract.py. Do not reorder. Do not swap .get() for a
    conditional: an absent vision field serialises as null, not omitted, and
    consumers rely on key presence rather than value presence.
    """
    scenes = []
    for i, frame in enumerate(frames):
        start_s = float(frame["timestamp_s"])
        if i + 1 < len(frames):
            end_s = float(frames[i + 1]["timestamp_s"])
        else:
            end_s = media_duration_s
        if end_s < start_s:
            # db.get_frames is ORDER BY frame_index — nothing enforces that
            # timestamp_s rises with it, so clamp rather than emit a negative span.
            end_s = start_s
        scenes.append({
            "scene_index": frame["frame_index"],
            "start_s": start_s,
            "end_s": end_s,
            "duration_s": end_s - start_s,
            "description": frame.get("description", ""),
            "content_type": frame.get("content_type"),
            "focus_score": frame.get("focus_score"),
            "atmosphere": frame.get("atmosphere"),
            "energy": frame.get("energy"),
            "edit_position": frame.get("edit_position"),
            "edit_reason": frame.get("edit_reason"),
            "stability": frame.get("stability"),
            "exposure": frame.get("exposure"),
            "audio_quality": frame.get("audio_quality"),
        })
    return scenes


def _media_duration_s(rec: Dict[str, Any]) -> float:
    """`or` rather than an `is None` check is deliberate and pre-existing: a real
    0.0 and a NULL both collapse to 0.0. Preserved verbatim from the route."""
    return float(rec.get("duration_s") or 0.0)


def _keyframe_url(thumbnail_path: Optional[str]) -> Optional[str]:
    """HTTP-only: the /thumbnails/<basename> URL served by the authed thumbnail
    route. Meaningless over stdio — an MCP client has no host and no session to
    fetch it with, so the MCP surface uses _keyframe_path instead."""
    if not thumbnail_path:
        return None
    return "/thumbnails/{0}".format(Path(_resolve_media_path(thumbnail_path)).name)


def _keyframe_path(thumbnail_path: Optional[str]) -> Optional[str]:
    """MCP-only: the PROJECT_ROOT-relative path (basename for an out-of-root
    legacy row). Data rather than a server URL — a stdio MCP client runs on this
    same machine, so a path is actionable to it where a URL is not.

    Same leak guard as every other path the MCP server emits (mcp_server._safe_path
    is this function's `_display_path` too). Never hand a raw frame's
    thumbnail_path out: db.get_frames is SELECT *, so it is absolute for
    out-of-root legacy rows.
    """
    if not thumbnail_path:
        return None
    return _display_path(thumbnail_path)


def _scenes_core(media_id: int, rec: Dict[str, Any],
                 frames: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Envelope + scenes with NO path field. Shared by both surfaces; each one
    appends its own keyframe representation on top (see below)."""
    media_duration_s = _media_duration_s(rec)
    scenes = _build_scenes(frames, media_duration_s)
    return {
        "media_id": media_id,
        "media_duration_s": media_duration_s,
        "scenes": scenes,
        "total": len(scenes),
    }


# The two surface shapes live side by side on purpose: the ONLY difference
# between them should be the keyframe representation, and that is easiest to keep
# true when both are visible in one screenful. Everything above the fold —
# envelope, boundaries, vision fields — is shared by construction.

def _append_boundary_source(scene: Dict[str, Any], frame: Dict[str, Any]) -> None:
    """Shared by both surfaces, appended right after the keyframe key and only
    when recorded — rows ingested before the column existed omit it, so their
    bodies stay byte-identical. Absent = unknown, NOT "fixed-sample"."""
    src = frame.get("boundary_source")
    if src:
        scene["boundary_source"] = src


def _append_camera_motion(scene: Dict[str, Any], frame: Dict[str, Any]) -> None:
    """Shared by both surfaces, appended AFTER the keyframe key and only when the
    scene was measured — the same conditional-append convention as keyframe_url,
    so every pre-existing body (no measurement) stays byte-identical. Unlike the
    vision fields, absence here is meaningful: "not measured" (the pass is opt-in)
    must not read as "measured, static"."""
    cm = camera_motion.from_db(frame.get("camera_motion"))
    if cm is not None:
        scene["camera_motion"] = cm


def scene_people(start_s: float, end_s: float,
                 identities: Optional[List[Dict[str, Any]]]) -> List[str]:
    """Names annotated (db.identities rows) on any part of [start_s, end_s).

    A whole-clip row (start_s and end_s both NULL) applies to every scene. A
    ranged row applies when it overlaps the scene by more than a point — a range
    ending exactly where a scene starts does not leak into it. A zero-length
    scene (only possible as the last one of a clip with duration 0 / clamped
    boundaries) takes the rows that contain its instant. Sorted, de-duplicated.
    """
    names = set()
    for ident in identities or ():
        i_start, i_end = ident.get("start_s"), ident.get("end_s")
        if i_start is None and i_end is None:
            names.add(ident["name"])
            continue
        if i_start is None or i_end is None:
            continue  # half-open rows are rejected at write time; never guess
        if end_s > start_s:
            hit = i_start < end_s and i_end > start_s
        else:
            hit = i_start <= start_s <= i_end
        if hit:
            names.add(ident["name"])
    return sorted(names)


def _append_people(scene: Dict[str, Any],
                   identities: Optional[List[Dict[str, Any]]]) -> None:
    """Shared by both surfaces, appended LAST (after keyframe_* and
    camera_motion) and only when the clip carries at least one person
    annotation — so every un-annotated clip's body stays byte-identical. On an
    annotated clip every scene gets the key, [] meaning "annotated clip, nobody
    marked in this range" (vs absent = nobody annotated this clip at all)."""
    if identities:
        scene["people"] = scene_people(scene["start_s"], scene["end_s"], identities)


def _scenes_payload(media_id: int, rec: Dict[str, Any],
                    frames: List[Dict[str, Any]],
                    identities: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """The exact HTTP response body. Byte-frozen by tests/test_scenes_contract.py."""
    payload = _scenes_core(media_id, rec, frames)
    for scene, frame in zip(payload["scenes"], frames):
        if frame.get("thumbnail_path"):
            # Appended LAST, and conditionally: key order is contract, and a
            # scene with no thumbnail omits the key rather than carrying null.
            scene["keyframe_url"] = _keyframe_url(frame["thumbnail_path"])
        _append_boundary_source(scene, frame)
        _append_camera_motion(scene, frame)
        _append_people(scene, identities)
    return payload


def _scenes_for_mcp(media_id: int, rec: Dict[str, Any],
                    frames: List[Dict[str, Any]],
                    identities: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """The MCP tool body. Identical to the HTTP one except keyframe_path replaces
    keyframe_url — same position (last), same conditionality."""
    payload = _scenes_core(media_id, rec, frames)
    for scene, frame in zip(payload["scenes"], frames):
        if frame.get("thumbnail_path"):
            scene["keyframe_path"] = _keyframe_path(frame["thumbnail_path"])
        _append_boundary_source(scene, frame)
        _append_camera_motion(scene, frame)
        _append_people(scene, identities)
    return payload
