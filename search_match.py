"""What a search result matched, and where in the clip that is.

The app's search (routers/media.py) and the MCP server (mcp_server.py) both answer
with this, so a person and an AI client are pointed to the same sentence and the same
second:

  attach_descriptions   one sentence about each clip, for a card or a row
  attach_matches        for a search: the sentence that matched and its time
  nearest_matches       for the results attach_matches could not decide by words

A leaf module: no router, no server, no web framework.
"""
from __future__ import annotations

import logging
from typing import Optional

import db
import framelines
import mediatypes
import transcript_time
from pathres import _display_path

_LOGGER = logging.getLogger(__name__)


def attach_descriptions(records) -> dict:
    """`description`: one sentence of what the vision model saw, for the card. Absent
    on a clip that was never analysed. Returns all the sentences of these clips."""
    lines = framelines.lines_by_media([rec["id"] for rec in records])
    for rec in records:
        text = framelines.card_line(lines.get(rec["id"], ()), rec.get("duration_s"))
        if text:
            rec["description"] = text
    return lines


def _frame_match(rec, line, words=()) -> dict:
    """What a result shows for one frame: its sentence, the query's words in it, its
    picture and its time."""
    found = {"excerpt": line.text}
    if words:
        found["match_words"] = list(words)
    if line.thumb:
        found["match_thumbnail_path"] = _display_path(line.thumb)
    if (rec.get("ext") or "").lower() not in mediatypes.IMAGE_EXT:    # a still has no time to go to
        found["match_start_s"] = round(line.t, 2)
    return found


def _spoken_matches(items, semantic, q) -> dict:
    """{media id: (fields, whether the query itself is said there)} for the results
    that have a place in their transcript: where the query is said, or where the
    passage begins that matched by meaning. One query for the page."""
    passages = {mid: hit["excerpt"] for mid, hit in semantic.items()
                if hit.get("chunk_type") == "transcript" and hit.get("excerpt")}
    by_passage = [rec["id"] for rec in items if rec["id"] in passages]
    others = [rec["id"] for rec in items if rec["id"] not in passages]
    with db.get_conn() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT id, transcript, segments_json FROM media "
            "WHERE id IN ({0}) OR (id IN ({1}) AND transcript LIKE ?)".format(
                ",".join("?" * len(by_passage)), ",".join("?" * len(others))),
            by_passage + others + ["%{0}%".format(q)],
        ).fetchall()]
    out = {}
    for row in rows:
        text = row["transcript"] or ""
        begins = transcript_time.find_text(text, passages.get(row["id"]))
        # Said in that passage or later, else said anywhere, else the passage itself.
        at = transcript_time.find_text(text, q, begins or 0)
        if at is None and begins:
            at = transcript_time.find_text(text, q)
        said = at is not None
        if not said:
            at = begins
        if at is None:
            continue
        found = {"excerpt": transcript_time.passage(text, at)}
        if said:
            found["match_words"] = [q]
        t = transcript_time.locate(text, row["segments_json"], at)
        if t is not None:
            found["match_start_s"] = round(t, 2)
        out[row["id"]] = (found, said)
    return out


def attach_matches(items, lines, semantic, q) -> dict:
    """Say what each result matched and where in the clip that is: `excerpt` is the
    sentence, `match_start_s` its time, `match_thumbnail_path` the picture it is
    about, `match_words` the query's words in it.

    The query's own words come first, said or described; when both, whichever the
    index matched. Then the passage that matched by meaning, then a sentence with
    most of the query's words. What is left was found by meaning alone, and picking
    its sentence costs an embedding per sentence: `match_pending` tells the page to
    ask for it (/api/media/match-lines) when the row comes into view. A result found
    by its file name or by a tag somebody typed has no place in the clip: no time.

    Returns where each excerpt comes from, {media id: "transcript" | "vision"}:
    speech-to-text, or the vision model's words for one frame. A clip that is not in it
    shows what the index matched (file name and tags)."""
    try:
        spoken = _spoken_matches(items, semantic, q)
    except Exception as exc:  # a timestamp is a convenience; the results must still return
        _LOGGER.warning("match time lookup failed: %s", exc)
        spoken = {}
    asked = q.lower()
    source = {}
    for rec in items:
        mid = rec["id"]
        by_passage = semantic.get(mid, {}).get("chunk_type") == "transcript"
        passage, said = spoken.get(mid, (None, False))
        seen = framelines.words_match(q, lines.get(mid, ()))
        share = seen.score if seen else 0
        if by_passage:
            source[mid] = "transcript"
        elif rec.get("description"):
            rec["excerpt"] = rec["description"]
            source[mid] = "vision"
        if said and (by_passage or share < 1):
            rec.update(passage)
            source[mid] = "transcript"
        elif share == 1 or (share >= framelines.WORDS_DECIDE and not passage):
            rec.update(_frame_match(rec, seen.line, seen.words))
            source[mid] = "vision"
        elif passage:
            rec.update(passage)
            source[mid] = "transcript"
        elif mid in semantic and not by_passage and lines.get(mid):
            named = asked in (rec.get("filename") or "").lower() or any(
                asked in tag["name"].lower() for tag in rec["tags"] if tag["source"] == "manual")
            if len(lines[mid]) == 1:
                rec.update(_frame_match(rec, lines[mid][0]))
                source[mid] = "vision"
            elif not named:
                rec["match_pending"] = True
    return source


def nearest_matches(records, lines, q, seconds: Optional[float] = None) -> dict:
    """{media id: fields} for results that were found by meaning alone (`match_pending`):
    which of the clip's sentences is nearest to the query. The same fields as above; no
    `match_words` when the sentence has none of the query's words. Raises what the
    embedding service raises. `seconds`: see framelines.closest_lines."""
    nearest = framelines.closest_lines(q, lines, seconds)
    out = {}
    for rec in records:
        line = nearest.get(rec["id"])
        if line:
            shared = framelines.words_match(q, [line])
            out[rec["id"]] = _frame_match(rec, line, shared.words if shared else ())
    return out
