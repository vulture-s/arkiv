"""Let a server-spawned worker die with the server that spawned it.

Audit 2026-10-09 N1. The desktop shell stops the backend with `Child::kill()`
(SIGKILL — no handler runs), and every ingest worker is started in its OWN
session (`start_new_session`, so a timeout can `killpg` the whole tree). The two
together meant: quit the app mid-ingest and ingest.py + whisper + ffmpeg keep
running, re-parented to launchd, still writing project.db. The next launch's
single-flight slot is in-memory and empty, so a second whisper can start next to
the orphan — the 16 GB OOM the H3 slot exists to prevent.

A SIGKILLed parent cannot clean up, so the child has to notice. The spawn
helpers export ARKIV_PARENT_PID; `install()` arms a daemon thread that polls
`getppid()` and, the moment the server is gone, SIGKILLs the worker's own
process group (its session: ffmpeg, whisper subprocesses, itself). Ingest
writes go through SQLite transactions and offload through .partial + rename +
an atomically replaced state file, so a hard stop loses at most the clip in
flight, which the next run redoes.

Inert unless ARKIV_PARENT_PID is set AND equals our actual parent at start-up:
a CLI run, a `nohup` run, or a worker launched through some intermediary is
never armed — guessing wrong here would kill legitimate detached work.

Windows does not re-parent (getppid keeps returning the dead pid), so there the
guard waits on the server's process handle and ends a job object instead
(`_install_windows`). It used to do nothing at all on Windows: closing the app in
the middle of an import left ingest.py running with 11.5 GB of graphics memory.
In a Windows venv python.exe is a launcher that sits between server and worker, so
the guard stays inert there; the packaged app starts its python.exe directly.
"""
from __future__ import annotations

import os
import signal
import threading
import time
from typing import Mapping, Optional

ENV = "ARKIV_PARENT_PID"


def child_env(env: Optional[Mapping[str, str]] = None) -> dict:
    """Environment for a worker this process spawns: `env` (default: ours)
    plus our pid as ARKIV_PARENT_PID."""
    out = dict(os.environ if env is None else env)
    out[ENV] = str(os.getpid())
    return out


def _go_down() -> None:
    try:
        if os.getpgid(0) == os.getpid():
            # We lead our own session/group (start_new_session) — take the
            # whole tree, ourselves included.
            os.killpg(os.getpid(), signal.SIGKILL)
    except OSError:
        pass
    # Not a group leader (or killpg failed): never signal a group we do not
    # own — it could be the terminal's job or the app's. Just ourselves.
    os._exit(1)


_SYNCHRONIZE = 0x00100000
_INFINITE = 0xFFFFFFFF
_WAIT_OBJECT_0 = 0
_ERROR_INVALID_PARAMETER = 87  # OpenProcess: there is no process with this pid


def _kernel32():
    """kernel32 with the signatures used below. A HANDLE is pointer-sized: without
    the types ctypes would cut it to 32 bits."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.WaitForSingleObject.restype = wintypes.DWORD
    k.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.GetCurrentProcess.argtypes = []
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k.AssignProcessToJobObject.restype = wintypes.BOOL
    k.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k.TerminateJobObject.restype = wintypes.BOOL
    k.last_error = ctypes.get_last_error
    return k


def _install_windows(expected: int, k) -> bool:
    """Same promise, with what Windows has: wait on the server's process handle,
    and hold ourselves in a job object. Everything started from here on (ffmpeg)
    joins the job by itself, so ending the job ends the whole tree."""
    server = k.OpenProcess(_SYNCHRONIZE, False, expected)
    if not server:
        if k.last_error() == _ERROR_INVALID_PARAMETER:
            os._exit(1)  # closed while we were still loading: already an orphan
        return False
    job = k.CreateJobObjectW(None, None)
    if job and not k.AssignProcessToJobObject(job, k.GetCurrentProcess()):
        job = None

    def _watch() -> None:
        if k.WaitForSingleObject(server, _INFINITE) != _WAIT_OBJECT_0:
            return  # the wait itself failed: that is not "the server is gone"
        if job:
            k.TerminateJobObject(job, 1)  # includes this process
        os._exit(1)

    threading.Thread(target=_watch, name="arkiv-orphan-guard", daemon=True).start()
    return True


def install(poll_s: float = 1.0) -> bool:
    """Arm the guard if we were spawned directly by an arkiv server. Returns
    whether it was armed."""
    raw = os.environ.get(ENV, "")
    try:
        expected = int(raw)
    except ValueError:
        return False
    if expected <= 1 or os.getppid() != expected:
        return False
    if os.name == "nt":
        return _install_windows(expected, _kernel32())
    if os.name != "posix":
        return False

    def _watch() -> None:
        while True:
            time.sleep(poll_s)
            if os.getppid() != expected:
                _go_down()
                return

    threading.Thread(target=_watch, name="arkiv-orphan-guard", daemon=True).start()
    return True
