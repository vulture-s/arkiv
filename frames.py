from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path
from typing import Dict, List, Optional

import color_profiles
import config
import liveness
import mediatypes

THUMBNAILS_DIR = config.THUMBNAILS_DIR


# Phase 8.3b: dual-fisheye 360 (Insta360 .insv / GoPro Max .360) get stitched into a
# full equirectangular panorama BEFORE frame extraction so vision sees an undistorted
# scene. Phase 8.3a POC (references/plans/arkiv/2026-06-13-arkiv-8.3a-360-indexing-poc):
# the raw fisheye buries the wearer + on-screen text (event name, bib #) in the
# distorted edge and the VLM reads nothing; the equirect stitch surfaces them. 360
# frames extract larger (1024px vs the normal 320px) so reprojected detail survives.
_FISHEYE_360_EXT = mediatypes.VIDEO_360_EXT  # R5-24: shared source of truth
_V360_360_FILTER = "v360=dfisheye:equirect:ih_fov=193:iv_fov=193"
_360_SCALE = "scale=1024:-1"
_NORMAL_SCALE = "scale=320:-1"
_is_360_cache: dict = {}


def _is_360_dualfisheye(video_path: str) -> bool:
    """True for a dual-fisheye 360 source: ext gate + two video streams confirmed via
    ffprobe (so a single-lens file mislabeled .360 won't try to stitch a missing
    stream). Cache keyed by (path, mtime, size) — like codec.py — so a replaced file
    re-probes; a failed/errored probe is NOT cached so it retries next time."""
    if Path(video_path).suffix.lower() not in _FISHEYE_360_EXT:
        return False
    try:
        st = os.stat(video_path)
        key = (os.path.abspath(video_path), st.st_mtime_ns, st.st_size)
    except OSError:
        return False
    if key in _is_360_cache:
        return _is_360_cache[key]
    try:
        out = subprocess.run(
            [config.FFPROBE_PATH, "-v", "error", "-select_streams", "v",
             "-show_entries", "stream=index", "-of", "csv=p=0", video_path],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        if out.returncode != 0:
            return False  # transient/failed probe — don't cache, retry next time
        ok = len([r for r in out.stdout.splitlines() if r.strip()]) >= 2
    except Exception:
        return False  # don't cache transient failure
    _is_360_cache[key] = ok
    return ok


def _frame_vf_args(video_path: str) -> List[str]:
    """ffmpeg filter args for frame extraction: a full-360 equirect stitch for
    dual-fisheye sources (both lenses hstacked → dfisheye→equirect), else a plain
    downscale. Slots in where ``["-vf", "scale=320:-1"]`` used to be.

    Uses video-stream-relative mapping ``[0:v:0][0:v:1]`` (not ``[0:0][0:1]``) so an
    audio stream sitting between the two fisheye tracks can't get hstacked by mistake.
    """
    if _is_360_dualfisheye(video_path):
        fc = "[0:v:0][0:v:1]hstack[f];[f]{0},{1}[o]".format(_V360_360_FILTER, _360_SCALE)
        return ["-filter_complex", fc, "-map", "[o]"]
    return ["-vf", _NORMAL_SCALE]


_animated_gif_cache: dict = {}


def _is_animated_gif(video_path: str) -> bool:
    """True for a `.gif` carrying more than one frame.

    `.gif` is the one extension in STILL_RASTER_EXT that does not decide the
    question. png/jpg/webp are stills; a gif is a still or a short silent movie
    and only the file knows which. Same shape as `_is_360_dualfisheye`: ext gate,
    then ffprobe, cached by (path, mtime, size) so a replaced file re-probes and a
    failed probe is not cached.

    Falls back to "not animated" on any probe failure — that is the old
    behaviour, so a broken ffprobe degrades to the single-frame path instead of
    seeking into something that might not support it.
    """
    if Path(video_path).suffix.lower() != ".gif":
        return False
    try:
        st = os.stat(video_path)
        key = (os.path.abspath(video_path), st.st_mtime_ns, st.st_size)
    except OSError:
        return False
    if key in _animated_gif_cache:
        return _animated_gif_cache[key]
    try:
        out = subprocess.run(
            [config.FFPROBE_PATH, "-v", "error", "-select_streams", "v:0",
             "-count_frames", "-show_entries", "stream=nb_read_frames",
             "-of", "csv=p=0", video_path],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        if out.returncode != 0:
            return False  # transient/failed probe — don't cache, retry next time
        animated = int((out.stdout.strip() or "0").splitlines()[0]) > 1
    except Exception:
        return False  # don't cache transient failure
    _animated_gif_cache[key] = animated
    return animated


def _is_still_raster(video_path: str) -> bool:
    """True for a single-frame raster still (png/jpg/jpeg/webp/gif), which must be
    read whole rather than seeked into.

    Deliberately keyed on the extension, NOT on the probed duration: ffprobe hands
    back `duration=0.040000` for a `.jpg` (mjpeg, one frame at an assumed 25fps)
    and `N/A` → 0.0 for `.png` / `.webp`, so the old `duration_s <= 0` test called
    every JPEG a video.

    🔴 With one carve-out. The extension answers the question for every member of
    the set except `.gif`, and treating an ANIMATED gif as a still collapsed it to
    a single frame at t=0 — one thumbnail, one visual-tag pass, and a 30-frame
    clip indexed as though it were its own first frame. Measured: `-ss` works
    perfectly well on an animated gif (three seek positions, three different
    frames), so nothing about gif ever needed this path. The original defect was
    mjpeg-specific; `.gif` was swept in with it.
    """
    if Path(video_path).suffix.lower() not in mediatypes.STILL_RASTER_EXT:
        return False
    return not _is_animated_gif(video_path)


def _safe_stem(video_path: str) -> str:
    """Thumbnail filename stem scoped by a hash of the absolute source path.

    The bare filename stem is NOT unique: camera cards routinely reuse names
    (Sony C0001.MP4, GoPro GX010001.MP4). With --recursive over several card
    dumps, two clips share a stem, the second finds the first's thumbnail
    already on disk and reuses it — so its vision tags/score are computed from
    the wrong frames. Proxies already guard this via config.proxy_path_for;
    thumbnails get the same path-hash treatment here.
    """
    stem = Path(video_path).stem
    digest = hashlib.sha1(os.path.abspath(video_path).encode("utf-8")).hexdigest()[:10]
    return f"{stem}_{digest}"


def _ensure_thumbnails_dir() -> None:
    """Phase 8.0e last-line defense. Dangling symlink (target gone) →
    mkdir(exist_ok=True) raises FileExistsError on every call, which is
    what triggered 222/222 fails on 2026-05-25 overnight. Preflight in
    health.py should catch this earlier; this stays as fallback so the
    failure mode is loud (sys.exit 3) instead of 222× silent retries."""
    if THUMBNAILS_DIR.is_symlink():
        target = THUMBNAILS_DIR.resolve(strict=False)
        if not target.exists():
            import sys
            print(
                f"\n[FATAL] THUMBNAILS_DIR 是 dangling symlink: "
                f"{THUMBNAILS_DIR} -> {target}（target 不存在）。\n"
                f"        修法：rm {THUMBNAILS_DIR} 後重跑；或設 ARKIV_THUMBNAILS_DIR env",
                file=sys.stderr,
            )
            sys.exit(3)
    THUMBNAILS_DIR.mkdir(parents=True, exist_ok=True)


def _run_ffmpeg(cmd, out_path: Optional[Path] = None, timeout: float = 60) -> bool:
    """Strict ffmpeg success: returncode == 0 AND out_path (if given)
    is a non-zero-size file. 0-byte file from ffmpeg-exit-0-but-failed
    is treated as fail (avoids registering empty frames as valid)."""
    try:
        # Single-frame extraction must not hang forever on a corrupt file —
        # an unbounded ffmpeg here wedged whole Phase 1 batches (audit H6).
        result = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        # audit H6: timeout → fail loud; drop any partial output so a torn
        # jpg isn't reused as "already_ok" on the next pass
        print(f"  [frames] ffmpeg timed out (>{int(timeout)}s), skipping frame", flush=True)
        if out_path is not None:
            out_path.unlink(missing_ok=True)
        return False
    if result.returncode != 0:
        # audit M18: failures used to be silently dropped — clips ended up
        # permanently frameless with zero diagnostics
        err = (result.stderr or b"").decode("utf-8", "replace").strip()
        print(f"  [frames] ffmpeg failed rc={result.returncode}: {err[-300:] or '(no stderr)'}", flush=True)
        return False
    if out_path is not None:
        if not out_path.exists() or out_path.stat().st_size == 0:
            return False
    liveness.pulse()
    return True


def _extract_frame_to(video_path: str, t: float, out: Path, lut: Optional[str] = None) -> bool:
    """Extract one frame at time ``t`` to ``out`` atomically: ffmpeg writes a temp
    sibling, then os.replace onto ``out`` only on success. So a forced re-extraction
    (--refresh) that times out / fails can't destroy the prior good thumbnail while
    the DB still references it (issue #53 / Codex). For 360 sources the filter is the
    full-equirect stitch (see _frame_vf_args)."""
    # Temp MUST keep the real image suffix (…tmp.<pid>.jpg, not …jpg.tmp): ffmpeg
    # infers the output format from the extension, and a bare ".tmp" makes it abort
    # ("Unable to choose an output format"). The <pid> keeps concurrent refreshes of
    # the same output from clobbering each other's temp.
    tmp = out.with_name("{0}.tmp.{1}{2}".format(out.stem, os.getpid(), out.suffix))
    # A still has exactly one frame, so there is nothing to seek to. The seek is
    # not merely redundant, it is destructive: `-ss` before `-i` on a single-frame
    # mjpeg makes ffmpeg exit 0 having encoded nothing ("Output file is empty"),
    # which _run_ffmpeg then correctly rejects as a 0-byte result. It happens even
    # at `-ss 0`, so no choice of `t` rescues it. That is why every .jpg big enough
    # to be a real photo used to land with no thumbnail and no frames while
    # .png / .webp came through fine. Omit the seek entirely for stills.
    seek = [] if _is_still_raster(video_path) else ["-ss", str(t)]
    # -noautorotate must precede -i: it is a demuxer option, so after the input
    # it is silently ignored and the frame still comes out rotated.
    norot = ["-noautorotate"] if getattr(config, "IGNORE_ROTATION", False) else []
    cmd = (
        [config.FFMPEG_PATH] + norot + seek + ["-i", video_path]
        + color_profiles.add_lut_to_vf_args(
            _frame_vf_args(video_path), lut,
            color_profiles.yuv_matrix_for(video_path) if lut else "bt709")
        + ["-frames:v", "1", str(tmp), "-y"]
    )
    if _run_ffmpeg(cmd, tmp):
        os.replace(str(tmp), str(out))
        return True
    tmp.unlink(missing_ok=True)
    return False


_EOF_MARGIN_S = 0.05


def _thumbnail_seek(duration_s: float) -> float:
    """Seek position for the poster frame. Pure function, so it is testable
    without ffmpeg or a real file.

    Mid-point, floored at 1s (so short clips don't all show frame 0) and then
    capped just short of EOF (so the floor can't push the seek past the end).
    EOF_MARGIN keeps us off the exact last timestamp, which some containers
    refuse to decode.
    """
    return min(max(duration_s * 0.5, 1.0), max(duration_s - _EOF_MARGIN_S, 0.0))


def extract_thumbnail(video_path: str, duration_s: float, force: bool = False,
                      lut: Optional[str] = None) -> Optional[str]:
    """
    Extract one representative frame (50% position) and save permanently
    to thumbnails/{stem}.jpg. Returns saved path or None on failure.

    By default an existing non-empty poster is reused (cheap re-ingest). Pass
    force=True to actually rebuild it (used by `ingest.py --regenerate-thumbnails`
    after the thumbnail-rendering logic changes).
    """
    _ensure_thumbnails_dir()
    stem = _safe_stem(video_path)
    out = THUMBNAILS_DIR / f"{stem}.jpg"
    if not force and out.exists() and out.stat().st_size > 0:
        return str(out)

    # Stills sample their only frame; videos get the mid-point (clamped to >=1s so
    # very short clips don't all hit t=0). The still test is by extension, not by
    # duration — see _is_still_raster for why a .jpg reports 0.04s.
    #
    # The >=1s floor needs an upper clamp too, or it seeks past EOF on sub-second
    # clips: a 0.5s file computes 0.25s, gets raised to 1.0s, and ffmpeg returns
    # "Nothing was written into output file" — so every clip shorter than ~1s had
    # no thumbnail at all. Measured on A7520260906_0116.MP4 (0.5s): seek 1.0s →
    # zero bytes, seek 0.25s → a normal 239 KB JPEG.
    #
    # Note this only ever bit the thumbnail path: _adaptive_frame_count already
    # special-cases duration_s < 2 (returns 1 frame), so visual tags looked fine
    # while the poster was silently missing. Two code paths, two different
    # assumptions about very short media.
    t = 0.0 if (_is_still_raster(video_path) or duration_s <= 0) \
        else _thumbnail_seek(duration_s)
    return str(out) if _extract_frame_to(video_path, t, out, lut) else None


# Values of frames.boundary_source (see extract_frames).
BOUNDARY_FIXED = "fixed-sample"
BOUNDARY_CUT = "scene-detect"
BOUNDARY_DISSOLVE = "dissolve"

SCENE_PASS_MIN_S = 60     # shorter clips get evenly spaced frames, no full decode
SCENE_CUT_SCORE = 0.3     # ffmpeg scene score above which a frame starts a new shot

# Dissolve / cross-fade detection. The scene score only gets over 0.3 on a hard
# cut: a 1 s dissolve spreads the same change over ~25 frames, none of which
# scores 0.3. Method adapted from hevin-ai-os remotion-studio
# scripts/film-forensics.py (blend_test): on a small grey decode, a window of
# frames is a dissolve when every middle frame is (1-a)*first + a*last with a
# low residual, a rising strictly through (0, 1), and the first->last change is
# not explained by shifting the picture (= the camera moved, not a blend).
DISSOLVE_FPS = 10
DISSOLVE_W = 160
DISSOLVE_WIN = 7          # frames per window (0.6 s at DISSOLVE_FPS)
DISSOLVE_STEP = 3
DISSOLVE_RES_MAX = 3.0    # mean residual, grey levels 0-255
DISSOLVE_MIN_AREA = 0.2   # fraction of pixels that must change first->last
DISSOLVE_MERGE_S = 0.5    # a dissolve this close to a hard cut is that cut


def _adaptive_frame_count(duration_s: float) -> int:
    if duration_s < 2:
        return 1
    if duration_s <= 10:
        return 3
    if duration_s <= 60:
        return 5
    return 5 + max(1, int((duration_s - 60) / 30))


def extract_frames(video_path: str, duration_s: float, fps: float, force: bool = False,
                   lut: Optional[str] = None) -> List[Dict]:
    """
    Extract representative frames from a video and persist thumbnails.
    Returns list of {index, timestamp_s, thumbnail_path, boundary_source}.
    - Short clip: fixed evenly-spaced frames
    - Long clip: scene detect with adaptive cap, fallback to fixed frames

    boundary_source says what put each frame where it is, because the scenes
    built from these frames are only real shot boundaries on the scene-detect
    path: "fixed-sample" (evenly spaced, no detection ran or it found nothing)
    or "scene-detect" (a hard cut, ffmpeg scene score) or "dissolve" (the
    middle of a gradual cross-fade / fade, see _detect_dissolves).

    force=True re-extracts even when a thumbnail already exists — needed when the
    extraction logic itself changed (e.g. Phase 8.3b 360 reproject), so `--refresh`
    actually re-applies it to already-ingested clips instead of reusing stale frames
    (issue #53). Default reuses existing thumbnails for cheap re-ingest.
    """
    _ensure_thumbnails_dir()
    stem = _safe_stem(video_path)
    n_frames = _adaptive_frame_count(duration_s)

    if duration_s < SCENE_PASS_MIN_S:
        results = _extract_fixed_persistent(video_path, duration_s, fps, stem, n_frames=n_frames, force=force, lut=lut)
    else:
        results = _extract_scene_persistent(video_path, duration_s, stem, max_frames=n_frames, force=force, lut=lut)
        if not results:
            results = _extract_fixed_persistent(video_path, duration_s, fps, stem, n_frames=n_frames, force=force, lut=lut)
    for r in results:
        r.setdefault("boundary_source", BOUNDARY_FIXED)

    if not results:
        # audit M18: a video ending up with zero frames used to look like [OK]
        # — leave at least one trace in the log
        print(f"  [frames] WARNING: extracted 0 frames for {video_path}", flush=True)
    return results


def _extract_fixed_persistent(
    video_path: str,
    duration_s: float,
    fps: float,
    stem: str,
    n_frames: int = 3,
    force: bool = False,
    lut: Optional[str] = None,
) -> List[Dict]:
    # One frame at t=0 for a still: sampling "50% of 0.04s" would both record a
    # meaningless timestamp and, before the seek fix in _extract_frame_to, extract
    # nothing at all.
    if _is_still_raster(video_path):
        positions = [0.0]
    else:
        positions = [float(i) / float(n_frames + 1) for i in range(1, n_frames + 1)]
    results = []
    for i, pct in enumerate(positions):
        t = duration_s * pct
        out = THUMBNAILS_DIR / f"{stem}_frame{i}.jpg"
        already_ok = (not force) and out.exists() and out.stat().st_size > 0
        if not already_ok:
            if not _extract_frame_to(video_path, t, out, lut):
                continue
        results.append({
            "index": i,
            "timestamp_s": round(t, 2),
            "thumbnail_path": str(out),
        })
    return results


def _blend_window(frames, res_max=DISSOLVE_RES_MAX, min_area=DISSOLVE_MIN_AREA,
                  step_min=0.02, max_shift=3) -> bool:
    """True when the middle frames of `frames` (float32 grey arrays) are a
    linear blend of the first and last, with the blend weight rising frame by
    frame — i.e. a dissolve, not a cut (weights jump 0 -> 1) and not motion."""
    import numpy as np
    a, b = frames[0], frames[-1]
    d = b - a
    ch = np.abs(d) > 10
    if float(ch.mean()) < min_area:
        return False
    dd = d[ch]
    den = float((dd * dd).sum())
    alphas = []
    for img in frames[1:-1]:
        e = (img - a)[ch]
        al = float((e * dd).sum() / den)
        if float(np.abs(e - al * dd).mean()) > res_max:
            return False
        alphas.append(al)
    if not all(0.03 < x < 0.97 for x in alphas):
        return False
    if any(alphas[i + 1] <= alphas[i] + step_min for i in range(len(alphas) - 1)):
        return False
    # Can an integer shift of `a` explain `b`? Then the camera moved.
    base = float(np.abs(d)[ch].mean())
    h, w = a.shape
    m = max_shift
    sb, sc = b[m:h - m, m:w - m], ch[m:h - m, m:w - m]
    if sc.any():
        for dy in range(-m, m + 1):
            for dx in range(-m, m + 1):
                if dy == 0 and dx == 0:
                    continue
                sa = a[m + dy:h - m + dy, m + dx:w - m + dx]
                if float(np.abs(sb - sa)[sc].mean()) < 0.5 * base:
                    return False
    return True


def _detect_dissolves(video_path: str, timeout: float) -> List[float]:
    """Midpoints (seconds) of the dissolves / cross-fades in a video. Advisory:
    any failure (no numpy, ffmpeg error, timeout) returns [] and the clip keeps
    its hard cuts only."""
    try:
        import numpy as np
    except ImportError:
        return []
    try:
        probe = subprocess.run(
            [config.FFPROBE_PATH, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "csv=p=0", video_path],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        src_w, src_h = [int(x) for x in probe.stdout.strip().split(",")[:2]]
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return []
    if src_w <= 0 or src_h <= 0:
        return []
    w = min(DISSOLVE_W, src_w) // 2 * 2
    h = max(2, int(round(src_h * w / float(src_w))) // 2 * 2)
    cmd = [config.FFMPEG_PATH, "-v", "error", "-nostdin", "-i", video_path,
           "-vf", "fps={0},scale={1}:{2}:flags=area,format=gray".format(DISSOLVE_FPS, w, h),
           "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    # Streamed through a sliding window: a whole decode held in memory would be
    # ~1 GB for a 2 h clip even at this size.
    from collections import deque
    size = w * h
    win: "deque" = deque(maxlen=DISSOLVE_WIN)
    spans: List[List[int]] = []
    n = 0
    try:
        decode = liveness.Decode(cmd, timeout)
    except OSError:
        return []
    with decode:
        while True:
            buf = decode.stdout.read(size)
            if len(buf) < size:
                break
            decode.tick()
            win.append(np.frombuffer(buf, dtype=np.uint8).reshape(h, w).astype(np.float32))
            n += 1
            start = n - DISSOLVE_WIN
            if start < 0 or start % DISSOLVE_STEP or not _blend_window(list(win)):
                continue
            end = n - 1
            if spans and start <= spans[-1][1]:
                spans[-1][1] = end
            else:
                spans.append([start, end])
    if decode.stopped:
        print(f"  [frames] dissolve pass stopped: {decode.why_stopped()}, hard cuts only", flush=True)
        return []
    if decode.returncode != 0:
        return []
    return [round((s + e) / 2.0 / DISSOLVE_FPS, 2) for s, e in spans]


# How long one full decode of a clip may take: 2.5x its length. Measured on a PC with
# an RTX 4070: a 4K60 10-bit clip needs about 0.55x per pass, so a computer four times
# slower still has enough, and both passes fit in the import's budget (ingest_budget).
# It is not what catches a stuck ffmpeg: liveness.DECODE_IDLE_S does, after five
# minutes without a frame.
FULL_PASS_FLOOR_S = 600.0
FULL_PASS_RTF = 2.5
FULL_PASS_CAP_S = 12 * 3600.0  # a damaged file can claim any length


def _full_pass_timeout(duration_s: float) -> float:
    return min(max(FULL_PASS_FLOOR_S, duration_s * FULL_PASS_RTF), FULL_PASS_CAP_S)


def _scene_cuts(video_path: str, timeout: float) -> Optional[List[float]]:
    """Times (seconds) of the hard cuts: frames whose ffmpeg scene score is over
    SCENE_CUT_SCORE. None when the pass failed or was stopped (audit H6: the caller
    then uses evenly spaced frames).

    Every frame's score is printed, not only the cuts: that line is what shows the
    pass is moving. `-progress` would not do, it counts frames that come OUT of
    `select`, and a 24-minute single shot has none.
    """
    cmd = [
        config.FFMPEG_PATH, "-v", "error", "-nostdin", "-i", video_path,
        "-an", "-vf", "select='gte(scene,0)',metadata=mode=print:file=-:direct=1",
        "-fps_mode", "vfr", "-f", "null", os.devnull,
    ]
    try:
        decode = liveness.Decode(cmd, timeout)
    except OSError as exc:
        print(f"  [frames] scene-detect failed: {exc}", flush=True)
        return None
    cuts: List[float] = []
    pts = None
    with decode:
        for raw in decode.stdout:
            line = raw.decode("ascii", "replace")
            try:
                if "pts_time:" in line:
                    decode.tick()
                    pts = float(line.split("pts_time:")[1].split()[0])
                elif line.startswith("lavfi.scene_score=") and pts is not None:
                    if float(line.split("=", 1)[1]) > SCENE_CUT_SCORE:
                        cuts.append(pts)
            except (ValueError, IndexError):
                pts = None
    if decode.stopped:
        print(f"  [frames] scene-detect stopped: {decode.why_stopped()}, falling back to fixed frames", flush=True)
        return None
    if decode.returncode != 0:
        # audit M18: surface why scene detection failed instead of silent []
        print(f"  [frames] scene-detect failed rc={decode.returncode}: "
              f"{decode.stderr[-300:] or '(no stderr)'}", flush=True)
        return None
    return cuts


def _extract_scene_persistent(
    video_path: str,
    duration_s: float,
    stem: str,
    max_frames: int = 5,
    force: bool = False,
    lut: Optional[str] = None,
) -> List[Dict]:
    """Use scene detection, then persist top scene-change frames."""
    # Two full decodes, both bounded so that one bad file can't hang the batch (H6).
    pass_timeout = _full_pass_timeout(duration_s)
    timestamps = _scene_cuts(video_path, pass_timeout)
    if timestamps is None:
        return []

    marks = [(t, BOUNDARY_CUT) for t in timestamps]
    for t in _detect_dissolves(video_path, pass_timeout):
        if all(abs(t - c) > DISSOLVE_MERGE_S for c in timestamps):
            marks.append((t, BOUNDARY_DISSOLVE))
    marks.sort()

    if not marks:
        return []

    # Same cap as before, over cuts and dissolves together.
    if len(marks) > max_frames:
        step = float(len(marks)) / float(max_frames)
        marks = [marks[int(step * i)] for i in range(max_frames)]

    results = []
    for i, (t, source) in enumerate(marks[:max_frames]):
        out = THUMBNAILS_DIR / f"{stem}_frame{i}.jpg"
        already_ok = (not force) and out.exists() and out.stat().st_size > 0
        if not already_ok:
            if not _extract_frame_to(video_path, t, out, lut):
                continue
        results.append({
            "index": i,
            "timestamp_s": round(t, 2),
            "thumbnail_path": str(out),
            "boundary_source": source,
        })
    return results
