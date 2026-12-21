"""--skip-photos: leave DCIM stills for a separate photo tool, offload everything else.

The scope is "photo extension AND under DCIM/" on purpose — each half alone loses video:
Sony keeps clip thumbnails as .JPG under PRIVATE/M4ROOT/THMNL, and GoPro/DJI/Canon
write their MP4s inside DCIM/.
"""
import importlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# A Sony-shaped card: stills in DCIM, clips + sidecars + thumbnails in PRIVATE,
# plus a GoPro-style MP4 that lives inside DCIM.
CARD = {
    "DCIM/100MSDCF/A7509747.ARW": b"raw1",
    "DCIM/100MSDCF/A7509747.JPG": b"jpg1",
    "DCIM/100MSDCF/A7509748.HIF": b"hif1",
    "DCIM/100GOPRO/GX010001.MP4": b"gopro",
    "PRIVATE/M4ROOT/CLIP/A7520261219_0707.MP4": b"clip",
    "PRIVATE/M4ROOT/CLIP/A7520261219_0707M01.XML": b"<xml/>",
    "PRIVATE/M4ROOT/THMNL/A7520261219_0707T01.JPG": b"thumb",
}
PHOTOS = {"DCIM/100MSDCF/A7509747.ARW", "DCIM/100MSDCF/A7509747.JPG", "DCIM/100MSDCF/A7509748.HIF"}


@pytest.fixture
def card(monkeypatch):
    temp_root = ROOT / "temp"
    temp_root.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="arkiv-skipphotos-", dir=str(temp_root)))
    src = root / "card"
    for rel, payload in CARD.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(payload)
    monkeypatch.chdir(root)
    sys.modules.pop("offload", None)
    yield root, src, importlib.import_module("offload")
    shutil.rmtree(root, ignore_errors=True)


def _rels(files, src):
    return {p.relative_to(src).as_posix() for p in files}


def test_default_still_takes_the_whole_card(card):
    _, src, offload = card
    assert _rels(offload._collect_sources(src), src) == set(CARD)


def test_skip_photos_drops_only_dcim_stills(card):
    _, src, offload = card
    got = _rels(offload._collect_sources(src, skip_photos=True), src)
    assert got == set(CARD) - PHOTOS
    # the two traps the DCIM+extension rule exists for
    assert "PRIVATE/M4ROOT/THMNL/A7520261219_0707T01.JPG" in got
    assert "DCIM/100GOPRO/GX010001.MP4" in got


def test_count_card_photos(card):
    _, src, offload = card
    assert offload.count_card_photos(src) == len(PHOTOS)


def test_run_offload_copies_video_only_and_records_flag(card):
    root, src, offload = card
    dst = root / "dst"
    code, summary, state_path = offload.run_offload(src, [dst], skip_photos=True, progress="json")
    assert code == 0
    copied = {p.relative_to(dst).as_posix() for p in dst.rglob("*")
              if p.is_file() and "ascmhl" not in p.parts}
    assert copied == set(CARD) - PHOTOS
    state = json.loads(Path(state_path).read_text(encoding="utf-8"))
    assert state["skip_photos"] is True


def test_photo_only_card_with_skip_photos_refuses_empty_done(card):
    root, src, offload = card
    only = root / "photo-card"
    (only / "DCIM/100MSDCF").mkdir(parents=True)
    (only / "DCIM/100MSDCF/A0001.ARW").write_bytes(b"raw")
    with pytest.raises(ValueError, match="--skip-photos"):
        offload.run_offload(only, [root / "dst2"], skip_photos=True, progress="json")


def test_cli_done_event_reports_skipped_photos(card, capsys):
    root, src, offload = card
    rc = offload.main(["--src", str(src), "--dst", str(root / "dst3"),
                       "--skip-photos", "--progress", "json"])
    assert rc == 0
    done = [json.loads(l) for l in capsys.readouterr().out.splitlines()
            if l.startswith('{"type": "done"')][-1]
    assert done["skipped_photos"] == len(PHOTOS)
