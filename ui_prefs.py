"""The desktop app's interface preferences: language, theme, scale, panels, card size.

In a browser the page keeps these in localStorage. localStorage belongs to one origin,
and the desktop shell starts the backend on a new free port every time — at launch and
again for every library switch — so the app always opened with empty storage: back to
the system language and the dark theme. The shell therefore names one file in its own
data folder (ARKIV_UI_PREFS, src-tauri/src/main.rs). `inject()` hands what is in it to
the page inside index.html, so the first paint is already right, and the page sends
changes back (frontend/src/lib/prefStore.js → PUT /api/ui-prefs).

Why not simply keep the port: a URL like /api/stream/5 is a different clip in another
library. With a reused port, WebKit and Chromium both played the previous library's
clip from their cache (tested 2026-12-25), and a late write from the old page would
reach the new library. A new origin every time rules out both.

Without ARKIV_UI_PREFS nothing is stored here: a server can have several people on it,
and each browser keeps its own.
"""
import html
import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, Optional

# The access token is stored as "arkiv_token": it does not match, so it can never end
# up in this file or in the page.
_KEY = re.compile(r"arkiv\.[A-Za-z]{1,32}")
_MAX_VALUE = 200
_MAX_KEYS = 32

_lock = threading.Lock()   # read-modify-write of the file


def _file() -> Optional[Path]:
    name = os.getenv("ARKIV_UI_PREFS", "").strip()
    return Path(name) if name else None


def _clean(data: Any) -> Dict[str, str]:
    """Keep only what the page itself could have saved: its own keys, short text."""
    if not isinstance(data, dict):
        return {}
    ok = {
        k: v for k, v in data.items()
        if isinstance(k, str) and _KEY.fullmatch(k) and isinstance(v, str) and len(v) <= _MAX_VALUE
    }
    return dict(list(ok.items())[:_MAX_KEYS])


def load() -> Optional[Dict[str, str]]:
    """The saved preferences: {} when nothing is saved yet, None outside the desktop app."""
    path = _file()
    if path is None:
        return None
    try:
        return _clean(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def save(changes: Dict[str, str]) -> None:
    """Merge `changes` into the file. ValueError if they are not preferences."""
    path = _file()
    if path is None:
        raise ValueError("not started by the desktop app")
    if _clean(changes) != changes:
        raise ValueError("not a preference")
    with _lock:
        merged = _clean(dict(load() or {}, **changes))
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name("{0}.{1}.tmp".format(path.name, os.getpid()))
        tmp.write_text(json.dumps(merged), encoding="utf-8")
        os.replace(str(tmp), str(path))


def inject(page: str) -> str:
    """index.html with the saved preferences in it. Unchanged outside the desktop app.
    A <meta> and not a script: the page's CSP allows no inline script."""
    prefs = load()
    if prefs is None:
        return page
    tag = '<meta name="arkiv-ui-prefs" content="{0}">'.format(html.escape(json.dumps(prefs), quote=True))
    return page.replace("<head>", "<head>\n    " + tag, 1)
