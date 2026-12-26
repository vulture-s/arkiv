"""One sentence of what the vision model saw: which one a card shows, which one a
search result shows, and where in the clip that is (framelines.py, /api/media,
/api/media/match-lines, /api/collections)."""
import pathlib
import re

import pytest

import db as db_mod
import framelines as fl
import vectordb as vdb


def _line(t, text, tags=""):
    return fl.Line(t, text, tags, None)


# ── which sentences count ────────────────────────────────────────────────────
def test_framelines_is_a_leaf_module():
    src = (pathlib.Path(__file__).resolve().parent.parent / "framelines.py").read_text(encoding="utf-8")
    assert not re.search(r"^\s*(import|from)\s+(server|routers)\b", src, re.M)


@pytest.mark.parametrize("stored, shown", [
    ("一名男子站在橋上。", "一名男子站在橋上。"),
    ("  A man on a bridge ", "A man on a bridge"),
    ("[skipped: unusable frame]", ""),    # vision.py's placeholder for a black frame
    ("{", ""), ("{}", ""), ("", ""), (None, ""),
])
def test_only_real_sentences_are_shown(stored, shown):
    assert fl.readable(stored) == shown


def test_the_placeholder_is_the_one_vision_writes():
    src = (pathlib.Path(__file__).resolve().parent.parent / "vision.py").read_text(encoding="utf-8")
    assert "[skipped: unusable frame]" in src


def test_card_line_is_about_the_picture_on_the_card():
    # the poster of a 12 s clip is taken at 6 s
    lines = [_line(2.0, "開頭"), _line(5.5, "中間"), _line(9.0, "結尾")]
    assert fl.card_line(lines, 12.0) == "中間"
    assert fl.card_line(lines, None) == "開頭"
    assert fl.card_line([], 12.0) is None


# ── by words ─────────────────────────────────────────────────────────────────
LINES = [
    _line(1.0, "一名白髮男子在橋上走路。", "人物 橋"),
    _line(3.0, "一名年輕男子戴著眼罩。", "人物 特寫"),
    _line(5.0, "Two robots cross a street, one wears a scarf.", "robot"),
]


@pytest.mark.parametrize("query, t, score, words", [
    ("眼罩", 3.0, 1.0, ["眼罩"]),
    ("特寫", 3.0, 1.0, []),                 # in the frame's tags, not in the sentence
    ("男子", 1.0, 1.0, ["男子"]),           # in two sentences: the earlier one
    ("橋上的男子", 1.0, 1.0, ["橋", "男子"]),
    ("ROBOT", 5.0, 1.0, ["robot"]),
    ("robot dog", 5.0, 5 / 8, ["robot"]),
])
def test_the_sentence_that_shares_the_words(query, t, score, words):
    found = fl.words_match(query, LINES)
    assert (found.line.t, found.words) == (t, words)
    assert found.score == pytest.approx(score)


def test_a_latin_word_inside_chinese_text():
    lines = [_line(1.0, "一名男子手持iPhone拍攝。"), _line(2.0, "一台RED攝影機")]
    assert fl.words_match("iphone", lines).line.t == 1.0
    assert fl.words_match("red", lines).line.t == 2.0
    assert fl.words_match("phone", lines) is None


@pytest.mark.parametrize("query", ["海豚", "car", "", "  ", "的", "the", "!?"])
def test_no_sentence_shares_a_word(query):
    assert fl.words_match(query, LINES) is None    # "car" is not in "scarf"


def test_a_weak_overlap_does_not_decide():
    # 1 of 3 pairs: "looking at the camera" must not pick "back to the camera"
    found = fl.words_match("女生看著鏡頭", [_line(2.0, "一名女子背對鏡頭。")])
    assert found.score < fl.WORDS_DECIDE


# ── by meaning ───────────────────────────────────────────────────────────────
@pytest.fixture
def embeddings(monkeypatch):
    """Two dimensions, outdoors and indoors; keeps what it was asked for."""
    asked = []

    def embed_batch(texts):
        asked.append(list(texts))
        return [[3.0, 0.1] if any(w in t for w in ("戶外", "樹", "海")) else [0.1, 3.0] for t in texts]
    monkeypatch.setattr(vdb, "embed_batch", embed_batch)
    fl._vectors.clear()
    yield asked
    fl._vectors.clear()


def test_the_sentence_nearest_in_meaning(embeddings):
    a, b = _line(1.0, "一間廚房。"), _line(4.0, "一排樹。")
    assert fl.closest_lines("戶外", {7: [a, b], 8: [a]}) == {7: b, 8: a}
    assert fl.closest_lines("戶外", {}) == {}


def test_a_sentence_is_embedded_once(embeddings, monkeypatch):
    lines = {7: [_line(1.0, "一間廚房。"), _line(4.0, "一排樹。")]}
    fl.closest_lines("戶外", lines)
    fl.closest_lines("戶外", lines)
    fl.closest_lines("海", lines)
    assert embeddings == [["戶外", "一間廚房。", "一排樹。"], ["海"]]
    monkeypatch.setattr(vdb, "EMBED_MODEL", "another-model")    # its vectors are not comparable
    fl.closest_lines("海", lines)
    assert embeddings[-1] == ["海", "一間廚房。", "一排樹。"]


def test_with_a_time_limit_a_clip_is_compared_whole_or_not_at_all(embeddings, monkeypatch):
    monkeypatch.setattr(fl, "_STEP", 3)
    short = [_line(1.0, "一間廚房。"), _line(4.0, "一排樹。")]
    talk = [_line(float(i), "第 {0} 句".format(i)) for i in range(4)]
    clips = {1: short, 2: talk}
    assert fl.closest_lines("戶外", clips, seconds=0) == {1: short[1]}    # the first request always goes out
    assert embeddings == [["戶外", "一間廚房。", "一排樹。"]]
    assert set(fl.closest_lines("戶外", clips, seconds=0)) == {1}         # three of the talk's four: no answer yet
    assert set(fl.closest_lines("戶外", clips, seconds=0)) == {1, 2}      # what was embedded is kept
    assert sum(map(len, embeddings)) == 1 + 2 + 4
    fl._vectors.clear()
    assert set(fl.closest_lines("戶外", clips, seconds=60)) == {1, 2}


def test_the_cache_is_bounded(embeddings, monkeypatch):
    monkeypatch.setattr(fl, "_VECTORS_MAX", 3)
    fl.closest_lines("戶外", {1: [_line(i, "第 {0} 棵樹".format(i)) for i in range(9)]})
    assert len(fl._vectors) == 3


# ── the API ──────────────────────────────────────────────────────────────────
def _clip(conn, name, frames=(), ext=".mp4", duration=12.0, manual=()):
    mid = conn.execute(
        "INSERT INTO media (path, filename, ext, duration_s, thumbnail_path) VALUES (?,?,?,?,?)",
        ("/p/" + name, name, ext, duration, "thumbs/{0}.jpg".format(name))).lastrowid
    for i, (t, text, tags) in enumerate(frames):
        conn.execute(
            "INSERT INTO frames (media_id, frame_index, timestamp_s, thumbnail_path, description, tags) "
            "VALUES (?,?,?,?,?,?)", (mid, i, t, "/somewhere/else/{0}_{1}.jpg".format(name, i), text, tags))
    for tag in manual:
        conn.execute("INSERT INTO tags (media_id, name, source) VALUES (?,?,'manual')", (mid, tag))
    conn.commit()
    return mid


BRIDGE = [(2.0, "一名白髮男子站在橋上。", "人物,橋"), (6.0, "[skipped: unusable frame]", ""),
          (7.0, "兩人在樹下說話。", "樹,對話"), (10.0, "河邊的船。", "船")]


@pytest.fixture
def library(fastapi_client, monkeypatch):
    with db_mod.get_conn() as conn:
        ids = {
            "bridge": _clip(conn, "C0001.mp4", BRIDGE),
            "bare": _clip(conn, "C0002.mp4"),
            "photo": _clip(conn, "P0003.jpg", [(0.0, "一名男子的眼罩特寫。", "特寫")], ext=".jpg", duration=0),
            "tagged": _clip(conn, "C0004.mp4", BRIDGE, manual=("片頭",)),
        }
    monkeypatch.setattr(vdb, "search", lambda q, n_results=10: [
        {"media_id": m, "score": 0.9, "excerpt": "[x.mp4] 標籤 標籤", "chunk_type": "tags"}
        for m in ids.values()])

    def search(q):
        body = fastapi_client.get("/api/media", params={"q": q})
        assert body.status_code == 200
        return {name: next(it for it in body.json()["items"] if it["id"] == mid)
                for name, mid in ids.items()}
    return ids, search


def test_every_list_carries_the_card_sentence(fastapi_client, library):
    ids, _ = library
    wanted = {ids["bridge"]: "兩人在樹下說話。", ids["photo"]: "一名男子的眼罩特寫。", ids["bare"]: None}
    plain = fastapi_client.get("/api/media").json()["items"]
    picked = fastapi_client.get("/api/media", params={"ids": ",".join(map(str, wanted))}).json()["items"]
    collected = [it for c in fastapi_client.get("/api/collections").json()["collections"] for it in c["items"]]
    for items in (plain, picked, collected):
        assert {it["id"]: it.get("description") for it in items if it["id"] in wanted} == wanted
    # the clip by itself says the same, for a link that opens one outside the list
    alone = {mid: fastapi_client.get("/api/media/{0}".format(mid)).json() for mid in wanted}
    assert {mid: rec.get("description") for mid, rec in alone.items()} == wanted
    # never analysed: no field at all, not an empty one
    assert "description" not in next(it for it in plain if it["id"] == ids["bare"])


def test_a_result_shows_the_sentence_with_the_words_and_its_time(library):
    _, search = library
    hit = search("白髮男子")["bridge"]
    assert hit["excerpt"] == "一名白髮男子站在橋上。" and hit["match_words"] == ["白髮男子"]
    assert hit["match_start_s"] == 2.0
    assert hit["match_thumbnail_path"] == "C0001.mp4_0.jpg"    # never the folder it is in
    assert "match_pending" not in hit
    assert hit["description"] == "兩人在樹下說話。"             # the card keeps its own


def test_a_still_has_a_sentence_but_no_time(library):
    _, search = library
    for q in ("眼罩", "戴著海盜裝扮的人"):
        hit = search(q)["photo"]
        assert hit["excerpt"] == "一名男子的眼罩特寫。" and hit["match_thumbnail_path"]
        assert "match_start_s" not in hit and "match_pending" not in hit


def test_a_result_found_by_meaning_is_marked_for_the_page_to_ask(library):
    _, search = library
    hits = search("戶外")
    assert hits["bridge"]["match_pending"] is True
    assert hits["bridge"]["excerpt"] == "兩人在樹下說話。"      # what the card says, until then
    assert "match_start_s" not in hits["bridge"]
    # nothing to ask: no sentences
    assert "match_pending" not in hits["bare"] and "match_start_s" not in hits["bare"]


def test_a_name_or_a_typed_tag_is_not_a_place_in_the_clip(library):
    _, search = library
    for q, name in (("c0001", "bridge"), ("片頭", "tagged")):
        hit = search(q)[name]
        assert "match_pending" not in hit and "match_start_s" not in hit


def test_filters_alone_have_no_match(fastapi_client, library):
    ids, _ = library
    items = fastapi_client.get("/api/media", params={"q": "tag:片頭"}).json()["items"]
    assert [it["id"] for it in items] == [ids["tagged"]]
    assert items[0]["description"] == "兩人在樹下說話。"
    assert not {"match_pending", "match_start_s", "match_words"} & set(items[0])


def test_match_lines_answers_for_the_marked_results(fastapi_client, library, embeddings):
    ids, _ = library
    asked = {"q": "戶外", "ids": "{0},{1},{2},99999".format(ids["bridge"], ids["bare"], ids["photo"])}
    body = fastapi_client.get("/api/media/match-lines", params=asked)
    assert body.status_code == 200
    assert body.json() == {"items": [
        {"id": ids["bridge"], "excerpt": "兩人在樹下說話。", "match_start_s": 7.0,
         "match_thumbnail_path": "C0001.mp4_2.jpg"},
        {"id": ids["photo"], "excerpt": "一名男子的眼罩特寫。", "match_thumbnail_path": "P0003.jpg_0.jpg"},
    ]}
    # the filters in the search box are not part of what is asked
    fastapi_client.get("/api/media/match-lines", params=dict(asked, q="tag:片頭 海"))
    assert embeddings[-1] == ["海"]


def test_match_lines_takes_eight_clips_at_most(fastapi_client, embeddings):
    with db_mod.get_conn() as conn:
        many = [_clip(conn, "M{0}.mp4".format(i), [(1.0, "樹 {0}".format(i), "")]) for i in range(10)]
    body = fastapi_client.get("/api/media/match-lines", params={"q": "海", "ids": ",".join(map(str, many))})
    assert [it["id"] for it in body.json()["items"]] == many[:8]


def test_match_lines_without_an_embedding_service(fastapi_client, library, monkeypatch):
    ids, _ = library

    def down(_texts):
        raise ConnectionError("no embedding service")
    monkeypatch.setattr(vdb, "embed_batch", down)
    fl._vectors.clear()
    body = fastapi_client.get("/api/media/match-lines", params={"q": "戶外", "ids": str(ids["bridge"])})
    assert body.status_code == 200 and body.json() == {"items": [], "search_degraded": True}
