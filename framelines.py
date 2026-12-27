"""What the vision model wrote about a clip: one sentence per sampled frame.

A clip has several of these sentences, and most places have room for one. The
choice is made here, so the grid, the search results and the inspector agree:

  card_line       nothing was asked: the sentence for the picture the card shows
  words_match     a search: the sentence that shares the query's words
  closest_lines   a search that found the clip by meaning alone: the sentence whose
                  embedding is nearest to the query's

Measured 2026-12-25 on 23 analysed clips (113 sentences, 40 queries, the first 8
results of each): where a sentence or its frame's tags hold at least half of the
query's words, it is also the nearest in meaning in 56 of 64 results, and in all but
one of the others the words are as good an answer. Below half it is 40 of 48, and
there the misses are the harmful kind ("looking at the camera" picked "back to the
camera"). So words decide from half upwards (WORDS_DECIDE); below that, meaning does.

The sentences are the model's reading, not a record of what happened. A clip that
was never analysed has none, and then nothing is shown.

A leaf module: db, frames and stdlib. vectordb is imported where it is used, like
everywhere else, because it needs a vector backend the rest does not.
"""
from __future__ import annotations

import math
import re
import threading
import time
from array import array
from collections import OrderedDict
from operator import mul
from typing import (Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence,
                    Tuple)

import db
from frames import _thumbnail_seek


class Line(NamedTuple):
    t: float                # where the frame sits in the clip, seconds
    text: str               # the model's sentence
    tags: str               # the same frame's tags, space separated
    thumb: Optional[str]    # the frame's stored thumbnail path


class WordsMatch(NamedTuple):
    line: Line
    score: float            # 1.0 = every word of the query
    words: List[str]        # the shared words that are in the sentence itself


def readable(description: Optional[str]) -> str:
    """The sentence, or "" when the stored text is not one: vision.py stores
    "[skipped: unusable frame]" for a black or blurred frame, and older rows hold
    the first character of a truncated JSON answer."""
    text = (description or "").strip()
    return "" if text[:1] in ("[", "]", "{", "}") else text


def lines_by_media(media_ids: Iterable[int]) -> Dict[int, List[Line]]:
    """Every clip's sentences in time order. Clips without any are left out."""
    ids = list(dict.fromkeys(int(m) for m in media_ids))
    out: Dict[int, List[Line]] = {}
    if not ids:
        return out
    with db.get_conn() as conn:
        for start in range(0, len(ids), 500):    # SQLite's variable limit, as in mediarecords
            chunk = ids[start:start + 500]
            rows = conn.execute(
                "SELECT media_id, timestamp_s, thumbnail_path, description, tags FROM frames "
                "WHERE media_id IN ({0}) AND description IS NOT NULL AND description != '' "
                "ORDER BY media_id, timestamp_s, frame_index".format(",".join("?" * len(chunk))),
                chunk,
            ).fetchall()
            for r in rows:
                text = readable(r["description"])
                if text:
                    out.setdefault(r["media_id"], []).append(Line(
                        float(r["timestamp_s"] or 0.0), text,
                        (r["tags"] or "").replace(",", " "), r["thumbnail_path"]))
    return out


def card_line(lines: Sequence[Line], duration_s: Optional[float]) -> Optional[str]:
    """The sentence of the frame nearest to the moment the poster was taken, so
    that the words on a card are about the picture above them."""
    if not lines:
        return None
    poster = _thumbnail_seek(float(duration_s or 0.0))
    return min(lines, key=lambda ln: abs(ln.t - poster)).text


# ── by words ─────────────────────────────────────────────────────────────────

WORDS_DECIDE = 0.5

# Chinese, Japanese and Korean are compared by pairs of characters: there are no
# spaces to split on, and a segmenter would be a dependency for a tie-breaker.
_CJK = "\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af"
_RUNS = re.compile("([{0}]+)|([^\\W_{0}]+)".format(_CJK))
_LETTER = "[^\\W_{0}]".format(_CJK)    # of a word with spaces around it, or a digit
# Characters that say nothing about the picture by themselves; a query is split at
# them, so "橋上的男子" asks for 橋 and 男子.
_EMPTY_CJK = re.compile("[的在一個有了是和與及或上下中著把被這那]+")
_EMPTY_WORDS = frozenset(
    "a an and are at by for from in is it of on or the to with".split())


def _finder(word: str) -> Callable[[str], bool]:
    """Is this word in a (lower-case) text? A Latin word has to start where a word of
    the text does: "car" is in "cars" and in "一輛car", not in "scarf"."""
    if not re.match(_LETTER, word):
        return lambda text: word in text
    pattern = re.compile("(?<!{0})".format(_LETTER) + re.escape(word))
    return lambda text: pattern.search(text) is not None


def _words(query: str) -> Dict[str, int]:
    """The query's words and their weight: a Latin word counts its letters, a pair of
    characters (or one that stands alone) counts two."""
    out: Dict[str, int] = {}
    for run, word in _RUNS.findall(query):
        if word and word not in _EMPTY_WORDS:
            out[word] = len(word)
        for part in filter(None, _EMPTY_CJK.split(run)):
            for i in range(max(1, len(part) - 1)):
                out[part[i:i + 2]] = 2
    return out


def words_match(query: str, lines: Sequence[Line]) -> Optional[WordsMatch]:
    """The sentence that shares most of the query's words; the earlier one when two
    are equal. A frame's own tags count too, because they are about that frame.
    None when no sentence shares any."""
    phrase = " ".join(query.lower().split())
    if not phrase:
        return None
    whole = _finder(phrase)
    words = [(w, n, _finder(w)) for w, n in _words(phrase).items()]
    total = sum(n for _, n, _ in words)
    best: Optional[WordsMatch] = None
    for line in lines:
        text = line.text.lower()
        both = text + " " + line.tags.lower()
        if whole(both):
            score, shown = 1.0, [phrase] if whole(text) else []
        elif total:
            score = sum(n for _, n, found in words if found(both)) / total
            shown = [w for w, _, found in words if found(text)]
        else:
            continue
        if score > 0 and (best is None or score > best.score):
            best = WordsMatch(line, score, shown)
    return best


# ── by meaning ───────────────────────────────────────────────────────────────

# Sentences are embedded when a result comes into view, not at ingest: storing them
# would mean re-indexing every library. A bge-m3 vector is 4 KB here, so this holds
# about 20 MB at most, and scrolling back or refining a query costs nothing.
_VECTORS_MAX = 5000
_STEP = 8      # sentences per request when there is a time limit
_vectors: "OrderedDict[Tuple[str, str], array]" = OrderedDict()
_vectors_lock = threading.Lock()


def _unit(vector: Sequence[float]) -> array:
    norm = math.sqrt(sum(map(mul, vector, vector))) or 1.0
    return array("f", (x / norm for x in vector))


def _embed(texts: Iterable[str], seconds: Optional[float] = None) -> Dict[str, array]:
    """Text to vector. With a time limit some may be missing."""
    import vectordb as vdb
    wanted = list(dict.fromkeys(texts))
    found: Dict[str, array] = {}
    with _vectors_lock:
        for text in wanted:
            key = (vdb.EMBED_MODEL, text)
            if key in _vectors:
                _vectors.move_to_end(key)
                found[text] = _vectors[key]
    missing = [t for t in wanted if t not in found]
    step = max(1, len(missing)) if seconds is None else _STEP
    until = time.monotonic() + (seconds or 0.0)
    for start in range(0, len(missing), step):
        if start and time.monotonic() >= until:
            break
        chunk = missing[start:start + step]
        fresh = {t: _unit(v) for t, v in zip(chunk, vdb.embed_batch(chunk))}
        found.update(fresh)
        with _vectors_lock:
            for text, vector in fresh.items():
                _vectors[(vdb.EMBED_MODEL, text)] = vector
            while len(_vectors) > _VECTORS_MAX:
                _vectors.popitem(last=False)
    return found


def closest_lines(query: str, by_media: Dict[int, List[Line]],
                  seconds: Optional[float] = None) -> Dict[int, Line]:
    """For each clip, its sentence nearest to the query in meaning. Raises whatever
    the embedding service raises: the caller decides what a result shows without it.

    `seconds`: stop embedding after about that long. The clips are taken in the order
    given, and one whose sentences were not all compared is left out, because the
    nearest of some is not the nearest. What was embedded is kept, so the next search
    gets further."""
    texts = [ln.text for lines in by_media.values() for ln in lines]
    if not texts:
        return {}
    vectors = _embed([query] + texts, seconds)
    q = vectors[query]
    return {
        mid: max(lines, key=lambda ln: sum(map(mul, q, vectors[ln.text])))
        for mid, lines in by_media.items()
        if lines and all(ln.text in vectors for ln in lines)
    }
