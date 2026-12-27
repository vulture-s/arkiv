"""--refresh must not blank the frame descriptions it has not replaced yet.

A refresh re-extracts every clip's frames first and runs the vision model after the
whole batch. The first phase deleted the frame rows and wrote them back without their
description, tags, focus score or exposure, so skipping vision, a vision service that is
down, or stopping the run in between left the library without them — hours of GPU work,
and for a hosted model money. Driven through ingest.main(); only the media tools and the
model are stand-ins.
"""
import importlib
import json
import sys

import pytest


ANALYSIS = dict(description="a dog runs into the sea", tags="dog,sea", content_type="B-Roll", focus_score=4,
                exposure="normal", stability="steady", audio_quality="clean", atmosphere="calm", energy="high",
                edit_position="opening", edit_reason="sets the scene")
MOTION = json.dumps({"label": "pan"})


@pytest.fixture
def clip(tmp_db, tmp_path, monkeypatch):
    """One indexed clip with two described frames → object that runs a refresh over it."""
    db = importlib.import_module("db")
    ingest = importlib.import_module("ingest")
    media_dir = tmp_path / "footage"
    media_dir.mkdir()
    path = media_dir / "C0001.mp4"
    path.write_bytes(b"x")
    monkeypatch.setattr(ingest.config, "IMPORT_TIMINGS_PATH", tmp_path / "bench_ingest.json")
    for name in ("_preflight_vision_model", "_unload_ollama_model", "_ensure_vision_ready", "run_proxy_phase"):
        monkeypatch.setattr(ingest, name, lambda *a, **k: None)
    monkeypatch.setattr(ingest.config, "VISION_FALLBACK_MODEL", "")

    class Clip:
        frames = [(0, 0.0), (1, 10.0)]  # what the next extraction finds: (index, time)
        file_hash = "same-bytes"
        vision_calls = 0

        def record(self):
            return {"path": db.to_relative(str(path)), "filename": path.name, "ext": ".mp4", "duration_s": 20.0,
                    "file_hash": self.file_hash,
                    "_frames": [{"index": i, "timestamp_s": t, "thumbnail_path": "thumbs/f{0}.jpg".format(i)}
                                for i, t in self.frames]}

        def refresh(self, *flags, vision=None):
            def describe(paths, model=None):
                self.vision_calls += 1
                return vision(paths)

            monkeypatch.setattr(ingest, "process_file", lambda *a, **k: self.record())
            monkeypatch.setattr(ingest.vis, "describe_frames", describe)
            monkeypatch.setattr(sys, "argv", ["ingest.py", "--dir", str(media_dir), "--refresh", "--no-embed"]
                                + list(flags))
            try:
                ingest.main()
            except (SystemExit, KeyboardInterrupt) as exc:
                return exc
            return None

        def rows(self):
            with db.get_conn() as c:
                return [dict(r) for r in c.execute("SELECT * FROM frames ORDER BY frame_index")]

        def media(self):
            with db.get_conn() as c:
                return dict(c.execute("SELECT * FROM media").fetchone())

        def auto_tags(self):
            with db.get_conn() as c:
                return {r[0] for r in c.execute("SELECT name FROM tags WHERE source='auto'")}

    clip = Clip()
    record = clip.record()
    frames = record.pop("_frames")
    db.upsert(record)
    mid = clip.media()["id"]
    for f in frames:
        db.upsert_frame(mid, f["index"], f["timestamp_s"], thumbnail_path=f["thumbnail_path"],
                        **dict(ANALYSIS, description="{0} #{1}".format(ANALYSIS["description"], f["index"])))
        db.set_frame_camera_motion(mid, f["index"], MOTION)
    for tag in ("dog", "sea"):
        db.add_tag(mid, tag, source="auto")
    db.update_media_frame_tags(mid, json.dumps([{"description": ANALYSIS["description"], "tags": ["dog", "sea"]}] * 2))
    return clip


def _good(text):
    return lambda paths: [dict(description="{0} {1}".format(text, i), tags=["new"], focus_score=5)
                          for i, _ in enumerate(paths)]


def _down(paths):
    return [{"description": "", "tags": [], "error": "connection refused"} for _ in paths]


def _raises(paths):
    raise ConnectionError("connection refused")


def _stopped(paths):
    raise KeyboardInterrupt()


def _assert_untouched(rows):
    assert [r["description"] for r in rows] == ["a dog runs into the sea #0", "a dog runs into the sea #1"]
    for r in rows:
        assert {k: r[k] for k in ANALYSIS if k != "description"} == \
            {k: v for k, v in ANALYSIS.items() if k != "description"}
        assert r["camera_motion"] == MOTION


@pytest.mark.parametrize("flags, vision", [
    (["--skip-vision"], None),
    ([], _down),
    (["--skip-failed"], _down),
    ([], _raises),
    ([], _stopped),
], ids=["skip-vision", "service-down", "service-down-skip-failed", "service-raises", "stopped-midway"])
def test_descriptions_survive_a_refresh_without_vision(clip, flags, vision):
    clip.refresh(*flags, vision=vision)
    assert clip.vision_calls == (0 if vision is None else 1)
    _assert_untouched(clip.rows())
    assert [f["description"] for f in json.loads(clip.media()["frame_tags"])] != ["", ""]
    assert clip.auto_tags() == {"dog", "sea"}


def test_a_missing_vision_model_leaves_descriptions_alone(clip, monkeypatch):
    ingest = importlib.import_module("ingest")

    def not_installed():
        raise SystemExit(4)

    monkeypatch.setattr(ingest, "_preflight_vision_model", not_installed)
    assert clip.refresh(vision=_good("unused")).code == 4
    _assert_untouched(clip.rows())


def test_vision_success_replaces_them(clip):
    assert clip.refresh(vision=_good("new")) is None
    rows = clip.rows()
    assert [r["description"] for r in rows] == ["new 0", "new 1"]
    assert [(r["tags"], r["focus_score"], r["exposure"]) for r in rows] == [("new", 5, None)] * 2
    assert clip.auto_tags() == {"new"}


def test_only_the_frame_that_failed_keeps_the_old_one(clip):
    def second_fails(paths):
        return [_good("new")(paths)[0], {"description": "", "tags": [], "error": "bad json"}]

    clip.refresh("--skip-failed", vision=second_fails)
    rows = clip.rows()
    assert [r["description"] for r in rows] == ["new 0", "a dog runs into the sea #1"]
    assert [r["exposure"] for r in rows] == [None, "normal"], "one frame never mixes two runs"
    rolled_up = json.loads(clip.media()["frame_tags"])
    assert [f["description"] for f in rolled_up] == ["new 0", "a dog runs into the sea #1"]
    assert rolled_up[1]["tags"] == ["dog", "sea"]
    assert clip.auto_tags() == {"new", "dog", "sea"}


def test_a_description_follows_its_picture_not_its_index(clip):
    """Scene detection now also finds a cut at 5 s: everything after it moves up one."""
    clip.frames = [(0, 0.0), (1, 5.0), (2, 10.02)]
    clip.refresh("--skip-vision")
    assert [(r["timestamp_s"], r["description"]) for r in clip.rows()] == [
        (0.0, "a dog runs into the sea #0"), (5.0, ""), (10.02, "a dog runs into the sea #1")]


def test_a_replaced_file_does_not_inherit_the_old_pictures(clip):
    clip.file_hash = "other-bytes"  # same name, different content
    clip.refresh("--skip-vision")
    assert [r["description"] for r in clip.rows()] == ["", ""]


def test_a_library_from_before_file_hashes_still_keeps_them(clip):
    db = importlib.import_module("db")
    with db.get_conn() as c:
        c.execute("UPDATE media SET file_hash=NULL")
    clip.refresh("--skip-vision")
    _assert_untouched(clip.rows())


def test_a_stored_frame_without_tags_does_not_break_the_run(clip):
    db = importlib.import_module("db")
    with db.get_conn() as c:
        c.execute("UPDATE frames SET tags=NULL")
    assert clip.refresh("--skip-failed", vision=_down) is None
    assert [r["description"] for r in clip.rows()] == ["a dog runs into the sea #0", "a dog runs into the sea #1"]


def test_the_run_says_the_descriptions_are_the_old_ones(clip, capsys):
    clip.refresh("--skip-vision")
    out = capsys.readouterr().out
    assert "previous descriptions" in out and "--refresh" in out
    clip.refresh(vision=_good("new"))
    assert "previous descriptions" not in capsys.readouterr().out
