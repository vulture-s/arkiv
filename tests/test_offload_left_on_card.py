"""A card with files still on it must never read as fully backed up.

An offload used to drop every ``.heic`` without a word: not copied, not counted,
absent from the state file, and the run still said ``done`` / exit 0 — the one
answer that tells a DIT the card may be formatted. The same scan has other rules
that leave files behind (manifests from an earlier offload, ``.partial``
leftovers, the card's Trash, folders it cannot read, links it does not follow).

Pinned here:
  * nothing is left behind without a count: copied + counted == what is on the card;
  * ``.heic`` is copied by default, leaving it out is an explicit choice;
  * anything left behind except the OS's own bookkeeping keeps every status word
    (card and drive, event and state file) off ``done``;
  * ``--skip-photos`` keeps its contract: exit 0 plus ``skipped_photos``.
"""
import importlib
import json
import os
import shutil
from pathlib import Path

import pytest

import offload


CLIP = "PRIVATE/M4ROOT/CLIP/C0001.MP4"
HEIC = {"DCIM/100APPLE/IMG_0003.HEIC": b"heic one", "DCIM/100APPLE/IMG_0004.heic": b"heic two"}

# One file for every rule that can leave something on the card.
LEFTOVERS = {
    "heic": HEIC,
    "mhl": {"ascmhl/0001_card.mhl": b"<m/>", "ascmhl/ascmhl_chain.xml": b"<c/>", "A001.mhl": b"<v1/>"},
    "partial": {"PRIVATE/M4ROOT/CLIP/C0009.MP4.partial": b"half a clip"},
    "trash": {".Trashes/501/C0002.MP4": b"dragged to the Trash", "$RECYCLE.BIN/S-1-5-21/$R1.MP4": b"deleted"},
}
OS_FILES = {
    ".DS_Store": b"finder", "DCIM/._IMG_0001.MOV": b"appledouble", ".Spotlight-V100/Store-V2/x": b"idx",
    ".fseventsd/0001": b"ev", "System Volume Information/IndexerVolumeGuid": b"w",
    ".Trashes/501/.DS_Store": b"finder", "$RECYCLE.BIN/S-1-5-21/desktop.ini": b"shell",
}
FOOTAGE = {CLIP: b"clip", "DCIM/100APPLE/IMG_0001.MOV": b"mov", "DCIM/100APPLE/IMG_0002.JPG": b"jpg"}


def _card(root, *trees):
    for tree in trees:
        for rel, payload in tree.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(payload)
    return root


def _files(root):
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def _copied(dst):
    return {rel for rel in _files(dst) if not rel.startswith("ascmhl/")}


def _counts(not_copied):
    return {reason: item["count"] for reason, item in not_copied.items()}


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    """Drive the real CLI → (exit code, done event, state file, destination)."""
    monkeypatch.chdir(tmp_path)

    def _run(card, *flags, dst="dst"):
        capsys.readouterr()
        rc = offload.main(["--src", str(card), "--dst", str(tmp_path / dst), "--progress", "json"] + list(flags))
        done = [json.loads(l) for l in capsys.readouterr().out.splitlines() if l.startswith('{"type": "done"')]
        event = done[-1] if done else None
        state = json.loads(Path(event["state"]).read_text(encoding="utf-8")) if event else None
        return rc, event, state, tmp_path / dst

    return _run


def _assert_not_finished(event, state):
    """No status word a consumer could read says this card is done."""
    assert event["status"] == "incomplete"
    assert [s["status"] for s in event["summary"].values()] == ["incomplete"]
    assert [d["status"] for d in state["destinations"].values()] == ["incomplete"]
    assert offload.overall_status(event["summary"]) != "done"


# ── .heic is footage unless somebody says otherwise ─────────────────────────
def test_heic_is_copied_by_default(run, tmp_path):
    card = _card(tmp_path / "card", FOOTAGE, HEIC)
    rc, event, _state, dst = run(card)
    assert _copied(dst) == set(FOOTAGE) | set(HEIC)
    assert (rc, event["code"], event["status"]) == (0, 0, "done")
    assert event["not_copied"] == {} and event["left_on_card"] == 0


def test_include_heic_flag_still_works(run, tmp_path):
    card = _card(tmp_path / "card", FOOTAGE, HEIC)
    rc, event, _state, dst = run(card, "--include-heic")
    assert (rc, event["status"]) == (0, "done")
    assert set(HEIC) <= _copied(dst)


def test_excluding_heic_is_explicit_counted_and_never_done(run, tmp_path):
    card = _card(tmp_path / "card", FOOTAGE, HEIC)
    rc, event, state, dst = run(card, "--exclude-heic")
    assert _copied(dst) == set(FOOTAGE)
    assert rc == event["code"] == offload.EXIT_INCOMPLETE
    _assert_not_finished(event, state)
    for record in (event, state):
        assert _counts(record["not_copied"]) == {"heic": 2}
        assert record["left_on_card"] == 2
    assert sorted(event["not_copied"]["heic"]["examples"]) == sorted(HEIC)
    assert event["skipped_photos"] == 0, "that field is --skip-photos' own count"


def test_include_and_exclude_heic_together_is_refused(tmp_path):
    with pytest.raises(SystemExit):
        offload.build_parser().parse_args(["--dst", str(tmp_path), "--include-heic", "--exclude-heic"])


def test_every_engine_entry_point_defaults_to_copying_heic(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    card = _card(tmp_path / "card", FOOTAGE, HEIC)
    everything = set(FOOTAGE) | set(HEIC)
    assert {p.relative_to(card).as_posix() for p in offload._collect_sources(card)} == everything
    assert {f["rel"] for f in offload.preview_layout(card)["files"]} == everything
    assert offload.run_offload(card, [tmp_path / "d1"], emit_mhl=False)[0] == 0
    assert _copied(tmp_path / "d1") == everything
    offload.run_card_watch([tmp_path / "d2"], once=True, emit_mhl=False,
                           _list_fn=lambda: {str(card)}, _mounts_fn=iter([{"/"}, {"/", str(card)}]).__next__)
    assert _copied(tmp_path / "d2") == everything


# ── nothing is left without a count ─────────────────────────────────────────
@pytest.mark.parametrize("flags", [
    {}, {"include_heic": False}, {"skip_photos": True}, {"include_heic": False, "skip_photos": True},
])
def test_copied_plus_counted_is_everything_on_the_card(tmp_path, flags):
    card = _card(tmp_path / "card", FOOTAGE, OS_FILES, *LEFTOVERS.values())
    files, not_copied = offload._scan_sources(card, **flags)
    assert len(files) + sum(_counts(not_copied).values()) == len(_files(card))


@pytest.mark.parametrize("reason", sorted(set(LEFTOVERS) - {"heic"}))
def test_each_kind_of_leftover_keeps_the_card_off_done(run, tmp_path, reason):
    card = _card(tmp_path / "card", FOOTAGE, LEFTOVERS[reason])
    rc, event, state, dst = run(card)
    assert rc == event["code"] == offload.EXIT_INCOMPLETE
    _assert_not_finished(event, state)
    assert _counts(event["not_copied"]) == {reason: len(LEFTOVERS[reason])} == _counts(state["not_copied"])
    assert _copied(dst) == set(FOOTAGE), "the rest of the card is still backed up"


def test_os_bookkeeping_is_counted_but_does_not_block(run, tmp_path):
    card = _card(tmp_path / "card", FOOTAGE, OS_FILES)
    rc, event, _state, _dst = run(card)
    assert (rc, event["status"], event["left_on_card"]) == (0, "done", 0)
    assert _counts(event["not_copied"]) == {"os_metadata": len(OS_FILES)}


def test_unreadable_folder_is_reported_not_dropped(run, tmp_path, monkeypatch):
    """rglob() swallows a folder it may not list, so its clips simply vanished."""
    card = _card(tmp_path / "card", FOOTAGE, {"PRIVATE/LOCKED/C0002.MP4": b"cannot be listed"})
    real = os.scandir

    def scandir(path="."):
        if Path(path).name == "LOCKED":
            raise PermissionError(13, "Permission denied", str(path))
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    rc, event, state, dst = run(card)
    assert rc == offload.EXIT_INCOMPLETE
    _assert_not_finished(event, state)
    assert event["not_copied"]["unreadable"] == {"count": 1, "examples": ["PRIVATE/LOCKED"]}
    assert _copied(dst) == set(FOOTAGE)


def test_unreadable_os_folder_does_not_block_every_mac_card(run, tmp_path, monkeypatch):
    # .Trashes / .Spotlight-V100 are not listable by the user on HFS+/APFS volumes.
    card = _card(tmp_path / "card", FOOTAGE, OS_FILES)
    real = os.scandir

    def scandir(path="."):
        if Path(path).name in (".Trashes", ".Spotlight-V100"):
            raise PermissionError(13, "Permission denied", str(path))
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    rc, event, _state, _dst = run(card)
    assert (rc, event["status"]) == (0, "done")
    assert "unreadable" not in event["not_copied"]


def _symlink_or_skip(link, target, is_dir):
    try:
        os.symlink(str(target), str(link), target_is_directory=is_dir)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks need a privilege this host does not grant")


def test_links_the_scan_does_not_follow_are_reported(run, tmp_path):
    card = _card(tmp_path / "card", FOOTAGE)
    elsewhere = _card(tmp_path / "elsewhere", {"C0100.MP4": b"behind a link"})
    _symlink_or_skip(card / "linked", elsewhere, True)
    _symlink_or_skip(card / "dangling.MP4", tmp_path / "gone.MP4", False)
    rc, event, state, dst = run(card)
    assert rc == offload.EXIT_INCOMPLETE
    _assert_not_finished(event, state)
    assert event["not_copied"]["symlink"] == {"count": 2, "examples": ["dangling.MP4", "linked"]}


def test_empty_result_says_what_is_on_the_card(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    card = _card(tmp_path / "card", HEIC)
    with pytest.raises(ValueError, match=r"--exclude-heic.*2|2.*--exclude-heic"):
        offload.run_offload(card, [tmp_path / "dst"], include_heic=False)
    assert not (tmp_path / "offload-state.json").exists()


# ── --skip-photos: exit 0 and `skipped_photos` are read by another program ──
def test_skip_photos_keeps_exit_0_and_its_count_but_is_not_done(run, tmp_path):
    card = _card(tmp_path / "card", FOOTAGE, HEIC)
    rc, event, state, dst = run(card, "--skip-photos")
    assert rc == event["code"] == 0
    assert event["skipped_photos"] == 3 == event["left_on_card"]
    assert _copied(dst) == {CLIP, "DCIM/100APPLE/IMG_0001.MOV"}
    _assert_not_finished(event, state)


def test_skip_photos_without_photos_is_an_ordinary_done(run, tmp_path):
    card = _card(tmp_path / "card", {CLIP: b"clip"})
    rc, event, _state, _dst = run(card, "--skip-photos")
    assert (rc, event["status"], event["skipped_photos"]) == (0, "done", 0)


def test_skip_photos_does_not_excuse_other_leftovers(run, tmp_path):
    card = _card(tmp_path / "card", FOOTAGE, LEFTOVERS["partial"])
    rc, event, state, _dst = run(card, "--skip-photos")
    assert rc == event["code"] == offload.EXIT_INCOMPLETE
    assert event["skipped_photos"] == 1
    _assert_not_finished(event, state)


def test_skipped_photos_survives_pulling_the_card(run, tmp_path, monkeypatch):
    """The count is what the scan saw. Counting again after the copy answered 0
    once the card was out of the reader — which reads as "nothing left on it"."""
    card = _card(tmp_path / "card", FOOTAGE)
    real = offload.run_offload

    def run_then_unplug(*args, **kwargs):
        result = real(*args, **kwargs)
        card.rename(tmp_path / "unplugged")
        return result

    monkeypatch.setattr(offload, "run_offload", run_then_unplug)
    _rc, event, _state, _dst = run(card, "--skip-photos")
    assert event["skipped_photos"] == 1


# ── the other ways a run ends ───────────────────────────────────────────────
def test_resolving_the_last_conflict_does_not_hide_leftovers(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    dst = tmp_path / "dst"
    _card(dst, {CLIP: b"another card's clip"})
    card = _card(tmp_path / "card", FOOTAGE, HEIC)
    state = tmp_path / "st.json"
    code, _summary, _ = offload.run_offload(card, [dst], resume=state, include_heic=False)
    assert code == offload.EXIT_NEEDS_RENAME
    result = offload.resolve_conflict(state, dst, CLIP, "rename", new_name="C0001_b.MP4")
    assert result["file"]["status"] == "verified"
    assert result["status"] == "incomplete", "2 .heic files are still only on the card"


def test_resolving_a_conflict_from_an_older_state_file_counts_leftovers_first(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    dst = tmp_path / "dst"
    _card(dst, {CLIP: b"another card's clip"})
    card = _card(tmp_path / "card", FOOTAGE, HEIC)
    state = tmp_path / "st.json"
    offload.run_offload(card, [dst], resume=state, include_heic=False)
    old = json.loads(state.read_text(encoding="utf-8"))
    del old["not_copied"], old["left_on_card"]  # the fields an older version did not write
    state.write_text(json.dumps(old), encoding="utf-8")
    result = offload.resolve_conflict(state, dst, CLIP, "rename", new_name="C0001_b.MP4")
    assert result["status"] == "incomplete"


def test_one_good_drive_is_still_told_apart_from_none(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    card = _card(tmp_path / "card", FOOTAGE, HEIC)
    bad = (tmp_path / "bad").resolve()
    monkeypatch.setattr(offload, "_check_destination_mount", lambda root: root != bad)
    code, summary, _ = offload.run_offload(card, [tmp_path / "good", bad], include_heic=False)
    assert offload.overall_status(summary) == "failed" and code == 1


def test_dry_run_is_not_done(run, tmp_path):
    card = _card(tmp_path / "card", FOOTAGE)
    rc, event, _state, dst = run(card, "--dry-run")
    assert rc == 0 and not _files(dst)
    assert event["status"] != "done", "nothing was copied"


def test_plain_cli_output_names_what_was_left(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    card = _card(tmp_path / "card", FOOTAGE, HEIC)
    rc = offload.main(["--src", str(card), "--dst", str(tmp_path / "dst"), "--exclude-heic"])
    out, err = capsys.readouterr()
    assert rc == offload.EXIT_INCOMPLETE
    assert json.loads(out[out.index("{"):])["status"] == "incomplete"
    assert "IMG_0003.HEIC" in err


def test_card_watch_does_not_call_an_incomplete_card_done(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    card = _card(tmp_path / "card", FOOTAGE, HEIC)
    handled = offload.run_card_watch(
        [tmp_path / "dst"], once=True, emit_mhl=False, include_heic=False,
        _list_fn=lambda: {str(card)}, _mounts_fn=iter([{"/"}, {"/", str(card)}]).__next__)
    out = capsys.readouterr().out
    assert [code for _vol, code in handled] == [offload.EXIT_INCOMPLETE]
    assert "IMG_0003.HEIC" in out
    assert "{0} done".format(card) not in out
    assert offload.NOT_COPIED_LABELS["os_metadata"] not in out


# ── API ─────────────────────────────────────────────────────────────────────
@pytest.fixture
def state_dir(tmp_path, monkeypatch):
    config = importlib.import_module("config")
    d = tmp_path / "arkiv-state" / "thumbnails"
    d.mkdir(parents=True)
    monkeypatch.setattr(config, "THUMBNAILS_DIR", d)
    return d.parent


def _api_done(response):
    assert response.status_code == 200, response.text
    return [json.loads(l) for l in response.text.splitlines() if '"type": "done"' in l][-1]


def test_api_copies_heic_unless_told_not_to(fastapi_client, tmp_path, state_dir):
    card = _card(tmp_path / "card", FOOTAGE, HEIC)
    done = _api_done(fastapi_client.post("/api/offload", json={"src": str(card), "dst": [str(tmp_path / "b1")]}))
    assert done["status"] == "done" and set(HEIC) <= _copied(tmp_path / "b1")

    done = _api_done(fastapi_client.post("/api/offload", json={
        "src": str(card), "dst": [str(tmp_path / "b2")], "include_heic": False}))
    assert done["code"] == offload.EXIT_INCOMPLETE and done["status"] == "incomplete"
    assert _counts(done["not_copied"]) == {"heic": 2}


def test_api_preview_says_what_will_stay_on_the_card(fastapi_client, tmp_path):
    card = _card(tmp_path / "card", FOOTAGE, HEIC, OS_FILES)
    body = fastapi_client.post("/api/offload/preview", json={"src": str(card), "include_heic": False}).json()
    assert body["left_on_card"] == 2
    assert _counts(body["not_copied"]) == {"heic": 2, "os_metadata": len(OS_FILES)}


def test_api_interrupted_run_from_before_the_default_changed_still_resumes(tmp_path):
    """A card without .heic files keeps the state-file name it had when .heic was
    excluded by default, so an upgrade in the middle of a card does not restart it."""
    import hashlib
    import routers.offload as ro
    card = _card(tmp_path / "card", FOOTAGE).resolve()
    fingerprint = offload.source_fingerprint(offload._collect_sources(card), card)
    before = hashlib.sha1("{0}\0{1}\0{2}".format(card, 0, fingerprint).encode("utf-8")).hexdigest()[:16]
    assert ro._offload_state_path(tmp_path, card).name == "offload-state-{0}.json".format(before)


def test_state_written_while_heic_was_silently_left_out_is_not_resumed(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    card = _card(tmp_path / "card", FOOTAGE, HEIC)
    state = tmp_path / "st.json"
    offload.run_offload(card, [tmp_path / "dst"], resume=state, include_heic=False, emit_mhl=False)
    with pytest.raises(ValueError, match="does not match this source"):
        offload.run_offload(card, [tmp_path / "dst"], resume=state, emit_mhl=False)
    shutil.copy(state, tmp_path / "old.json")
    assert offload.run_offload(card, [tmp_path / "dst"], resume=tmp_path / "new.json", emit_mhl=False)[0] == 0
    assert set(HEIC) <= _copied(tmp_path / "dst")
