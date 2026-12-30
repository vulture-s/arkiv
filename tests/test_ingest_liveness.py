"""A long healthy import is not killed; a stuck one still is.

A 1454 s 4K60 clip was stopped at 2182 s while it was working: scene detection reads
the whole file twice without printing anything, and neither limit knew about it.
"""
import importlib
import shutil
import subprocess
import sys
import time

import pytest

import config
import frames
import ingest_budget as ib
import liveness
import proctree

LINE = '__ARKIV__ {"t": "alive"}\n'
needs_ffmpeg = pytest.mark.skipif(
    not shutil.which(config.FFMPEG_PATH or "ffmpeg"), reason="ffmpeg not installed")


@pytest.fixture
def pulses(monkeypatch, capsys):
    """Counts the liveness lines since the last call, without the interval limit."""
    monkeypatch.setenv(liveness.ENV, "1")
    monkeypatch.setattr(liveness, "INTERVAL_S", 0.0)
    return lambda: capsys.readouterr().out.count(LINE)


def _py(code):
    return [sys.executable, "-c", code]


# ── the line itself ───────────────────────────────────────────────────────────

def test_pulse_is_silent_in_a_terminal_run(monkeypatch, capsys):
    monkeypatch.delenv(liveness.ENV, raising=False)
    monkeypatch.setattr(liveness, "_last", [float("-inf")])
    liveness.pulse()
    assert capsys.readouterr().out == ""


def test_pulse_prints_at_most_once_per_interval(monkeypatch, capsys):
    monkeypatch.setenv(liveness.ENV, "1")
    monkeypatch.setattr(liveness, "_last", [float("-inf")])
    for _ in range(1000):
        liveness.pulse()
    assert capsys.readouterr().out == LINE


def test_strip_restores_an_inline_marker_line():
    assert "".join(liveness.strip(x) for x in ("[3] a.mp4 >proxy" + LINE, LINE, " [OK]\n")) \
        == "[3] a.mp4 >proxy [OK]\n"
    other = '__ARKIV__ {"t": "stage", "stage": "frames"}\n'
    assert liveness.strip(other) == other


# ── ffmpeg passes ─────────────────────────────────────────────────────────────

def test_a_decode_that_stops_delivering_frames_is_killed(pulses):
    """The wedged-ffmpeg case: one frame, then nothing. No pulse may come from
    anywhere but the frame."""
    t0 = time.time()
    with liveness.Decode(_py("import sys,time; sys.stdout.write('f\\n'); sys.stdout.flush();"
                             " time.sleep(60)"), timeout=50, idle_s=1.0) as d:
        for _ in d.stdout:
            d.tick()
    assert d.stopped == "idle"
    assert time.time() - t0 < 20
    assert pulses() == 1


def test_a_decode_that_never_ends_is_killed_at_its_cap():
    with liveness.Decode(_py("import time\nwhile True: print('f', flush=True); time.sleep(.05)"),
                         timeout=1.5, idle_s=30) as d:
        for _ in d.stdout:
            d.tick()
    assert d.stopped == "timeout"


def test_a_decode_with_a_flood_on_stderr_does_not_block():
    with liveness.Decode(_py("import sys; sys.stderr.write('x' * 2000000); print('f')"),
                         timeout=30) as d:
        assert d.stdout.read().split() == [b"f"]
    assert (d.stopped, d.returncode) == (None, 0)
    assert len(d.stderr) == 2000000


def test_a_stuck_scene_pass_falls_back_to_even_sampling(monkeypatch, capsys):
    class Stuck(liveness.Decode):
        def __init__(self, cmd, timeout):
            super().__init__(_py("import time; time.sleep(60)"), timeout, idle_s=0.5)
    monkeypatch.setattr(liveness, "Decode", Stuck)
    assert frames._scene_cuts("/x/v.mp4", 50) is None
    assert "falling back to fixed frames" in capsys.readouterr().out


def _clip(path, src="testsrc2=s=320x180:d=4:r=25", audio=False):
    cmd = [config.FFMPEG_PATH, "-v", "error", "-y", "-f", "lavfi", "-i", src]
    if audio:
        cmd += ["-f", "lavfi", "-i", "sine=d=4"]
    subprocess.run(cmd + ["-pix_fmt", "yuv420p", str(path)], check=True)
    return str(path)


@needs_ffmpeg
def test_both_full_passes_report_every_frame(pulses, tmp_path):
    """A single shot has no cut at all, which is when `-progress` would be silent."""
    clip = _clip(tmp_path / "one_shot.mp4")
    assert frames._scene_cuts(clip, 60) == []
    assert pulses() == 100      # 4 s x 25 fps
    frames._detect_dissolves(clip, 60)
    assert pulses() == 40       # 4 s x 10 fps


@needs_ffmpeg
def test_encodes_and_audio_extraction_report_progress(pulses, tmp_path, monkeypatch):
    import ingest
    import transcribe
    clip = _clip(tmp_path / "a.mp4", audio=True)
    transcribe.Path(transcribe._to_wav(clip)).unlink()
    assert pulses() >= 1
    monkeypatch.setattr(config, "PROXIES_DIR", tmp_path / "proxies")
    assert ingest.generate_proxy(1, clip, hwaccel=False)
    assert pulses() >= 1


def test_repeated_ffmpeg_position_is_not_progress(pulses):
    """ffmpeg prints its progress block on a clock, stuck or not."""
    with liveness.ffmpeg_progress() as fd:
        subprocess.run(_py("print('out_time=N/A\\n' + 'out_time=00:00:01\\nprogress=continue\\n' * 50)"),
                       stdout=fd, check=True)
    assert pulses() == 1


# ── the watcher side ──────────────────────────────────────────────────────────

def test_liveness_lines_keep_a_run_alive_and_stay_out_of_its_output():
    r = proctree.run_tree_watched(
        _py("import os,time\nassert os.environ['ARKIV_LIVENESS'] == '1'\n"
            "print(' >frames', end='', flush=True)\n"
            "for _ in range(8):\n    print('__ARKIV__ {\"t\": \"alive\"}', flush=True); time.sleep(.4)\n"
            "print(' [OK]')"),
        stall_timeout=1.8, total_timeout=60)
    assert r.returncode == 0
    assert r.stdout == " >frames [OK]\n"


def test_import_screen_run_survives_on_liveness_lines_and_logs_none(monkeypatch, tmp_path, capsys):
    ri = importlib.import_module("routers.ingest")
    sent = []

    async def broadcast(msg):
        sent.append(msg)
    monkeypatch.setattr(ri.ingest_ws, "broadcast", broadcast)
    monkeypatch.setattr(ri, "_ingest_limits", lambda *a, **k: (3, 60))
    real_exec = ri.asyncio.create_subprocess_exec

    async def fake_exec(*cmd, **kw):
        assert kw["env"][liveness.ENV] == "1"
        return await real_exec(*_py(
            "import time\nprint('Found 1 media files. Processing 1')\n"
            "print('[1/1] a b.mp4 >probe', end='', flush=True)\n"
            "for _ in range(10):\n    print('__ARKIV__ {\"t\": \"alive\"}', flush=True); time.sleep(.5)\n"
            "print(' [2.0s] [OK]')"), **kw)
    monkeypatch.setattr(ri.asyncio, "create_subprocess_exec", fake_exec)
    ri.asyncio.run(ri._run_ingest_with_ws(tmp_path, 0))
    assert sent[-1]["type"] == "complete"
    assert (sent[-1]["ok"], sent[-1]["halted"]) == (1, None)
    log = capsys.readouterr().out
    assert "alive" not in log
    assert "[ingest-ws] [1/1] a b.mp4 >probe [2.0s] [OK]" in log


# ── the limits ────────────────────────────────────────────────────────────────

CLIP_S = 1454.0


def test_the_measured_clip_fits_with_room_to_spare():
    lim = ib.limits([CLIP_S])
    decode = CLIP_S * 1.1
    vision = 51 * 6.6
    assert lim.estimate_s > decode + vision * 0.8
    # The same clip on a PC with no usable graphics card and half the speed.
    slow = config.INGEST_MODEL_LOAD_SECONDS + 2 * decode + CLIP_S * 1.22 + 2 * vision
    assert lim.budget_s > 1.2 * slow
    # Both passes may use their own cap before the budget ends the run.
    assert 2 * frames._full_pass_timeout(CLIP_S) < lim.budget_s
    # One stuck ffmpeg costs one clip, not the import.
    assert liveness.DECODE_IDLE_S < config.INGEST_STALL_FLOOR_SECONDS


def test_frame_pass_cap_follows_the_clip_but_not_a_bogus_length():
    assert frames._full_pass_timeout(CLIP_S) > 1800
    assert frames._full_pass_timeout(60) == frames.FULL_PASS_FLOOR_S
    assert frames._full_pass_timeout(1e9) == frames.FULL_PASS_CAP_S


def test_only_clips_that_are_fully_decoded_pay_for_it():
    assert ib._clip_seconds(60) - ib._clip_seconds(59.9) > 60
    assert ib._clip_seconds(59.9) < 60


def test_single_clip_runs_keep_ten_minutes_unless_the_clip_is_long():
    assert ib.single_clip_seconds(None) == ib.single_clip_seconds(8) == 600
    assert ib.single_clip_seconds(CLIP_S) > CLIP_S * 4


def test_watch_folder_uses_the_clip_length(monkeypatch, tmp_path):
    import pathres
    import watch
    seen = []
    monkeypatch.setattr(pathres, "_probe_duration", lambda p: CLIP_S if "long" in p else None)

    class R:
        returncode, stdout, stderr = 0, "", ""
    monkeypatch.setattr(watch, "run_tree", lambda cmd, timeout: seen.append(timeout) or R())
    watch.ingest_file(tmp_path / "long.mp4")
    watch.ingest_batch([tmp_path / "long.mp4", tmp_path / "b.mp4"])
    assert seen == [ib.single_clip_seconds(CLIP_S), ib.single_clip_seconds(CLIP_S) + 600]


def test_scan_shows_the_limits_the_run_uses(fastapi_client, monkeypatch, tmp_path):
    ri = importlib.import_module("routers.ingest")
    monkeypatch.setenv("ARKIV_INGEST_ROOTS", str(tmp_path))
    lengths = {"a.mp4": 1454.0, "b.mp4": 20.0, "c.mp4": 300.0}
    for name in lengths:
        (tmp_path / name).write_bytes(b"\x00" * 64)
    monkeypatch.setattr(ri, "_probe_durations",
                        lambda paths: [lengths[ri.Path(p).name] for p in paths])
    monkeypatch.setattr(ri, "_unprocessed", lambda paths: [p for p in paths if "a.mp4" not in p])
    budgets = set()
    for limit, refresh in ((0, False), (1, False), (0, True), (1, True)):
        est = fastapi_client.post("/api/ingest/scan", json={
            "path": str(tmp_path), "limit": limit, "refresh": refresh}).json()["estimate"]
        stall, budget = ri._ingest_limits(tmp_path.resolve(), limit, refresh)
        assert (est["stall_s"], est["budget_s"]) == (round(stall), round(budget))
        budgets.add(est["budget_s"])
    assert len(budgets) == 4                 # refresh and limit both matter
