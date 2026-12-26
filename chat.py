"""arkiv chat RAG surface.

Natural-language queries are routed by a 5-intent classifier
(compilation / refinement / similarity / analytics / general), each with a
live handler: vector search over the media library feeds the LLM response, and
compilation/similarity intents also return candidate scene ids for the UI.
"""
from __future__ import annotations

import json
import logging
import re
import requests
from typing import Any, Dict, List, Optional

from nanoid import generate as nanoid_generate

from config import ARKIV_CHAT_MODEL, ARKIV_INTENT_MODEL
from db import get_conn
from export_builders import _parse_frame_tags
from llm import chat as llm_chat
from vectordb import EmbeddingDimensionMismatch, search as vector_search
from zh_convert import to_taiwan


INTENT_PROMPT = """你是 video archive 助手。將用戶 prompt 分類成下列其中一個 intent，回 JSON 不要任何其他文字：

- compilation: 想要剪輯素材清單（例："給我所有黃昏鏡頭"）
- refinement: 對剛剛結果再過濾（例："只要室內的"）
- similarity: 找跟某 scene 相似（例："跟這個像的"）
- analytics: 庫存統計（例："我這個月拍了幾小時"）
- general: 其他

回 JSON: {"intent": "<one of above>", "search_params": {"query": "<extracted keyword>"}, "limit": <int default 20>}
"""

MAX_PROMPT_CHARS = 4000
KNOWN_INTENTS = {"compilation", "refinement", "similarity", "analytics", "general"}
# The language of an answer is the language of the interface that asked; a caller that
# does not say gets Chinese, as before.
DEFAULT_LANG = "zh-TW"
# Chinese answers must be Taiwan Traditional Chinese — qwen models default to
# Simplified, so enforce it explicitly on every response-generating call.
RESPONSE_ZH = (
    "請一律用台灣正體中文（繁體字）回答，禁止出現任何簡體字。"
    "用詞採用台灣的慣用說法，例如軟體、影片、檔案、資訊、搜尋、品質，不夾雜不必要的英文。"
)
# What the chat says itself, and how it asks the model to answer.
SAY = {
    "zh-TW": {
        "answer": RESPONSE_ZH,
        # The search always lists the closest clips, up to the limit; it has no idea which of
        # them really fit, and the model answering here has not seen them either.
        "found": (
            "使用者問：{0}\n語意搜尋從素材庫列出最接近的 {1} 支素材，最接近的排在最前面，"
            "排在後面的可能不符合。請用一到兩句話告訴使用者這件事。"
            "這是搜尋結果，不是剪好的影片，arkiv 不會自動剪輯；可以說明選取素材後能匯出 "
            "EDL、FCPXML 或 SRT，再到 DaVinci Resolve 剪輯，絕對不要說或暗示已經剪好。"
            "你看不到素材的內容，不要描述素材。想找得更準時，請使用者把條件寫得更具體。"
        ),
        "none": (
            "使用者問：{0}\n語意搜尋沒有找到任何素材。請用一句話告訴使用者，"
            "並請對方確認素材已匯入，也已建立語意搜尋索引。"
        ),
        "filter": (
            "上一次列出的 {0} 支素材（編號: 內容）：\n{2}\n\n"
            "只留下符合這個條件的素材：{1}\n"
            "回 JSON: {{\"filtered_ids\": [<編號>], \"reason\": \"<用一句繁體中文說明留下的依據>\"}}"
        ),
        "filter_unread": "無法判斷哪些符合條件，因此保留全部結果。",
        "filtered": "已從 {0} 支素材中篩選出 {1} 支。{2}",
        "similar": "語意搜尋列出與素材 {0} 最接近的 {1} 支素材。請用一句話告訴使用者，不要描述素材的內容。",
        "hours": "總長度 {0:.1f} 小時",
        "count": "共有 {0} 支素材",
        "stats": "統計結果：\n{0}\n請用一句話告訴使用者，只寫統計結果裡有的內容，不要推測。",
        "general": (
            "你是 arkiv 素材庫的助理。這個問題不需要查素材庫，請直接回答。"
            "如果使用者其實想找素材，請提示換個問法（例如「給我所有黃昏的鏡頭」）。"
        ),
        "no_answer": "語言模型暫時無回應（{0}），請稍後再試。",
        "no_model": "語言模型拒絕此要求，原因通常是模型尚未安裝。請在執行 Ollama 的電腦上執行：ollama pull {0}",
        "index": "語意搜尋索引與目前的嵌入模型不相容。請在執行 arkiv 的電腦上執行：python embed.py --rebuild",
        "cut_off": "回答過程中與語言模型的連線中斷（{0}），請稍後再試。",
        "broken": "處理時發生內部錯誤，請調整提問方式後再試。",
    },
    "en": {
        "answer": "Always answer in English, even if the question, the earlier messages or the "
                  "material is in another language.",
        "found": (
            "The user asked: {0}\nThe semantic search listed the {1} closest clips in the library, "
            "the closest first; the ones further down may not fit. Tell the user this in one or two "
            "sentences. It is a search result, not an edited video: arkiv does not edit on its own. "
            "You may add that selected clips can be exported as EDL, FCPXML or SRT and edited in "
            "DaVinci Resolve. Never say or imply that a video has already been cut. You cannot see "
            "the clips, so do not describe them. For closer results, suggest a more specific request."
        ),
        "none": (
            "The user asked: {0}\nThe semantic search found no clips at all. Say so in one sentence "
            "and ask the user to check that media has been imported and the semantic search index built."
        ),
        "filter": (
            "The {0} clips listed before (id: content):\n{2}\n\n"
            "Keep only the clips that fit this condition: {1}\n"
            "Return JSON: {{\"filtered_ids\": [<ids>], \"reason\": \"<one sentence in English on what decided it>\"}}"
        ),
        "filter_unread": "It was not clear which clips fit, so all results are kept.",
        "filtered": "Kept {1} of {0} results. {2}",
        "similar": "The semantic search listed the {1} clips closest to clip {0}. Tell the user in one "
                   "sentence, without describing the clips.",
        "hours": "Total duration: {0:.1f} hours",
        "count": "Clips in total: {0}",
        "stats": "Statistics:\n{0}\nTell the user in one sentence. Use only what the statistics say and do "
                 "not guess.",
        "general": (
            "You are the assistant of arkiv, a local media library. This question does not need "
            "a search of the library, so answer it directly. If the user is really looking for "
            "clips, suggest another way to ask (for example “show me all sunset shots”)."
        ),
        "no_answer": "The language model is not responding ({0}). Try again in a moment.",
        "no_model": "The language model rejected the request, usually because the model is not "
                    "installed. On the computer that runs Ollama, run: ollama pull {0}",
        "index": "The semantic search index does not match the current embedding model. On the "
                 "computer that runs arkiv, run: python embed.py --rebuild",
        "cut_off": "The connection to the language model was lost while it was answering ({0}). "
                   "Try again in a moment.",
        "broken": "Something went wrong while answering. Try asking in a different way.",
    },
}


def _trim_prompt(prompt: str) -> str:
    if len(prompt) <= MAX_PROMPT_CHARS:
        return prompt
    return prompt[:MAX_PROMPT_CHARS - 50] + "\n[...prompt 過長已截斷]"


def classify_intent(prompt: str, history: List[Dict[str, Any]]) -> Dict[str, Any]:
    result = llm_chat(
        prompt,
        model=ARKIV_INTENT_MODEL,
        system=INTENT_PROMPT,
        conversation=history,
        json_mode=True,
    )
    try:
        parsed = json.loads(result["text"])
    except (TypeError, ValueError):
        parsed = {"intent": "general", "search_params": {"query": prompt}, "limit": 20}

    if not isinstance(parsed, dict):
        parsed = {"intent": "general", "search_params": {"query": prompt}, "limit": 20}
    if parsed.get("intent") not in KNOWN_INTENTS:
        parsed["intent"] = "general"
    if not isinstance(parsed.get("search_params"), dict):
        parsed["search_params"] = {"query": prompt}
    if not parsed["search_params"].get("query"):
        parsed["search_params"]["query"] = prompt
    try:
        parsed["limit"] = int(parsed.get("limit", 20))
    except (TypeError, ValueError):
        parsed["limit"] = 20
    # Clamp both ends: a model-returned 0/negative limit becomes n_results<=0
    # downstream and makes Chroma raise (M3).
    parsed["limit"] = max(1, min(parsed["limit"], 100))

    parsed["tokens_used"] = result.get("tokens_used", 0)
    parsed["latency_ms"] = result.get("latency_ms", 0)
    return parsed


def _clip_ids(results: List[Dict[str, Any]]) -> List[int]:
    """The clips of a search result as numbers. The search index keeps the ids as text; a
    refinement compares them with numbers, so as text no clip ever matched and every
    "only the outdoor ones" kept the whole list."""
    return [int(r["media_id"]) for r in results if r.get("media_id")]


def handle_compilation(
    prompt: str,
    history: List[Dict[str, Any]],
    project_scope: Optional[List[str]],
    conversation_id: str,
    intent_result: Optional[Dict[str, Any]] = None,
    lang: str = DEFAULT_LANG,
) -> Dict[str, Any]:
    del conversation_id
    # Reuse dispatch's classification instead of re-running the intent LLM call —
    # the common compilation path otherwise classified twice per request (H10).
    intent = intent_result if intent_result is not None else classify_intent(prompt, history)
    results = vector_search(
        intent["search_params"]["query"],
        n_results=intent.get("limit", 20),
        project_scope=project_scope,
    )
    say = SAY[lang]
    asked = say["found" if results else "none"].format(prompt, len(results))
    summary = llm_chat(asked, model=ARKIV_CHAT_MODEL,
                       system=say["answer"], conversation=history)
    return {
        "assistant_text": summary["text"],
        "scene_ids": _clip_ids(results),
        "intent": "compilation",
        "tokens_used": intent.get("tokens_used", 0) + summary.get("tokens_used", 0),
        "stage": "done",
        "latency_ms": intent.get("latency_ms", 0) + summary.get("latency_ms", 0),
    }


# How much a refinement reads about all clips together. On a computer with little memory Ollama
# gives a model 4,096 tokens and drops the start of anything longer without a word; Chinese
# text takes about 0.8 tokens a character.
FILTER_CHARS = 3200
FILTER_SCHEMA = {
    "type": "object",
    "properties": {
        "filtered_ids": {"type": "array", "items": {"type": "integer"}},
        "reason": {"type": "string"},
    },
    "required": ["filtered_ids", "reason"],
}


def _media_summary(row, room: int) -> str:
    """What the model may know about a clip: its name, what the first picture shows, and with
    the room that is left the first words spoken. The picture comes before the words, since a
    condition like "only outdoors" is about what is seen. Only the first picture: with the
    descriptions of all of them the model kept nearly every clip."""
    seen, _, tags = _parse_frame_tags(row["frame_tags"])[:3]
    text = "{0} {1}".format(row["filename"] or "untitled", " ".join(seen.split())).strip()
    if tags:
        text += " ({0})".format(", ".join(tags[:5]))
    said = " ".join((row["transcript"] or "").split())[:100]
    if said:
        text += " | " + said
    return text[:room]


def handle_refinement(
    prompt: str,
    history: List[Dict[str, Any]],
    project_scope: Optional[List[str]],
    conversation_id: str,
    lang: str = DEFAULT_LANG,
) -> Dict[str, Any]:
    with get_conn() as conn:
        last_assistant = conn.execute(
            "SELECT scene_ids_json FROM chat_messages "
            "WHERE conversation_id = ? AND role = 'assistant' AND scene_ids_json IS NOT NULL "
            "ORDER BY created_at DESC LIMIT 1",
            (conversation_id,),
        ).fetchone()

        if not last_assistant or not last_assistant["scene_ids_json"]:
            return handle_compilation(prompt, history, project_scope, conversation_id, lang=lang)

        try:
            # older answers hold the ids as text
            prior_ids = [int(i) for i in json.loads(last_assistant["scene_ids_json"])]
        except (TypeError, ValueError):
            prior_ids = []

        if not prior_ids:
            return handle_compilation(prompt, history, project_scope, conversation_id, lang=lang)

        placeholders = ",".join("?" * len(prior_ids))
        rows = conn.execute(
            "SELECT id, filename, transcript, frame_tags FROM media "
            "WHERE id IN ({0})".format(placeholders),
            prior_ids,
        ).fetchall()
    rows.sort(key=lambda row: prior_ids.index(row["id"]))  # the order the user sees

    room = max(60, min(200, FILTER_CHARS // max(1, len(rows))))
    scene_text = "\n".join("{0}: {1}".format(row["id"], _media_summary(row, room)) for row in rows)
    say = SAY[lang]
    filter_prompt = say["filter"].format(len(rows), prompt, scene_text)
    # The list holds everything needed. With the conversation in front of it the model mixed the
    # earlier question into this condition and answered with file names instead of ids.
    # temperature 0: the same condition keeps the same clips every time.
    result = llm_chat(filter_prompt, model=ARKIV_CHAT_MODEL, conversation=[], schema=FILTER_SCHEMA,
                      temperature=0)
    try:
        parsed = json.loads(result["text"])
        answered, reason = parsed["filtered_ids"], parsed.get("reason") or ""
        if not isinstance(answered, list):
            raise ValueError("no list of ids")
    except (AttributeError, KeyError, TypeError, ValueError):
        answered, reason = prior_ids, say["filter_unread"]

    # Intersect with the prior set: the filter prompt embeds raw transcript/
    # filename text, so a transcript can steer the model to emit arbitrary IDs
    # that would otherwise be persisted into scene_ids_json (H9). Coerce to int
    # and keep only ids that were actually in the previous result.
    picked = set()
    for i in answered:
        try:
            picked.add(int(i))
        except (TypeError, ValueError):
            continue
    filtered = [i for i in prior_ids if i in picked]
    # All returned ids were outside the prior set → treat as hallucinated/injected
    # and keep the prior set rather than persisting bogus ids or showing nothing.
    if answered and not filtered:
        filtered, reason = prior_ids, say["filter_unread"]
    return {
        "assistant_text": say["filtered"].format(
            len(prior_ids), len(filtered), reason
        ),
        "scene_ids": filtered,
        "intent": "refinement",
        "tokens_used": result.get("tokens_used", 0),
        "stage": "done",
        "latency_ms": result.get("latency_ms", 0),
    }


def handle_similarity(
    prompt: str,
    history: List[Dict[str, Any]],
    project_scope: Optional[List[str]],
    conversation_id: str,
    lang: str = DEFAULT_LANG,
) -> Dict[str, Any]:
    match = re.search(r"(?:scene|id)\s*(\d+)", prompt, re.IGNORECASE)
    if match:
        ref_id = int(match.group(1))
    else:
        with get_conn() as conn:
            last_assistant = conn.execute(
                "SELECT scene_ids_json FROM chat_messages "
                "WHERE conversation_id = ? AND role = 'assistant' AND scene_ids_json IS NOT NULL "
                "ORDER BY created_at DESC LIMIT 1",
                (conversation_id,),
            ).fetchone()
        if not last_assistant or not last_assistant["scene_ids_json"]:
            return handle_compilation(prompt, history, project_scope, conversation_id, lang=lang)
        try:
            prior_ids = json.loads(last_assistant["scene_ids_json"])
        except (TypeError, ValueError):
            prior_ids = []
        if not prior_ids:
            return handle_compilation(prompt, history, project_scope, conversation_id, lang=lang)
        ref_id = int(prior_ids[0])

    import vectordb

    find_similar = getattr(vectordb, "find_similar", None)
    if find_similar is None:
        return handle_compilation(prompt, history, project_scope, conversation_id, lang=lang)

    similar = find_similar(ref_id, n_results=20, project_scope=project_scope)
    say = SAY[lang]
    summary = llm_chat(
        say["similar"].format(ref_id, len(similar)),
        model=ARKIV_CHAT_MODEL,
        system=say["answer"],
        conversation=history,
    )
    return {
        "assistant_text": summary["text"],
        "scene_ids": _clip_ids(similar),
        "intent": "similarity",
        "tokens_used": summary.get("tokens_used", 0),
        "stage": "done",
        "latency_ms": summary.get("latency_ms", 0),
    }


def handle_analytics(
    prompt: str,
    history: List[Dict[str, Any]],
    project_scope: Optional[List[str]],
    conversation_id: str,
    lang: str = DEFAULT_LANG,
) -> Dict[str, Any]:
    del project_scope, conversation_id
    analytics_prompt = (
        "從用戶問題抓出統計參數，回 JSON：\n"
        "{{\"metric\": \"count\" | \"duration_sum\" | \"by_month\", "
        "\"time_range\": {{\"start\": \"YYYY-MM\" or null, \"end\": \"YYYY-MM\" or null}}}}\n"
        "用戶問：{0}"
    ).format(prompt)
    params_result = llm_chat(
        analytics_prompt,
        model=ARKIV_INTENT_MODEL,
        conversation=history,
        json_mode=True,
    )
    try:
        params = json.loads(params_result["text"])
    except (TypeError, ValueError):
        params = {"metric": "count", "time_range": {"start": None, "end": None}}
    if not isinstance(params, dict):
        params = {"metric": "count", "time_range": {"start": None, "end": None}}
    if not isinstance(params.get("time_range"), dict):
        params["time_range"] = {"start": None, "end": None}

    # Validate shape before string-concatenating: json_mode only guarantees
    # syntactic JSON, so the model can return {"start": 2026} (int) which used to
    # raise TypeError → unhandled 500 (M1). Accept only "YYYY-MM" strings.
    def _valid_year_month(v) -> bool:
        return isinstance(v, str) and re.match(r"^\d{4}-\d{2}$", v) is not None

    where = ""
    args = []
    start = params["time_range"].get("start")
    if _valid_year_month(start):
        where += " AND processed_at >= ?"
        args.append(start + "-01")
    end = params["time_range"].get("end")
    if _valid_year_month(end):
        where += " AND processed_at < ?"
        args.append(end + "-32")

    say = SAY[lang]
    metric = params.get("metric", "count")
    with get_conn() as conn:
        if metric == "duration_sum":
            row = conn.execute(
                "SELECT COALESCE(SUM(duration_s), 0) AS s FROM media WHERE 1=1 {0}".format(where),
                args,
            ).fetchone()
            stat = say["hours"].format((row["s"] or 0) / 3600)
        elif metric == "by_month":
            rows = conn.execute(
                "SELECT substr(processed_at, 1, 7) AS month, COUNT(*) AS n "
                "FROM media WHERE 1=1 {0} GROUP BY month ORDER BY month".format(where),
                args,
            ).fetchall()
            stat = "\n".join("- {0}: {1}".format(r["month"], r["n"]) for r in rows)
        else:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM media WHERE 1=1 {0}".format(where),
                args,
            ).fetchone()
            stat = say["count"].format(row["n"])

    summary = llm_chat(
        say["stats"].format(stat),
        model=ARKIV_CHAT_MODEL,
        system=say["answer"],
        conversation=history,
    )
    return {
        "assistant_text": summary["text"],
        "scene_ids": [],
        "intent": "analytics",
        "tokens_used": params_result.get("tokens_used", 0) + summary.get("tokens_used", 0),
        "stage": "done",
        "latency_ms": params_result.get("latency_ms", 0) + summary.get("latency_ms", 0),
    }


def handle_general(
    prompt: str,
    history: List[Dict[str, Any]],
    project_scope: Optional[List[str]],
    conversation_id: str,
    lang: str = DEFAULT_LANG,
) -> Dict[str, Any]:
    del project_scope, conversation_id
    system = SAY[lang]["answer"] + "\n" + SAY[lang]["general"]
    result = llm_chat(prompt, model=ARKIV_CHAT_MODEL, system=system, conversation=history)
    return {
        "assistant_text": result["text"],
        "scene_ids": [],
        "intent": "general",
        "tokens_used": result.get("tokens_used", 0),
        "stage": "done",
        "latency_ms": result.get("latency_ms", 0),
    }


HANDLERS = {
    "compilation": handle_compilation,
    "refinement": handle_refinement,
    "similarity": handle_similarity,
    "analytics": handle_analytics,
    "general": handle_general,
}


def load_history(conversation_id: str, limit: int = 10) -> List[Dict[str, str]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT role, content FROM chat_messages "
            "WHERE conversation_id = ? ORDER BY created_at DESC LIMIT ?",
            (conversation_id, limit),
        ).fetchall()
    return [{"role": row["role"], "content": row["content"]} for row in reversed(rows)]


def conversation_exists(conversation_id: str) -> bool:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id FROM chat_conversations WHERE id = ?",
            (conversation_id,),
        ).fetchone()
    return row is not None


def dispatch(
    prompt: str,
    conversation_id: str,
    project_scope: Optional[List[str]] = None,
    lang: str = DEFAULT_LANG,
) -> Dict[str, Any]:
    say = SAY[lang]
    prompt = _trim_prompt(prompt)
    history = load_history(conversation_id, limit=10)
    try:
        intent_result = classify_intent(prompt, history)
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
        return {
            "assistant_text": say["no_answer"].format(type(exc).__name__),
            "scene_ids": [],
            "tokens_used": 0,
            "stage": "error",
            "intent": "general",
            "latency_ms": 0,
        }
    except requests.exceptions.HTTPError:
        return {
            "assistant_text": say["no_model"].format(ARKIV_INTENT_MODEL),
            "scene_ids": [],
            "tokens_used": 0,
            "stage": "error",
            "intent": "general",
            "latency_ms": 0,
        }

    intent = intent_result.get("intent")
    if intent not in KNOWN_INTENTS:
        intent = "general"
    handler = HANDLERS.get(intent, handle_general)
    try:
        if handler is handle_compilation:
            # Pass the precomputed intent so the flagship path classifies once.
            result = handler(prompt, history, project_scope, conversation_id, intent_result, lang=lang)
        else:
            result = handler(prompt, history, project_scope, conversation_id, lang=lang)
    except EmbeddingDimensionMismatch:
        return {
            "assistant_text": say["index"],
            "scene_ids": [],
            "tokens_used": intent_result.get("tokens_used", 0),
            "stage": "error",
            "intent": intent,
            "latency_ms": intent_result.get("latency_ms", 0),
        }
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
        return {
            "assistant_text": say["cut_off"].format(type(exc).__name__),
            "scene_ids": [],
            "tokens_used": intent_result.get("tokens_used", 0),
            "stage": "error",
            "intent": intent,
            "latency_ms": intent_result.get("latency_ms", 0),
        }
    except requests.exceptions.HTTPError:
        return {
            "assistant_text": say["no_model"].format(ARKIV_CHAT_MODEL),
            "scene_ids": [],
            "tokens_used": intent_result.get("tokens_used", 0),
            "stage": "error",
            "intent": intent,
            "latency_ms": intent_result.get("latency_ms", 0),
        }
    except Exception as exc:
        # Belt-and-suspenders: a handler bug or malformed-but-parseable model
        # output (bad type/value) must not surface as an unhandled 500 after the
        # user turn was already persisted (M1/H4).
        logging.getLogger(__name__).warning("chat handler %s failed: %s", intent, exc)
        return {
            "assistant_text": say["broken"],
            "scene_ids": [],
            "tokens_used": intent_result.get("tokens_used", 0),
            "stage": "error",
            "intent": intent,
            "latency_ms": intent_result.get("latency_ms", 0),
        }
    result["intent"] = result.get("intent", intent)
    if lang == DEFAULT_LANG:
        # The models slip into mainland usage (軟件, 視頻) whatever the prompt says.
        result["assistant_text"] = to_taiwan(result["assistant_text"])
    return result


def create_conversation(
    user_token_id: Optional[str],
    first_prompt: str,
    project_scope: Optional[List[str]] = None,
) -> str:
    conv_id = nanoid_generate(size=12)
    title = first_prompt[:50]
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO chat_conversations (id, user_token_id, title, project_scope_json) "
            "VALUES (?, ?, ?, ?)",
            (
                conv_id,
                user_token_id,
                title,
                json.dumps(project_scope, ensure_ascii=False) if project_scope else None,
            ),
        )
    return conv_id


def persist_message(
    conversation_id: str,
    role: str,
    content: str,
    intent: Optional[str] = None,
    scene_ids: Optional[List[Any]] = None,
    tokens_used: int = 0,
    stage: Optional[str] = None,
    latency_ms: Optional[int] = None,
) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO chat_messages (id, conversation_id, role, content, intent, "
            "scene_ids_json, tokens_used, stage, latency_ms) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                nanoid_generate(size=12),
                conversation_id,
                role,
                content,
                intent,
                json.dumps(scene_ids, ensure_ascii=False) if scene_ids else None,
                tokens_used,
                stage,
                latency_ms,
            ),
        )
