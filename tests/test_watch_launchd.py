"""Phase 11.5 — the login agent for watch.py (plist shape + install/uninstall wiring)."""
import plistlib
import subprocess
import sys

import pytest

import watch_launchd as wl


def _ok(cmd, **kw):
    return subprocess.CompletedProcess(cmd, 0, "", "")


def test_plist_shape(tmp_path):
    p = wl.build_plist(["/Volumes/SD", "/Users/x/inbox"], "/py", 7.0, home=tmp_path)
    assert p["Label"] == "com.arkiv.watch"
    args = p["ProgramArguments"]
    assert args[0] == "/py" and args[1].endswith("watch.py")
    assert args[2:4] == ["/Volumes/SD", "/Users/x/inbox"]
    assert args[-3:] == ["--debounce", "7.0", "--allow-missing"]
    assert p["RunAtLoad"] is True
    assert p["KeepAlive"] == {"PathState": {"/Volumes/SD": True, "/Users/x/inbox": True}}
    assert "/opt/homebrew/bin" in p["EnvironmentVariables"]["PATH"]
    assert p["StandardOutPath"].startswith(str(tmp_path))
    plistlib.loads(plistlib.dumps(p))  # serialisable


def test_relative_root_rejected():
    with pytest.raises(ValueError):
        wl.build_plist(["inbox"], "/py")


def test_empty_roots_rejected():
    with pytest.raises(ValueError):
        wl.build_plist([], "/py")


def test_normalize_expands_tilde_and_dedups(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    out = wl.normalize_roots(["~/in", str(tmp_path / "in"), "/Volumes/SD"])
    assert out[0] == str((tmp_path / "in").resolve())
    assert len(out) == 2 and out[1] == "/Volumes/SD"


def test_dry_run_writes_nothing(tmp_path, capsys):
    calls = []
    rc = wl.install([str(tmp_path)], 5.0, dry_run=True, python="/py", home=tmp_path,
                    run=lambda *a, **k: calls.append(a) or _ok(a))
    assert rc == 0 and calls == []
    assert not wl.agent_path(tmp_path).exists()
    assert "<key>Label</key>" in capsys.readouterr().out


def test_install_writes_and_bootstraps(tmp_path):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return _ok(cmd)

    rc = wl.install([str(tmp_path), "/Volumes/NOPE"], 5.0, python="/py", home=tmp_path, run=run)
    assert rc == 0
    dst = wl.agent_path(tmp_path)
    assert plistlib.loads(dst.read_bytes())["KeepAlive"]["PathState"]["/Volumes/NOPE"] is True
    assert [c[1] for c in calls] == ["bootout", "bootstrap"]
    assert calls[1][-1] == str(dst)


def test_install_reports_bootstrap_failure(tmp_path):
    def run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 5 if cmd[1] == "bootstrap" else 0, "", "")
    assert wl.install([str(tmp_path)], 5.0, python="/py", home=tmp_path, run=run) == 1


def test_uninstall_removes_plist_and_is_idempotent(tmp_path):
    wl.install([str(tmp_path)], 5.0, python="/py", home=tmp_path, run=_ok)
    assert wl.agent_path(tmp_path).exists()
    assert wl.uninstall(home=tmp_path, run=_ok) == 0
    assert not wl.agent_path(tmp_path).exists()
    assert wl.uninstall(home=tmp_path, run=_ok) == 0


def test_non_macos_exits_2(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "win32")
    assert wl.main(["status"]) == 2
    assert "macOS-only" in capsys.readouterr().out


# ---- watch.py --allow-missing ----

def test_allow_missing_skips_absent_and_exits_clean(tmp_path, monkeypatch, capsys):
    import watch
    monkeypatch.setattr(sys, "argv", ["watch.py", str(tmp_path / "gone"), "--allow-missing", "--once"])
    watch.main()  # no SystemExit
    assert "no watched root is present" in capsys.readouterr().out


def test_without_allow_missing_still_exits_1(tmp_path, monkeypatch):
    import watch
    monkeypatch.setattr(sys, "argv", ["watch.py", str(tmp_path / "gone"), "--once"])
    with pytest.raises(SystemExit) as e:
        watch.main()
    assert e.value.code == 1
