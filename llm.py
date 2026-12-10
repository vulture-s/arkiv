from __future__ import annotations

import time
from enum import Enum
from typing import Any, Dict, List, Optional

import requests

from config import (
    OLLAMA_CHAT_MODEL,
    OLLAMA_EMBED_MODEL,
    OLLAMA_URL,
    OLLAMA_VISION_MODEL,
    OLLAMA_VISION_NUM_CTX,
)


EMBED_MAX_CHARS = 2000


class Provider(str, Enum):
    OLLAMA = "ollama"


def _safe_nonnegative_int(value: Any) -> int:
    try:
        number = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def _ollama_post(path: str, payload: Dict[str, Any], timeout: int):
    return requests.post("{0}{1}".format(OLLAMA_URL, path), json=payload, timeout=timeout)


def chat(
    prompt: str,
    model: Optional[str] = None,
    system: Optional[str] = None,
    conversation: Optional[List[Dict[str, Any]]] = None,
    json_mode: bool = False,
    schema: Optional[Dict[str, Any]] = None,
    provider: Provider = Provider.OLLAMA,
    timeout: int = 120,
    temperature: Optional[float] = None,
) -> Dict[str, Any]:
    """Call the chat model. `json_mode` asks for syntactically valid JSON; it does
    NOT constrain the shape, so the model can answer a "return {"groups":[...]}"
    prompt with {"慢跑":"路跑"} and the caller silently gets nothing. Pass
    `schema` (a JSON Schema dict) to constrain the structure at the source —
    Ollama has supported this in `format` since 0.5. Callers must STILL validate
    the parsed result (see chat.py): schema adherence is model-dependent and a
    non-conforming provider must not be able to crash the caller."""
    model = model or OLLAMA_CHAT_MODEL
    start = time.time()

    messages = list(conversation or [])
    if system:
        messages.insert(0, {"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
    }
    if schema:
        payload["format"] = schema
    elif json_mode:
        payload["format"] = "json"
    # Left unset by default on purpose: forcing a temperature here would silently
    # change tag generation (ingest.py) and every RAG answer (chat.py).
    if temperature is not None:
        payload["options"] = {"temperature": temperature}

    # 120 s stays the default for the ten existing call sites — chat.py's
    # interactive RAG path SHOULD fail fast. Only long-form work (transcript
    # polish) asks for patience, and it asks explicitly.
    response = _ollama_post("/api/chat", payload, timeout=timeout)
    response.raise_for_status()
    data = response.json()
    return {
        "text": data.get("message", {}).get("content", ""),
        "tokens_used": _safe_nonnegative_int(data.get("eval_count")) + _safe_nonnegative_int(
            data.get("prompt_eval_count")
        ),
        "provider": provider.value,
        "model": model,
        "latency_ms": int((time.time() - start) * 1000),
    }


def embed(
    text: str,
    model: Optional[str] = None,
    provider: Provider = Provider.OLLAMA,
) -> List[float]:
    del provider
    model = model or OLLAMA_EMBED_MODEL
    payload = {"model": model, "prompt": text[:EMBED_MAX_CHARS]}
    response = _ollama_post("/api/embeddings", payload, timeout=30)
    response.raise_for_status()
    return response.json()["embedding"]


def _vision_openai(prompt: str, image_b64: str, model: str, base_url: str) -> Dict[str, Any]:
    """Same contract as vision(), against an OpenAI-compatible /chat/completions
    (mlx-vlm server, LM Studio, llama.cpp). num_ctx is an Ollama option and does
    not apply here; the server decides its own context."""
    start = time.time()
    response = requests.post(
        "{0}/chat/completions".format(base_url.rstrip("/")),
        json={
            "model": model,
            "temperature": 0,
            "max_tokens": 1024,
            "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + image_b64}},
                {"type": "text", "text": prompt},
            ]}],
        },
        timeout=300,
    )
    response.raise_for_status()
    data = response.json()
    usage = data.get("usage") or {}
    return {
        "text": ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "",
        "tokens_used": _safe_nonnegative_int(usage.get("total_tokens")),
        "provider": "openai-compatible",
        "model": model,
        "latency_ms": int((time.time() - start) * 1000),
    }


def vision(
    prompt: str,
    image_b64: str,
    model: Optional[str] = None,
    provider: Provider = Provider.OLLAMA,
    num_ctx: Optional[int] = None,
    base_url: str = "",
) -> Dict[str, Any]:
    model = model or OLLAMA_VISION_MODEL
    if base_url:
        return _vision_openai(prompt, image_b64, model, base_url)
    if num_ctx is None:
        num_ctx = OLLAMA_VISION_NUM_CTX
    start = time.time()
    response = _ollama_post(
        "/api/generate",
        {
            "model": model,
            "prompt": prompt,
            "images": [image_b64],
            "stream": False,
            "options": {"num_ctx": num_ctx},
        },
        timeout=300,
    )
    response.raise_for_status()
    data = response.json()
    return {
        "text": data.get("response", ""),
        "tokens_used": _safe_nonnegative_int(data.get("eval_count")) + _safe_nonnegative_int(
            data.get("prompt_eval_count")
        ),
        "provider": provider.value,
        "model": model,
        "latency_ms": int((time.time() - start) * 1000),
    }
