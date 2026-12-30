"""liveness.py — how a long, silent pass tells its watcher that it is still moving.

The server kills an import that prints nothing for `ingest_budget.stall_seconds`.
Some of the work reads a whole file and has nothing to say while it does: scene
detection on a 38 GB clip took longer than the old limit, and a healthy import was
killed for it. Such a pass calls `pulse()` each time it has really moved on (a
frame decoded, a block hashed, a sentence transcribed).

Two rules keep the stall limit meaningful:

* `pulse()` is only ever called from progress, never from a timer. A wedged ffmpeg
  delivers no frame, so nothing is printed and the stall limit still catches it.
* The line is `__ARKIV__ {"t": "alive"}` and the watcher takes it out again
  (`strip`), so it reaches neither backend.log nor the text returned to the caller.

It is off unless the parent sets ARKIV_LIVENESS=1, so a run in a terminal prints
what it always did.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from typing import Optional

ENV = "ARKIV_LIVENESS"
INTERVAL_S = 15.0
_LINE = '__ARKIV__ {"t": "alive"}\n'
_LINE_RE = re.compile(r'__ARKIV__ \{"t": "alive"\}\r?\n?')

# A decode that has not delivered a frame for this long is stuck. Shorter than
# INGEST_STALL_FLOOR_SECONDS on purpose: the one clip falls back (evenly spaced
# frames) instead of the server stopping the whole import.
DECODE_IDLE_S = 300.0

_last = [float("-inf")]


def pulse() -> None:
    """Something moved. Prints at most one line per INTERVAL_S."""
    if os.environ.get(ENV) != "1":
        return
    now = time.monotonic()
    if now - _last[0] < INTERVAL_S:
        return
    _last[0] = now
    try:
        sys.stdout.write(_LINE)  # one write, so two threads cannot interleave
        sys.stdout.flush()
    except (OSError, ValueError):
        pass  # reporting progress must never break the work


def strip(text: str) -> str:
    """`text` without the liveness lines. The rest of an inline `>marker` line that
    was cut in two by one keeps no newline, so joining the parts restores it."""
    return _LINE_RE.sub("", text) if "__ARKIV__" in text else text


class Decode:
    """An ffmpeg that writes to stdout, read by the caller until EOF.

    The caller calls `tick()` for every frame it got. A second thread kills ffmpeg
    when no frame came for `idle_s`, or after `timeout` in total: the caller is
    blocked in read() at that point and cannot look at a clock itself. `stopped`
    then says which ("idle" / "timeout"). stderr goes to a file, so an ffmpeg with
    much to complain about cannot fill a pipe nobody reads.
    """

    def __init__(self, cmd, timeout: float, idle_s: Optional[float] = None):
        self.timeout = timeout
        self.idle_s = DECODE_IDLE_S if idle_s is None else idle_s
        self.stopped = None  # type: Optional[str]
        self.returncode = None  # type: Optional[int]
        self.stderr = ""
        self._err = tempfile.TemporaryFile()
        try:
            self._proc = subprocess.Popen(
                cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=self._err)
        except OSError:
            self._err.close()
            raise
        self.stdout = self._proc.stdout
        self._started = self._last = time.monotonic()
        self._done = threading.Event()
        self._watcher = threading.Thread(target=self._watch, daemon=True)
        self._watcher.start()

    def _watch(self) -> None:
        while not self._done.wait(min(1.0, self.idle_s / 4.0, self.timeout / 4.0)):
            now = time.monotonic()
            if now - self._last > self.idle_s:
                self.stopped = "idle"
            elif now - self._started > self.timeout:
                self.stopped = "timeout"
            else:
                continue
            self._proc.kill()
            return

    def tick(self) -> None:
        self._last = time.monotonic()
        pulse()

    def why_stopped(self) -> str:
        if self.stopped == "idle":
            return "no new frame for {0}s".format(int(self.idle_s))
        return "timed out (>{0}s)".format(int(self.timeout))

    def __enter__(self) -> "Decode":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc_type is not None:
            self._proc.kill()  # the caller stopped reading: ffmpeg would block
        # At EOF ffmpeg is on its way out; the watcher still bounds this wait.
        self.returncode = self._proc.wait()
        self._done.set()
        self._watcher.join()
        self.stdout.close()
        self._err.seek(0)
        self.stderr = self._err.read().decode("utf-8", "replace").strip()
        self._err.close()
        return False


class ffmpeg_progress:
    """For an ffmpeg that writes a file: a `stdout=` for `-progress pipe:1`.

        with liveness.ffmpeg_progress() as fd:
            subprocess.run([ffmpeg, *liveness.PROGRESS_ARGS, ...], stdout=fd)

    ffmpeg repeats its progress block on a clock, also when it is stuck, so only a
    change of the output position counts.
    """

    def __enter__(self) -> int:
        self._r, self._w = os.pipe()
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()
        return self._w

    def _read(self) -> None:
        seen = None
        with os.fdopen(self._r, "r", encoding="utf-8", errors="replace") as pipe:
            for line in pipe:
                key, _, value = line.strip().partition("=")
                if key == "out_time" and value != "N/A" and value != seen:
                    seen = value
                    pulse()

    def __exit__(self, *exc_info) -> bool:
        os.close(self._w)
        self._thread.join(timeout=5)
        return False


PROGRESS_ARGS = ["-nostats", "-progress", "pipe:1"]
