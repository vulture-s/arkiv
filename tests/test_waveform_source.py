"""The inspector's waveform decoded the 4K original every time.

`/api/stream` has served the H.264 proxy since the proxy feature shipped. The
waveform endpoint — which runs ffmpeg over the whole file to produce sixty numbers
— never did. So drawing a 60-bar strip meant a full decode of the camera original,
on a clip we already keep a small proxy of. It is the slowest thing the inspector
does and the one with the least excuse.

The second half of this is the cache key. `waveforms/{id}_{bins}.json` recorded
nothing about where the peaks came from, so the first answer cached won a clip
forever: draw it before its proxy exists and it is drawn from the original for
good. The source is now part of the filename.
"""
from __future__ import annotations

import importlib
import json
import os
import pathlib
import subprocess
import sys

import pytest

import config
import pathres


@pytest.fixture(autouse=True)
def _isolated_cache(tmp_path, monkeypatch):
    """A library of its own for every test. Without this they read each other's cached
    answers, which is how three of them first passed for the wrong reason."""
    monkeypatch.setattr(config, "WAVEFORMS_DIR", tmp_path / ".arkiv" / "waveforms")
    monkeypatch.setattr(config, "OLD_WAVEFORMS_DIR", tmp_path / "code" / "waveforms")
    yield


def _recording_waveform(seen, value=0.5):
    def _compute(path, bins):
        seen.append(path)
        return [value] * bins
    return _compute


def _seed(db, sample_record, tmp_path):
    src = tmp_path / "cam" / "A001.mov"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_bytes(b"\x00" * 16)
    db.upsert(sample_record(path=str(src), filename="A001.mov", ext=".mov", has_audio=1))
    # Not always 1: on its own this file starts with the sample library in the database.
    with db.get_conn() as conn:
        return conn.execute("SELECT id FROM media WHERE filename = 'A001.mov'").fetchone()[0], src


def _make_proxy(media_id, src):
    p = config.proxy_path_for(media_id, str(src))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\x00" * 16)
    return p


def test_the_proxy_is_decoded_when_there_is_one(
    fastapi_client, server_module, sample_record, tmp_path, monkeypatch
):
    db = importlib.import_module("db")
    mid, src = _seed(db, sample_record, tmp_path)
    proxy = _make_proxy(mid, src)

    seen = []
    import routers.media as rm
    monkeypatch.setattr(rm, "_compute_waveform", _recording_waveform(seen))

    r = fastapi_client.get("/api/media/%d/waveform?bins=8" % mid)

    assert r.status_code == 200
    assert seen == [str(proxy)], "decoded the original instead of the proxy"


def test_the_original_is_decoded_when_there_is_no_proxy(
    fastapi_client, server_module, sample_record, tmp_path, monkeypatch
):
    db = importlib.import_module("db")
    mid, src = _seed(db, sample_record, tmp_path)

    seen = []
    import routers.media as rm
    monkeypatch.setattr(rm, "_compute_waveform", _recording_waveform(seen))

    fastapi_client.get("/api/media/%d/waveform?bins=8" % mid)

    assert seen == [str(src)]


def test_an_empty_proxy_file_is_not_treated_as_a_proxy(
    fastapi_client, server_module, sample_record, tmp_path, monkeypatch
):
    """A killed encode leaves a zero-byte file. Decoding it yields no peaks at all,
    and the clip would show a flat line forever — the same `_proxy_ready` rule
    /api/stream uses."""
    db = importlib.import_module("db")
    mid, src = _seed(db, sample_record, tmp_path)
    proxy = _make_proxy(mid, src)
    proxy.write_bytes(b"")
    assert pathres._proxy_ready(proxy) is False

    seen = []
    import routers.media as rm
    monkeypatch.setattr(rm, "_compute_waveform", _recording_waveform(seen))

    fastapi_client.get("/api/media/%d/waveform?bins=8" % mid)

    assert seen == [str(src)]


def test_the_cache_filename_records_the_source(
    fastapi_client, server_module, sample_record, tmp_path, monkeypatch
):
    db = importlib.import_module("db")
    mid, src = _seed(db, sample_record, tmp_path)
    import routers.media as rm
    monkeypatch.setattr(rm, "_compute_waveform", lambda path, bins: [0.25] * bins)

    fastapi_client.get("/api/media/%d/waveform?bins=8" % mid)
    _make_proxy(mid, src)
    fastapi_client.get("/api/media/%d/waveform?bins=8" % mid)

    names = sorted(p.name for p in config.WAVEFORMS_DIR.glob("*.json"))
    assert names == ["%d_8_o.json" % mid, "%d_8_p.json" % mid]


def test_gaining_a_proxy_redraws_instead_of_serving_the_old_picture(
    fastapi_client, server_module, sample_record, tmp_path, monkeypatch
):
    """The bug the tag exists for. With one key per (id, bins) the answer computed
    from the original is served for the rest of the library's life."""
    db = importlib.import_module("db")
    mid, src = _seed(db, sample_record, tmp_path)
    import routers.media as rm

    monkeypatch.setattr(rm, "_compute_waveform", lambda path, bins: [0.1] * bins)
    first = fastapi_client.get("/api/media/%d/waveform?bins=8" % mid).json()

    _make_proxy(mid, src)
    monkeypatch.setattr(rm, "_compute_waveform", lambda path, bins: [0.9] * bins)
    second = fastapi_client.get("/api/media/%d/waveform?bins=8" % mid).json()

    assert first["peaks"][0] == 0.1
    assert second["peaks"][0] == 0.9, "served the pre-proxy picture from cache"


def test_the_cache_is_still_used_when_the_source_has_not_changed(
    fastapi_client, server_module, sample_record, tmp_path, monkeypatch
):
    """Tagging must not accidentally turn the cache off — that would make every
    inspector click re-decode."""
    db = importlib.import_module("db")
    mid, _src = _seed(db, sample_record, tmp_path)
    import routers.media as rm

    calls = []
    monkeypatch.setattr(rm, "_compute_waveform", _recording_waveform(calls, 0.3))

    fastapi_client.get("/api/media/%d/waveform?bins=8" % mid)
    fastapi_client.get("/api/media/%d/waveform?bins=8" % mid)

    assert len(calls) == 1


def test_a_clip_whose_original_is_offline_still_draws_from_its_proxy(
    fastapi_client, server_module, sample_record, tmp_path, monkeypatch
):
    """A side effect worth having: the NAS being unmounted no longer blanks the
    waveform for clips that have a local proxy."""
    db = importlib.import_module("db")
    mid, src = _seed(db, sample_record, tmp_path)
    _make_proxy(mid, src)
    src.unlink()

    import routers.media as rm
    monkeypatch.setattr(rm, "_compute_waveform", lambda path, bins: [0.4] * bins)

    r = fastapi_client.get("/api/media/%d/waveform?bins=8" % mid)

    assert r.status_code == 200
    assert r.json()["peaks"][0] == 0.4


def _peaks(client, mid):
    r = client.get("/api/media/%d/waveform?bins=8" % mid)
    assert r.status_code == 200, r.text
    return r.json()["peaks"]


def test_the_same_number_in_another_library_is_another_clip(
    fastapi_client, server_module, sample_record, tmp_path, monkeypatch
):
    """Every library counts its clips from 1. The cache sat beside the code, so after
    switching libraries clip 1 was drawn with the other library's sound."""
    db = importlib.import_module("db")
    mid, _src = _seed(db, sample_record, tmp_path)
    import routers.media as rm
    monkeypatch.setattr(rm, "_compute_waveform", _recording_waveform([], 0.2))
    assert _peaks(fastapi_client, mid) == [0.2] * 8

    other = tmp_path / "other library" / ".arkiv" / "waveforms"
    monkeypatch.setattr(config, "WAVEFORMS_DIR", other)
    monkeypatch.setattr(rm, "_compute_waveform", _recording_waveform([], 0.9))
    assert _peaks(fastapi_client, mid) == [0.9] * 8
    assert [f.name for f in other.iterdir()] == ["%d_8_o.json" % mid]


def test_the_cache_folder_belongs_to_the_library(tmp_path):
    code = "import config; print(config.WAVEFORMS_DIR); print(config.BASE_DIR)"
    for name in ("one", "two"):
        root = tmp_path / name
        root.mkdir()
        env = dict(os.environ, ARKIV_PROJECT_ROOT=str(root))
        out = subprocess.run([sys.executable, "-c", code], env=env, cwd=str(config.BASE_DIR),
                             capture_output=True, encoding="utf-8", check=True).stdout.splitlines()
        assert pathlib.Path(out[0]) == root / ".arkiv" / "waveforms"
        assert pathlib.Path(out[1]) not in pathlib.Path(out[0]).parents


def test_a_library_that_cannot_be_written_still_gets_its_waveform(
    fastapi_client, server_module, sample_record, tmp_path, monkeypatch
):
    db = importlib.import_module("db")
    mid, _src = _seed(db, sample_record, tmp_path)
    locked = tmp_path / "locked"
    locked.write_text("a file where the folder should go", encoding="utf-8")
    monkeypatch.setattr(config, "WAVEFORMS_DIR", locked / "waveforms")
    import routers.media as rm
    seen = []
    monkeypatch.setattr(rm, "_compute_waveform", _recording_waveform(seen, 0.4))
    assert _peaks(fastapi_client, mid) == [0.4] * 8
    assert _peaks(fastapi_client, mid) == [0.4] * 8
    assert len(seen) == 2, "nothing was stored, so it is worked out again"


def test_clearing_waveforms_also_empties_the_old_shared_folder(fastapi_client, server_module):
    for folder in (config.WAVEFORMS_DIR, config.OLD_WAVEFORMS_DIR):
        folder.mkdir(parents=True)
        (folder / "1_60_o.json").write_text("{}", encoding="utf-8")
    assert fastapi_client.get("/api/cache/info").json()["caches"]["waveforms"]["count"] == 2
    r = fastapi_client.post("/api/cache/clear", params={"target": "waveforms"})
    assert r.json()["cleared"] == ["waveforms (2 removed)"]
    assert not list(config.WAVEFORMS_DIR.iterdir()) + list(config.OLD_WAVEFORMS_DIR.iterdir())
