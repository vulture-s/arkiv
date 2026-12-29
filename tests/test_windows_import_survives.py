"""2026-12-29, PC trial of v1.11.0: two ways an import died on zh-TW Windows, and the
import screen that kept counting afterwards."""
import asyncio
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_server_output_survives_a_codepage_that_lacks_the_character():
    """The server echoes ingest.py's lines; cp950 has no U+2139."""
    child_env = dict(os.environ, PYTHONIOENCODING="cp950", PYTHONPATH=str(ROOT))
    child_env.pop("PYTHONUTF8", None)
    say = "print(chr(0x2139) + ' ok', flush=True)"
    bare = subprocess.run([sys.executable, "-c", say], env=child_env, capture_output=True)
    assert b"UnicodeEncodeError" in bare.stderr, "the control must fail, or this proves nothing"
    fixed = subprocess.run(
        [sys.executable, "-c", "import stdio_utf8; stdio_utf8.install(); " + say],
        env=child_env, capture_output=True)
    assert fixed.returncode == 0, fixed.stderr
    assert fixed.stdout.decode("utf-8").strip() == chr(0x2139) + " ok"


def test_server_installs_it_before_importing_anything_that_prints():
    src = (ROOT / "server.py").read_text(encoding="utf-8")
    assert src.index("stdio_utf8.install()") < src.index("\nimport admin")


def test_every_locked_pyav_still_takes_what_faster_whisper_passes():
    lock = (ROOT / "constraints.txt").read_text(encoding="utf-8")
    majors = [int(v) for v in re.findall(r"^av==(\d+)\.", lock, re.M)]
    assert majors and max(majors) < 19, majors


@pytest.fixture
def run_import(monkeypatch, tmp_path):
    import routers.ingest as ri
    sent = []

    async def fake_broadcast(msg):
        sent.append(msg)

    monkeypatch.setattr(ri.ingest_ws, "broadcast", fake_broadcast)
    monkeypatch.setattr(ri, "_ingest_limits", lambda *a, **k: (300, 300))
    real_exec = asyncio.create_subprocess_exec

    def go(child):
        async def fake_exec(*cmd, **kw):
            return await real_exec(sys.executable, "-c", child, **kw)
        monkeypatch.setattr(ri.asyncio, "create_subprocess_exec", fake_exec)
        try:
            asyncio.run(asyncio.wait_for(ri._run_ingest_with_ws(tmp_path, 0), 30))
        finally:
            go.complete = [m for m in sent if m.get("type") == "complete"]
    return ri, go


def test_a_failed_import_says_why(run_import):
    _, go = run_import
    go("import sys; print('Found 1 media files. Processing 1...'); "
       "print('[exit 2] 1 file(s) failed: A.MP4 - TypeError: nope'); sys.exit(2)")
    assert len(go.complete) == 1
    assert go.complete[0]["returncode"] == 2 and go.complete[0]["failed"] == 1
    assert "TypeError: nope" in go.complete[0]["error"]


def test_a_clean_import_carries_no_error(run_import):
    _, go = run_import
    go("print('Done.')")
    assert go.complete[0]["returncode"] == 0 and go.complete[0]["error"] is None


def test_a_crashed_runner_still_ends_the_run_on_screen(run_import, monkeypatch):
    ri, go = run_import

    def boom(*a, **k):
        raise UnicodeEncodeError("cp950", "x", 0, 1, "nope")

    monkeypatch.setattr(ri, "print", boom, raising=False)
    with pytest.raises(UnicodeEncodeError):
        go("print('Found 1 media files. Processing 1...')")
    assert len(go.complete) == 1
    assert go.complete[0]["returncode"] != 0
    assert "UnicodeEncodeError" in go.complete[0]["error"]
