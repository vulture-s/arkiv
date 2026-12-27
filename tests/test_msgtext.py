"""A reason found below the routers still reaches the page in both languages.

A folder that cannot be allowed, a setting out of range, a damaged correction dictionary:
these are found in plain Python and used to arrive as finished sentences, in Chinese on an
English page or (the watched folders and the numbers) in English on a Chinese page.
"""
import json
import re
from pathlib import Path

import pytest

import config
import corrections
import settings
from apimsg import ApiError, error_from, text_fields
from msgtext import Text

ROOT = Path(__file__).resolve().parent.parent
KNOWN = json.loads((ROOT / "frontend/src/lib/i18n/backend-keys.json").read_text(encoding="utf-8"))["keys"]
CJK = re.compile(r"[\u3400-\u9fff]")


def _in_both(body, field):
    """The Chinese sentence, its template (which the page translates) and the values agree."""
    assert CJK.search(body[field])
    assert body[field + "_key"] in KNOWN
    assert body[field] == body[field + "_key"].format(**body[field + "_params"])


def test_a_text_is_an_ordinary_sentence_that_knows_its_template():
    text = Text("找不到 {path}", path=Path("a"))
    assert text == "找不到 a" and isinstance(text, str) and bool(text)
    assert (text.key, text.params) == ("找不到 {path}", {"path": "a"})
    assert Text("只有 {n} 個", n=3).params == {"n": 3}


def test_an_error_with_a_text_keeps_the_template_and_any_other_stays_as_it_was():
    err = error_from(422, ValueError(Text("「{name}」必須是整數", ("name",), name="連接埠")))
    assert isinstance(err, ApiError)
    assert (err.status_code, err.detail, err.key, err.params, err.tr_params) == (
        422, "「連接埠」必須是整數", "「{name}」必須是整數", {"name": "連接埠"}, ["name"])
    plain = error_from(400, ValueError("boom"))
    assert not isinstance(plain, ApiError)
    assert (plain.status_code, plain.detail) == (400, "boom")


def test_a_body_carries_the_template_only_when_there_is_one():
    assert text_fields("load_error", None) == {"load_error": None}
    assert text_fields("load_error", "x") == {"load_error": "x"}
    assert text_fields("load_error", Text("無法讀取 {p}", p="a")) == {
        "load_error": "無法讀取 a", "load_error_key": "無法讀取 {p}", "load_error_params": {"p": "a"}}


def _setting(**want):
    return next(k for k, s in settings.SETTINGS_SCHEMA.items()
                if s.get("editable", True) and all(s.get(a) is not None if b is ... else s.get(a) == b
                                                   for a, b in want.items()))


NUMBER = _setting(type="int", min=..., max=...)
FOLDERS = [k for k, s in settings.SETTINGS_SCHEMA.items() if s.get("validate") is not None]


@pytest.mark.parametrize("key,value", [
    (NUMBER, "many"),
    (NUMBER, settings.SETTINGS_SCHEMA[NUMBER]["min"] - 1),
    (NUMBER, settings.SETTINGS_SCHEMA[NUMBER]["max"] + 1),
] + [(key, value) for key in FOLDERS for value in ("Movies/inbox", "/")])
def test_a_refused_setting_says_why_in_both_languages(fastapi_client, key, value):
    r = fastapi_client.put("/api/settings", json={"values": {key: value}})
    assert r.status_code == 422, r.text
    _in_both(r.json(), "detail")


def test_there_are_two_lists_of_folders_to_check():
    assert len(FOLDERS) == 2


def test_a_damaged_dictionary_and_a_refused_rule_say_why_in_both_languages(
        tmp_path, monkeypatch, fastapi_client):
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    (tmp_path / ".arkiv").mkdir(exist_ok=True)
    path = corrections.corrections_path()
    rule = {"from": "a", "to": "b"}
    for damaged in ("{ not json", '{"other": 1}'):
        path.write_text(damaged, encoding="utf-8")
        _in_both(fastapi_client.get("/api/corrections").json(), "load_error")
        refused = fastapi_client.post("/api/corrections/learn", json={"rule": rule})
        assert refused.status_code == 400
        _in_both(refused.json(), "detail")
    path.write_text('{"version": 1, "rules": []}', encoding="utf-8")
    for bad in ({"from": "", "to": "x"}, {"from": "x", "to": "x"}):
        refused = fastapi_client.post("/api/corrections/learn", json={"rule": bad})
        assert refused.status_code == 400
        _in_both(refused.json(), "detail")
