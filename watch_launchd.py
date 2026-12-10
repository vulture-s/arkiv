#!/usr/bin/env python3
"""arkiv — run the folder watcher at login on macOS (Phase 11.5).

Installs a per-user LaunchAgent that runs `watch.py` on the roots you give it,
so cards and inbox folders are ingested without a terminal left open.

    python watch_launchd.py install ~/Movies/inbox /Volumes/SDCARD
    python watch_launchd.py install ~/Movies/inbox --debounce 10 --dry-run
    python watch_launchd.py status
    python watch_launchd.py uninstall

How it behaves:
  * RunAtLoad — starts at login.
  * KeepAlive/PathState on every root — launchd (re)starts the watcher whenever
    any root exists, so an unplugged card does not spin a crash loop; watch.py
    runs with --allow-missing and skips roots that aren't mounted yet.
  * ThrottleInterval 30 — a watcher that keeps dying is retried at most every 30 s.
  * Log: ~/Library/Logs/arkiv/watch.log (survives reboot, unlike /tmp).

macOS only; on other systems it exits 2 and says so. Docker cannot see
/Volumes, so this is for a native install (see Phase 11 notes in README).
"""
from __future__ import annotations

import argparse
import os
import plistlib
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence

LABEL = "com.arkiv.watch"
REPO = Path(__file__).resolve().parent


def agent_path(home: Optional[Path] = None) -> Path:
    return (home or Path.home()) / "Library" / "LaunchAgents" / (LABEL + ".plist")


def log_path(home: Optional[Path] = None) -> Path:
    return (home or Path.home()) / "Library" / "Logs" / "arkiv" / "watch.log"


def normalize_roots(roots: Sequence[str]) -> List[str]:
    """Absolute, de-duplicated, order-preserving. launchd has no shell, so a
    relative path or a literal `~` would be resolved against `/` and silently
    watch nothing."""
    out: List[str] = []
    for r in roots:
        p = str(Path(os.path.expanduser(r)).resolve(strict=False))
        if p not in out:
            out.append(p)
    return out


def build_plist(roots: Sequence[str], python: str, debounce: float = 5.0,
                home: Optional[Path] = None) -> Dict:
    if not roots:
        raise ValueError("at least one root is required")
    for r in roots:
        if not os.path.isabs(r):
            raise ValueError("root must be absolute: %r" % r)
    args = [python, str(REPO / "watch.py"), *roots, "--debounce", str(debounce), "--allow-missing"]
    return {
        "Label": LABEL,
        "ProgramArguments": args,
        "WorkingDirectory": str(REPO),
        "RunAtLoad": True,
        "KeepAlive": {"PathState": {r: True for r in roots}},
        "ThrottleInterval": 30,
        "EnvironmentVariables": {
            # launchd's PATH lacks Homebrew; ingest needs ffmpeg/ffprobe.
            "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            "PYTHONUNBUFFERED": "1",
        },
        "StandardOutPath": str(log_path(home)),
        "StandardErrorPath": str(log_path(home)),
    }


def _launchctl(*args: str, run=subprocess.run) -> int:
    return run(["launchctl", *args], capture_output=True, text=True, encoding="utf-8", errors="replace").returncode


def install(roots: Sequence[str], debounce: float, dry_run: bool = False,
            python: Optional[str] = None, home: Optional[Path] = None, run=subprocess.run) -> int:
    roots = normalize_roots(roots)
    plist = build_plist(roots, python or sys.executable, debounce, home)
    dst = agent_path(home)
    domain = "gui/%d" % os.getuid()
    present = [r for r in roots if os.path.isdir(r)]
    print("  agent : %s" % dst)
    print("  roots : %s" % ", ".join(roots))
    if len(present) < len(roots):
        print("  note  : not present now (will start when mounted): %s"
              % ", ".join(r for r in roots if r not in present))
    if dry_run:
        sys.stdout.write(plistlib.dumps(plist).decode())
        print("  (dry run — nothing written, launchctl not called)")
        return 0
    dst.parent.mkdir(parents=True, exist_ok=True)
    log_path(home).parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".plist.tmp")
    tmp.write_bytes(plistlib.dumps(plist))
    os.replace(tmp, dst)
    _launchctl("bootout", "%s/%s" % (domain, LABEL), run=run)  # fine if not loaded
    rc = _launchctl("bootstrap", domain, str(dst), run=run)
    if rc != 0:
        print("  launchctl bootstrap failed (rc=%d); plist left at %s" % (rc, dst))
        return 1
    print("  loaded — log: %s" % log_path(home))
    return 0


def uninstall(home: Optional[Path] = None, run=subprocess.run) -> int:
    dst = agent_path(home)
    _launchctl("bootout", "gui/%d/%s" % (os.getuid(), LABEL), run=run)
    if dst.exists():
        dst.unlink()
        print("  removed %s" % dst)
    else:
        print("  not installed")
    return 0


def status(home: Optional[Path] = None, run=subprocess.run) -> int:
    dst = agent_path(home)
    if not dst.exists():
        print("  not installed")
        return 1
    plist = plistlib.loads(dst.read_bytes())
    roots = list((plist.get("KeepAlive") or {}).get("PathState", {}))
    rc = _launchctl("print", "gui/%d/%s" % (os.getuid(), LABEL), run=run)
    print("  installed : %s" % dst)
    print("  roots     : %s" % ", ".join(roots))
    print("  loaded    : %s" % ("yes" if rc == 0 else "no"))
    return 0 if rc == 0 else 1


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Run the arkiv folder watcher at login (macOS)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pi = sub.add_parser("install", help="install (or replace) the login agent")
    pi.add_argument("roots", nargs="+")
    pi.add_argument("--debounce", type=float, default=5.0)
    pi.add_argument("--dry-run", action="store_true", help="print the plist; write nothing")
    sub.add_parser("uninstall", help="unload and remove the login agent")
    sub.add_parser("status", help="show whether the agent is installed and loaded")
    a = ap.parse_args(argv)
    if sys.platform != "darwin":
        print("watch_launchd.py is macOS-only (launchd). On %s run `python watch.py <roots>` "
              "under your own service manager." % sys.platform)
        return 2
    if a.cmd == "install":
        return install(a.roots, a.debounce, a.dry_run)
    if a.cmd == "uninstall":
        return uninstall()
    return status()


if __name__ == "__main__":
    sys.exit(main())
