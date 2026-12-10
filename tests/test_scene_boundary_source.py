"""Every scene says what placed its start_s (frames.boundary_source).

Clips under 60 s never ran scene detection — they got 3-5 evenly spaced frames —
yet get_scenes described every entry as "one scene-detect boundary", so an agent
would cut on a sample point as if it were a shot change. Long clips where the
scene pass finds nothing fall back to the same even sampling, so the label has
to be recorded at extraction time; it cannot be derived from duration later.
"""
import importlib
import shutil
import subprocess

import pytest

frames = importlib.import_module("frames")
config = importlib.import_module("config")
scenes = importlib.import_module("scenes")


def _fake_extract(monkeypatch, tmp_path):
    monkeypatch.setattr(frames, "THUMBNAILS_DIR", tmp_path)

    def _to(video_path, t, out, lut=None):
        out.write_bytes(b"\xff\xd8\xff")
        return True
    monkeypatch.setattr(frames, "_extract_frame_to", _to)
    monkeypatch.setattr(frames, "_is_still_raster", lambda p: False)


def test_short_clip_frames_are_fixed_samples(monkeypatch, tmp_path):
    _fake_extract(monkeypatch, tmp_path)
    out = frames.extract_frames("/x/short.mp4", 30.0, 25.0, force=True)
    assert len(out) == 5
    assert {f["boundary_source"] for f in out} == {"fixed-sample"}


def test_long_clip_without_cuts_falls_back_to_fixed_samples(monkeypatch, tmp_path):
    _fake_extract(monkeypatch, tmp_path)
    monkeypatch.setattr(frames, "_extract_scene_persistent", lambda *a, **k: [])
    out = frames.extract_frames("/x/long.mp4", 120.0, 25.0, force=True)
    assert out
    assert {f["boundary_source"] for f in out} == {"fixed-sample"}


@pytest.mark.skipif(not shutil.which(config.FFMPEG_PATH or "ffmpeg"), reason="ffmpeg not installed")
def test_long_clip_cut_is_labelled_scene_detect(monkeypatch, tmp_path):
    clip = tmp_path / "two_scenes.mp4"
    subprocess.run(
        [config.FFMPEG_PATH, "-v", "error", "-y",
         "-f", "lavfi", "-i", "color=c=red:s=160x90:d=1:r=10",
         "-f", "lavfi", "-i", "color=c=blue:s=160x90:d=1:r=10",
         "-filter_complex", "[0:v][1:v]concat=n=2:v=1[v]", "-map", "[v]",
         "-pix_fmt", "yuv420p", str(clip)],
        check=True,
    )
    monkeypatch.setattr(frames, "THUMBNAILS_DIR", tmp_path)
    # duration_s >= 60 routes to the scene-detect path; the file itself is 2 s.
    out = frames.extract_frames(str(clip), 61.0, 10.0, force=True)
    cuts = [f for f in out if 0.8 <= f["timestamp_s"] <= 1.2]
    assert cuts and cuts[0]["boundary_source"] == "scene-detect"


def test_boundary_source_persists_and_survives_a_vision_rewrite(tmp_db):
    db = importlib.import_module("db")
    db.upsert({"path": "/tmp/a.mp4", "filename": "a.mp4", "duration_s": 30.0})
    with db.get_conn() as conn:
        mid = conn.execute("SELECT id FROM media").fetchone()[0]
    db.upsert_frame(media_id=mid, frame_index=0, timestamp_s=7.5,
                    boundary_source="fixed-sample")
    # A later write that does not know the source (e.g. a vision update) must
    # not erase it.
    db.upsert_frame(media_id=mid, frame_index=0, timestamp_s=7.5, description="d")
    row = db.get_frames(mid)[0]
    assert row["boundary_source"] == "fixed-sample"
    assert row["description"] == "d"


def _frame(**over):
    f = {"frame_index": 0, "timestamp_s": 0.0, "description": "",
         "thumbnail_path": "thumbnails/a.jpg"}
    f.update(over)
    return f


def test_scenes_carry_boundary_source_when_recorded(monkeypatch):
    monkeypatch.setattr(scenes, "_display_path", lambda p: p)
    monkeypatch.setattr(scenes, "_resolve_media_path", lambda p: p)
    rec = {"duration_s": 10.0}
    fr = [_frame(boundary_source="fixed-sample")]
    mcp_scene = scenes._scenes_for_mcp(1, rec, fr)["scenes"][0]
    http_scene = scenes._scenes_payload(1, rec, fr)["scenes"][0]
    assert mcp_scene["boundary_source"] == "fixed-sample"
    assert http_scene["boundary_source"] == "fixed-sample"
    # right after the keyframe key on both surfaces
    assert list(mcp_scene)[-1] == "boundary_source"
    assert list(http_scene)[-2:] == ["keyframe_url", "boundary_source"]


def test_legacy_frames_omit_boundary_source(monkeypatch):
    """NULL = ingested before the column existed — unknown, so absent rather
    than guessed (and every pre-existing body stays byte-identical)."""
    monkeypatch.setattr(scenes, "_display_path", lambda p: p)
    scene = scenes._scenes_for_mcp(1, {"duration_s": 10.0},
                                   [_frame(boundary_source=None)])["scenes"][0]
    assert "boundary_source" not in scene


def test_get_scenes_doc_no_longer_calls_every_scene_a_cut():
    pytest.importorskip("mcp")
    m = importlib.import_module("mcp_server")
    doc = m.get_scenes.__doc__ if hasattr(m.get_scenes, "__doc__") else ""
    assert "Each scene is one\n    scene-detect boundary" not in doc
    assert "boundary_source" in doc and "fixed-sample" in doc


# ── dissolve / cross-fade detection ──────────────────────────────────────────
_HAVE_FFMPEG = bool(shutil.which(config.FFMPEG_PATH or "ffmpeg")) and bool(
    shutil.which(config.FFPROBE_PATH or "ffprobe"))
needs_ffmpeg = pytest.mark.skipif(not _HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")


def _xfade_clip(path, transition="fade"):
    """red 3 s → 1 s xfade → blue: the change is spread over 25 frames, none of
    which crosses the scene>0.3 hard-cut threshold."""
    subprocess.run(
        [config.FFMPEG_PATH, "-v", "error", "-y",
         "-f", "lavfi", "-i", "color=c=red:s=160x90:d=3:r=25",
         "-f", "lavfi", "-i", "color=c=blue:s=160x90:d=3:r=25",
         "-filter_complex",
         "[0:v][1:v]xfade=transition={0}:duration=1:offset=2,format=yuv420p[v]".format(transition),
         "-map", "[v]", str(path)],
        check=True,
    )


def _cut_clip(path):
    subprocess.run(
        [config.FFMPEG_PATH, "-v", "error", "-y",
         "-f", "lavfi", "-i", "color=c=red:s=160x90:d=2:r=25",
         "-f", "lavfi", "-i", "color=c=blue:s=160x90:d=2:r=25",
         "-filter_complex", "[0:v][1:v]concat=n=2:v=1[v]", "-map", "[v]",
         "-pix_fmt", "yuv420p", str(path)],
        check=True,
    )


@needs_ffmpeg
def test_detect_dissolves_finds_the_crossfade(tmp_path):
    clip = tmp_path / "xfade.mp4"
    _xfade_clip(clip)
    found = frames._detect_dissolves(str(clip), 60.0)
    assert len(found) == 1
    assert 2.0 <= found[0] <= 3.0          # inside the 2 s → 3 s dissolve


@needs_ffmpeg
def test_detect_dissolves_ignores_a_hard_cut(tmp_path):
    clip = tmp_path / "cut.mp4"
    _cut_clip(clip)
    assert frames._detect_dissolves(str(clip), 60.0) == []


@needs_ffmpeg
def test_scene_pass_labels_the_dissolve(monkeypatch, tmp_path):
    """Before: the scene pass found nothing on this clip and the caller fell back
    to even sampling. Now the dissolve itself becomes a scene boundary."""
    clip = tmp_path / "xfade.mp4"
    _xfade_clip(clip)
    monkeypatch.setattr(frames, "THUMBNAILS_DIR", tmp_path)
    out = frames._extract_scene_persistent(str(clip), 5.0, "xfade")
    assert [f["boundary_source"] for f in out] == ["dissolve"]
    assert 2.0 <= out[0]["timestamp_s"] <= 3.0


@needs_ffmpeg
def test_hard_cut_results_unchanged_by_dissolve_pass(monkeypatch, tmp_path):
    clip = tmp_path / "cut.mp4"
    _cut_clip(clip)
    monkeypatch.setattr(frames, "THUMBNAILS_DIR", tmp_path)
    with_pass = frames._extract_scene_persistent(str(clip), 4.0, "cut_a")
    monkeypatch.setattr(frames, "_detect_dissolves", lambda *a, **k: [])
    without = frames._extract_scene_persistent(str(clip), 4.0, "cut_b")
    strip = lambda rs: [(r["index"], r["timestamp_s"], r["boundary_source"]) for r in rs]
    assert strip(with_pass) == strip(without)
    assert {r["boundary_source"] for r in with_pass} == {"scene-detect"}


def test_dissolve_near_a_cut_is_merged_and_cap_still_applies(monkeypatch, tmp_path):
    _fake_extract(monkeypatch, tmp_path)

    class _P:
        returncode = 0
        stderr = "\n".join("x pts_time:{0} y".format(t) for t in (10.0, 20.0, 30.0))
    monkeypatch.setattr(frames.subprocess, "run", lambda *a, **k: _P())
    # 10.3 is within DISSOLVE_MERGE_S of the 10.0 cut → dropped; 15/25/35 kept.
    monkeypatch.setattr(frames, "_detect_dissolves",
                        lambda *a, **k: [10.3, 15.0, 25.0, 35.0])
    out = frames._extract_scene_persistent("/x/v.mp4", 100.0, "v", max_frames=10, force=True)
    assert [(f["timestamp_s"], f["boundary_source"]) for f in out] == [
        (10.0, "scene-detect"), (15.0, "dissolve"), (20.0, "scene-detect"),
        (25.0, "dissolve"), (30.0, "scene-detect"), (35.0, "dissolve")]
    capped = frames._extract_scene_persistent("/x/v.mp4", 100.0, "v", max_frames=3, force=True)
    assert len(capped) == 3


def test_dissolve_pass_failure_keeps_hard_cuts(monkeypatch, tmp_path):
    _fake_extract(monkeypatch, tmp_path)

    class _P:
        returncode = 0
        stderr = "x pts_time:10.0 y"
        stdout = "160,90"   # the ffprobe call, so the decode Popen is reached
    monkeypatch.setattr(frames.subprocess, "run", lambda *a, **k: _P())
    monkeypatch.setattr(frames.subprocess, "Popen",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("boom")))
    out = frames._extract_scene_persistent("/x/v.mp4", 100.0, "v", force=True)
    assert [f["boundary_source"] for f in out] == ["scene-detect"]
