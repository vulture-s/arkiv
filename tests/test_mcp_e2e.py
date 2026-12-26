"""End-to-end stdio smoke for the MCP server — a real subprocess, a real client.

docs/phase-14-mcp-handover.md and CHANGELOG both claimed "an end-to-end stdio
smoke" since Phase 14, but no such artifact was ever checked in: it was an ad-hoc
manual run. This is that claim, made true.

It earns its keep beyond the unit tests, which all call `*_impl` functions
directly and so never touch the MCP layer at all. Everything between an agent and
those impls — FastMCP registration, the stdio JSON-RPC framing, tool dispatch,
schema coercion of arguments, `_j` serialisation — is exercised only here. A tool
can be perfectly correct at the impl level and still be unreachable, misnamed, or
carry a broken schema.

Runs anywhere `mcp` is importable — including CI. It used to self-skip on any
env without a real chromadb, because `mcp_server` imported `vectordb` (→ chromadb)
at module scope and the server could not boot without it. That import is now lazy
(only `search_media` pulls it in, inside a try that degrades to SQL), so the
server starts on a box with no vector backend and this smoke needs no skip. Only
gate left is the 3.9 leg, where the MCP SDK is absent (`importorskip("mcp")`).
"""
import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

pytest.importorskip("mcp")

import anyio  # ships with mcp/fastapi; only reached past the importorskip gate
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# Every test here drives a real `python mcp_server.py` subprocess over async stdio.
# Marked so the coverage CI leg can `-m "not subprocess_stdio"` deselect them: under
# --cov the parent-side tracer slows the stdio pump into the anyio.fail_after bound and
# teardown flakes (the F3 MCP SDK×OS stall, deferred to the health-hardening handoff).
# The child is un-instrumented, so these contribute ~0 coverage. The `test` job still
# runs them (no marker filter) for correctness.
pytestmark = pytest.mark.subprocess_stdio

_REPO = Path(__file__).resolve().parent.parent

# F3 / AC2 (2026-07-25): the stdio handshake, tool calls and teardown have no
# native timeout, so a Windows-specific stall blocks the whole suite (>180s
# observed on windows-latest + mcp 1.28). Bound each session with anyio.fail_after
# so a hang fails FAST with a stage label instead of hanging. This makes the
# FAILURE bounded — it does NOT diagnose the hang (root cause = MCP SDK version ×
# OS matrix, tracked in the arkiv-health-hardening handoff). anyio is already a
# transitive dep (no new requirement); mcp is intentionally NOT pinned here.
_MCP_SESSION_TIMEOUT = 90.0  # generous for a healthy run (~seconds); trips well under 180s


async def _run_bounded_mcp(params, body):
    """Open an MCP stdio session, run ``await body(session)``, and return its
    result — all under a single bounded scope. On timeout, fail with the stage
    (connect / initialize / call / cleanup) the session was in, so a Windows hang
    is legible instead of silent."""
    stage = "connect"
    result = None
    try:
        with anyio.fail_after(_MCP_SESSION_TIMEOUT):
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    stage = "initialize"
                    await session.initialize()
                    stage = "call"
                    # `else`, NOT `finally`: a `finally` also runs when the
                    # fail_after cancellation unwinds THROUGH this frame, so a
                    # hang inside `body` was relabelled "cleanup" on its way out
                    # — the F3 Windows deadlock reported stage "cleanup" for two
                    # rounds when it was really stuck mid-call. Advance the label
                    # only once body has actually returned; if body raises, the
                    # stage stays where the failure happened.
                    result = await body(session)
                    stage = "cleanup"  # body done; teardown runs next, still bounded
    except TimeoutError:
        pytest.fail("MCP stdio E2E timed out (stage: {0})".format(stage))
    return result

# Seeds a project the same way an ingest would, in a subprocess so that this
# test's own config/db import state is untouched — the server subprocess must
# read the DB from disk exactly as a real deployment does.
_SEED = """
import db
db.init_db()
db.upsert({
    "path": "clips/e2e.mp4", "filename": "e2e.mp4", "ext": ".mp4",
    "duration_s": 30.0, "size_mb": 5.0, "width": 1920, "height": 1080,
    "fps": 25.0, "has_audio": 1, "lang": "zh",
    "transcript": "第一句第二句",
    "segments_json": '[{"id":0,"seek":0,"start":0.0,"end":2.4,"text":"第一句",'
                     '"tokens":[50364,2503],"temperature":0.0,"avg_logprob":-0.3,'
                     '"compression_ratio":1.2,"no_speech_prob":0.01}]',
    "words_json": '[{"word":"第一","start":0.1,"end":0.4,"score":0.98}]',
    "processed_at": "2026-07-16T00:00:00",
})
db.upsert_frame(
    media_id=1, frame_index=0, timestamp_s=0.0,
    thumbnail_path="thumbnails/e2e_f0.jpg",
    description="手持走入店內", content_type="Establishing",
    focus_score=3, atmosphere="紀實",
)
db.upsert_frame(media_id=1, frame_index=1, timestamp_s=12.0, description="seg 1")
"""


@pytest.fixture
def seeded_project(tmp_path):
    env = dict(os.environ, ARKIV_PROJECT_ROOT=str(tmp_path))
    env.pop("ARKIV_DB_PATH", None)
    proc = subprocess.run(
        [sys.executable, "-c", _SEED],
        cwd=str(_REPO), env=dict(env, PYTHONIOENCODING="utf-8"),
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert proc.returncode == 0, "seed failed:\n{0}\n{1}".format(proc.stdout, proc.stderr)
    return env


async def _call(session, name, **args):
    result = await session.call_tool(name, args)
    return json.loads(result.content[0].text)


@pytest.mark.asyncio
async def test_mcp_stdio_end_to_end(seeded_project):
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(_REPO / "mcp_server.py")],
        env=seeded_project,
    )
    async def _body(session):
        # ── the server is reachable and advertises what it should ──────────
        tools = {t.name for t in (await session.list_tools()).tools}
        assert {
            "search_media", "get_media", "get_transcript",
            "list_recent", "library_stats", "list_tags", "get_scenes",
        } <= tools

        # ── get_scenes: the timecoded breakdown, over the real protocol ────
        scenes = await _call(session, "get_scenes", media_id=1)
        assert scenes["media_id"] == 1
        assert scenes["media_duration_s"] == 30.0
        assert scenes["total"] == 2
        first = scenes["scenes"][0]
        assert first["start_s"] == 0.0
        assert first["end_s"] == 12.0            # next frame's start
        assert first["description"] == "手持走入店內"
        assert first["keyframe_path"] == "thumbnails/e2e_f0.jpg"
        assert scenes["scenes"][1]["end_s"] == 30.0   # last → media duration
        # the MCP surface must never emit the HTTP URL form
        assert "keyframe_url" not in first

        # ── unknown id is null, not an error and not an empty list ─────────
        assert await _call(session, "get_scenes", media_id=999999) is None

        # ── get_transcript: segments on by default, words off ─────────────
        tr = await _call(session, "get_transcript", media_id=1)
        assert tr["duration_s"] == 30.0
        assert tr["segments"] == [{"start": 0.0, "end": 2.4, "text": "第一句"}]
        assert tr["has_words"] is True
        assert "words" not in tr
        # decoder internals must not survive the round trip
        assert "tokens" not in json.dumps(tr)

        # ── …and on request ───────────────────────────────────────────────
        tr_w = await _call(session, "get_transcript", media_id=1, include_words=True)
        assert tr_w["words"] == [
            {"word": "第一", "start": 0.1, "end": 0.4, "score": 0.98}
        ]
        assert tr_w["words_truncated"] is False

        # ── the pre-existing tools still answer ────────────────────────────
        stats = await _call(session, "library_stats")
        assert stats["total"] == 1

        # ── search_media works with NO vector backend (the CI reality) ─────
        # On CI chromadb isn't installed, so the lazy `import vectordb` in
        # search_media_impl fails and it degrades to a SQL filename/transcript
        # LIKE. The seeded row is filename "e2e.mp4" — a text match finds it.
        # (Normal shape is a bare list; a stale index would wrap it in
        # {items, search_degraded} — accept either.)
        sm = await _call(session, "search_media", query="e2e")
        hits = sm["items"] if isinstance(sm, dict) else sm
        assert any(h["id"] == 1 for h in hits), sm
        assert "full_path" not in hits[0]       # the user has not switched it on

        # ── …and says which sentence it is and when ───────────────────────
        said = await _call(session, "search_media", query="第一句")
        hit = (said["items"] if isinstance(said, dict) else said)[0]
        assert (hit["excerpt_source"], hit["match_start_s"], hit["match_words"]) == (
            "transcript", 0.0, ["第一句"])
        assert "第一句" in hit["excerpt"]

    await _run_bounded_mcp(params, _body)


@pytest.mark.asyncio
async def test_mcp_stdio_full_paths_follow_the_setting(seeded_project):
    """The switch in the app's settings page, seen from the other end of the wire. It
    is read on every call: no restart of the server the AI client started."""
    def switch(on):
        proc = subprocess.run(
            [sys.executable, "-c",
             "import settings; settings.put({{'mcp.full_paths': {0}}})".format(on)],
            cwd=str(_REPO), env=seeded_project, capture_output=True, text=True,
            encoding="utf-8", timeout=120)
        assert proc.returncode == 0, proc.stderr

    params = StdioServerParameters(
        command=sys.executable, args=[str(_REPO / "mcp_server.py")], env=seeded_project,
    )

    async def _body(session):
        seen = []
        for on in (True, False):
            await anyio.to_thread.run_sync(switch, on)
            seen.append(await _call(session, "get_media", media_id=1))
        return seen

    on, off = await _run_bounded_mcp(params, _body)
    where = os.path.join(seeded_project["ARKIV_PROJECT_ROOT"], "clips", "e2e.mp4")
    assert os.path.realpath(on["full_path"]) == os.path.realpath(where)
    assert on["path"] == off["path"] == "clips/e2e.mp4"
    assert "full_path" not in off


@pytest.mark.asyncio
async def test_mcp_stdio_never_leaks_absolute_paths(tmp_path):
    """The server's stated red line, checked at the far end of the wire rather
    than at the impl. Seeded with an out-of-root absolute path — what a legacy
    row from another machine looks like."""
    env = dict(os.environ, ARKIV_PROJECT_ROOT=str(tmp_path))
    env.pop("ARKIV_DB_PATH", None)
    seed = """
import db
db.init_db()
db.upsert({
    "path": "/Volumes/SomeoneElse/private/secret.mp4", "filename": "secret.mp4",
    "ext": ".mp4", "duration_s": 10.0, "lang": "zh",
    "thumbnail_path": "C:/Users/me/private/secret.jpg",
    "processed_at": "2026-07-16T00:00:00",
})
db.upsert_frame(media_id=1, frame_index=0, timestamp_s=0.0,
                thumbnail_path="C:/Users/me/private/f0.jpg", description="x")
"""
    proc = subprocess.run(
        [sys.executable, "-c", seed],
        cwd=str(_REPO), env=dict(env, PYTHONIOENCODING="utf-8"),
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert proc.returncode == 0, proc.stderr

    params = StdioServerParameters(
        command=sys.executable, args=[str(_REPO / "mcp_server.py")], env=env,
    )
    async def _body(session):
        media = json.dumps(await _call(session, "get_media", media_id=1))
        scenes = json.dumps(await _call(session, "get_scenes", media_id=1))
        recent = json.dumps(await _call(session, "list_recent"))
        return media, scenes, recent

    media, scenes, recent = await _run_bounded_mcp(params, _body)

    for surface, payload in (("get_media", media), ("get_scenes", scenes),
                             ("list_recent", recent)):
        assert "/Volumes/SomeoneElse" not in payload, surface
        assert "C:/Users/me" not in payload, surface
        assert "private" not in payload, surface


def test_mcp_boots_and_degrades_without_chromadb(seeded_project):
    """The server must import and serve on a box with NO vector backend.

    The other tools never touch a vector index, yet before the lazy-import
    change `import mcp_server` died at module load if chromadb was missing. Here a
    FRESH interpreter (no conftest fake) blocks both `vectordb` and `chromadb`,
    imports the server, and drives the impls: the non-vector tools work and
    `search_media` degrades to a SQL text match instead of raising. This is the
    condition that let the stdio smoke above stop self-skipping on CI.
    """
    script = textwrap.dedent(
        """
        import sys
        # simulate a machine with no vector backend installed
        sys.modules["chromadb"] = None
        sys.modules["vectordb"] = None

        import mcp_server  # must NOT import vectordb at module scope anymore

        st = mcp_server.library_stats_impl()
        assert st["total"] == 1, st
        assert mcp_server.get_scenes_impl(1)["total"] == 2

        # the lazy `import vectordb` fails -> vdb=None -> SQL filename LIKE
        hits = mcp_server.search_media_impl("e2e", limit=5)
        assert any(h["id"] == 1 for h in hits), hits

        print("NOCHROMA_OK")
        """
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(_REPO), env=dict(seeded_project, PYTHONIOENCODING="utf-8"),
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert proc.returncode == 0, "boot-without-chromadb failed:\n{0}\n{1}".format(
        proc.stdout, proc.stderr
    )
    assert "NOCHROMA_OK" in proc.stdout, proc.stdout


def test_vectordb_is_prewarmed_before_the_stdio_transport_starts(monkeypatch):
    """The vector backend must be imported BEFORE `mcp.run()`, not on first use.

    On Windows the stdio transport parks a worker thread in a blocking readline()
    on the stdin pipe; importing numpy (via chromadb) while a thread sits in that
    pipe read deadlocks the interpreter permanently — the server stops answering
    and only the client's timeout ends the session. Order is the whole fix, so it
    is what this test pins: a refactor that drops the prewarm, or moves it after
    `mcp.run()`, brings the deadlock back on Windows while macOS CI stays green.
    """
    import mcp_server

    calls = []
    monkeypatch.setattr(mcp_server, "_STDIO", False)    # main() sets it; put back afterwards
    monkeypatch.setattr(mcp_server, "_prewarm_vectordb", lambda: calls.append("prewarm"))
    monkeypatch.setattr(mcp_server.mcp, "run", lambda: calls.append("run"))

    mcp_server.main()

    assert calls == ["prewarm", "run"], calls


def test_inside_the_desktop_app_it_finds_its_own_libraries(tmp_path):
    """An AI client names the app's python and this file, nothing else. pywin32, which
    `mcp` needs on Windows, is found through a .pth file: a plain sys.path entry (what
    PYTHONPATH gives) is not enough. Same folders as the app, a stand-in library."""
    src = tmp_path / "backend" / "src"
    libs = tmp_path / "backend" / "site-packages"
    (libs / "inside").mkdir(parents=True)
    (libs / "stand_in.pth").write_text("inside\n", encoding="utf-8")
    (libs / "inside" / "only_through_a_pth.py").write_text("", encoding="utf-8")
    src.mkdir()
    for module in _REPO.glob("*.py"):
        shutil.copy(module, src / module.name)

    def run(folder):
        return subprocess.run(
            [sys.executable, "-B", "-c",
             "import sys; sys.path.insert(0, sys.argv[1]); import mcp_server, only_through_a_pth",
             str(folder)],
            cwd=str(tmp_path), env=dict(os.environ, ARKIV_PROJECT_ROOT=str(tmp_path)),
            capture_output=True, text=True, encoding="utf-8", timeout=120)

    packaged = run(src)
    assert packaged.returncode == 0, packaged.stderr
    # a checkout does not go looking around itself
    assert "only_through_a_pth" in run(_REPO).stderr


def test_prewarm_is_silent_without_a_vector_backend(monkeypatch):
    """…and it must not take the server down on a box with no chromadb: the
    tools that never touch an index still have to boot and serve."""
    import builtins

    import mcp_server

    real_import = builtins.__import__

    def _boom(name, *a, **kw):
        if name == "vectordb":
            raise ImportError("no vector backend")
        return real_import(name, *a, **kw)

    monkeypatch.setattr(builtins, "__import__", _boom)
    mcp_server._prewarm_vectordb()  # must not raise


@pytest.mark.asyncio
async def test_mcp_uninitialised_root_gives_clear_error(tmp_path):
    """Pointed at an empty project root (nothing ingested), a tool call must fail
    with an actionable 'not initialised' message rather than leaking a raw
    `no such table: media` to the agent. The server still starts and lists its
    tools — only the call fails, and legibly."""
    env = dict(os.environ, ARKIV_PROJECT_ROOT=str(tmp_path))
    env.pop("ARKIV_DB_PATH", None)
    params = StdioServerParameters(
        command=sys.executable, args=[str(_REPO / "mcp_server.py")], env=env,
    )
    async def _body(session):
        # the server is up and advertises its tools despite the empty root
        tools = {t.name for t in (await session.list_tools()).tools}
        assert "library_stats" in tools
        # …but a call fails with a clear, actionable message
        result = await session.call_tool("library_stats", {})
        assert result.isError
        msg = result.content[0].text
        assert "not initialised" in msg, msg
        assert "media" in msg, msg
        # the raw driver string must NOT be what reaches the agent
        assert "no such table" not in msg, msg

    await _run_bounded_mcp(params, _body)
