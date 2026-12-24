"""The desktop app remembers language, theme, scale… between launches (ui_prefs.py).

Every launch is a new port, so the page's localStorage is always empty there. The
shell names a file, the backend writes the page's choices into it and puts them back
into index.html. Without the file (a plain server) none of this happens.
"""
import html
import json
import re
from pathlib import Path

import pytest

import ui_prefs

ROOT = Path(__file__).resolve().parent.parent
SPA = "<!doctype html>\n<html>\n  <head>\n    <title>arkiv</title>\n  </head>\n  <body></body>\n</html>"
META = re.compile(r'<meta name="arkiv-ui-prefs" content="([^"]*)">')


@pytest.fixture
def prefs_file(tmp_path, monkeypatch):
    f = tmp_path / "data" / "ui-prefs.json"   # the folder does not exist yet either
    monkeypatch.setenv("ARKIV_UI_PREFS", str(f))
    return f


@pytest.fixture
def page(fastapi_client, server_module, tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text(SPA, encoding="utf-8")
    monkeypatch.setattr(server_module, "FRONTEND_DIST", dist)

    def _get():
        r = fastapi_client.get("/")
        m = META.search(r.text)
        return r.text, json.loads(html.unescape(m.group(1))) if m else None
    return _get


def _put(client, prefs):
    return client.put("/api/ui-prefs", json={"prefs": prefs})


def test_a_choice_is_in_the_page_on_the_next_start(fastapi_client, page, prefs_file):
    assert page()[1] == {}   # present but empty: the page knows where to send changes
    assert _put(fastapi_client, {"arkiv.locale": "en"}).status_code == 200
    assert _put(fastapi_client, {"arkiv.theme": "light"}).status_code == 200
    text, prefs = page()
    assert prefs == {"arkiv.locale": "en", "arkiv.theme": "light"}
    assert text.index("<head>") < text.index("arkiv-ui-prefs") < text.index("</head>")
    # a second backend (the next launch, another library) reads the same file
    assert ui_prefs.load() == prefs
    assert [p.name for p in prefs_file.parent.iterdir()] == ["ui-prefs.json"]   # no .tmp left


def test_a_value_cannot_break_out_of_the_page(fastapi_client, page, prefs_file):
    nasty = '"><script>alert(1)</script>'
    assert _put(fastapi_client, {"arkiv.panels": nasty}).status_code == 200
    text, prefs = page()
    assert prefs["arkiv.panels"] == nasty
    assert "<script" not in text


@pytest.mark.parametrize("bad", [
    {"arkiv_token": "secret"},          # the access token has another name, on purpose
    {"theme": "light"},
    {"arkiv.theme": "x" * 201},
    {"arkiv.theme": "light", "other": "x"},   # one bad entry refuses the whole request
])
def test_only_preferences_are_stored(fastapi_client, page, prefs_file, bad):
    assert _put(fastapi_client, bad).status_code == 422
    assert not prefs_file.exists()


@pytest.mark.parametrize("content", ["", "{broken", "[1, 2]", '{"arkiv.theme": 3, "arkiv_token": "secret"}'])
def test_a_damaged_file_means_defaults_and_is_repaired(fastapi_client, page, prefs_file, content):
    prefs_file.parent.mkdir()
    prefs_file.write_text(content, encoding="utf-8")
    text, prefs = page()
    assert prefs == {} and "secret" not in text
    assert _put(fastapi_client, {"arkiv.theme": "light"}).status_code == 200
    assert page()[1] == {"arkiv.theme": "light"}


def test_a_plain_server_stores_nothing(fastapi_client, page, monkeypatch):
    monkeypatch.delenv("ARKIV_UI_PREFS", raising=False)
    text, prefs = page()
    assert prefs is None and text == SPA
    assert _put(fastapi_client, {"arkiv.theme": "light"}).status_code == 422


def test_writing_needs_the_admin_scope(server_module, prefs_file):
    import admin
    from starlette.testclient import TestClient

    raw = admin.create_token(name="reader", scopes=["videos_read"])["raw_token"]
    c = TestClient(server_module.app, client=("10.1.1.1", 40000), headers={"Authorization": "Bearer " + raw})
    assert _put(c, {"arkiv.theme": "light"}).status_code == 403
    assert not prefs_file.exists()


# ── the two ends this module cannot see ──────────────────────────────────────
def test_the_shell_names_the_file_for_every_backend_it_starts():
    src = (ROOT / "src-tauri" / "src" / "main.rs").read_text(encoding="utf-8")
    spawn = src.split("fn spawn_backend", 1)[1].split("\nfn ", 1)[0]
    assert '"ARKIV_UI_PREFS", &spec.ui_prefs' in spawn
    # in the app's own folder, not inside one library
    assert 'state_file.with_file_name("ui-prefs.json")' in src


def test_the_real_index_html_has_the_place_it_goes_into():
    source = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert source.count("<head>") == 1


def test_no_other_file_in_the_interface_uses_localstorage_for_preferences():
    """A preference that goes straight to localStorage is forgotten by the desktop app
    at every start. api.js keeps the access token there, which the app does not use."""
    src = ROOT / "frontend" / "src"
    users = {
        p.relative_to(src).as_posix()
        for p in src.rglob("*") if p.suffix in (".js", ".svelte")
        and re.search(r"\blocalStorage\s*\.", p.read_text(encoding="utf-8"))
    }
    assert users == {"lib/prefStore.js", "lib/api.js"}
