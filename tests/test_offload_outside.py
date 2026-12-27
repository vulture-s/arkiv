"""A source that is not the top of the card: what else is on the card must be named.

An offload covers the folder it is given. With DCIM/100MSDCF as the source the run ended
green while DCIM/101MSDCF and PRIVATE/M4ROOT were neither copied nor mentioned, and the card
got formatted.

Pinned here:
  * everything beside the way from the card's top level to the source is listed, once, at the
    topmost folder that does not contain the source, with files and size;
  * nothing is listed for a whole card, the built-in disk or a network share, and a share is
    never walked;
  * a count that was cut short, or a folder that cannot be read, is said, never a small number
    or silence;
  * the preview, the run and its JSON stream do not wait for it or change.
"""
import json
import os
import plistlib
import sys
from types import SimpleNamespace

import pytest

import offload


CARD = {
    "DCIM/100MSDCF/C0001.MP4": 10,       # the chosen folder
    "DCIM/100MSDCF/sub/C0002.MP4": 20,
    "DCIM/101MSDCF/C0101.MP4": 1000,
    "DCIM/101MSDCF/deep/er/C0102.MP4": 500,
    "DCIM/readme.txt": 7,
    "PRIVATE/M4ROOT/CLIP/C0001.MP4": 4000,
    "PRIVATE/M4ROOT/MEDIAPRO.XML": 3,
    "notes.txt": 5,
    # the system's own, on every card a computer has seen
    ".DS_Store": 9, "._notes.txt": 9, "DCIM/._101MSDCF": 9, "DCIM/101MSDCF/._C0101.MP4": 9,
    ".Spotlight-V100/Store-V2/x": 9, ".Trashes/501/old.MP4": 9, ".fseventsd/0001": 9,
    "System Volume Information/IndexerVolumeGuid": 9, "$RECYCLE.BIN/S-1/desktop.ini": 9,
}


def _fill(root, tree):
    for rel, size in tree.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
    return root


@pytest.fixture(autouse=True)
def _the_route_uses_this_copy(monkeypatch):
    """Other test files put a fresh copy of the module in its place, and the route imports it
    by name: what is replaced below would then be replaced in a copy nobody uses."""
    monkeypatch.setitem(sys.modules, "offload", offload)


@pytest.fixture
def card(tmp_path, monkeypatch):
    """A folder that counts as the top level of a card."""
    root = _fill(tmp_path.resolve() / "CARD", CARD)
    (root / "EMPTY" / "inside").mkdir(parents=True)
    monkeypatch.setattr(offload, "_volume_kind", lambda mount: "card")
    monkeypatch.setattr(offload, "_mount_of", lambda path: root)
    return root


def _listed(outside):
    return {(item["path"], item["loose"]): (item["files"], item["bytes"], item["state"])
            for item in outside["items"]}


# ── what is listed ───────────────────────────────────────────────────────────

def test_everything_beside_the_source_is_listed_once_with_files_and_size(card):
    outside = offload.folders_outside_source(str(card / "DCIM" / "100MSDCF"))
    assert outside["root"] == str(card) and outside["checked"] is True
    assert _listed(outside) == {
        ("DCIM/101MSDCF", False): (2, 1500, "counted"),
        ("DCIM", True): (1, 7, "counted"),
        ("PRIVATE", False): (2, 4003, "counted"),
        ("", True): (1, 5, "counted"),
    }
    assert [item["path"] for item in outside["items"]] == ["PRIVATE", "DCIM/101MSDCF", "DCIM", ""], "largest first"


def test_with_what_is_copied_it_adds_up_to_the_whole_card(card):
    """No file can fall between the two lists."""
    source = card / "DCIM" / "100MSDCF"
    copied = len(offload._collect_sources(source))
    outside = sum(item["files"] for item in offload.folders_outside_source(str(source))["items"])
    assert copied + outside == len(offload._collect_sources(card))


def test_the_whole_card_as_the_source_leaves_nothing_out(card, monkeypatch):
    monkeypatch.setattr(offload, "_volume_kind", lambda mount: pytest.fail("no need to ask"))
    assert offload.folders_outside_source(str(card)) == {"root": str(card), "checked": True, "items": []}


def test_nothing_else_on_the_card(tmp_path, monkeypatch):
    root = _fill(tmp_path.resolve() / "CARD", {"DCIM/100MSDCF/C0001.MP4": 1, "DCIM/.DS_Store": 1, ".Trashes/501/a": 1})
    (root / "MISC").mkdir()
    monkeypatch.setattr(offload, "_volume_kind", lambda mount: "card")
    monkeypatch.setattr(offload, "_mount_of", lambda path: root)
    assert offload.folders_outside_source(str(root / "DCIM" / "100MSDCF")) == {
        "root": str(root), "checked": True, "items": []}


def test_one_file_as_the_source(card):
    listed = _listed(offload.folders_outside_source(str(card / "DCIM" / "101MSDCF" / "C0101.MP4")))
    assert listed[("DCIM/101MSDCF/deep", False)] == (1, 500, "counted")
    assert listed[("DCIM/100MSDCF", False)] == (2, 30, "counted")
    assert ("DCIM/101MSDCF", True) not in listed, "the file itself is not left out"


def test_the_way_to_the_source_is_found_in_any_letter_case(card, monkeypatch):
    """macOS and Windows open dcim/100msdcf as DCIM/100MSDCF; the chosen folder must not come
    back as one that was left out."""
    if not (card / "dcim").exists():  # a case-sensitive disk: there the typed path would not exist
        os.rename(str(card / "DCIM"), str(card / "dcim"))
        os.rename(str(card / "dcim" / "100MSDCF"), str(card / "dcim" / "100msdcf"))
    listed = _listed(offload.folders_outside_source(str(card / "dcim" / "100msdcf")))
    folders = {path.lower() for path, loose in listed if not loose}
    assert folders == {"dcim/101msdcf", "private"}


# ── what could not be counted or read ────────────────────────────────────────

def test_a_count_cut_short_by_number_shows_no_number(card):
    outside = offload.folders_outside_source(str(card / "DCIM" / "100MSDCF"), max_files=1)
    listed = _listed(outside)
    assert listed[("DCIM/101MSDCF", False)] == (None, None, "cut")
    assert listed[("PRIVATE", False)] == (None, None, "cut"), "what the count never reached is listed too"
    assert outside["items"][0]["state"] == "cut", "first in the list: it may be the largest"


def test_a_count_cut_short_by_time_shows_no_number(card, monkeypatch):
    levels = {str(card), str(card / "DCIM")}
    clock, real = [0.0], os.scandir

    def slow_below_the_names(path="."):
        if os.path.normpath(str(path)) not in levels:
            clock[0] = 100.0
        return real(path)
    monkeypatch.setattr(offload.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(offload.os, "scandir", slow_below_the_names)
    outside = offload.folders_outside_source(str(card / "DCIM" / "100MSDCF"))
    listed = _listed(outside)
    assert outside["checked"] is True, "every name is there, only the numbers are not"
    assert listed[("DCIM/101MSDCF", False)] == listed[("PRIVATE", False)] == (None, None, "cut")
    assert listed[("DCIM", True)] == (1, 7, "counted")


def test_out_of_time_while_listing_is_not_taken_for_an_empty_card(card):
    outside = offload.folders_outside_source(str(card / "DCIM" / "100MSDCF"), max_seconds=-1)
    assert outside["checked"] is False


def _refuse(monkeypatch, *folders):
    real = os.scandir

    def scandir(path="."):
        if os.path.normpath(str(path)) in {os.path.normpath(str(f)) for f in folders}:
            raise PermissionError(13, "Operation not permitted", str(path))
        return real(path)
    monkeypatch.setattr(offload.os, "scandir", scandir)


def test_a_folder_that_cannot_be_read_is_named_without_a_number(card, monkeypatch):
    _refuse(monkeypatch, card / "DCIM" / "101MSDCF" / "deep")
    outside = offload.folders_outside_source(str(card / "DCIM" / "100MSDCF"))
    assert _listed(outside)[("DCIM/101MSDCF", False)] == (None, None, "unreadable")
    assert _listed(outside)[("PRIVATE", False)] == (2, 4003, "counted")


def test_a_level_that_cannot_be_listed_is_said(card, monkeypatch):
    _refuse(monkeypatch, card / "DCIM")
    outside = offload.folders_outside_source(str(card / "DCIM" / "100MSDCF"))
    assert outside["checked"] is False
    assert ("PRIVATE", False) in _listed(outside), "what could be read is still listed"


def test_a_volume_the_system_cannot_name_is_said(card, monkeypatch):
    monkeypatch.setattr(offload, "_volume_kind", lambda mount: "unknown")
    assert offload.folders_outside_source(str(card / "DCIM")) == {"root": str(card), "checked": False, "items": []}


def test_a_card_that_is_out_of_the_reader_is_said(tmp_path):
    assert offload.folders_outside_source(str(tmp_path / "gone" / "DCIM")) == {
        "root": None, "checked": False, "items": []}


# ── which volumes are asked about ────────────────────────────────────────────

def test_the_built_in_disk_and_a_share_are_never_walked(card, monkeypatch):
    monkeypatch.setattr(offload, "_volume_kind", lambda mount: "other")
    monkeypatch.setattr(offload.os, "scandir", lambda path=".": pytest.fail("walked"))
    assert offload.folders_outside_source(str(card / "DCIM")) == {"root": str(card), "checked": True, "items": []}


def test_a_folder_on_this_computers_own_disk_is_not_a_card(tmp_path):
    """Nothing patched: the real question on whatever system runs the tests."""
    (tmp_path / "beside").mkdir()
    (tmp_path / "beside" / "a.mp4").write_bytes(b"x")
    (tmp_path / "src").mkdir()
    outside = offload.folders_outside_source(str(tmp_path / "src"))
    assert (outside["checked"], outside["items"]) == (True, [])


def _mounted(monkeypatch, platform, *entries):
    psutil = pytest.importorskip("psutil")
    asked = []
    monkeypatch.setattr(offload.sys, "platform", platform)
    monkeypatch.setattr(psutil, "disk_partitions", lambda all=False: [
        SimpleNamespace(mountpoint=m, device=d, fstype=f, opts=o) for m, d, f, o in entries] if all else [])

    def diskutil(argv, **kwargs):
        asked.append(argv[-1])
        if "Broken" in argv[-1]:
            raise OSError("no diskutil")
        # as macOS answers: a card in the built-in slot is "internal" and removable
        return SimpleNamespace(stdout=plistlib.dumps({
            "Internal": "USB" not in argv[-1], "RemovableMediaOrExternalDevice": "Inside" not in argv[-1]}))
    monkeypatch.setattr(offload.subprocess, "run", diskutil)
    return asked


MAC = [
    ("/", "/dev/disk3s1s1", "apfs", "ro,local,rootfs"),
    ("/Volumes/Untitled", "/dev/disk9s1", "exfat", "rw,nosuid,local"),
    ("/Volumes/USB", "/dev/disk8s1", "apfs", "rw,nosuid,local"),
    ("/Volumes/Inside", "/dev/disk3s7", "apfs", "rw,local"),
    ("/Volumes/Broken", "/dev/disk7s1", "exfat", "rw,local"),
    ("/Volumes/home", "//someone@nas/home", "smbfs", "rw,nosuid"),
]


@pytest.mark.parametrize("mount,kind", [
    ("/", "other"), ("/System/Volumes/Data", "other"),
    ("/Volumes/Untitled", "card"), ("/volumes/untitled", "card"),
    ("/Volumes/USB", "card"), ("/Volumes/Inside", "other"),
    ("/Volumes/Broken", "card"),   # no answer: rather a list too many
    ("/Volumes/home", "other"), ("/Volumes/NotListed", "unknown"),
])
def test_mac_volumes(monkeypatch, mount, kind):
    asked = _mounted(monkeypatch, "darwin", *MAC)
    assert offload._volume_kind(mount) == kind
    assert "/Volumes/home" not in asked, "a share is not even asked about"


@pytest.mark.parametrize("mount,kind", [
    ("/", "other"), ("/home", "other"), ("/media/me/CARD", "card"), ("/mnt/nas", "other"),
    ("/mnt/auto", "other"), ("/run/media/me/Gone", "unknown"),
])
def test_linux_volumes(monkeypatch, mount, kind):
    _mounted(monkeypatch, "linux",
             ("/", "/dev/sda1", "ext4", "rw"), ("/media/me/CARD", "/dev/sdb1", "exfat", "rw"),
             ("/mnt/nas", "nas:/share", "nfs4", "rw"),
             ("/mnt/auto", "/dev/sdc1", "autofs", "rw"), ("/mnt/auto", "//nas/x", "cifs", "rw"))
    assert offload._volume_kind(mount) == kind


@pytest.mark.parametrize("mount,drive_type,like_card,kind", [
    ("E:\\", 2, False, "card"),      # a card in a reader, a USB stick
    ("C:\\", 3, True, "other"),      # the system drive, whatever lies on it
    ("D:\\", 3, False, "other"),     # a second built-in disk
    ("F:\\", 3, True, "card"),       # fast readers and SSDs report "fixed": recognised by what is on them
    ("Z:\\", 4, True, "other"), ("\\\\nas\\home\\", 4, True, "other"),
    ("X:\\", 0, True, "unknown"),
])
def test_windows_drives(monkeypatch, mount, drive_type, like_card, kind):
    monkeypatch.setattr(offload.sys, "platform", "win32")
    monkeypatch.setenv("SystemDrive", "C:")
    monkeypatch.setattr(offload, "_windows_drive_type", lambda root: drive_type if root == mount else pytest.fail(root))
    monkeypatch.setattr(offload, "_looks_like_card", lambda root: like_card)
    assert offload._volume_kind(mount) == kind


def test_no_psutil_is_said_not_taken_for_a_built_in_disk(monkeypatch):
    monkeypatch.setattr(offload.sys, "platform", "darwin")
    monkeypatch.setitem(offload.sys.modules, "psutil", None)
    assert offload._volume_kind("/Volumes/Untitled") == "unknown"
    assert offload._volume_kind("/") == "other"


def test_the_removable_places_are_the_ones_the_library_uses():
    import db
    assert offload._REMOVABLE_PREFIXES == db._REMOVABLE_PREFIXES


# ── where it is shown, and what must not change ──────────────────────────────

def test_the_page_asks_for_it_on_its_own(fastapi_client, card):
    source = str(card / "DCIM" / "100MSDCF")
    r = fastapi_client.post("/api/offload/outside", json={"src": source})
    assert r.status_code == 200
    assert r.json() == offload.folders_outside_source(source)
    assert fastapi_client.post("/api/offload/outside", json={"src": str(card / "nope")}).status_code == 400


def test_the_preview_does_not_wait_for_it(fastapi_client, card, monkeypatch):
    monkeypatch.setattr(offload, "folders_outside_source", lambda *a, **k: pytest.fail("the preview counted the card"))
    r = fastapi_client.post("/api/offload/preview", json={"src": str(card / "DCIM" / "100MSDCF")})
    assert r.status_code == 200 and r.json()["count"] == 2


def test_the_stream_of_a_run_is_as_before(card, tmp_path, monkeypatch, capsys):
    """The page reads this stream; a run that waited for the count would end later."""
    monkeypatch.setattr(offload, "folders_outside_source", lambda *a, **k: pytest.fail("the run counted the card"))
    monkeypatch.chdir(tmp_path)
    code = offload.main(["--src", str(card / "DCIM" / "100MSDCF"), "--dst", str(tmp_path / "backup"),
                         "--no-mhl", "--progress", "json"])
    out, err = capsys.readouterr()
    assert code == 0 and "part of this offload" not in err
    assert json.loads(out.strip().splitlines()[-1])["type"] == "done"


def test_the_terminal_names_what_was_left_out(card, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    code = offload.main(["--src", str(card / "DCIM" / "100MSDCF"), "--dst", str(tmp_path / "backup"), "--no-mhl"])
    out, err = capsys.readouterr()
    assert code == 0 and json.loads(out)["status"] == "done", "stdout is still one JSON document"
    assert "NOT part of this offload" in err and str(card) in err
    assert "DCIM/101MSDCF: 2 files, 1.5 KB" in err
    assert "DCIM (files directly in it): 1 file, 7 B" in err


def test_the_terminal_says_nothing_after_a_whole_card(card, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    offload.main(["--src", str(card), "--dst", str(tmp_path / "backup"), "--no-mhl"])
    err = capsys.readouterr().err
    assert "part of this offload" not in err and "what else is on the card" not in err


def test_the_terminal_text_for_what_could_not_be_counted():
    many = [{"path": "F{0:03d}".format(i), "loose": False, "files": 1, "bytes": 1, "state": "counted"} for i in range(30)]
    text = offload.describe_outside({"root": "/Volumes/X", "checked": False, "items": [
        {"path": "DCIM", "loose": False, "files": None, "bytes": None, "state": "cut"},
        {"path": "", "loose": True, "files": None, "bytes": None, "state": "unreadable"}] + many})
    assert "  DCIM: not fully counted" in text
    assert "  top level (files directly in it): could not be read in full" in text
    assert "… and 12 more" in text
    assert "Could not check what else is on the card" in text
    assert offload.describe_outside({"root": "/", "checked": True, "items": []}) == ""
