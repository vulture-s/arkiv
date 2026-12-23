"""A destination that is the source, or lies inside it, is not a backup.

With the same folder on both sides every clip was already "at the destination"
with identical bytes, so the run verified the card against itself, wrote a
manifest onto it and answered ``done`` / exit 0 — with no second copy anywhere.
Engine and API refuse before writing anything, however the path is spelled.
"""
import importlib
import json
import os
from pathlib import Path

import pytest

import offload


CLIP = "PRIVATE/M4ROOT/CLIP/C0001.MP4"


@pytest.fixture
def card(tmp_path, monkeypatch):
    work = tmp_path / "cwd"
    work.mkdir()
    monkeypatch.chdir(work)  # where the engine would drop offload-state.json
    root = tmp_path / "Volumes" / "CARD"
    (root / CLIP).parent.mkdir(parents=True)
    (root / CLIP).write_bytes(b"the only copy")
    return root


def _snapshot(root):
    # test.db* is the API fixture's own library database, touched by every request.
    return {p.relative_to(root).as_posix(): (p.stat().st_mtime_ns if p.is_file() else None)
            for p in root.rglob("*") if not p.name.startswith("test.db")}


def _case_insensitive(folder):
    return (folder.parent / folder.name.swapcase()).exists()


def _symlink_or_skip(link, target):
    try:
        os.symlink(str(target), str(link), target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks need a privilege this host does not grant")


def _same(card):
    return card


def _trailing_slash(card):
    return str(card) + os.sep


def _dotdot(card):
    return str(card / "PRIVATE" / "..")


def _relative(card):
    return os.path.relpath(str(card))


def _other_case(card):
    if not _case_insensitive(card):
        pytest.skip("this volume tells CARD and card apart")
    return card.parent / card.name.swapcase()


def _drive_letter_case(card):
    if os.name != "nt":
        pytest.skip("drive letters are a Windows thing")
    text = str(card)
    return text[0].swapcase() + text[1:]


def _link_to_it(card):
    link = card.parent.parent / "link-to-card"
    _symlink_or_skip(link, card)
    return link


def _inside(card):
    return card / "PRIVATE"


def _inside_new(card):
    return card / "backup" / "day1"


def _inside_new_other_case(card):
    return Path(_other_case(card)) / "backup"


def _inside_through_link(card):
    return Path(_link_to_it(card)) / "backup"


SPELLINGS = [_same, _trailing_slash, _dotdot, _relative, _other_case, _drive_letter_case, _link_to_it,
             _inside, _inside_new, _inside_new_other_case, _inside_through_link]


@pytest.mark.parametrize("spell", SPELLINGS, ids=lambda f: f.__name__.strip("_"))
@pytest.mark.parametrize("dry_run", [False, True])
def test_engine_refuses_and_writes_nothing(card, tmp_path, spell, dry_run):
    dst = spell(card)
    before = _snapshot(tmp_path)
    with pytest.raises(ValueError, match="source"):
        offload.run_offload(card, [dst], dry_run=dry_run)
    assert _snapshot(tmp_path) == before


def test_engine_refuses_when_the_source_is_the_link(card, tmp_path):
    link = _link_to_it(card)
    before = _snapshot(tmp_path)
    with pytest.raises(ValueError, match="source"):
        offload.run_offload(link, [card])
    assert _snapshot(tmp_path) == before


def test_one_bad_destination_stops_the_run_before_the_good_one(card, tmp_path):
    before = _snapshot(tmp_path)
    with pytest.raises(ValueError, match="source"):
        offload.run_offload(card, [tmp_path / "good", card])
    assert _snapshot(tmp_path) == before


def test_cli_exits_4_and_writes_nothing(card, tmp_path, capsys):
    before = _snapshot(tmp_path)
    assert offload.main(["--src", str(card), "--dst", str(card), "--progress", "json"]) == 4
    assert '"type": "done"' not in capsys.readouterr().out
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize("make", [
    lambda card: card.parent / "CARD2",       # shares a name prefix, not a folder
    lambda card: card.parent,                 # the source lies in the destination, not the reverse
    lambda card: card.parent.parent / "SSD",
], ids=["name-prefix", "parent", "elsewhere"])
def test_other_destinations_are_still_accepted(card, make):
    dst = make(card)
    code, summary, _ = offload.run_offload(card, [dst], emit_mhl=False)
    assert code == 0
    assert (Path(dst) / CLIP).read_bytes() == b"the only copy"


def test_filesystem_without_file_ids_is_not_mistaken_for_one_folder(card, monkeypatch):
    """Some network shares report inode 0 for everything."""
    real = os.stat

    class NoId:
        def __init__(self, st):
            self._st = st

        def __getattr__(self, name):
            return 0 if name == "st_ino" else getattr(self._st, name)

    monkeypatch.setattr(offload.os, "stat", lambda *a, **k: NoId(real(*a, **k)))
    assert offload.destination_on_source(card, card.parent) is False
    assert offload.destination_on_source(card, card) is True


def test_a_file_is_never_verified_against_itself(card, tmp_path):
    """The folders differ, but a folder inside the destination leads back to the card."""
    dst = tmp_path / "SSD"
    dst.mkdir()
    state = tmp_path / "st.json"
    code, _summary, _ = offload.run_offload(card, [dst], resume=state, emit_mhl=False)
    assert code == 0
    (dst / "PRIVATE").rename(tmp_path / "moved-away")
    _symlink_or_skip(dst / "PRIVATE", card / "PRIVATE")
    # A fresh run, and a resume whose state already calls the clip verified.
    for resume in (None, state):
        code, summary, _ = offload.run_offload(card, [dst], resume=resume, emit_mhl=False)
        [row] = summary.values()
        assert code != 0 and row["verified_files"] == 0 and row["failed_files"] == 1
    assert (card / CLIP).read_bytes() == b"the only copy"


def test_organize_cannot_map_a_clip_onto_itself(tmp_path, monkeypatch):
    work = tmp_path / "cwd"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setattr(offload, "_probe_camera_meta_batch", lambda paths: {
        str(p): {"date": "2026-12-01", "camera": None, "reel": None} for p in paths})
    drive = tmp_path / "drive"
    src = drive / "2026-12-01"
    src.mkdir(parents=True)
    (src / "C0001.MP4").write_bytes(b"the only copy")
    code, summary, _ = offload.run_offload(src, [drive], organize="{date}", emit_mhl=False)
    assert code != 0 and list(summary.values())[0]["verified_files"] == 0


# ── API ─────────────────────────────────────────────────────────────────────
@pytest.fixture
def api(fastapi_client, tmp_path, monkeypatch):
    config = importlib.import_module("config")
    thumbs = tmp_path / "library" / ".arkiv" / "thumbnails"
    monkeypatch.setattr(config, "THUMBNAILS_DIR", thumbs)  # does not exist yet
    return fastapi_client


@pytest.mark.parametrize("spell", SPELLINGS, ids=lambda f: f.__name__.strip("_"))
def test_api_refuses_and_writes_nothing(api, card, tmp_path, spell):
    dst = str(spell(card))
    before = _snapshot(tmp_path)
    r = api.post("/api/offload", json={"src": str(card), "dst": [str(tmp_path / "good"), dst]})
    assert r.status_code == 400
    assert dst in json.dumps(r.json(), ensure_ascii=False).replace("\\\\", "\\")
    r = api.post("/api/offload/resolve", json={
        "src": str(card), "dst": dst, "rel": CLIP, "action": "rename", "new_name": "x.MP4"})
    assert r.status_code == 400
    assert _snapshot(tmp_path) == before
