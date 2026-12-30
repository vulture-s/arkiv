"""The packaged app never started Ollama, and could not find ffmpeg.

Two failures with the same shape: both work perfectly from a dev shell and both
are invisible until someone runs the actual `.app`.

* `main.rs` contained the string "ollama" **zero times**. Vision tagging, chat and
  embeddings each soft-fail by design — a clip simply comes back with no
  description — so inside the bundle they all degraded silently.
* A Finder-launched app inherits a minimal PATH (`/usr/bin:/bin:/usr/sbin:/sbin`),
  not the shell's. Homebrew is not on it, so `faster-whisper` shelling out to a
  bare `ffmpeg` dies with `[Errno 2]` and takes the whole batch with it.

These are source assertions, not behaviour tests — the Rust shell has no test
harness and the failure only reproduces inside a real bundle. They exist so the
next person to touch `main.rs` cannot delete the fix without noticing. `cargo
check` on both macOS and Windows runners is what proves it compiles.
"""
from __future__ import annotations

import re
from pathlib import Path

_MAIN_RS = Path(__file__).resolve().parent.parent / "src-tauri" / "src" / "main.rs"
_CI = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "ci.yml"


def _src():
    return _MAIN_RS.read_text(encoding="utf-8")


def test_the_app_starts_ollama_when_nothing_is_serving():
    src = _src()
    assert "fn spawn_ollama_if_needed" in src
    assert "spawn_ollama_if_needed(" in src.split("fn spawn_ollama_if_needed", 1)[1], (
        "defined but never called"
    )


def test_it_probes_before_starting_one():
    """Starting a second daemon on a machine that already runs Ollama would fight
    the user's own install for the port."""
    body = _src().split("fn spawn_ollama_if_needed", 1)[1]
    assert "port_open(OLLAMA_PORT)" in body.split("\n}", 1)[0]


def test_only_an_ollama_we_started_is_killed_on_exit():
    """Killing a daemon we did not start would take down whatever else the user
    has pointed at it."""
    src = _src()
    assert "struct Ollama(Mutex<Option<Child>>)" in src
    assert "try_state::<Ollama>()" in src
    # The probe returns None when one is already running, so the state holds
    # nothing and the exit path has nothing to kill.
    body = _src().split("fn spawn_ollama_if_needed", 1)[1].split("\n}", 1)[0]
    assert "return None" in body


def test_the_backend_is_given_an_augmented_path():
    src = _src()
    assert "fn augmented_path" in src
    assert re.search(r'\.env\("PATH", augmented_path\(\)\)', src), (
        "the backend still inherits the Finder PATH"
    )


def test_homebrew_is_on_that_path():
    """The specific directory whose absence broke ffmpeg on every Apple Silicon
    install of the packaged app."""
    assert "/opt/homebrew/bin" in _src()


def test_the_existing_path_still_wins():
    """Prepending would shadow a binary the user deliberately put earlier on their
    own PATH — e.g. a pinned ffmpeg build."""
    body = _src().split("fn augmented_path", 1)[1].split("\n}", 1)[0]
    assert "let mut out = current.clone();" in body


def test_the_windows_only_code_is_actually_compiled_somewhere():
    """main.rs carries `#[cfg(windows)]` blocks that the macOS runner does not
    compile at all. Without a Windows job, a type error there first appears during
    a release build — after the tag is pushed."""
    assert "#[cfg(windows)]" in _src()
    ci = _CI.read_text(encoding="utf-8")
    assert "tauri-check-windows" in ci
    assert "runs-on: windows-latest" in ci


# ── exit cleanup ─────────────────────────────────────────────────────────────
# Found by actually quitting the packaged app rather than reading the code: with
# only `ExitRequested`, an Apple Event quit (⌘Q, `osascript -e 'quit app "arkiv"'`)
# never reached the cleanup at all, and every such quit left a uvicorn holding its
# port. Measured before the fix: `pgrep` finds the backend after the app is gone.


def test_cleanup_runs_on_both_exit_events():
    """`Exit` is the last event before the process ends and fires on every path;
    `ExitRequested` alone misses the Apple Event route."""
    src = _src()
    assert "RunEvent::ExitRequested { .. } | tauri::RunEvent::Exit" in src, (
        "the quit path that leaves orphans is the one not handled"
    )


def test_the_children_are_reaped_not_just_signalled():
    """kill() without wait() leaves a zombie for the life of the parent."""
    src = _src()
    tail = src.split(".run(|app_handle, event|", 1)[1]
    assert tail.count("child.kill()") == 2
    assert tail.count("child.wait()") == 2


def test_windows_stops_what_the_children_started_and_does_it_first():
    """`child.kill()` ends one process on Windows. taskkill /T finds the rest through
    the parent, so it has to run while the parent is still there."""
    src = _src()
    body = src.split("fn stop_descendants", 1)[1].split("\n}", 1)[0]
    assert '"taskkill"' in body and '"/T"' in body and "CREATE_NO_WINDOW" in body
    kills = [i for i in range(len(src)) if src.startswith("let _ = child.kill();", i)]
    assert len(kills) == 3
    for i in kills:
        assert "stop_descendants(&child);" in src[i - 80:i]


def test_closing_the_window_asks_but_cannot_be_trapped():
    src = _src()
    handler = src.split("CloseRequested { api, .. }", 1)[1].split(".invoke_handler", 1)[0]
    assert "asking.swap(true" in handler      # a second close goes through
    assert "thread::spawn" in handler         # a slow backend cannot freeze the window
    ask = src.split("fn ask_then_close", 1)[1].split("\n}", 1)[0]
    assert "try_lock()" in ask and "Duration::from_millis(1500)" in ask
    assert "None => true" in ask              # no answer = close


def test_taking_the_child_out_of_state_keeps_it_idempotent():
    """Both events can fire on one quit; the second must find nothing to kill."""
    tail = _src().split(".run(|app_handle, event|", 1)[1]
    assert tail.count(".lock().unwrap().take()") == 2
