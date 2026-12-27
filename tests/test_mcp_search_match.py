"""Over MCP: which sentence of a clip a search matched and when that is, and where the
file is on this computer (only when the user switched that on).

Real tmp DB (not mocks): sentences, times and typed tags come from rows. The vector
index and the embedding service are the only fakes.
"""
import json
import os
import pathlib
import re
import sqlite3

import pytest

pytest.importorskip("mcp")

import config
import db
import framelines as fl
import mcp_server as m
import search_match
import settings
import vectordb as vdb

_ROOT = pathlib.Path(__file__).resolve().parent.parent

BRIDGE = [(2.0, "一名白髮男子站在橋上。"), (6.0, "[skipped: unusable frame]"),
          (7.0, "兩人在樹下說話。"), (10.0, "河邊的船。")]
SPEECH = [(0.0, 3.0, "大家好歡迎收看。"), (3.0, 8.5, "今天要講的是防水測試。")]


def _clip(name, frames=(), speech=(), ext=".mp4", duration=12.0, manual=(), path=None):
    with db.get_conn() as conn:
        mid = conn.execute(
            "INSERT INTO media (path, filename, ext, duration_s, transcript, segments_json, processed_at) "
            "VALUES (?,?,?,?,?,?,'2026-12-25T00:00:00')",
            (path or "media-in/" + name, name, ext, duration, "".join(t for _, _, t in speech),
             json.dumps([{"start": a, "end": b, "text": t} for a, b, t in speech]))).lastrowid
        for i, (t, text) in enumerate(frames):
            conn.execute(
                "INSERT INTO frames (media_id, frame_index, timestamp_s, thumbnail_path, description) "
                "VALUES (?,?,?,?,?)", (mid, i, t, "/somewhere/else/{0}_{1}.jpg".format(name, i), text))
        for tag in manual:
            conn.execute("INSERT INTO tags (media_id, name, source) VALUES (?,?,'manual')", (mid, tag))
        conn.commit()
    return mid


@pytest.fixture
def library(tmp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(m, "_DB_READY", True)
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    ids = {
        "bridge": _clip("C0001.mp4", BRIDGE, manual=("片頭",)),
        "talk": _clip("C0002.mp4", speech=SPEECH),
        "photo": _clip("P0003.jpg", [(0.0, "一名男子的眼罩特寫。")], ext=".jpg", duration=0),
        "bare": _clip("C0004.mp4"),
    }
    monkeypatch.setattr(vdb, "search", lambda q, n_results=10: [
        {"media_id": i, "score": 0.9, "excerpt": "[x] 標籤 標籤", "chunk_type": "tags"} for i in ids.values()])

    def embed_batch(texts):
        return [[3.0, 0.1] if any(w in t for w in ("戶外", "樹", "海")) else [0.1, 3.0] for t in texts]
    monkeypatch.setattr(vdb, "embed_batch", embed_batch)
    fl._vectors.clear()
    yield ids
    fl._vectors.clear()


def _search(q, ids, **kw):
    found = {i["id"]: i for i in m.search_media_impl(q, 20, **kw)}
    return {name: found[mid] for name, mid in ids.items() if mid in found}


def _match(item):
    return tuple(item.get(k) for k in ("excerpt", "excerpt_source", "match_start_s", "match_words"))


# ── one implementation ───────────────────────────────────────────────────────
def test_the_app_and_the_mcp_server_share_one_answer():
    src = (_ROOT / "search_match.py").read_text(encoding="utf-8")
    assert not re.search(r"^\s*(import|from)\s+(server|routers|fastapi|apierrors)\b", src, re.M), "a leaf module"
    for name in ("routers/media.py", "mcp_server.py"):
        src = (_ROOT / name).read_text(encoding="utf-8")
        assert "search_match.attach_matches(" in src and "search_match.nearest_matches(" in src
        # mcp_server has its own _attach_matches: what it does with the answer, not how to get it
        assert not re.search(r"^def _?(spoken_matches|frame_match|nearest_matches)\b", src, re.M)


# ── the sentence and its time ────────────────────────────────────────────────
def test_words_the_vision_model_wrote(library):
    hit = _search("白髮男子", library)["bridge"]
    assert _match(hit) == ("一名白髮男子站在橋上。", "vision", 2.0, ["白髮男子"])
    # nothing that only the app needs, and no picture's folder
    assert set(hit) <= {"id", "filename", "duration_s", "path", "score", "tags", "lang", "size_mb",
                        "rating", "created_at", "excerpt", "excerpt_source", "match_start_s", "match_words"}


def test_words_somebody_said(library):
    text, source, t, words = _match(_search("防水測試", library)["talk"])
    assert "防水測試" in text and (source, t, words) == ("transcript", 3.0, ["防水測試"])


def test_found_by_meaning_has_the_nearest_sentence_and_no_words(library):
    hits = _search("戶外", library)
    assert _match(hits["bridge"]) == ("兩人在樹下說話。", "vision", 7.0, None)
    # never analysed: what the index gave, and no claim about where it is from
    assert _match(hits["bare"]) == ("[x] 標籤 標籤", None, None, None)


def test_a_still_a_name_and_a_typed_tag_have_no_time(library):
    assert _match(_search("眼罩", library)["photo"]) == ("一名男子的眼罩特寫。", "vision", None, ["眼罩"])
    for q in ("c0001", "片頭"):
        assert "match_start_s" not in _search(q, library)["bridge"]


def test_without_a_vector_index_the_words_still_have_a_time(library, monkeypatch):
    def down(*_a, **_k):
        raise RuntimeError("no index")
    monkeypatch.setattr(vdb, "search", down)
    hits = _search("防水測試", library)
    assert list(hits) == ["talk"] and hits["talk"]["match_start_s"] == 3.0


def test_the_results_survive_a_failed_lookup(library, monkeypatch):
    def down(*_a, **_k):
        raise ConnectionError("no embedding service")
    monkeypatch.setattr(vdb, "embed_batch", down)
    hits = _search("戶外", library)
    assert len(hits) == 4 and _match(hits["bridge"]) == ("兩人在樹下說話。", "vision", None, None)
    monkeypatch.setattr(search_match, "attach_matches", down)
    assert _match(_search("戶外", library)["bridge"]) == ("[x] 標籤 標籤", None, None, None)


def test_a_long_clip_cannot_use_up_the_time_of_the_others(library, monkeypatch):
    talk = _clip("T0009.mp4", [(float(i), "第 {0} 句".format(i)) for i in range(6)], duration=3600)
    monkeypatch.setattr(vdb, "search", lambda q, n_results=10: [
        {"media_id": i, "score": 0.9, "excerpt": "x", "chunk_type": "tags"} for i in (talk, library["bridge"])])
    monkeypatch.setattr(m, "_NEAREST_SECONDS", 0)      # one request to the embedding service per search
    monkeypatch.setattr(m, "_LONG_CLIP", 5)
    monkeypatch.setattr(fl, "_STEP", 4)                # the query and the three sentences of the short clip
    both = dict(library, talk=talk)
    first = _search("戶外", both)
    assert first["bridge"]["match_start_s"] == 7.0
    assert _match(first["talk"]) == ("第 5 句", "vision", None, None)     # the card's sentence, no time
    _search("戶外", both)
    assert "match_start_s" in _search("戶外", both)["talk"], "each search gets further"


# ── where the file is ────────────────────────────────────────────────────────
def _answers():
    """Everything the four tools that name a file say, as an agent receives it."""
    return "\n".join([m.search_media("白髮男子"), m.search_media("tag:片頭"), m.get_media(1),
                      m.list_recent(), m.export_project()])


@pytest.fixture
def switched_on(library):
    settings.put({"mcp.full_paths": True})
    return library


def test_relative_by_default(library, tmp_path, monkeypatch):
    monkeypatch.setattr(m, "_STDIO", True)
    assert settings.mcp_full_paths() is False
    text = _answers()
    assert "media-in/C0001.mp4" in text
    assert "full_path" not in text and str(tmp_path) not in text


def test_switched_on_every_file_says_where_it_is(switched_on, tmp_path, monkeypatch):
    monkeypatch.setattr(m, "_STDIO", True)
    where = os.path.join(os.path.realpath(str(tmp_path)), "media-in", "C0001.mp4")
    records = [json.loads(m.search_media("白髮男子")), json.loads(m.search_media("tag:片頭")),
               [json.loads(m.get_media(1))], json.loads(m.list_recent()),
               json.loads(m.export_project())["items"]]
    for found in records:
        rec = next(r for r in found if r["id"] == switched_on["bridge"])
        assert rec["path"] == "media-in/C0001.mp4", "the relative one stays"
        assert os.path.realpath(rec["full_path"]) == where
    # the file, not the pictures arkiv made of it
    assert "/somewhere/else" not in _answers() + m.get_scenes(1)


def test_the_network_never_gets_it(switched_on, tmp_path):
    """mcp_http_server serves these tools without going through main()."""
    assert m._STDIO is False
    text = _answers()
    assert "full_path" not in text and str(tmp_path) not in text
    src = (_ROOT / "mcp_server.py").read_text(encoding="utf-8")
    assert src.count("_STDIO = True") == 1 and "_STDIO = True" in src[src.index("\ndef main("):]
    http = (_ROOT / "mcp_http_server.py").read_text(encoding="utf-8")
    assert "mcp_server.main" not in http and "_STDIO" not in http


def test_main_is_what_makes_it_local(monkeypatch):
    monkeypatch.setattr(m, "_STDIO", False)
    monkeypatch.setattr(m, "_prewarm_vectordb", lambda: None)
    seen = []
    monkeypatch.setattr(m.mcp, "run", lambda: seen.append(m._STDIO))
    m.main()
    assert seen == [True]


def test_a_row_outside_the_library(switched_on, monkeypatch):
    monkeypatch.setattr(m, "_STDIO", True)
    out = json.loads(m.get_media(_clip("x.mp4", path="../../x.mp4")))
    assert "full_path" not in out                       # climbs out of the library: refused
    moved = json.loads(m.get_media(_clip("y.mp4", path="/Volumes/CARD/y.mp4")))
    assert moved["path"] == "y.mp4"                     # an old absolute row: still never in `path`
    assert moved["full_path"] == "/Volumes/CARD/y.mp4"


def test_off_when_the_setting_cannot_be_read(library, monkeypatch):
    monkeypatch.setattr(m, "_STDIO", True)

    def no_table(*_a):
        raise sqlite3.OperationalError("no such table: settings")
    monkeypatch.setattr(settings, "mcp_full_paths", no_table)
    assert m._full_paths() is False and "full_path" not in m.get_media(1)
