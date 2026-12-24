"""Search hits carry where in the clip they matched (``match_start_s``).

The vector index has no time information — chunks are cut by character count —
so the time is recovered from ``segments_json`` at query time. The stored
transcript and the segments do NOT always agree verbatim (punctuation restoration,
opencc, re-correction rewrite one but not the other), so transcript_time anchors on
normalized windows and returns None rather than guess.
"""
import json

import db as db_mod
import transcript_time as tt
import vectordb as vdb

SEGS = [
    {"start": 0.0, "end": 4.0, "text": "今天我們來聊聊黑膠唱盤"},
    {"start": 4.0, "end": 9.5, "text": "首先是唱頭的選擇"},
    {"start": 9.5, "end": 15.0, "text": "然後要注意循軌力的調整"},
    {"start": 15.0, "end": 21.0, "text": "最後是防滑力的設定"},
]
# punctuation restored + one word re-corrected ("選擇" → "挑選"): not verbatim
TRANSCRIPT = "今天我們來聊聊黑膠唱盤。首先是唱頭的挑選，然後要注意循軌力的調整。最後是防滑力的設定。"


# ── transcript_time ──────────────────────────────────────────────────────────
def _said_at(transcript, segments, needle):
    at = tt.find_text(transcript, needle)
    return None if at is None else tt.locate(transcript, segments, at)


def test_locates_each_segment_despite_punctuation_and_rewording():
    for needle, want in (("黑膠唱盤", 0.0), ("唱頭", 4.0), ("循軌力", 9.5), ("防滑力", 15.0)):
        assert _said_at(TRANSCRIPT, json.dumps(SEGS), needle) == want, needle


def test_position_near_the_end_still_located():
    # only anchors BEFORE the target exist this close to the end
    assert tt.locate(TRANSCRIPT, SEGS, len(TRANSCRIPT) - 2) == 15.0


def test_excerpt_is_matched_ignoring_spacing_and_punctuation():
    # chunk_text re-joins CJK sentences with no separator
    excerpt = "然後要注意循軌力的調整最後是防滑力"
    assert _said_at(TRANSCRIPT, SEGS, excerpt) == 9.5


def test_returns_none_instead_of_guessing():
    assert _said_at(TRANSCRIPT, SEGS, "完全不存在的句子") is None
    assert _said_at(TRANSCRIPT, None, "唱頭") is None
    assert _said_at(TRANSCRIPT, "not json", "唱頭") is None
    assert _said_at("", SEGS, "唱頭") is None
    unrelated = [{"start": 0.0, "text": "aaaaaaaaaaaa"}, {"start": 5.0, "text": "bbbbbbbbbbbb"}]
    assert tt.locate(TRANSCRIPT, unrelated, 10) is None


def test_single_segment_needs_no_alignment():
    assert tt.locate("3 2 1 走", [{"start": 1.25, "end": 3.0, "text": "321走"}], 0) == 1.25


def test_find_from_a_later_position():
    text = "唱頭很重要。換唱頭的時候要小心。"
    assert tt.find_text(text, "唱頭") == 0
    assert tt.find_text(text, "唱頭", 5) == 7
    assert tt.find_text(text, "唱頭", 9) is None


def test_passage_starts_at_the_sentence_when_it_is_near():
    at = TRANSCRIPT.index("循軌力")
    assert tt.passage(TRANSCRIPT, at).startswith("首先是唱頭的挑選，然後要注意循軌力的調整。")
    assert tt.passage(TRANSCRIPT, 0) == TRANSCRIPT


def test_passage_keeps_what_was_found_in_view():
    # no sentence mark anywhere near: start after a comma or a space, and say so
    text = "一" * 40 + "，" + "二" * 10 + "循軌力" + "三" * 200
    assert tt.passage(text, text.index("循軌力")) == "…" + "二" * 10 + "循軌力" + "三" * 147
    latin = "well " * 30 + "check the tonearm again"
    assert tt.passage(latin, latin.index("tonearm")) == "…well check the tonearm again"


def test_latin_text():
    segs = [{"start": 0.0, "text": "so if it's okay with you"},
            {"start": 3.0, "text": "I'll start with the tonearm"},
            {"start": 7.0, "text": "and then the cartridge alignment"}]
    t = "So, if it's okay with you, I'll start with the tonearm. And then the cartridge alignment."
    assert _said_at(t, segs, "cartridge") == 7.0
    assert _said_at(t, segs, "TONEARM") == 3.0


# ── /api/media search wiring ─────────────────────────────────────────────────
def _seed(conn):
    rows = [
        ("/p/a.mp4", "a.mp4", TRANSCRIPT, json.dumps(SEGS)),   # semantic transcript hit
        ("/p/b.mp4", "b.mp4", TRANSCRIPT, json.dumps(SEGS)),   # semantic TAGS hit, but it is said
        ("/p/c.mp4", "c.mp4", TRANSCRIPT, json.dumps(SEGS)),   # keyword hit
        ("/p/d.mp4", "d.mp4", "循軌力 only text", None),        # keyword hit, no segments
        ("/p/e.mp4", "e.mp4", "今天天氣很好。", json.dumps(SEGS)),  # semantic TAGS hit, not said
    ]
    ids = []
    for path, fn, tr, sj in rows:
        cur = conn.execute(
            "INSERT INTO media (path, filename, transcript, segments_json, ext, lang) "
            "VALUES (?,?,?,?,?,?)", (path, fn, tr, sj, ".mp4", "zh"))
        ids.append(cur.lastrowid)
    conn.commit()
    return ids


def test_search_results_carry_match_start(fastapi_client, monkeypatch):
    with db_mod.get_conn() as conn:
        a, b, c, d, e = _seed(conn)

    def fake_search(q, n_results=10):
        return [
            {"media_id": a, "score": 0.9, "excerpt": "然後要注意循軌力的調整", "chunk_type": "transcript"},
            # What the index matched here is the tag doc, which has no time. The words
            # that were searched for are said in b all the same, and not in e.
            {"media_id": b, "score": 0.8, "excerpt": "循軌力的調整", "chunk_type": "tags"},
            {"media_id": e, "score": 0.7, "excerpt": "循軌力的調整", "chunk_type": "tags"},
        ]
    monkeypatch.setattr(vdb, "search", fake_search)

    items = fastapi_client.get("/api/media", params={"q": "循軌力", "limit": 10}).json()["items"]
    by_id = {it["id"]: it for it in items}
    for hit in (a, b, c):
        assert by_id[hit]["match_start_s"] == 9.5
        assert "循軌力的調整" in by_id[hit]["excerpt"]
        assert by_id[hit]["match_words"] == ["循軌力"]
    assert by_id[c]["match_type"] == "text"
    assert "match_start_s" not in by_id[d]            # no segments: unknown, not 0
    assert by_id[d]["excerpt"] == "循軌力 only text"
    assert "match_start_s" not in by_id[e]            # tag hit: no place in the timeline


def test_a_passage_found_by_meaning_starts_where_it_starts(fastapi_client, monkeypatch):
    with db_mod.get_conn() as conn:
        a, *_ = _seed(conn)
    monkeypatch.setattr(vdb, "search", lambda q, n_results=10: [
        {"media_id": a, "score": 0.9, "excerpt": "首先是唱頭的挑選，然後要注意循軌力的調整。最後是防滑力的設定。",
         "chunk_type": "transcript"}])

    def first(q):
        return fastapi_client.get("/api/media", params={"q": q}).json()["items"][0]
    by_meaning = first("怎麼校正唱臂")
    assert by_meaning["match_start_s"] == 4.0 and by_meaning["excerpt"].startswith("首先是唱頭的挑選")
    assert "match_words" not in by_meaning              # nobody says the query there
    # said inside that passage, later than its first words: go to the words
    assert first("防滑力")["match_start_s"] == 15.0
    # said only before it: still what was asked for
    assert first("黑膠唱盤")["match_start_s"] == 0.0


def test_a_passage_that_is_no_longer_in_the_transcript_keeps_its_text(fastapi_client, monkeypatch):
    with db_mod.get_conn() as conn:
        a, *_ = _seed(conn)
    monkeypatch.setattr(vdb, "search", lambda q, n_results=10: [
        {"media_id": a, "score": 0.9, "excerpt": "重新轉錄之前的舊句子", "chunk_type": "transcript"}])
    item = fastapi_client.get("/api/media", params={"q": "完全無關"}).json()["items"][0]
    assert item["excerpt"] == "重新轉錄之前的舊句子"
    assert "match_start_s" not in item and "match_pending" not in item


def test_time_lookup_failure_never_breaks_search(fastapi_client, monkeypatch):
    with db_mod.get_conn() as conn:
        a, *_ = _seed(conn)
    monkeypatch.setattr(vdb, "search", lambda q, n_results=10: [
        {"media_id": a, "score": 0.9, "excerpt": "循軌力", "chunk_type": "transcript"}])

    def boom(*_a, **_k):
        raise RuntimeError("bad segments")
    monkeypatch.setattr(tt, "find_text", boom)
    r = fastapi_client.get("/api/media", params={"q": "循軌力"})
    assert r.status_code == 200
    assert all("match_start_s" not in it for it in r.json()["items"])
