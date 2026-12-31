"""Server-spawned workers must not outlive the server (audit 2026-10-09 N1).

The desktop shell stops the backend with Child::kill() — SIGKILL — and every
ingest worker runs in its own session (start_new_session, so a timeout can
killpg the tree). Together that meant quitting the app mid-ingest left
ingest.py + whisper + ffmpeg running, re-parented to launchd, still writing the
DB; reopening the app found an empty in-memory single-flight slot and happily
started a second whisper.

`orphan_guard` makes a worker notice that the process which spawned it is gone
and take its own process group down with it.
"""
import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # a reaped-but-not-yet-collected zombie still answers kill(0); ask ps
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, encoding="utf-8").stdout.strip()
    return bool(out) and not out.startswith("Z")


@pytest.mark.skipif(os.name != "posix", reason="POSIX re-parenting semantics")
def test_worker_and_its_grandchild_die_when_server_is_sigkilled(tmp_path):
    worker = tmp_path / "worker.py"
    worker.write_text(textwrap.dedent("""
        import subprocess, sys, time
        sys.path.insert(0, {root!r})
        import orphan_guard
        assert orphan_guard.install(poll_s=0.1)
        g = subprocess.Popen(["sleep", "30"])   # stands in for ffmpeg / whisper
        print(g.pid, flush=True)
        time.sleep(30)
    """).format(root=str(ROOT)))
    server = tmp_path / "server.py"
    server.write_text(textwrap.dedent("""
        import subprocess, sys, time
        sys.path.insert(0, {root!r})
        import proctree
        # the real spawn helper — same session/env handling as /api/ingest
        proctree.run_tree([sys.executable, {worker!r}], timeout=30)
    """).format(root=str(ROOT), worker=str(worker)))

    srv = subprocess.Popen([sys.executable, str(server)], stdout=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        # the worker's stdout is captured by run_tree, so find it via ps instead
        deadline = time.time() + 10
        worker_pid = gpid = None
        while time.time() < deadline and gpid is None:
            ps = subprocess.run(["ps", "-ax", "-o", "pid=,ppid=,command="], capture_output=True, text=True, encoding="utf-8").stdout
            for line in ps.splitlines():
                parts = line.split(None, 2)
                if len(parts) == 3 and parts[1] == str(srv.pid) and str(worker) in parts[2]:
                    worker_pid = int(parts[0])
            if worker_pid:
                for line in ps.splitlines():
                    parts = line.split(None, 2)
                    if len(parts) == 3 and parts[1] == str(worker_pid) and parts[2].startswith("sleep 30"):
                        gpid = int(parts[0])
            time.sleep(0.1)
        assert worker_pid and gpid, "worker/grandchild never started"

        os.kill(srv.pid, signal.SIGKILL)  # what Tauri's child.kill() does
        srv.wait(timeout=5)

        deadline = time.time() + 5
        while time.time() < deadline and (_alive(worker_pid) or _alive(gpid)):
            time.sleep(0.1)
        assert not _alive(worker_pid), "ingest worker outlived the server"
        assert not _alive(gpid), "worker's ffmpeg/whisper grandchild outlived the server"
    finally:
        for pid in (srv.pid,):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        subprocess.run(["pkill", "-f", str(worker)], capture_output=True)


def test_spawn_helpers_tell_the_child_who_its_server_is():
    import proctree

    code = "import os; print(os.environ.get('ARKIV_PARENT_PID'))"
    r = proctree.run_tree([sys.executable, "-c", code], timeout=30)
    assert r.stdout.strip() == str(os.getpid())
    r = proctree.run_tree_watched([sys.executable, "-c", code], stall_timeout=30, total_timeout=30)
    assert r.stdout.strip() == str(os.getpid())
    # an explicit env is extended, not replaced
    r = proctree.run_tree([sys.executable, "-c", code + "; print(os.environ.get('X_KEEP'))"],
                          timeout=30, env={**os.environ, "X_KEEP": "1"})
    assert r.stdout.split() == [str(os.getpid()), "1"]


def test_install_is_inert_without_a_server(monkeypatch):
    import orphan_guard

    monkeypatch.delenv("ARKIV_PARENT_PID", raising=False)
    assert orphan_guard.install(poll_s=0.01) is False  # plain CLI / nohup runs untouched
    monkeypatch.setenv("ARKIV_PARENT_PID", "not-a-pid")
    assert orphan_guard.install(poll_s=0.01) is False
    # spawned through an intermediary: don't guess, don't arm
    monkeypatch.setenv("ARKIV_PARENT_PID", str(os.getppid() + 999999))
    assert orphan_guard.install(poll_s=0.01) is False


# ── Windows: no re-parenting, so a process handle and a job object ───────────
# Only a Windows machine can prove the real calls (the last test here runs there);
# elsewhere a stand-in for kernel32 checks what is done with the answers.

class _Kernel32:
    def __init__(self, server=11, wait=0, assign=1, error=0):
        self.calls, self._server, self._wait, self._assign, self._error = [], server, wait, assign, error

    def OpenProcess(self, access, inherit, pid):
        self.calls.append(("open", access, pid))
        return self._server

    def last_error(self):
        return self._error

    def CreateJobObjectW(self, *a):
        return 22

    def GetCurrentProcess(self):
        return -1

    def AssignProcessToJobObject(self, job, proc):
        self.calls.append(("assign", job, proc))
        return self._assign

    def WaitForSingleObject(self, handle, ms):
        self.calls.append(("wait", handle))
        return self._wait

    def TerminateJobObject(self, job, code):
        self.calls.append(("terminate", job))
        return 1


def _run_windows_guard(monkeypatch, k):
    """Run the guard with its thread inline. Returns (armed, exit codes)."""
    import orphan_guard
    exits = []

    class Inline:
        def __init__(self, target, **kw):
            self.start = target
    monkeypatch.setattr(orphan_guard.threading, "Thread", Inline)
    monkeypatch.setattr(orphan_guard.os, "_exit", exits.append)
    return orphan_guard._install_windows(4242, k), exits


def test_windows_worker_takes_its_tree_down_when_the_server_ends(monkeypatch):
    k = _Kernel32()
    assert _run_windows_guard(monkeypatch, k) == (True, [1])
    assert k.calls == [("open", 0x00100000, 4242), ("assign", 22, -1), ("wait", 11), ("terminate", 22)]


def test_windows_worker_still_stops_itself_without_a_job(monkeypatch):
    k = _Kernel32(assign=0)
    assert _run_windows_guard(monkeypatch, k) == (True, [1])
    assert ("terminate", 22) not in k.calls


def test_windows_failed_wait_does_not_count_as_a_dead_server(monkeypatch):
    k = _Kernel32(wait=0xFFFFFFFF)
    assert _run_windows_guard(monkeypatch, k) == (True, [])
    assert ("terminate", 22) not in k.calls


def test_windows_server_that_is_already_gone(monkeypatch):
    """The worker needs seconds to load before it can look."""
    import orphan_guard

    def leave(code):
        raise SystemExit(code)
    monkeypatch.setattr(orphan_guard.os, "_exit", leave)
    with pytest.raises(SystemExit):
        orphan_guard._install_windows(4242, _Kernel32(server=None, error=87))
    # Not allowed to look (5) says nothing about the server: leave the run alone.
    assert orphan_guard._install_windows(4242, _Kernel32(server=None, error=5)) is False


@pytest.mark.skipif(os.name != "nt", reason="real kernel32")
def test_windows_worker_and_grandchild_die_for_real(tmp_path):
    base = getattr(sys, "_base_executable", sys.executable)  # not the venv launcher
    sleeper = [base, "-c", "import time; time.sleep(60)"]
    worker = ("import subprocess,sys,time; sys.path.insert(0, {0!r}); import orphan_guard;"
              " assert orphan_guard.install();"
              " g = subprocess.Popen({1!r}); print(g.pid, flush=True); time.sleep(60)").format(str(ROOT), sleeper)
    server = ("import subprocess,sys,time; sys.path.insert(0, {0!r}); import orphan_guard;"
              " w = subprocess.Popen([{1!r}, '-c', {2!r}], env=orphan_guard.child_env());"
              " print(w.pid, flush=True); time.sleep(60)").format(str(ROOT), base, worker)
    srv = subprocess.Popen([base, "-c", server], stdout=subprocess.PIPE, text=True, encoding="utf-8")
    pids = [int(srv.stdout.readline()), int(srv.stdout.readline())]
    srv.kill()
    deadline = time.time() + 10
    left = pids
    while left and time.time() < deadline:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True,
                             text=True, encoding="utf-8", errors="replace").stdout
        left = [p for p in pids if '"{0}"'.format(p) in out]
        time.sleep(0.2)
    assert not left


@pytest.mark.parametrize("module,argv", [
    ("ingest", ["ingest.py", "--help"]),
    ("offload", None),
])
def test_worker_entry_points_arm_the_guard_first(monkeypatch, module, argv):
    import importlib
    import orphan_guard

    calls = []
    monkeypatch.setattr(orphan_guard, "install", lambda *a, **k: calls.append(1) or False)
    mod = importlib.import_module(module)
    if argv is not None:
        monkeypatch.setattr(sys, "argv", argv)
        with pytest.raises(SystemExit):
            mod.main()
    else:
        with pytest.raises(SystemExit):
            mod.main(["--help"])
    assert calls == [1]


# ── Claude review (1009 R1): the guard can only take the tree down if the worker
# leads its own process group. `/api/ingest` spawns with start_new_session, but
# the bins-copy ingest and the offload worker did not — so on a server SIGKILL
# orphan_guard fell back to `os._exit` of the worker alone, and its ffmpeg /
# exiftool children (same group as the dead SERVER) ran on as orphans.

class _RecPopen:
    def __init__(self, calls):
        self.calls = calls

    def __call__(self, cmd, **kw):
        import io
        self.calls.append(kw)
        inst = _RecPopen(self.calls)
        inst.returncode = 0
        inst.stdout = io.StringIO('{"type": "done", "code": 0, "summary": {}}\n')
        return inst

    def wait(self, timeout=None):
        self.returncode = 0

    def terminate(self):
        pass

    kill = terminate


@pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX")
def test_offload_worker_leads_its_own_group(fastapi_client, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, "Popen", _RecPopen(calls))
    card = tmp_path / "card"; card.mkdir()
    (card / "A.MP4").write_bytes(b"a")
    dst = tmp_path / "dst"; dst.mkdir()
    r = fastapi_client.post("/api/offload", json={"src": str(card), "dst": [str(dst)]})
    assert r.status_code == 200, r.text
    assert calls and calls[0].get("start_new_session") is True, calls
    assert calls[0]["env"].get("ARKIV_PARENT_PID") == str(os.getpid())


@pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX")
def test_bin_copy_ingest_leads_its_own_group(fastapi_client, tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("ARKIV_BINS_PATH", str(tmp_path / "bins.json"))
    monkeypatch.setenv("ARKIV_PROJECTS_REGISTRY", str(tmp_path / "registry.json"))
    monkeypatch.delenv("ARKIV_PROJECT_ROOTS", raising=False)
    bins = importlib.import_module("bins")
    src = tmp_path / "src" / "clip.mp4"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"v")
    monkeypatch.setattr(bins, "resolve_source", lambda p, m, expect_filename=None: {
        "status": "ok", "absolute_path": str(src), "filename": "clip.mp4"})
    b = bins.create_bin("grp")
    bins.add_items(b.id, [{"project_name": "libA", "media_id": "1", "filename": "clip.mp4"}])
    calls = []
    monkeypatch.setattr(subprocess, "Popen", _RecPopen(calls))
    r = fastapi_client.post("/api/bins/{0}/copy".format(b.id), json={
        "dest": str(tmp_path / "np"), "create_new": True, "dest_name": "群組案", "mode": "reference",
        "skip_vision": True, "no_embed": True})
    assert r.status_code == 200, r.text
    assert calls and calls[0].get("start_new_session") is True, calls
    assert calls[0]["env"].get("ARKIV_PARENT_PID") == str(os.getpid())
