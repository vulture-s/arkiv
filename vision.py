from __future__ import annotations
import base64
import contextvars
import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional

import requests

import config
import progress
import zh_convert
from llm import vision

OLLAMA_URL = f"{config.OLLAMA_URL}/api/generate"

_model_avail_cache: Dict[str, bool] = {}


def model_available(name: str) -> bool:
    """True if `name` is installed in the local Ollama (matched by tag or base
    name). Cached per process. Lets the fallback path skip cleanly when its model
    isn't pulled instead of erroring (404) once per failed frame."""
    if not name:
        return False
    if name in _model_avail_cache:
        return _model_avail_cache[name]
    avail = False
    try:
        r = requests.get(f"{config.OLLAMA_URL}/api/tags", timeout=5)
        installed = {m.get("name", "") for m in r.json().get("models", [])}
        base = name.split(":")[0]
        avail = name in installed or any(n.split(":")[0] == base for n in installed)
    except Exception:
        avail = False
    _model_avail_cache[name] = avail
    return avail


def _norm_tag(name: str) -> str:
    """Normalize an Ollama model reference the way the daemon resolves it: a bare
    name (no ':') means the ':latest' tag. Used for exact install checks."""
    return name if ":" in name else name + ":latest"


def openai_model_served(base_url: str, name: str) -> Optional[bool]:
    """Preflight twin of is_model_installed() for an OpenAI-compatible server:
    True/False from {base}/models, None when unreachable or unparseable (caller
    proceeds; warm-up surfaces the real error)."""
    if not (base_url and name):
        return None
    try:
        r = requests.get("{0}/models".format(base_url.rstrip("/")), timeout=5)
        ids = {m.get("id", "") for m in r.json().get("data", []) if isinstance(m, dict)}
    except Exception:
        return None
    if not ids:
        return None
    return name in ids


def is_model_installed(name: str) -> Optional[bool]:
    """Strict, tag-exact install check for the ingest preflight (issue #218).

    Unlike model_available() — which matches by base name and so can say "yes"
    when only a *different* tag of the same base is pulled — this compares the
    exact tag Ollama's /api/generate would need (bare name → ':latest'). Returns:
      True  — the exact tag is installed,
      False — Ollama is reachable and the exact tag is definitively absent,
      None  — Ollama is unreachable, so absence can't be confirmed (caller should
              proceed rather than block; warm-up surfaces the real error).
    A confirmed False is what lets the preflight fail loud instead of grinding
    every frame into a 404 on a fresh project."""
    if not name:
        return None
    try:
        r = requests.get(f"{config.OLLAMA_URL}/api/tags", timeout=5)
        installed = {_norm_tag(m.get("name", "")) for m in r.json().get("models", []) if m.get("name")}
    except Exception:
        return None
    if not installed:
        # Reachable but no models at all — treat as unconfirmable (don't hard-fail
        # on a transient empty/garbled /api/tags reading).
        return None
    return _norm_tag(name) in installed


# Vision-capable model name families — used as a fallback when Ollama's
# /api/show doesn't report capabilities (older Ollama) or is unreachable.
_VISION_NAME_RE = re.compile(
    r"(?:^|[-_/.\d])v(?:l|ision)(?:[-_.:]|$)"   # …vl / …-vision (qwen2.5vl, qwen3-vl, llama3.2-vision)
    r"|llava|bakllava|moondream|minicpm-v|granite[\d.]*-vision|cogvlm",
    re.IGNORECASE,
)

_vision_capable_cache: Dict[str, bool] = {}


def _is_vision_model(name: str) -> bool:
    """Best-effort vision-capability check for an installed Ollama model. Prefers
    Ollama's own reported capabilities (POST /api/show → capabilities: [...]),
    falling back to a name heuristic when capabilities are absent (older Ollama)
    or the show call fails. Cached per process."""
    if not name:
        return False
    if name in _vision_capable_cache:
        return _vision_capable_cache[name]
    result = None
    try:
        r = requests.post(f"{config.OLLAMA_URL}/api/show", json={"name": name}, timeout=5)
        if r.ok:
            caps = r.json().get("capabilities")
            if isinstance(caps, list):
                result = "vision" in caps
    except Exception:
        result = None  # fall through to the name heuristic
    if result is None:
        result = bool(_VISION_NAME_RE.search(name))
    _vision_capable_cache[name] = result
    return result


def list_vision_models() -> List[str]:
    """Installed Ollama models that can do vision, for the ingest-setup picker so
    the UI is driven by backend truth instead of a hardcoded list. Returns a
    sorted list of model tags; empty when Ollama is unreachable (the UI then
    falls back to a free-text vision-model field)."""
    try:
        r = requests.get(f"{config.OLLAMA_URL}/api/tags", timeout=5)
        installed = [m.get("name", "") for m in r.json().get("models", []) if m.get("name")]
    except Exception:
        return []
    return sorted(n for n in installed if _is_vision_model(n))
PROMPT = (
    "請用繁體中文分析這個影片畫面，回傳嚴格的 JSON 格式（不要加 markdown 標記）：\n"
    "{\n"
    '  "description": "1-2句描述可見內容（地點、事件、人物）",\n'
    '  "tags": ["標籤1", "標籤2", "標籤3", "標籤4", "標籤5"],\n'
    '  "content_type": "A-Roll|B-Roll|Talking-Head|Product-Shot|Transition|Establishing|Undefined 擇一",\n'
    '  "focus_score": 1到5的整數,\n'
    '  "exposure": "dark|normal|over 擇一",\n'
    '  "stability": "穩定|輕微晃動|嚴重晃動 擇一",\n'
    '  "audio_quality": "清晰|嘈雜|靜音 擇一",\n'
    '  "atmosphere": "一個詞描述氛圍",\n'
    '  "energy": "高|中|低 擇一",\n'
    '  "edit_position": "開場|中段-轉場|中段-互動|收尾 擇一",\n'
    '  "edit_reason": "一句話說明建議用途"\n'
    "}\n"
    "規則：只描述清楚可見的內容，不要推測。所有欄位必填。\n"
    "標籤精準度：不確定具體品項時用上層通稱（魚→「魚肉」、肉→「生肉」），不要猜具體品項（鮪魚／三文魚／牛肉）。"
    "同一個概念固定只用一個詞，不要交替使用近義詞或異體字——例：夜景／夜間、生肉／生魚／肉類、戶外／戶外活動、吧台／吧檯，各擇一個固定用，全片一致。"
    "每個標籤只用一個詞；寧可通用正確，也不要具體但可能錯。"
)

LIGHT_PROMPT = (
    "請用繁體中文分析這個影片畫面，回傳嚴格的 JSON 格式（不要加 markdown 標記）：\n"
    '{"description": "一句話描述可見內容", "tags": ["標籤1","標籤2","標籤3"],'
    ' "content_type": "A-Roll|B-Roll|Talking-Head|Product-Shot|Transition|Establishing|Undefined 擇一",'
    ' "focus_score": 1到5的整數, "exposure": "dark|normal|over 擇一",'
    ' "stability": "穩定|輕微晃動|嚴重晃動 擇一", "audio_quality": "清晰|嘈雜|靜音 擇一",'
    ' "atmosphere": "一個詞描述氛圍", "energy": "高|中|低 擇一",'
    ' "edit_position": "開場|中段-轉場|中段-互動|收尾 擇一"}\n'
    "規則：只描述可見內容，不推測。所有欄位必填。"
    "不確定具體品項用上層通稱（魚→「魚肉」、肉→「生肉」，不猜鮪魚／牛肉）；同一概念固定用一個詞、勿用近義詞或異體字，每標籤一個詞。"
)

_LIGHT_FIELDS = ("content_type", "focus_score", "exposure", "stability", "audio_quality", "atmosphere", "energy", "edit_position")

_VISION_FIELDS = (
    "content_type",
    "focus_score",
    "exposure",
    "stability",
    "audio_quality",
    "atmosphere",
    "energy",
    "edit_position",
    "edit_reason",
)


def _to_taiwan_result(result: Dict) -> Dict:
    """Traditionalise every human-readable field of a vision result, in place.

    Only `description` was converted before, and the reason that mattered is not
    cosmetic: **tags are index keys**. A Simplified tag is a permanently
    unfindable one — the user searches 场景 and the library has 場景, or worse,
    both exist as separate tags and the pool splits in two. The structured fields
    (`content_type`, `atmosphere`, `energy`, `edit_position`, `edit_reason`) are
    Chinese phrases too, and they are displayed and filtered on.

    One place instead of four assignments, because four was how one of them came
    to be missing.
    """
    result["description"] = zh_convert.to_taiwan(result.get("description") or "")
    result["tags"] = [zh_convert.to_taiwan(t) for t in (result.get("tags") or [])]
    for field in _VISION_FIELDS:
        value = result.get(field)
        if isinstance(value, str):  # focus_score is an int — leave it alone
            result[field] = zh_convert.to_taiwan(value)
    return result


def _empty_result() -> Dict:
    result = {"description": "", "tags": []}
    for field in _VISION_FIELDS:
        result[field] = None
    return result


def vision_concurrency() -> int:
    """How many vision requests `describe_frames` keeps in flight (client side).

    Read at call time so a test (or an operator editing the env of a long-lived
    server) is honoured without a re-import. Clamped to [1, 8]; anything
    unparseable falls back to the default.
    """
    try:
        n = int(getattr(config, "VISION_CONCURRENCY", _DEFAULT_VISION_CONCURRENCY))
    except (TypeError, ValueError):
        n = _DEFAULT_VISION_CONCURRENCY
    return max(1, min(_MAX_VISION_CONCURRENCY, n))


_DEFAULT_VISION_CONCURRENCY = 1
_MAX_VISION_CONCURRENCY = 8


def describe_frames(frame_paths: List[str], model: Optional[str] = None) -> List[Dict]:
    """
    Representative frame strategy:
    - Middle frame: full 12-field analysis
    - Other frames: light 11-field + inherit edit_reason only
    - Skip unusable frames (black/white/blurry)

    `model` is threaded down to `_call_vision`; when None the effective/default
    model is resolved from settings (behavior-preserving). Callers pass an explicit
    model name to force the fallback path onto that model (round-5 #50).

    Requests go out with bounded client-side concurrency (`config.VISION_CONCURRENCY`,
    default 2). Measured on M2 Max (bench 2026-10-17, PR #548): two in-flight
    requests against an Ollama with server-side NUM_PARALLEL=1 is +26% frames/min —
    the client's base64/JSON/zh_convert work overlaps the GPU's inference instead of
    alternating with it. The server still queues to one inference at a time, so this
    loads no second model and adds no VRAM; it only keeps one request queued.
    With concurrency 1 the original serial loop runs, unchanged.
    """
    if not frame_paths:
        return []
    workers = min(vision_concurrency(), len(frame_paths))
    if workers <= 1:
        return _describe_frames_serial(frame_paths, model=model)
    return _describe_frames_concurrent(frame_paths, model=model, workers=workers)


def _describe_frames_concurrent(frame_paths: List[str], model: Optional[str], workers: int) -> List[Dict]:
    """Same output, same progress events, same order as the serial loop.

    Order: results are indexed by submission, never by completion — `futures[i]`
    belongs to `frame_paths[i]` and the output list is assembled by walking i.
    Errors: every per-frame failure is already folded into the result dict inside
    `_describe_one` / `_describe_one_light` / `_is_usable_frame` (none of them
    raise), exactly as in the serial loop. An unexpected exception is re-raised
    here when its index is reached, as the serial loop would have raised it.
    Progress: `progress.report` uses a ContextVar, so it is only ever called from
    this (the caller's) thread, in the same sequence the serial loop emits.
    """
    total = len(frame_paths)
    rep_idx = total // 2
    inheritable = ("edit_reason",)

    def light_task(path):
        if not _is_usable_frame(path):
            return None  # marker: skipped — built below once rep_result is known
        return _describe_one_light(path, model=model)

    # Each task runs in a copy of the caller's context (settings scope, progress
    # sink, ...) — a fresh copy per task, since one Context can't be entered twice.
    def submit(fn, *args, **kwargs):
        return pool.submit(contextvars.copy_context().run, fn, *args, **kwargs)

    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="arkiv-vision")
    try:
        progress.report(stage="representative", done=0, total=total)
        # Representative first in the queue: it is the slowest call and everything
        # inherits from it, so it should never wait behind light frames.
        rep_future = submit(_describe_one, frame_paths[rep_idx], model=model)
        futures = {}
        for i, path in enumerate(frame_paths):
            if i != rep_idx:
                futures[i] = submit(light_task, path)

        rep_result = rep_future.result()
        rep_result["file"] = frame_paths[rep_idx]

        results = []
        for i, path in enumerate(frame_paths):
            progress.report(stage="frames", done=i, total=total)
            if i == rep_idx:
                results.append(rep_result)
                continue
            light = futures[i].result()
            if light is None:
                skip_result = _empty_result()
                skip_result["file"] = path
                skip_result["description"] = "[skipped: unusable frame]"
                for k in inheritable:
                    skip_result[k] = rep_result.get(k)
                results.append(skip_result)
                continue
            light["file"] = path
            for k in inheritable:
                light[k] = rep_result.get(k)
            results.append(light)

        progress.report(stage="frames", done=total, total=total)
        return results
    finally:
        # Normal exit: everything is already done. Exception / KeyboardInterrupt:
        # drop the queued frames and don't block on the (at most `workers`)
        # requests already in flight — they finish or time out on their own.
        pool.shutdown(wait=False, cancel_futures=True)


def _describe_frames_serial(frame_paths: List[str], model: Optional[str] = None) -> List[Dict]:
    """
    Representative frame strategy:
    - Middle frame: full 12-field analysis
    - Other frames: light 11-field + inherit edit_reason only
    - Skip unusable frames (black/white/blurry)

    `model` is threaded down to `_call_vision`; when None the effective/default
    model is resolved from settings (behavior-preserving). Callers pass an explicit
    model name to force the fallback path onto that model (round-5 #50).
    """
    if not frame_paths:
        return []

    total = len(frame_paths)
    rep_idx = total // 2
    # The representative frame is the expensive one (12 fields vs 11) and it runs
    # before the loop, so without this the UI sits at 0 through the slowest call.
    progress.report(stage="representative", done=0, total=total)
    rep_result = _describe_one(frame_paths[rep_idx], model=model)
    rep_result["file"] = frame_paths[rep_idx]

    inheritable = ("edit_reason",)

    results = []
    for i, path in enumerate(frame_paths):
        progress.report(stage="frames", done=i, total=total)
        if i == rep_idx:
            results.append(rep_result)
            continue

        if not _is_usable_frame(path):
            skip_result = _empty_result()
            skip_result["file"] = path
            skip_result["description"] = "[skipped: unusable frame]"
            for k in inheritable:
                skip_result[k] = rep_result.get(k)
            results.append(skip_result)
            continue

        light = _describe_one_light(path, model=model)
        light["file"] = path
        for k in inheritable:
            light[k] = rep_result.get(k)
        results.append(light)

    progress.report(stage="frames", done=total, total=total)
    return results


def _is_degenerate_desc(d: str) -> bool:
    """A 'description' that is really a broken-JSON fragment ('{', '}', '{}', '[',
    ']') or empty — a parse failure, not a real description (audit: 23 frames stored
    a bare '{' when qwen3-vl returned truncated JSON)."""
    return (d or "").strip() in ("", "{", "}", "{}", "[", "]")


def _normalize_result(parsed: Dict) -> Dict:
    result = _empty_result()
    # A non-object payload (double-encoded string / bare list) is a parse failure
    # masquerading as success — flag it so the frame is marked failed, not stored.
    if not isinstance(parsed, dict):
        result["error"] = "vision output JSON was not an object"
        return result
    # qwen3-vl ignores the "繁體中文" prompt and often emits Simplified — route the
    # description through zh_convert (s2twp), mirroring transcribe.py's write-path,
    # so frame descriptions honor the Traditional-Chinese contract (audit: 175 frames
    # / 159 clips had Simplified vision text because this path never converted).
    result["description"] = parsed.get("description", "")
    # Sanitize at the source: drop empty / pure-punctuation tags (e.g. the bare
    # "}" the JSON-fallback parser leaks) so they never enter the DB. Read-side
    # filtering (tag_quality.is_noise) also screens them, this just keeps storage clean.
    result["tags"] = [
        t.strip() for t in (parsed.get("tags") or [])
        if isinstance(t, str) and t.strip() and re.search(r"[一-鿿0-9A-Za-z]", t)
    ]
    for field in _VISION_FIELDS:
        result[field] = parsed.get(field)
    return _to_taiwan_result(result)


def _call_vision(img_path, prompt, max_retries=2, model=None):
    """Send image to Ollama vision, return raw response text.

    `model`, when given, is used verbatim (this is how the failure-fallback path
    forces the fallback model to actually run — round-5 #50). When None, Phase 9.7
    G5③ honors the operator's library default (settings table), falling back to
    config.VISION_MODEL / num_ctx when unset (behavior-preserving)."""
    with open(img_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    import settings as _settings
    eff_model = model if model is not None else _settings.vision_model()
    eff_num_ctx = _settings.vision_num_ctx()
    # An explicit `model` is the Ollama fallback path; only the library default
    # goes to an OpenAI-compatible server when one is configured.
    base_url = "" if model is not None else _settings.vision_base_url()
    for attempt in range(max_retries):
        try:
            extra = {"base_url": base_url} if base_url else {}
            resp = vision(prompt=prompt, image_b64=b64, model=eff_model, num_ctx=eff_num_ctx, **extra)
            raw = resp.get("text", "").strip()
            raw = re.sub(r"^```(?:json)?\s*", "", raw)
            raw = re.sub(r"\s*```$", "", raw)
            return raw.strip()
        except Exception:
            if attempt < max_retries - 1:
                continue
            raise
    return ""


def _describe_one(img_path, max_retries=2, model=None):
    try:
        raw = _call_vision(img_path, PROMPT, max_retries, model=model)
    except Exception as e:
        print(f" [VISION FAIL: {e}]", end="", flush=True)
        result = _empty_result()
        result["error"] = str(e)
        return result

    # Try JSON parse
    try:
        parsed = json.loads(raw)
        return _normalize_result(parsed)
    except json.JSONDecodeError:
        pass

    # Fallback: model returned plain text, not JSON. But if it returned MALFORMED
    # JSON (starts with { / [ yet failed to parse — e.g. a truncated "{"), the
    # free-text parse would store the raw fragment as a description; flag it as a
    # failure instead so the frame is marked failed (→ [skipped]/retry) and never
    # pollutes the index.
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip() and not ln.strip().startswith("```")]
    description = lines[0] if lines else ""
    if raw.lstrip().startswith(("{", "[")) or _is_degenerate_desc(description):
        result = _empty_result()
        result["error"] = "vision output not parseable as JSON (truncated/garbled)"
        return result
    tags = [t.strip() for t in lines[-1].split(",")] if len(lines) > 1 else []
    result = _empty_result()
    result["description"] = description
    result["tags"] = tags
    return _to_taiwan_result(result)


def _describe_one_light(img_path, max_retries=2, model=None):
    """Lightweight vision: description + tags + 7 quality/content fields."""
    try:
        raw = _call_vision(img_path, LIGHT_PROMPT, max_retries, model=model)
    except Exception as e:
        print(f" [VISION-LIGHT FAIL: {e}]", end="", flush=True)
        return _empty_result()
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            return _empty_result()  # non-object payload → empty desc → flagged failed
        result = _empty_result()
        result["description"] = parsed.get("description", "")
        result["tags"] = parsed.get("tags", []) or []
        for field in _LIGHT_FIELDS:
            result[field] = parsed.get(field)
        return _to_taiwan_result(result)
    except json.JSONDecodeError:
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip() and not ln.strip().startswith("```")]
        description = lines[0] if lines else ""
        if raw.lstrip().startswith(("{", "[")) or _is_degenerate_desc(description):
            return _empty_result()  # broken-JSON fragment → empty desc → flagged failed
        result = _empty_result()
        result["description"] = description
        result["tags"] = [t.strip() for t in lines[-1].split(",")] if len(lines) > 1 else []
        return _to_taiwan_result(result)


def _is_usable_frame(img_path):
    """Skip black/white/blurry frames before sending to LLM."""
    try:
        from PIL import Image
        import numpy as np
        img = np.array(Image.open(img_path).convert("L").resize((160, 90)))
        mean_brightness = float(img.mean())
        if mean_brightness < 10 or mean_brightness > 245:
            return False
        var_x = float(np.var(np.diff(img.astype(float), axis=0)))
        var_y = float(np.var(np.diff(img.astype(float), axis=1)))
        return (var_x + var_y) > 30
    except Exception:
        return True


def frames_to_json(results: List[Dict]) -> str:
    """Serialize frame results to JSON string for DB storage."""
    return json.dumps([
        {
            "description": r.get("description", ""),
            "tags": r.get("tags", []),
            "content_type": r.get("content_type"),
            "focus_score": r.get("focus_score"),
            "exposure": r.get("exposure"),
            "stability": r.get("stability"),
            "audio_quality": r.get("audio_quality"),
            "atmosphere": r.get("atmosphere"),
            "energy": r.get("energy"),
            "edit_position": r.get("edit_position"),
            "edit_reason": r.get("edit_reason"),
        }
        for r in results
    ], ensure_ascii=False)
