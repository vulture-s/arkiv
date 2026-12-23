"""A delete that is cut short is finished at the next start.

Deleting a clip removed its row, then moved the original into the recycle bin, then wrote
the recycle-bin entry. Stopping in between left a file no screen could show: still in the
footage folder without a row, or in the trash folder without an entry, so it could be
neither restored nor purged. When the original is on another volume the move is a full
copy, so the window is minutes long.

"Restart" here runs the server's real startup; a crash is a BaseException, which no
handler on the way may swallow.
"""
import asyncio
import importlib
import shutil
import threading

import pytest

import config
import db
import media_delete


CONTENT = b"original footage " * 500


class Crash(BaseException):
    pass


@pytest.fixture
def lib(tmp_db, tmp_path, monkeypatch):
    for name, value in (("PROJECT_ROOT", tmp_path), ("TRASH_DIR", tmp_path / ".arkiv" / "trash"),
                        ("WAVEFORMS_DIR", tmp_path / "waveforms"), ("PROXIES_DIR", tmp_path / "proxies"),
                        ("MEDIA_ROOTS", [])):
        monkeypatch.setattr(config, name, value)
    for sub in ("waveforms", "proxies", "media-in"):
        (tmp_path / sub).mkdir()
    monkeypatch.setattr(importlib.import_module("sample_prebuilt"), "maybe_autoseed", lambda: None)
    return tmp_path


def _clip(root, name="clip.mp4", content=CONTENT):
    (root / "media-in" / name).write_bytes(content)
    with db.get_conn() as c:
        return c.execute("INSERT INTO media (path, filename) VALUES (?,?)",
                         ("media-in/" + name, name)).lastrowid


def _restart():
    server = importlib.import_module("server")

    async def start():
        async with server._lifespan(server.app):
            pass

    asyncio.run(start())
    for t in threading.enumerate():
        if t.name == "finish-deletes":
            t.join(30)


def _half_copy(src, dst):
    """Another volume: the copy is under way when the power goes."""
    with open(src, "rb") as fh, open(dst, "wb") as out:
        out.write(fh.read(len(CONTENT) // 2))
    raise Crash()


def _crash(*a, **k):
    raise Crash()


def _crash_after_moving(src, dst):
    _real_move(src, dst)
    raise Crash()


_real_move = shutil.move


@pytest.mark.parametrize("where, what", [
    ((shutil, "move"), _crash),
    ((shutil, "move"), _half_copy),
    ((shutil, "move"), _crash_after_moving),
    ((media_delete, "_unlink_rel"), _crash),
    ((db, "trash_media"), _crash),
], ids=["before-the-move", "half-copied", "right-after-the-move", "during-clean-up", "before-the-entry"])
def test_the_file_ends_up_in_the_recycle_bin(lib, monkeypatch, where, what):
    mid = _clip(lib)
    with db.get_conn() as c:
        c.execute("UPDATE media SET thumbnail_path='t.jpg' WHERE id=?", (mid,))
    with monkeypatch.context() as m:
        m.setattr(where[0], where[1], what)
        with pytest.raises(Crash):
            media_delete.delete_media_full(mid)

    _restart()

    entries = db.list_trash()
    assert [e["filename"] for e in entries] == ["clip.mp4"]
    assert [p.read_bytes() for p in config.TRASH_DIR.iterdir()] == [CONTENT], "one whole file, no half copy"
    assert not (lib / "media-in" / "clip.mp4").exists()

    _restart()
    assert len(db.list_trash()) == 1, "a second start does nothing"
    assert db.restore_trash(entries[0]["id"]) == str(lib / "media-in" / "clip.mp4")
    assert (lib / "media-in" / "clip.mp4").read_bytes() == CONTENT


def _interrupted(lib, monkeypatch, how=_crash, **kw):
    mid = _clip(lib, **kw)
    with monkeypatch.context() as m:
        m.setattr(shutil, "move", how)
        with pytest.raises(Crash):
            media_delete.delete_media_full(mid)
    return mid


def test_nothing_is_lost_if_the_record_cannot_be_written(lib, monkeypatch):
    mid = _clip(lib)
    monkeypatch.setattr(db, "add_pending_delete", _crash)
    with pytest.raises(Crash):
        media_delete.delete_media_full(mid)
    with db.get_conn() as c:
        assert c.execute("SELECT COUNT(*) FROM media WHERE id=?", (mid,)).fetchone()[0] == 1
    assert (lib / "media-in" / "clip.mp4").exists()


def test_an_unfinished_delete_is_not_in_the_bin_yet(lib, monkeypatch):
    _interrupted(lib, monkeypatch, _half_copy)
    assert db.list_trash() == []
    assert db.purge_trash(ttl_days=0) == 0
    _restart()
    assert len(db.list_trash()) == 1


@pytest.mark.parametrize("how", [_crash, _half_copy])
def test_a_file_that_was_indexed_again_stays(lib, monkeypatch, how):
    old = _interrupted(lib, monkeypatch, how)
    new = _clip(lib)
    assert new == old, "ids are reused: what is filed under this one is the new clip's"
    proxy = config.proxy_path_for(new, db.resolve_path("media-in/clip.mp4"))
    waveform = config.WAVEFORMS_DIR / "{0}_8.json".format(new)
    for f in (proxy, waveform):
        f.write_bytes(b"new")
    _restart()
    assert (lib / "media-in" / "clip.mp4").read_bytes() == CONTENT
    assert proxy.exists() and waveform.exists()
    assert db.list_trash() == [] and db.list_pending_deletes() == []
    assert not config.TRASH_DIR.exists() or list(config.TRASH_DIR.iterdir()) == []


def test_another_file_at_the_same_path_stays(lib, monkeypatch):
    _interrupted(lib, monkeypatch)
    (lib / "media-in" / "clip.mp4").write_bytes(b"a different clip")
    _restart()
    assert (lib / "media-in" / "clip.mp4").read_bytes() == b"a different clip"
    assert db.list_trash() == []


def test_it_waits_for_a_volume_that_is_not_mounted(lib, monkeypatch):
    _interrupted(lib, monkeypatch)
    with monkeypatch.context() as m:
        m.setattr(db, "storage_status", lambda p: {"available": False})
        _restart()
        assert len(db.list_pending_deletes()) == 1
    _restart()
    assert len(db.list_trash()) == 1


def test_a_recovery_that_fails_is_tried_again(lib, monkeypatch):
    def locked(*a):
        raise PermissionError("in use")

    _interrupted(lib, monkeypatch)
    _interrupted(lib, monkeypatch, name="other.mp4")
    with monkeypatch.context() as m:
        m.setattr(shutil, "move", locked)
        _restart()
        assert db.list_trash() == []
    _restart()
    assert {e["filename"] for e in db.list_trash()} == {"clip.mp4", "other.mp4"}


def test_a_failure_the_user_was_told_about_is_not_retried_later(lib, monkeypatch):
    def full_disk(src, dst):
        with open(dst, "wb") as out:
            out.write(b"half")
        raise OSError("no space left on device")

    mid = _clip(lib)
    with monkeypatch.context() as m:
        m.setattr(shutil, "move", full_disk)
        result = media_delete.delete_media_full(mid)
    assert result["file_deleted"] is False and "failed" in result["warning"]
    assert list(config.TRASH_DIR.iterdir()) == [], "the half copy is gone"
    _restart()
    assert (lib / "media-in" / "clip.mp4").read_bytes() == CONTENT
    assert db.list_trash() == []
