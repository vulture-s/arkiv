"""The Resolve plugin for another machine: the original, or a proxy that says so.

It downloaded through /api/stream, which is for playback: for footage a browser cannot
play that is a low-resolution proxy, saved under the original's name and reported as
imported. And it stored files by media id alone. Ids start over in every library, so
importing from a second one replaced a file the first project was still using.

The real plugin talks to the real app here; only the network in between is a stand-in.
"""
import email.message
import importlib
import io
import os
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

import pytest

import config
import db
from tests.test_resolve_plugin_duplicate_names import _drive, _load


ORIGINAL = b"camera original " * 20000
PROXY = b"small proxy "


class _Response(io.BytesIO):
    def __init__(self, body, headers):
        super().__init__(body)
        self.headers = email.message.Message()
        for k, v in headers:
            self.headers[k] = v


@pytest.fixture
def server(fastapi_client, tmp_path, monkeypatch):
    """The app with one indexed clip, and switches for what the plugin finds."""
    proxies = tmp_path / "proxies"
    proxies.mkdir()
    monkeypatch.setattr(config, "PROXIES_DIR", proxies)

    class Server:
        old = False         # a version without /original and without the headers
        cut_at = None       # the connection drops after this many bytes
        requests = []
        client = fastapi_client

        def clip(self, name="C0001.MOV", folder="card", codec="h264", body=ORIGINAL, mid=None):
            path = tmp_path / folder / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(body)
            with db.get_conn() as c:
                mid = c.execute("INSERT INTO media (id, path, filename, codec, size_mb) VALUES (?,?,?,?,?)",
                                (mid, str(path), name, codec, round(len(body) / 1024 / 1024, 2))).lastrowid
            return mid, path

        def add_proxy(self, mid, path):
            config.proxy_path_for(mid, db.resolve_path(str(path))).write_bytes(PROXY)

        def open_another_library(self):
            """Same server, same token, its own database."""
            tables = ("access_tokens", "access_token_scopes")
            with db.get_conn() as c:
                rows = {t: [tuple(r) for r in c.execute("SELECT * FROM " + t)] for t in tables}
            db.set_db_path(tmp_path / "second-library.db")
            db.init_db()
            with db.get_conn() as c:
                for t in tables:
                    for row in rows[t]:
                        c.execute("INSERT INTO {0} VALUES ({1})".format(t, ",".join("?" * len(row))), row)

        def urlopen(self, req, timeout=None):
            assert req.get_header("Authorization") == "Bearer test-token-not-a-secret"
            url = urlsplit(req.full_url).path
            self.requests.append(url)
            if self.old and url.endswith("/original"):
                raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
            r = fastapi_client.get(url)
            if r.status_code >= 400:
                raise urllib.error.HTTPError(url, r.status_code, r.reason_phrase, None, None)
            headers = [(k, v) for k, v in r.headers.items()
                       if not (self.old and k.lower().startswith("x-arkiv"))]
            return _Response(r.content[:self.cut_at], headers)

    s = Server()
    s.requests = []
    monkeypatch.setattr(urllib.request, "urlopen", s.urlopen)
    yield s
    db.set_db_path(None)


@pytest.fixture
def plugin(monkeypatch, tmp_path):
    mod = _load(monkeypatch, "arkiv_resolve_lan")
    monkeypatch.setattr(mod, "_DOWNLOAD_DIR", str(tmp_path / "downloads"))
    return mod


def _size(mid):
    with db.get_conn() as c:
        return c.execute("SELECT size_mb FROM media WHERE id=?", (mid,)).fetchone()[0]


# ── the endpoint ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("codec", ["h264", "prores"])
def test_the_original_is_served_whatever_a_browser_can_play(server, codec):
    mid, path = server.clip(codec=codec)
    server.add_proxy(mid, path)
    r = server.client.get("/api/media/{0}/original".format(mid))
    assert r.status_code == 200 and r.content == ORIGINAL
    assert r.headers["x-arkiv-source"] == "original"
    assert 'filename="C0001.MOV"' in r.headers["content-disposition"]


def test_no_original_is_a_404_even_when_a_proxy_exists(server):
    mid, path = server.clip()
    server.add_proxy(mid, path)
    path.rename(path.with_name("moved-away.MOV"))
    assert server.client.get("/api/media/{0}/original".format(mid)).status_code == 404
    assert server.client.get("/api/media/999999/original").status_code == 404


def test_it_needs_a_token_and_only_serves_media(server):
    mid, _ = server.clip(name="notes.txt")
    assert server.client.get("/api/media/{0}/original".format(mid)).status_code == 403
    r = server.client.get("/api/media/{0}/original".format(mid), headers={"Authorization": "Bearer nope"})
    assert r.status_code in (401, 403)


def test_playback_is_unchanged_apart_from_saying_what_it_sent(server):
    """What the plugin before this one relies on."""
    mid, path = server.clip()
    r = server.client.get("/api/stream/{0}".format(mid))
    assert (r.status_code, r.content, r.headers["x-arkiv-source"]) == (200, ORIGINAL, "original")
    server.add_proxy(mid, path)
    r = server.client.get("/api/stream/{0}".format(mid))
    assert (r.status_code, r.content, r.headers["x-arkiv-source"]) == (200, PROXY, "proxy")
    assert 'filename="C0001_proxy.mp4"' in r.headers["content-disposition"]


# ── the plugin ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("codec", ["h264", "prores"])
def test_the_plugin_downloads_the_original(server, plugin, codec):
    mid, path = server.clip(codec=codec)
    server.add_proxy(mid, path)
    proxies = []
    dest = plugin._download_media(mid, "C0001.MOV", _size(mid), proxies)
    assert Path(dest).read_bytes() == ORIGINAL
    assert os.path.basename(dest) == "C0001.MOV"
    assert proxies == []


@pytest.mark.parametrize("old", [False, True], ids=["new-server", "old-server"])
def test_a_proxy_never_carries_the_originals_name(server, plugin, old, capsys):
    mid, path = server.clip()
    server.add_proxy(mid, path)
    server.old = old
    if not old:
        path.rename(path.with_name("offline.MOV"))
    proxies = []
    dest = plugin._download_media(mid, "C0001.MOV", _size(mid), proxies)
    assert Path(dest).read_bytes() == PROXY
    assert os.path.basename(dest) == "C0001_proxy.mp4"
    assert proxies == ["C0001.MOV"]
    assert "低解析度 proxy" in capsys.readouterr().out


def test_an_old_server_that_has_the_original_still_works(server, plugin):
    mid, _ = server.clip()
    server.old = True
    proxies = []
    dest = plugin._download_media(mid, "C0001.MOV", _size(mid), proxies)
    assert Path(dest).read_bytes() == ORIGINAL
    assert os.path.basename(dest) == "C0001.MOV" and proxies == []


def test_an_old_servers_sidecar_proxy_is_told_by_its_size(server, plugin, monkeypatch):
    """Editing software gives a proxy the clip's own name."""
    mid, path = server.clip()
    sidecar = path.parent / "Proxy" / "C0001.MOV"
    sidecar.parent.mkdir()
    sidecar.write_bytes(PROXY)
    monkeypatch.setattr(importlib.import_module("routers.misc"), "editor_proxy_for", lambda *a, **k: sidecar)
    monkeypatch.setattr(importlib.import_module("codec"), "probe_codec", lambda p: "h264")
    server.old = True
    proxies = []
    dest = plugin._download_media(mid, "C0001.MOV", _size(mid), proxies)
    assert os.path.basename(dest) == "C0001_proxy.MOV" and proxies == ["C0001.MOV"]


@pytest.mark.parametrize("old", [False, True], ids=["new-server", "old-server"])
def test_another_library_does_not_replace_a_file_in_use(server, plugin, old):
    server.old = old
    mid, _ = server.clip(folder="wedding")
    first = plugin._download_media(mid, "C0001.MOV", _size(mid))

    server.open_another_library()
    server.clip(folder="concert", body=b"another shoot " * 20000, mid=mid)
    second = plugin._download_media(mid, "C0001.MOV", _size(mid))
    assert second != first
    assert Path(first).read_bytes() == ORIGINAL
    assert Path(second).read_bytes() == b"another shoot " * 20000


def test_same_file_details_in_two_libraries_are_still_two_files(server, plugin):
    """Equal size and time: only the library tells them apart."""
    mid, path = server.clip(folder="a")
    os.utime(path, (1700000000, 1700000000))
    first = plugin._download_media(mid, "C0001.MOV")
    server.open_another_library()
    _, path = server.clip(folder="b", body=ORIGINAL[::-1], mid=mid)
    os.utime(path, (1700000000, 1700000000))
    second = plugin._download_media(mid, "C0001.MOV")
    assert Path(first).read_bytes() == ORIGINAL and Path(second).read_bytes() == ORIGINAL[::-1]


def test_an_id_that_was_reused_gets_its_own_file(server, plugin):
    mid, _ = server.clip(folder="monday")
    first = plugin._download_media(mid, "C0001.MOV")
    db.delete_media(mid)
    server.clip(folder="tuesday", body=b"tuesday " * 9000, mid=mid)
    second = plugin._download_media(mid, "C0001.MOV")
    assert Path(first).read_bytes() == ORIGINAL and Path(second).read_bytes() == b"tuesday " * 9000


def test_importing_the_same_clip_again_does_not_touch_the_file(server, plugin):
    mid, _ = server.clip()
    first = plugin._download_media(mid, "C0001.MOV")
    os.utime(first, (1600000000, 1600000000))
    with open(first, "rb"):  # as Resolve has it
        assert plugin._download_media(mid, "C0001.MOV") == first
    assert os.stat(first).st_mtime == 1600000000


def test_a_dropped_connection_is_a_failure_not_a_short_clip(server, plugin, tmp_path):
    mid, _ = server.clip()
    server.cut_at = 1000
    assert plugin._download_media(mid, "C0001.MOV") is None
    assert [f for _, _, fs in os.walk(str(tmp_path / "downloads")) for f in fs] == []


def test_the_window_says_how_many_are_proxies(monkeypatch, plugin):
    win, resolve = _drive(monkeypatch, plugin)

    def download(mid, filename, size_mb=None, proxies=None):
        if mid == 22:
            proxies.append(filename)
        return "/downloads/{0}/{1}".format(mid, filename)

    monkeypatch.setattr(plugin, "_download_media", download)
    win.tree.selected = {"r0": win.tree.rows[0]}
    win.On.ImportBtn.Clicked(None)
    assert "proxy" not in win.Find("StatusLabel").Text
    win.tree.selected = {"r0": win.tree.rows[0], "r1": win.tree.rows[1]}
    win.On.ImportBtn.Clicked(None)
    assert "已匯入 2 支素材，其中 1 支僅有低解析度 proxy" in win.Find("StatusLabel").Text
