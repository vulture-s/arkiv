"""Optional OpenAI-compatible vision server (vision.base_url / ARKIV_VISION_BASE_URL).

Blank (the default) keeps every frame on Ollama exactly as before. When set, the
library's primary vision model goes to {base}/chat/completions (mlx-vlm server,
LM Studio, llama.cpp); the explicit-model fallback path stays on Ollama.
"""
import importlib

import pytest


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


@pytest.fixture
def llm():
    return importlib.import_module("llm")


@pytest.fixture
def vision():
    return importlib.import_module("vision")


# ── llm.vision: routing ─────────────────────────────────────────────────────
def test_base_url_posts_openai_chat_completions(llm, monkeypatch):
    seen = {}

    def fake_post(url, json=None, timeout=None):
        seen["url"], seen["json"] = url, json
        return _Resp({"choices": [{"message": {"content": '{"description": "x"}'}}],
                      "usage": {"total_tokens": 42}})

    monkeypatch.setattr(llm.requests, "post", fake_post)
    out = llm.vision(prompt="P", image_b64="QUJD", model="m", base_url="http://h:8010/v1/")
    assert seen["url"] == "http://h:8010/v1/chat/completions"
    content = seen["json"]["messages"][0]["content"]
    assert content[0]["image_url"]["url"] == "data:image/jpeg;base64,QUJD"
    assert content[1] == {"type": "text", "text": "P"}
    assert seen["json"]["model"] == "m"
    assert out["text"] == '{"description": "x"}'
    assert out["tokens_used"] == 42
    assert out["provider"] == "openai-compatible"


def test_blank_base_url_stays_on_ollama(llm, monkeypatch):
    seen = {}

    def fake_post(path, payload, timeout):
        seen["path"] = path
        return _Resp({"response": "ok"})

    monkeypatch.setattr(llm, "_ollama_post", fake_post)
    monkeypatch.setattr(llm.requests, "post", lambda *a, **k: pytest.fail("must not call OpenAI path"))
    out = llm.vision(prompt="P", image_b64="QUJD", model="m")
    assert seen["path"] == "/api/generate"
    assert out["text"] == "ok"


# ── vision._call_vision: primary vs fallback ────────────────────────────────
def _capture_base_url(vision, monkeypatch, base_url):
    import settings
    monkeypatch.setattr(settings, "vision_base_url", lambda project=None: base_url)
    monkeypatch.setattr(settings, "vision_model", lambda project=None: "primary-model")
    monkeypatch.setattr(settings, "vision_num_ctx", lambda project=None: 4096)
    calls = []

    def fake_vision(**kw):
        calls.append(kw)
        return {"text": "{}"}

    monkeypatch.setattr(vision, "vision", fake_vision)
    return calls


def test_primary_goes_to_configured_server(vision, monkeypatch, tmp_path):
    img = tmp_path / "f.jpg"
    img.write_bytes(b"\xff\xd8")
    calls = _capture_base_url(vision, monkeypatch, "http://h:8010/v1")
    vision._call_vision(str(img), "P")
    assert calls[0]["base_url"] == "http://h:8010/v1"
    assert calls[0]["model"] == "primary-model"


def test_explicit_fallback_model_stays_on_ollama(vision, monkeypatch, tmp_path):
    img = tmp_path / "f.jpg"
    img.write_bytes(b"\xff\xd8")
    calls = _capture_base_url(vision, monkeypatch, "http://h:8010/v1")
    vision._call_vision(str(img), "P", model="minicpm-v:latest")
    assert "base_url" not in calls[0]
    assert calls[0]["model"] == "minicpm-v:latest"


# ── vision.openai_model_served: preflight signal ────────────────────────────
@pytest.mark.parametrize("ids,name,expected", [
    (["mlx-community/Qwen3-VL-8B-Instruct-4bit"], "mlx-community/Qwen3-VL-8B-Instruct-4bit", True),
    (["some/other"], "mlx-community/Qwen3-VL-8B-Instruct-4bit", False),
    ([], "x", None),
])
def test_openai_model_served(vision, monkeypatch, ids, name, expected):
    monkeypatch.setattr(vision.requests, "get",
                        lambda url, timeout=None: _Resp({"data": [{"id": i} for i in ids]}))
    assert vision.openai_model_served("http://h:8010/v1", name) is expected


def test_openai_model_served_unreachable_is_none(vision, monkeypatch):
    def boom(url, timeout=None):
        raise OSError("refused")
    monkeypatch.setattr(vision.requests, "get", boom)
    assert vision.openai_model_served("http://h:8010/v1", "m") is None


# ── ingest preflight + warm-up ──────────────────────────────────────────────
def test_preflight_exits_when_server_lacks_model(monkeypatch, capsys):
    ingest = importlib.import_module("ingest")
    import settings
    monkeypatch.setattr(settings, "vision_base_url", lambda project=None: "http://h:8010/v1")
    monkeypatch.setattr(settings, "vision_model", lambda project=None: "m")
    monkeypatch.setattr(ingest.vis, "openai_model_served", lambda b, n: False)
    monkeypatch.setattr(ingest.vis, "is_model_installed",
                        lambda n: pytest.fail("must not consult Ollama tags"))
    with pytest.raises(SystemExit) as e:
        ingest._preflight_vision_model()
    assert e.value.code == 2
    assert "not served by http://h:8010/v1" in capsys.readouterr().out


def test_preflight_proceeds_when_server_unreachable(monkeypatch):
    ingest = importlib.import_module("ingest")
    import settings
    monkeypatch.setattr(settings, "vision_base_url", lambda project=None: "http://h:8010/v1")
    monkeypatch.setattr(settings, "vision_model", lambda project=None: "m")
    monkeypatch.setattr(ingest.vis, "openai_model_served", lambda b, n: None)
    ingest._preflight_vision_model()  # no exit


def test_warm_up_skipped_for_openai_server(monkeypatch):
    ingest = importlib.import_module("ingest")
    import settings
    import urllib.request
    monkeypatch.setattr(settings, "vision_base_url", lambda project=None: "http://h:8010/v1")
    monkeypatch.setattr(settings, "vision_model", lambda project=None: "m")
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda *a, **k: pytest.fail("must not warm up Ollama"))
    ingest._warm_up_vision_model()


def test_settings_key_defaults_to_blank(tmp_db):
    settings = importlib.reload(importlib.import_module("settings"))
    assert settings.vision_base_url() == ""
    settings.put({"vision.base_url": "http://h:8010/v1/"})
    assert settings.vision_base_url() == "http://h:8010/v1"
