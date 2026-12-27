"""The opt-in check for a newer release (Settings → System).

The privacy page promises: off by default, off = no connection, on = at most one
question a day that carries nothing about the user. These tests are that promise.
"""
import json
from pathlib import Path
from urllib.parse import urlparse

import pytest
import requests

import update_check

ROOT = Path(__file__).resolve().parent.parent


class _Answer:
    def __init__(self, body, status=200):
        self.status_code, self._body = status, body

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


@pytest.fixture(autouse=True)
def state_file(tmp_path, monkeypatch):
    path = tmp_path / "update.json"
    monkeypatch.setenv("ARKIV_UPDATE_STATE", str(path))
    monkeypatch.setattr(update_check.config, "VERSION", "1.11.0")
    return path


@pytest.fixture
def github(monkeypatch):
    """Stands in for GitHub: counts the questions, gives the answer it is told to."""
    class Fake:
        calls = 0
        answer = _Answer({"tag_name": "v1.12.0"})

        def get(self, *a, **kw):
            Fake.calls += 1
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

    fake = Fake()
    Fake.calls = 0
    monkeypatch.setattr(update_check.requests, "get", fake.get)
    return fake


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        now = 1_800_000_000

    monkeypatch.setattr(update_check.time, "time", lambda: Clock.now)
    return Clock


def test_off_by_default_and_off_never_connects(fastapi_client, github, state_file):
    got = fastapi_client.get("/api/update-check").json()
    assert got == {"enabled": False, "current": "1.11.0", "latest": None,
                   "newer": False, "checked_at": None, "failed": False}
    update_check.refresh(force=True)
    assert github.calls == 0
    assert not state_file.exists(), "looking at the switch must not create the file"


@pytest.mark.parametrize("content", ["", "not json", "[]", '{"enabled": "yes"}', '{"enabled": 1}'])
def test_an_unreadable_file_means_off(github, state_file, content):
    state_file.write_text(content, encoding="utf-8")
    assert update_check.refresh()["enabled"] is False
    assert github.calls == 0


def test_on_asks_once_a_day(fastapi_client, github, clock):
    got = fastapi_client.post("/api/update-check", json={"enabled": True}).json()
    assert (got["enabled"], got["latest"], got["newer"], got["failed"]) == (True, "1.12.0", True, False)
    assert got["checked_at"] == clock.now and github.calls == 1

    clock.now += update_check.FRESH_S - 1
    fastapi_client.get("/api/update-check")
    assert github.calls == 1
    clock.now += 1
    fastapi_client.get("/api/update-check")
    assert github.calls == 2


def test_off_again_stops_and_forgets(fastapi_client, github, clock, state_file):
    fastapi_client.post("/api/update-check", json={"enabled": True})
    got = fastapi_client.post("/api/update-check", json={"enabled": False}).json()
    assert (got["enabled"], got["latest"], got["newer"]) == (False, None, False)
    clock.now += 10 * update_check.FRESH_S
    fastapi_client.get("/api/update-check")
    assert github.calls == 1
    assert json.loads(state_file.read_text(encoding="utf-8")) == {"enabled": False}


def test_a_failed_try_keeps_the_last_answer_and_waits_an_hour(github, clock):
    update_check.set_enabled(True)
    update_check.refresh()
    first = clock.now
    clock.now += update_check.FRESH_S
    github.answer = requests.ConnectionError("offline")
    got = update_check.refresh()
    assert (got["failed"], got["latest"], got["checked_at"]) == (True, "1.12.0", first)
    calls = github.calls
    clock.now += update_check.RETRY_S - 1
    update_check.refresh()
    assert github.calls == calls
    clock.now += 1
    github.answer = _Answer({"tag_name": "v1.13.0"})
    got = update_check.refresh()
    assert (got["failed"], got["latest"]) == (False, "1.13.0") and github.calls == calls + 1


def test_a_clock_set_back_does_not_silence_it(github, clock):
    update_check.set_enabled(True)
    update_check.refresh()
    clock.now -= 5 * update_check.FRESH_S
    update_check.refresh()
    assert github.calls == 2


@pytest.mark.parametrize("answer", [
    _Answer({"tag_name": "v1.12.0-rc1"}), _Answer({"tag_name": "<b>v9.9.9</b>"}), _Answer({"tag_name": None}),
    _Answer({"tag_name": 2}), _Answer({}), _Answer([]), _Answer(ValueError("not json")),
    _Answer({"tag_name": "v1.12.0"}, status=403), OSError("no CA bundle"),
])
def test_only_a_plain_release_number_is_believed(github, answer):
    github.answer = answer
    update_check.set_enabled(True)
    got = update_check.refresh()
    assert (got["failed"], got["latest"], got["newer"]) == (True, None, False)


@pytest.mark.parametrize("current,newer", [
    ("1.11.0", True), ("1.12.0", False), ("1.13.0", False), ("1.9.0", True), ("1.12.0+dryrun", False)])
def test_newer_compares_numbers_not_text(github, monkeypatch, current, newer):
    monkeypatch.setattr(update_check.config, "VERSION", current)
    update_check.set_enabled(True)
    assert update_check.refresh()["newer"] is newer


def test_switched_off_while_the_question_is_out(github, state_file, monkeypatch):
    def answer_after_the_user_changed_their_mind(*a, **kw):
        update_check.set_enabled(False)
        return _Answer({"tag_name": "v1.12.0"})

    monkeypatch.setattr(update_check.requests, "get", answer_after_the_user_changed_their_mind)
    update_check.set_enabled(True)
    assert update_check.refresh()["enabled"] is False
    assert json.loads(state_file.read_text(encoding="utf-8")) == {"enabled": False}


def test_the_question_says_nothing_about_the_user(monkeypatch, tmp_path):
    """The real request object, stopped just before the socket. A ~/.netrc login for
    api.github.com is what `requests` would add on its own."""
    netrc = tmp_path / "netrc"
    netrc.write_text("machine api.github.com login me password a-real-token\n", encoding="utf-8")
    monkeypatch.setenv("NETRC", str(netrc))
    sent = []

    def stop(self, request, **kw):
        sent.append(request)
        raise requests.ConnectionError("stopped by the test")

    monkeypatch.setattr(requests.Session, "send", stop)
    update_check.set_enabled(True)
    update_check.refresh()

    (req,) = sent
    assert (req.method, req.url, req.body) == ("GET", update_check.LATEST_URL, None)
    assert req.headers["User-Agent"] == "arkiv"
    assert set(req.headers) <= {"User-Agent", "Accept", "Accept-Encoding", "Connection"}


def test_a_read_only_token_cannot_flip_the_switch(server_module, state_file):
    import admin
    from starlette.testclient import TestClient

    token = admin.create_token(name="read-only", scopes=["projects_read"])["raw_token"]
    with TestClient(server_module.app, headers={"Authorization": "Bearer " + token}) as client:
        assert client.get("/api/update-check").status_code == 200
        assert client.post("/api/update-check", json={"enabled": True}).status_code == 403
    assert not state_file.exists()


def test_a_home_folder_that_cannot_be_written_is_said_out_loud(fastapi_client, github, monkeypatch):
    def full(*a, **kw):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(update_check, "_save", full)
    r = fastapi_client.post("/api/update-check", json={"enabled": True})
    assert r.status_code == 500 and "No space left on device" in r.json()["detail"]
    assert github.calls == 0


def test_the_privacy_page_names_the_host():
    page = (ROOT / "site" / "src" / "pages" / "privacy.astro").read_text(encoding="utf-8")
    assert urlparse(update_check.LATEST_URL).hostname in page
