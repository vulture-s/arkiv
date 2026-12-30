"""A run that was cut short says why, in the log and on `complete`.

backend.log used to end with only `COMPLETE ok=0 skipped=0 failed=1 rc=1`: the
watchdog knew which limit had fired and told nobody but the screens open right then.
"""
import asyncio
import re
import sys

import pytest

import proctree
import routers.ingest as ri

STAGES = (
    "import json,time\n"
    "def ev(**k): print('__ARKIV__ ' + json.dumps(k), flush=True)\n"
    "ev(t='file', status='start', index=1, total=1, file='C0001 a.MP4')\n"
    "ev(t='stage', stage='frames')\n")


def _run(monkeypatch, tmp_path, code, limits, cancel=False):
    sent = []

    async def broadcast(msg):
        sent.append(msg)
    monkeypatch.setattr(ri.ingest_ws, "broadcast", broadcast)
    monkeypatch.setattr(ri, "_ingest_limits", lambda *a, **k: limits)
    real_exec = asyncio.create_subprocess_exec

    async def fake_exec(*cmd, **kw):
        return await real_exec(sys.executable, "-c", STAGES + code, **kw)
    monkeypatch.setattr(ri.asyncio, "create_subprocess_exec", fake_exec)

    async def scenario():
        task = asyncio.create_task(ri._run_ingest_with_ws(tmp_path, 0))
        if cancel:
            while not any(m["type"] == "stage" for m in sent):
                await asyncio.sleep(0.05)
            await ri.cancel_ingest_ws(_tok={})
        await asyncio.wait_for(task, timeout=30)
    asyncio.run(scenario())
    assert sent[-1]["type"] == "complete"
    return sent


@pytest.mark.parametrize("kind, code, limits, word", [
    ("stall", "time.sleep(60)", (1.5, 300), "停滯"),
    ("budget", "while True: print('x', flush=True); time.sleep(.1)", (300, 1.5), "超過預估"),
])
def test_the_limit_that_fired_is_logged_and_sent(monkeypatch, tmp_path, capsys, kind, code, limits, word):
    sent = _run(monkeypatch, tmp_path, code, limits)
    done, halt = sent[-1], [m for m in sent if m["type"] == "halted"][0]
    for msg in (done, halt):
        assert word in msg["error"]
        assert msg["error_key"].format(**msg["error_params"]) == msg["error"]
    assert done["halted"] == halt["reason"] == kind
    log = capsys.readouterr().out
    assert re.search(r"HALTED reason=%s elapsed=\d+s idle=\d+s limit=2s at=C0001 a\.MP4 frames" % kind, log)
    assert re.search(r"COMPLETE .*halted=" + kind, log)


def test_stopped_by_the_user_is_not_an_error(monkeypatch, tmp_path, capsys):
    done = _run(monkeypatch, tmp_path, "time.sleep(60)", (300, 300), cancel=True)[-1]
    assert (done["halted"], done["error"]) == ("cancelled", None)
    assert "error_key" not in done
    log = capsys.readouterr().out
    assert "reason=cancelled" in log and "reason=stall" not in log


def test_an_upload_import_that_was_stopped_leaves_a_line(monkeypatch, tmp_path, capsys):
    """Nobody waits for this one, so the log is the only place it can say so."""
    def stopped(cmd, **kw):
        raise proctree.TreeTimeout(cmd, 600, "stall", elapsed=900, idle=601)
    monkeypatch.setattr(proctree, "run_tree_watched", stopped)
    ri._bg_ingest(str(tmp_path))
    assert "HALTED reason=stall elapsed=900s idle=601s limit=600s" in capsys.readouterr().out
