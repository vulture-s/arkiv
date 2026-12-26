"""The transcription quality chosen in Settings is the one that is used.

The setting was written, shown and read by nobody: ingest.py only looked at its own
flag, the import page sends that flag only for another level than the default, and the
re-transcribe routes ran with the level the module had picked when it was loaded.
"""
import importlib
import sys

import pytest

import settings
import transcribe


@pytest.fixture(autouse=True)
def _own_quality(tmp_db, monkeypatch):
    before = transcribe.WHISPER_GUARD_ACTIVE_MODE
    monkeypatch.delenv("ARKIV_WHISPER_GUARD_LAYERS", raising=False)
    settings.put({"transcription.default_mode": 1})
    yield
    transcribe._apply_whisper_guard_mode(before)


@pytest.fixture
def import_quality(tmp_path, monkeypatch):
    """Run `ingest.py --dir <folder with one clip>` and say which level it decoded with."""
    ingest = importlib.import_module("ingest")
    health = importlib.import_module("health")
    monkeypatch.setattr(health, "preflight_paths", lambda: (True, []))
    monkeypatch.setattr(ingest.tr, "warm_up", lambda: None)
    monkeypatch.setattr(ingest.tr, "warm_up_ollama", lambda: None)
    monkeypatch.setattr(ingest, "_file_hash", lambda p: None)
    (tmp_path / "clip.mp4").write_bytes(b"x")

    def go(*flags):
        used = []
        monkeypatch.setattr(ingest, "process_file", lambda *a, **k:
                            used.append(transcribe.WHISPER_GUARD_ACTIVE_MODE) or {})
        monkeypatch.setattr(sys, "argv", ["ingest.py", "--dir", str(tmp_path), "--skip-vision",
                                          "--no-embed", *flags])
        with pytest.raises(SystemExit):
            ingest.main()
        return used
    return go


def test_an_import_uses_the_saved_level_unless_it_is_given_one(import_quality, monkeypatch):
    assert import_quality() == [1]
    assert import_quality("--whisper-guard", "3") == [3]
    assert import_quality() == [1]
    monkeypatch.setenv("ARKIV_WHISPER_GUARD_LAYERS", "2")
    assert import_quality() == [2], "the environment still wins"


@pytest.mark.parametrize("whole_library", [False, True])
def test_transcribing_again_follows_a_change_in_settings(
        fastapi_client, sample_record, tmp_path, monkeypatch, whole_library):
    db = importlib.import_module("db")
    mediaprobe = importlib.import_module("mediaprobe")
    monkeypatch.setattr(mediaprobe, "blocking", lambda result: [])
    monkeypatch.setattr(mediaprobe, "probe", lambda paths, resolve=None: {
        "files": [{"verdict": mediaprobe.OK} for _ in paths]})
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"x")
    db.upsert(sample_record(path=str(media), filename="clip.mp4", ext=".mp4", has_audio=1))
    used = []
    monkeypatch.setattr(transcribe, "transcribe", lambda *a, **k:
                        used.append(transcribe.WHISPER_GUARD_ACTIVE_MODE) or
                        ("x", "zh", [{"start": 0.0, "end": 1.0, "text": "x"}], []))
    url = "/api/retranscribe-all" if whole_library else "/api/media/1/retranscribe"

    for level in (1, 3):
        settings.put({"transcription.default_mode": level})
        r = fastapi_client.post(url, json={"language": "zh"})
        assert r.status_code == 200, r.text

    assert used == [1, 3]
