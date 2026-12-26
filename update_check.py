"""Is there a newer arkiv release? Asked only when the user switched it on.

The switch (Settings → System) is OFF by default, and off means no connection at
all: `state()` never opens one, and `refresh()` returns before it would. The
privacy page promises exactly that (site/src/pages/privacy.astro, row "updates"),
so change the two together.

Switched on, arkiv sends one GET to GitHub's public release endpoint, at most once
a day, while the app is open. GitHub sees an IP address and the program name — not
the installed version, not an account, nothing about the library. Nothing is
downloaded or installed: what comes back is reduced to a version number, and the
link in the UI is a constant there, never a URL taken from the response.

The choice is kept per machine, in the home folder:
  * not in the `settings` table — that lives inside each library's database, so
    opening another library would silently change the answer;
  * not in localStorage — the desktop app serves itself from a new port on every
    launch, and a new origin starts with empty storage.
A file that is missing or unreadable means "off".
"""
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import requests

import config

LATEST_URL = "https://api.github.com/repos/vulture-s/arkiv/releases/latest"

FRESH_S = 24 * 3600   # an answer is kept for a day
RETRY_S = 3600        # after a failed try, wait an hour
_TIMEOUT = (4, 8)     # connect, read — the UI is waiting on this

_VERSION = re.compile(r"v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})")

_file_lock = threading.Lock()      # read-modify-write of the state file
_request_lock = threading.Lock()   # one question to GitHub at a time


def _state_path() -> Path:
    return Path(os.getenv("ARKIV_UPDATE_STATE", str(Path.home() / ".arkiv-update-check.json"))).expanduser()


def _load() -> Dict[str, Any]:
    try:
        data = json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(data: Dict[str, Any]) -> None:
    p = _state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name("{0}.{1}.tmp".format(p.name, os.getpid()))
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(str(tmp), str(p))


def _parse(text: Any) -> Optional[Tuple[int, int, int]]:
    """"v1.11.0" → (1, 11, 0). Anything that is not a plain release number is None."""
    m = _VERSION.fullmatch(text.strip()) if isinstance(text, str) else None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def state() -> Dict[str, Any]:
    """What the UI shows. Reads the file only; never opens a connection."""
    data = _load()
    enabled = data.get("enabled") is True
    latest = _parse(data.get("latest")) if enabled else None
    checked = data.get("checked_at")
    # A local build may carry a suffix ("1.11.0+dryrun"); only the number counts.
    current = _parse(config.VERSION.split("+")[0])
    return {
        "enabled": enabled,
        "current": config.VERSION,
        "latest": "{0}.{1}.{2}".format(*latest) if latest else None,
        "newer": bool(latest and current and latest > current),
        "checked_at": checked if latest and isinstance(checked, (int, float)) else None,
        "failed": bool(enabled and data.get("failed")),
    }


def set_enabled(on: bool) -> None:
    # Both ways drop the previous answer: off keeps nothing, on asks afresh.
    with _file_lock:
        _save({"enabled": bool(on)})


def _due(data: Dict[str, Any], now: float) -> bool:
    tried = data.get("tried_at")
    if not isinstance(tried, (int, float)):
        return True
    age = now - tried
    # age < 0: the clock was set back. Asking once more beats never asking again.
    return age < 0 or age >= (RETRY_S if data.get("failed") else FRESH_S)


def _anonymous(request):
    """requests adds a matching ~/.netrc login when no auth is given. A developer's
    GitHub token must not ride along on this one."""
    return request


def _ask_github() -> Optional[str]:
    try:
        resp = requests.get(
            LATEST_URL, timeout=_TIMEOUT, auth=_anonymous,
            headers={"Accept": "application/vnd.github+json", "User-Agent": "arkiv"},
        )
        if resp.status_code != 200:
            return None
        body = resp.json()
    except (OSError, ValueError):   # requests' own errors are OSErrors; so is a missing CA file
        return None
    tag = body.get("tag_name") if isinstance(body, dict) else None
    return tag if _parse(tag) else None


def refresh(force: bool = False) -> Dict[str, Any]:
    """Ask GitHub if the switch is on and the last try is old enough, then state()."""
    with _request_lock:
        data = _load()
        if data.get("enabled") is not True or not (force or _due(data, time.time())):
            return state()
        tag = _ask_github()
        with _file_lock:
            data = _load()
            if data.get("enabled") is True:   # may have been switched off meanwhile
                now = int(time.time())
                data["tried_at"] = now
                data["failed"] = tag is None
                if tag is not None:
                    data["latest"], data["checked_at"] = tag, now
                try:
                    _save(data)
                except OSError:
                    pass   # full disk: the last saved answer stands
    return state()
