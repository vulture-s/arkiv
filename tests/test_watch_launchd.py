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


# ---- Phase 11.4: pattern roots + --from-settings ----

def test_pattern_root_expands_on_each_call(tmp_path):
    import watch
    w = watch.Watcher([str(tmp_path / "SD*")], dispatch=lambda p: True)
    assert w.has_patterns and w.roots_alive() == []
    (tmp_path / "SD_A").mkdir()
    (tmp_path / "other").mkdir()
    (tmp_path / "SD_file").write_text("x")          # a file never counts as a root
    assert w.roots_alive() == [tmp_path / "SD_A"]
    (tmp_path / "SD_B").mkdir()
    assert w.roots_alive() == [tmp_path / "SD_A", tmp_path / "SD_B"]


def test_pattern_root_scans_matching_card(tmp_path):
    import watch
    card = tmp_path / "SDCARD1"
    card.mkdir()
    (card / "C001.mp4").write_bytes(b"\0" * 10)
    w = watch.Watcher([str(tmp_path / "SDCARD*")], dispatch=lambda p: True)
    assert [p.name for p in w._scan(w.roots_alive())] == ["C001.mp4"]


def test_plist_with_pattern_or_settings_keeps_alive_unconditionally(tmp_path):
    p = wl.build_plist(["/Volumes/SD*"], "/py", home=tmp_path)
    assert p["KeepAlive"] is True
    q = wl.build_plist([], "/py", home=tmp_path, from_settings=True)
    assert q["KeepAlive"] is True and q["ProgramArguments"][-1] == "--from-settings"


def test_from_settings_without_any_root_is_refused():
    with pytest.raises(ValueError):
        wl.build_plist([], "/py")


def test_watch_from_settings_reads_setting(tmp_path, monkeypatch, capsys):
    import watch
    import settings
    monkeypatch.setattr(settings, "watch_roots", lambda project=None: str(tmp_path / "gone") + "; " + str(tmp_path / "SD*"))
    monkeypatch.setattr(sys, "argv", ["watch.py", "--from-settings", "--allow-missing", "--once"])
    monkeypatch.setattr(watch.Watcher, "load_known", lambda self: None)
    watch.main()
    out = capsys.readouterr().out
    assert "skipping (not present): " + str(tmp_path / "gone") in out
    assert "dispatched 0 file(s)" in out


@pytest.mark.parametrize("entry,ok", [
    ("/Volumes/SDCARD*", True), ("/Volumes/*", True), ("/Users/x/inbox", True),
    ("inbox", False), ("/", False), ("/Vol*/x", False),
])
def test_watch_root_validation(entry, ok):
    import settings
    assert (settings.watch_root_problem(entry) is None) is ok


def test_watch_roots_setting_rejects_bad_entry(tmp_db):
    import importlib
    settings = importlib.reload(importlib.import_module("settings"))
    with pytest.raises(settings.SettingError):
        settings.put({"watch.roots": "/Users/x/in; relative/path"})
    settings.put({"watch.roots": "~/in; /Volumes/SD*"})
    assert settings.split_watch_roots(settings.watch_roots())[1] == "/Volumes/SD*"
