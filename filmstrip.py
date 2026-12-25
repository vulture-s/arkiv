"""The pictures a clip is laid out as on the main page: its sampled frames in time
order, at most MAX_PICTURES of them, without the ones that look the same.

  attach       a page of list rows: `strip` on every clip that has two pictures or more
  mark         at ingest: which of a clip's new frames repeat an earlier one
  fill_soon    the same for clips ingested before the marks existed, in the background

A fixed camera gives five times the same picture. frames.repeats says so: 1 = nearly
the same picture as an earlier frame of the clip, 0 = not, NULL = not compared yet.
Until a frame has been compared it is shown, and the list never waits for it: on a
network drive, reading the pictures of a whole library takes minutes.

A leaf module: config, db, pathres and Pillow.
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

import config
import db
from pathres import _basename_safe

_LOGGER = logging.getLogger(__name__)

MAX_PICTURES = 5

# A picture is compared as 16 by 9 patches of brightness, each measured against the
# picture's own average and contrast, so a cloud over the sun does not make it a new
# one. The distance is the mean difference between the patches. Measured 2026-12-25 on
# 223 pairs of frames from 23 clips: up to 0.60 a pair is the same shot with somebody
# moving in it, and from 0.64 it is another picture.
_PATCHES = (16, 9)
_LEAST_CONTRAST = 8.0    # below this, compression noise would be all there is to compare
ALIKE = 0.55


def _look(path: Path) -> Optional[List[float]]:
    """None when the picture cannot be read."""
    from PIL import Image
    try:
        with Image.open(path) as im:
            im.draft("L", (_PATCHES[0] * 4, _PATCHES[1] * 4))    # a JPEG is decoded small
            patches = im.convert("L").resize(_PATCHES, Image.Resampling.BOX).tobytes()
    except (OSError, ValueError):
        return None
    mean = sum(patches) / len(patches)
    contrast = (sum((p - mean) ** 2 for p in patches) / len(patches)) ** 0.5
    scale = max(contrast, _LEAST_CONTRAST)
    return [(p - mean) / scale for p in patches]


def _distance(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def repeats(thumbnail_paths: Iterable[Optional[str]]) -> List[int]:
    """For one clip's pictures in time order: 1 where one looks like an earlier one
    that is kept. A picture that cannot be read is not called a repeat."""
    kept: List[Sequence[float]] = []
    out = []
    for path in thumbnail_paths:
        look = _look(Path(config.THUMBNAILS_DIR) / _basename_safe(path)) if path else None
        again = look is not None and any(_distance(look, k) < ALIKE for k in kept)
        if look is not None and not again:
            kept.append(look)
        out.append(int(again))
    return out


def mark(frames: List[dict]) -> None:
    """`repeats` on the frames extract_frames returned, before they are stored."""
    in_time = sorted(frames, key=lambda f: f.get("timestamp_s") or 0.0)
    for frame, again in zip(in_time, repeats(f.get("thumbnail_path") for f in in_time)):
        frame["repeats"] = again


def _spread(items: list, count: int) -> list:
    """`count` of them, evenly over the whole."""
    if len(items) <= count:
        return items
    return [items[int((i + 0.5) * len(items) / count)] for i in range(count)]


# A frame the vision model could not use is black or a blur (vision.py).
_FRAMES = ("SELECT media_id, thumbnail_path, repeats FROM frames "
           "WHERE thumbnail_path IS NOT NULL AND COALESCE(description, '') NOT LIKE '[skipped%' "
           "AND media_id {0} ORDER BY media_id, timestamp_s, frame_index")


def attach(records: List[dict]) -> None:
    """`strip` on each row with two pictures or more: their file names in time order. A
    row without it has its poster (`thumbnail_path`) and nothing else."""
    ids = [rec["id"] for rec in records]
    by_media: Dict[int, list] = {}
    waiting = False
    with db.get_conn() as conn:
        for start in range(0, len(ids), 500):    # SQLite's variable limit, as in framelines
            chunk = ids[start:start + 500]
            for r in conn.execute(_FRAMES.format("IN ({0})".format(",".join("?" * len(chunk)))), chunk):
                waiting = waiting or r["repeats"] is None
                if r["repeats"] != 1:
                    by_media.setdefault(r["media_id"], []).append(_basename_safe(r["thumbnail_path"]))
    for rec in records:
        pictures = by_media.get(rec["id"], [])
        if len(pictures) > 1:
            rec["strip"] = _spread(pictures, MAX_PICTURES)
    if waiting:
        fill_soon()


# ── older libraries ──────────────────────────────────────────────────────────

_CLIPS_AT_ONCE = 100
_RETRY_S = 60.0
_filling = threading.Lock()
_not_before = 0.0


def fill() -> int:
    """Compare every frame that never was. Returns how many frames were marked."""
    marked, after = 0, 0
    while True:
        with db.get_conn() as conn:
            ids = [r["media_id"] for r in conn.execute(
                "SELECT DISTINCT media_id FROM frames WHERE repeats IS NULL AND media_id > ? "
                "ORDER BY media_id LIMIT ?", (after, _CLIPS_AT_ONCE))]
            rows = conn.execute(
                "SELECT id, media_id, thumbnail_path FROM frames WHERE media_id IN ({0}) "
                "ORDER BY media_id, timestamp_s, frame_index".format(",".join("?" * len(ids))), ids,
            ).fetchall() if ids else []
        if not ids:
            return marked
        clips: Dict[int, list] = {}
        for r in rows:
            clips.setdefault(r["media_id"], []).append(r)
        found = []    # read outside the write below, which would hold up an ingest
        for frames in clips.values():
            for r, again in zip(frames, repeats(f["thumbnail_path"] for f in frames)):
                found.append((again, r["id"], r["thumbnail_path"]))
        with db.get_conn() as conn:
            conn.executemany("UPDATE frames SET repeats = ? WHERE id = ? AND thumbnail_path IS ?", found)
        marked += len(found)
        after = ids[-1]


def _fill_quietly() -> None:
    global _not_before
    try:
        fill()
    except Exception as exc:  # noqa: BLE001 — the page only shows some pictures twice
        _LOGGER.warning("could not compare the frames of this library: %s", exc)
    finally:
        _not_before = time.monotonic() + _RETRY_S
        _filling.release()


def fill_soon() -> None:
    """In the background, one at a time, and not again within a minute."""
    if time.monotonic() < _not_before or not _filling.acquire(blocking=False):
        return
    threading.Thread(target=_fill_quietly, name="filmstrip-fill", daemon=True).start()
