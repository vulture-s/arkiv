"""Sony XAVC in MP4 (A7 V) has no tmcd track: the start TC sits on the `rtmd` data stream.

Shape below is the real ffprobe output for an ILCE-7M5 clip (2026-12-21), trimmed.
"""
import importlib
import json
import subprocess

import pytest

SONY_A7V = {
    "format": {"duration": "45.045", "tags": {}},
    "streams": [
        {"index": 0, "codec_type": "video", "codec_name": "hevc", "codec_tag_string": "hvc1",
         "width": 3840, "height": 2160, "r_frame_rate": "60000/1001", "avg_frame_rate": "60000/1001",
         "duration": "45.045", "tags": {}},
        {"index": 1, "codec_type": "audio", "codec_name": "pcm_s16be", "codec_tag_string": "twos",
         "tags": {}},
        {"index": 2, "codec_type": "data", "codec_name": "unknown", "codec_tag_string": "rtmd",
         "tags": {"timecode": "12:33:02:36"}},
    ],
}


@pytest.fixture
def clipmeta(monkeypatch):
    mod = importlib.import_module("clipmeta")
    monkeypatch.setattr(mod.config, "FFPROBE_PATH", "ffprobe")
    return mod


def _fake_run(payload):
    def run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")
    return run


def test_sony_rtmd_stream_timecode_is_read(clipmeta, monkeypatch):
    monkeypatch.setattr(clipmeta.subprocess, "run", _fake_run(SONY_A7V))
    meta = clipmeta.probe("/x/A7520261219_0707.MP4")
    assert meta["start_tc"] == "12:33:02:36"


def test_video_stream_timecode_still_wins(clipmeta, monkeypatch):
    payload = json.loads(json.dumps(SONY_A7V))
    payload["streams"][0]["tags"] = {"timecode": "01:00:00:00"}
    monkeypatch.setattr(clipmeta.subprocess, "run", _fake_run(payload))
    assert clipmeta.probe("/x/a.mp4")["start_tc"] == "01:00:00:00"


def test_no_timecode_anywhere_stays_none(clipmeta, monkeypatch):
    payload = json.loads(json.dumps(SONY_A7V))
    payload["streams"][2]["tags"] = {}
    monkeypatch.setattr(clipmeta.subprocess, "run", _fake_run(payload))
    assert clipmeta.probe("/x/a.mp4")["start_tc"] is None
