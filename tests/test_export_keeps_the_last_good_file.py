"""Exports: a failed re-export keeps the previous file, and a ZIP never loses one.

Exporting over an existing file opened it for writing first, which empties it, so a full
disk or a crash halfway cost the user the last good delivery as well. The batch ZIP
numbered repeats without looking at names already taken: `clip`, `clip`, `clip_1` put two
`clip_1.srt` in the archive and unzipping kept one.
"""
import errno
import importlib
import io
import json
import os
import sys
import unicodedata
import zipfile
from pathlib import Path

import pytest


OLD = "the version already delivered"


def _add(*filenames):
    db = importlib.import_module("db")
    ids = []
    for i, name in enumerate(filenames):
        path = "/tmp/card{0}/{1}".format(i, name)
        db.upsert({"path": path, "filename": name, "ext": ".mp4", "duration_s": 2.0, "fps": 25.0,
                   "transcript": "words of {0}".format(i), "lang": "en",
                   "segments_json": json.dumps([{"start": 0.0, "end": 1.0, "text": "words of {0}".format(i)}])})
        with db.get_conn() as c:
            ids.append(c.execute("SELECT id FROM media WHERE path=?", (path,)).fetchone()[0])
    return ids


@pytest.fixture(params=["clip", "metadata-csv"])
def export(request, fastapi_client, tmp_path):
    """→ (destination that already holds a delivered file, function that exports over it)"""
    mid = _add("clip.mp4")[0]
    folder = tmp_path / "delivery"
    folder.mkdir()
    dest = folder / ("clip.srt" if request.param == "clip" else "metadata.csv")
    dest.write_text(OLD, encoding="utf-8")

    def run():
        if request.param == "clip":
            return fastapi_client.post("/api/media/{0}/export-to".format(mid),
                                       json={"fmt": "srt", "dest": str(dest)})
        return fastapi_client.post("/api/export/metadata-csv-to", json={"dest": str(dest)})

    return dest, run


def test_the_new_version_replaces_the_old_one(export):
    dest, run = export
    r = run()
    assert r.status_code == 200, r.text
    text = dest.read_text(encoding="utf-8")
    assert "words of 0" in text and OLD not in text
    assert r.json()["size"] == dest.stat().st_size
    assert os.listdir(dest.parent) == [dest.name], "nothing left behind next to it"


def test_a_full_disk_leaves_the_delivered_file_alone(export, monkeypatch):
    dest, run = export
    real_open = Path.open

    def filling_up(self, mode="r", *a, **k):
        fh = real_open(self, mode, *a, **k)
        if self.parent == dest.parent and ("w" in mode or "x" in mode):
            write = fh.write

            def half(text):
                write(text[: len(text) // 2])
                fh.flush()
                raise OSError(errno.ENOSPC, "No space left on device")
            fh.write = half
        return fh

    monkeypatch.setattr(Path, "open", filling_up)
    with pytest.raises(OSError):
        run()
    assert dest.read_text(encoding="utf-8") == OLD
    assert os.listdir(dest.parent) == [dest.name]


def _assert_refused_and_untouched(dest, r):
    assert r.status_code == 409, r.text
    assert dest.name in r.json()["detail"]
    assert dest.read_text(encoding="utf-8") == OLD
    assert os.listdir(dest.parent) == [dest.name]


def test_a_file_another_program_keeps_open_is_reported(export, monkeypatch):
    dest, run = export
    router = importlib.import_module("routers.export")

    def locked(src, dst):
        raise PermissionError(errno.EACCES, "Access is denied")

    monkeypatch.setattr(router.time, "sleep", lambda s: None)
    monkeypatch.setattr(router.os, "replace", locked)
    _assert_refused_and_untouched(dest, run())


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to replace an open file")
def test_a_file_that_really_is_open_on_windows(export):
    dest, run = export
    with dest.open("r", encoding="utf-8"):
        _assert_refused_and_untouched(dest, run())
    assert run().status_code == 200


def test_a_lock_that_goes_away_is_waited_for(export, monkeypatch):
    dest, run = export
    router = importlib.import_module("routers.export")
    real, calls = os.replace, []

    def scanned(src, dst):
        calls.append(dst)
        if len(calls) < 3:
            raise PermissionError(errno.EACCES, "Access is denied")
        return real(src, dst)

    monkeypatch.setattr(router.time, "sleep", lambda s: None)
    monkeypatch.setattr(router.os, "replace", scanned)
    assert run().status_code == 200
    assert "words of 0" in dest.read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_the_file_keeps_its_permissions(export):
    dest, run = export
    dest.chmod(0o664)
    assert run().status_code == 200
    assert dest.stat().st_mode & 0o777 == 0o664


def _zip(client, ids, fmt="srt"):
    r = client.post("/api/export/batch", json={"ids": ids, "fmt": fmt})
    assert r.status_code == 200, r.text
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    return {n: zf.read(n).decode("utf-8") for n in zf.namelist()}, zf.namelist()


@pytest.mark.parametrize("names, expected", [
    (["clip.mp4", "clip.mp4", "clip_1.mp4"], ["clip.srt", "clip_2.srt", "clip_1.srt"]),
    (["clip_1.mp4", "clip.mp4", "clip.mp4"], ["clip_1.srt", "clip.srt", "clip_2.srt"]),
    (["clip.mp4", "clip.mp4", "clip.mp4"], ["clip.srt", "clip_1.srt", "clip_2.srt"]),
    (["clip.mp4", "clip.mov"], ["clip.srt", "clip_1.srt"]),
    (["Clip.mp4", "clip.mp4"], ["Clip.srt", "clip_1.srt"]),
    ([unicodedata.normalize("NFD", "café.mp4"), "café.mp4"],
     [unicodedata.normalize("NFD", "café.srt"), "café_1.srt"]),
], ids=["repeat-meets-real-name", "real-name-first", "three-alike", "two-containers", "case-only", "accent-form"])
def test_every_clip_gets_its_own_name_in_the_zip(fastapi_client, names, expected):
    """A real `clip_1` keeps its name: a repeat numbered into it would read as that clip."""
    files, listed = _zip(fastapi_client, _add(*names))
    assert listed == expected
    for i, name in enumerate(expected):
        assert "words of {0}".format(i) in files[name], "right name, right clip"


def test_the_same_clip_twice_is_two_files(fastapi_client):
    mid = _add("clip.mp4")[0]
    assert _zip(fastapi_client, [mid, mid])[1] == ["clip.srt", "clip_1.srt"]
