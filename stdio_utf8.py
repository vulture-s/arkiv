"""Make this process's stdout/stderr able to print anything.

On Windows, redirected output uses the ANSI codepage (cp950 on zh-TW). The desktop
app redirects the server into backend.log, and the import runner echoes every line
of ingest.py, which prints characters cp950 does not have. The resulting
UnicodeEncodeError killed the import task. Logging must never do that, so unknown
characters are replaced instead of raising.
"""
from __future__ import annotations

import sys


def install() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):  # replaced, detached or absent stream
            pass
