"""Speech recognition proves its device and falls back to the CPU (2026-12-29, PC trial).

On an RTX 4070 the model loaded, "[faster-whisper on cuda]" was printed, and then
every clip with sound failed: `Library cublas64_12.dll is not found or cannot be
loaded`. Nothing here needs a GPU or Windows; the platform, environment and model
are injected. That the DLL is really found through PATH was measured on the PC.
"""
import os
import sys
import types

import pytest

import transcribe

DLL_ERROR = "Library cublas64_12.dll is not found or cannot be loaded"


# ── PATH ─────────────────────────────────────────────────────────────────────
def _ollama(tmp_path, with_dll=True):
    folder = os.path.join(str(tmp_path), "Programs", "Ollama", "lib", "ollama", "cuda_v12")
    os.makedirs(folder)
    if with_dll:
        open(os.path.join(folder, "cublas64_12.dll"), "wb").close()
    return folder


def test_ollama_folder_is_appended_never_prepended(tmp_path):
    folder = _ollama(tmp_path)
    env = {"PATH": "C:\\Windows;C:\\Tools", "LOCALAPPDATA": str(tmp_path)}
    assert transcribe._add_ollama_cuda_to_path(env, "Windows") == folder
    assert env["PATH"] == "C:\\Windows;C:\\Tools;" + folder


def test_a_cuda_already_on_path_is_left_alone(tmp_path):
    _ollama(tmp_path)
    own = tmp_path / "own cuda"
    own.mkdir()
    (own / "cublas64_12.dll").write_bytes(b"")
    env = {"PATH": '"{0}";C:\\Windows'.format(own), "LOCALAPPDATA": str(tmp_path)}
    before = dict(env)
    assert transcribe._add_ollama_cuda_to_path(env, "Windows") is None
    assert env == before


@pytest.mark.parametrize("system", ["Darwin", "Linux"])
def test_other_platforms_are_untouched(tmp_path, system):
    _ollama(tmp_path)
    env = {"PATH": "/usr/bin", "LOCALAPPDATA": str(tmp_path)}
    assert transcribe._add_ollama_cuda_to_path(env, system) is None
    assert env["PATH"] == "/usr/bin"


def test_no_library_or_no_localappdata_changes_nothing(tmp_path):
    _ollama(tmp_path, with_dll=False)
    for env in ({"PATH": "C:\\W", "LOCALAPPDATA": str(tmp_path)}, {"PATH": "C:\\W"}):
        assert transcribe._add_ollama_cuda_to_path(env, "Windows") is None
        assert env["PATH"] == "C:\\W"


# ── probe + fallback ─────────────────────────────────────────────────────────
class LazyModel:
    """Like faster-whisper: transcribe() computes nothing until the generator is
    read, and a VAD filter or silence means it never computes at all."""
    log = []

    def __init__(self, name, device, compute_type):
        self.dev = device
        self.model = types.SimpleNamespace(device=device)
        LazyModel.log.append(("load", device, compute_type))

    def transcribe(self, audio, **opts):
        assert abs(audio).max() > 0, "silence can be skipped without computing"

        def run():
            if opts.get("vad_filter"):
                return
            LazyModel.log.append(("compute", self.dev))
            if self.dev in LazyModel.broken:
                raise RuntimeError(DLL_ERROR)
            yield types.SimpleNamespace(text="x")
        return run(), None


@pytest.fixture
def warm(monkeypatch):
    LazyModel.log, LazyModel.broken = [], set()
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=LazyModel))
    monkeypatch.setattr(transcribe, "_USE_MLX", False)
    monkeypatch.delenv("ARKIV_TRANSCRIBE_BACKEND", raising=False)
    monkeypatch.setattr(transcribe, "_add_ollama_cuda_to_path", lambda: None)
    for name, value in (("_whisper_loaded", False), ("_fw_model", None), ("_whisperx_model", None),
                        ("_active_device", None), ("device_fallback", None)):
        monkeypatch.setattr(transcribe, name, value)

    def go(device="cuda", explicit=False, broken=()):
        monkeypatch.setattr(transcribe, "WHISPER_DEVICE", device)
        monkeypatch.setattr(transcribe, "WHISPER_DEVICE_EXPLICIT", explicit)
        LazyModel.broken = set(broken)
        transcribe.warm_up()
        return LazyModel.log
    return go


def test_a_working_gpu_is_proven_and_kept(warm, capsys):
    assert warm() == [("load", "cuda", "float16"), ("compute", "cuda")]
    assert transcribe._active_device == "cuda" and transcribe.device_fallback is None
    assert "[faster-whisper on cuda]" in capsys.readouterr().out


def test_a_broken_gpu_reloads_once_on_cpu_and_says_why(warm, capsys):
    log = warm(broken={"cuda"})
    assert [e for e in log if e[0] == "load"] == [("load", "cuda", "float16"), ("load", "cpu", "int8")]
    assert transcribe._fw_model.dev == "cpu" and transcribe._active_device == "cpu"
    out = capsys.readouterr().out
    assert "[faster-whisper on cpu]" in out and "on cuda]" not in out
    assert "改用 CPU" in out and "慢很多" in out and "cublas64_12.dll" in out
    assert transcribe.device_fallback["requested"] is False


def test_an_explicit_device_is_not_swapped_silently(warm, capsys):
    warm(explicit=True, broken={"cuda"})
    out = capsys.readouterr().out
    assert "ARKIV_WHISPER_DEVICE=cuda" in out and "無法使用" in out
    assert transcribe.device_fallback["requested"] is True


def test_cpu_setting_never_touches_the_gpu(warm):
    assert warm(device="cpu", explicit=True) == [("load", "cpu", "int8")]
    assert transcribe.device_fallback is None


def test_the_log_names_what_auto_picked(warm, monkeypatch, capsys):
    real_init = LazyModel.__init__

    def init(self, name, device, compute_type):
        real_init(self, name, "cuda" if device == "auto" else device, compute_type)
    monkeypatch.setattr(LazyModel, "__init__", init)
    warm(device="auto", explicit=True)
    assert "[faster-whisper on cuda]" in capsys.readouterr().out


def test_when_the_cpu_fails_too_the_error_is_raised(warm, capsys):
    """E.g. the model could not be downloaded: that is not a graphics-card problem."""
    def no_model(*a, **k):
        raise OSError("no network")
    sys.modules["faster_whisper"].WhisperModel = no_model
    with pytest.raises(OSError):
        warm()
    assert "改用 CPU" not in capsys.readouterr().out
    assert transcribe._whisper_loaded is False


@pytest.mark.parametrize("requested,words", [(False, "顯示卡無法用於語音辨識"), (True, "你指定的裝置（cuda）無法使用")])
def test_the_import_screen_is_told(requested, words):
    """The event ingest.py prints becomes a sentence, repeated for a late screen."""
    import asyncio
    import json
    import routers.ingest as ri
    sent = []

    async def fake_broadcast(msg):
        sent.append(msg)
    event = {"t": "notice", "code": "whisper_cpu", "device": "cuda", "requested": requested, "reason": DLL_ERROR}
    child = "\n".join("print({0!r})".format(line) for line in (
        "__ARKIV__ " + json.dumps(event), "Found 1 media files. Processing 1...",
        '__ARKIV__ {"t": "file", "index": 1, "total": 1, "file": "A.MP4", "status": "start"}'))
    real_exec = asyncio.create_subprocess_exec

    async def fake_exec(*cmd, **kw):
        return await real_exec(sys.executable, "-c", child, **kw)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ri.ingest_ws, "broadcast", fake_broadcast)
        mp.setattr(ri, "_ingest_limits", lambda *a, **k: (300, 300))
        mp.setattr(ri.asyncio, "create_subprocess_exec", fake_exec)
        asyncio.run(asyncio.wait_for(ri._run_ingest_with_ws(ri.Path("/x"), 0), 30))
    notice = [m for m in sent if m["type"] == "notice"][0]
    assert words in notice["message"] and "慢很多" in notice["message"] and DLL_ERROR in notice["message"]
    assert [m for m in sent if m["type"] == "start"][-1]["notice"]["message"] == notice["message"]
    assert [m for m in sent if m["type"] == "file"][0]["notice"]["message"] == notice["message"]


def test_whisperx_probes_the_inner_model_and_aligns_on_the_same_device(warm, monkeypatch):
    aligned = []

    class Pipeline:
        def __init__(self, device, compute_type):
            self.model = LazyModel("m", device, compute_type)

        def transcribe(self, audio, **opts):
            return {"language": "zh", "segments": []}

    fake = types.SimpleNamespace(
        load_model=lambda name, device, compute_type: Pipeline(device, compute_type),
        load_audio=lambda wav: None,
        load_align_model=lambda language_code, device: (aligned.append(device), None),
        align=lambda segs, m, meta, audio, device, **k: (aligned.append(device), {"segments": []})[1],
    )
    monkeypatch.setitem(sys.modules, "whisperx", fake)
    monkeypatch.setenv("ARKIV_TRANSCRIBE_BACKEND", "whisperx")
    log = warm(broken={"cuda"})
    assert ("compute", "cuda") in log, "whisperx's own VAD must not hide the probe"
    monkeypatch.setattr(transcribe, "LLM_POLISH", False)
    transcribe._transcribe_whisperx("/x.wav", "zh")
    assert aligned == ["cpu", "cpu"]
