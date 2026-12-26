"""An import first describes the pictures an earlier one left without a description.

An import saves every clip first and describes the pictures afterwards. When it was stopped
in between (stop button, sleep, Ollama gone), the clips were in the library, so the next
import of the same folder skipped them, and they stayed without a description. The page
told people to redo the whole folder.

Driven through ingest.main(); only the media tools and the model are stand-ins.
"""
import importlib
import json
import sys

import pytest


class Library:
    """A folder of clips, and an import over it. `log` holds what happened, in order."""

    def __init__(self, tmp_path, monkeypatch, capsys):
        self.db = importlib.import_module("db")
        self.ingest = importlib.import_module("ingest")
        self.embed = importlib.import_module("embed")
        self.root, self.mp, self.capsys = tmp_path, monkeypatch, capsys
        self.log, self.broken, self.installed, self.embedded = [], set(), True, None
        self.frames = {}

        ing = self.ingest
        health = importlib.import_module("health")
        monkeypatch.setattr(health, "preflight_paths", lambda: (True, []))
        monkeypatch.setattr(ing.tr, "warm_up", lambda: None)
        monkeypatch.setattr(ing.tr, "warm_up_ollama", lambda: None)
        monkeypatch.setattr(ing, "detect_gpu", lambda: "test")
        monkeypatch.setattr(ing, "_file_hash", lambda p: None)
        monkeypatch.setattr(ing.config, "IMPORT_TIMINGS_PATH", tmp_path / "bench_ingest.json")
        monkeypatch.setattr(ing.config, "VISION_FALLBACK_MODEL", "")
        for name in ("_preflight_vision_model", "_ensure_vision_ready", "run_proxy_phase"):
            monkeypatch.setattr(ing, name, lambda *a, **k: None)
        monkeypatch.setattr(ing, "_unload_ollama_model", lambda model: self.log.append(("unload", model)))
        monkeypatch.setattr(ing, "process_file", self._process)
        monkeypatch.setattr(ing.vis, "describe_frames", self._describe)
        monkeypatch.setattr(ing.vis, "is_model_installed", lambda name: self.installed)
        monkeypatch.setattr(self.embed, "run_embed",
                            lambda force_ids=None, **k: setattr(self, "embedded", set(force_ids or ())))

    # ── stand-ins ──
    def _process(self, path, skip_vision, existing=None, refresh=False, file_hash=None):
        self.log.append(("import", path.name))
        shots = []
        for i in range(self.frames.get(path.name, 1)):
            picture = self.root / "thumbs" / "{0}_{1}.jpg".format(path.stem, i)
            picture.parent.mkdir(exist_ok=True)
            picture.write_bytes(b"x")
            shots.append({"index": i, "timestamp_s": float(i), "thumbnail_path": str(picture)})
        return {"path": self.db.to_relative(str(path)), "filename": path.name, "ext": ".mp4",
                "duration_s": 1.0, "_frames": shots}

    def _describe(self, paths, model=None):
        out = []
        for p in paths:
            name = p.replace("\\", "/").rsplit("/", 1)[1][:-4]
            self.log.append(("describe", name))
            if "STOP" in self.broken:
                raise KeyboardInterrupt()
            if name in self.broken or "ALL" in self.broken:
                out.append({"description": "", "tags": [], "error": "no answer"})
            else:
                out.append({"description": "picture " + name, "tags": ["tag " + name], "focus_score": 4})
        return out

    # ── use ──
    def run(self, folder, names=(), *flags):
        """Import `folder` after putting `names` in it → (exit code, output)."""
        where = self.root / folder
        where.mkdir(exist_ok=True)
        for name in names:
            (where / name).write_bytes(b"x")
        self.log.clear()
        self.embedded = None
        self.mp.setattr(sys, "argv", ["ingest.py", "--dir", str(where)] + list(flags))
        code = 0
        try:
            self.ingest.main()
        except SystemExit as exc:
            code = exc.code
        except KeyboardInterrupt:
            code = "stopped"
        out = self.capsys.readouterr().out
        # The page reads an event only when it begins the line; behind a half-printed line it is lost.
        assert not [ln for ln in out.splitlines() if "__ARKIV__" in ln and not ln.startswith("__ARKIV__")]
        return code, out

    def stopped_import(self, folder, names):
        """The clips are saved, their pictures are not described."""
        self.broken = {"STOP"}
        assert self.run(folder, names, "--no-catch-up")[0] == "stopped"
        self.broken = set()

    def imported_before_the_column(self, folder, names):
        """The same, in a library that has no record of it."""
        self.stopped_import(folder, names)
        with self.db.get_conn() as c:
            c.execute("UPDATE media SET vision_pending=NULL")

    def descriptions(self):
        with self.db.get_conn() as c:
            return {(r[0], r[1]): r[2] or "" for r in c.execute(
                "SELECT m.filename, f.frame_index, f.description FROM media m JOIN frames f ON f.media_id=m.id")}

    def media(self, name):
        with self.db.get_conn() as c:
            return dict(c.execute("SELECT * FROM media WHERE filename=?", (name,)).fetchone())

    def described(self):
        return [what for kind, what in self.log if kind == "describe"]


@pytest.fixture
def lib(tmp_db, tmp_path, monkeypatch, capsys):
    return Library(tmp_path, monkeypatch, capsys)


def test_the_next_import_describes_what_a_stopped_one_left_before_it_takes_new_files(lib):
    lib.stopped_import("card", ["a.mp4", "b.mp4"])
    assert set(lib.descriptions().values()) == {""}

    code, out = lib.run("card", ["c.mp4"])

    assert code == 0
    assert lib.descriptions() == {("a.mp4", 0): "picture a_0", ("b.mp4", 0): "picture b_0", ("c.mp4", 0): "picture c_0"}
    steps = [s for s in lib.log if s[0] in ("describe", "import")]
    assert steps == [("describe", "a_0"), ("describe", "b_0"), ("import", "c.mp4"), ("describe", "c_0")]
    assert "2 clip(s) from earlier imports" in out and "--no-catch-up" in out
    # the text model comes next: the picture model must not stay in memory
    unloads = [i for i, s in enumerate(lib.log) if s[0] == "unload"]
    assert any(lib.log.index(("describe", "b_0")) < i < lib.log.index(("import", "c.mp4")) for i in unloads)
    # search finds them only when their index is rebuilt too
    assert {lib.media("a.mp4")["id"], lib.media("b.mp4")["id"]} <= lib.embedded

    lib.run("card")
    assert lib.described() == [], "nothing is owed any more"
    assert {lib.media(n)["vision_pending"] for n in ("a.mp4", "b.mp4", "c.mp4")} == {0}


def test_it_works_when_the_folder_has_nothing_new(lib):
    lib.stopped_import("card", ["a.mp4"])
    assert lib.run("card")[0] == 0
    assert lib.descriptions() == {("a.mp4", 0): "picture a_0"}
    assert ("import", "a.mp4") not in lib.log
    assert lib.embedded == {lib.media("a.mp4")["id"]}


def test_a_clip_half_described_keeps_what_it_had(lib):
    """What search reads is the clip's roll-up. It was built from the new descriptions
    alone, so the clip was no longer found by the ones it already had."""
    lib.frames["a.mp4"] = 3
    lib.broken = {"a_1"}
    lib.run("card", ["a.mp4"], "--skip-failed")
    assert lib.descriptions()[("a.mp4", 1)] == ""
    assert lib.media("a.mp4")["vision_pending"] == 1
    lib.broken = set()

    lib.run("card")

    assert lib.described() == ["a_1"], "only the picture that had none"
    clip = lib.media("a.mp4")
    assert [f["description"] for f in json.loads(clip["frame_tags"])] == ["picture a_0", "picture a_1", "picture a_2"]
    assert clip["vision_pending"] == 0
    with lib.db.get_conn() as c:
        tags = {r[0] for r in c.execute("SELECT name FROM tags WHERE source='auto'")}
    assert tags == {"tag a_0", "tag a_1", "tag a_2"}


def test_vision_only_keeps_the_earlier_descriptions_in_the_roll_up_too(lib):
    lib.frames["a.mp4"] = 2
    lib.broken = {"a_1"}
    lib.run("card", ["a.mp4"], "--skip-failed")
    lib.broken = set()

    lib.run("card", (), "--vision-only")

    clip = lib.media("a.mp4")
    assert [f["description"] for f in json.loads(clip["frame_tags"])] == ["picture a_0", "picture a_1"]
    assert clip["vision_pending"] == 0


@pytest.mark.parametrize("flag", ["--no-catch-up", "--skip-vision"])
def test_it_can_be_left_out(lib, flag):
    lib.stopped_import("card", ["a.mp4"])
    lib.run("card", ["b.mp4"], flag)
    assert "a_0" not in lib.described()
    assert lib.media("a.mp4")["vision_pending"] == 1, "still owed to the next import"


def test_pictures_left_out_on_purpose_are_not_owed(lib):
    lib.run("card", ["a.mp4"], "--skip-vision")
    assert lib.media("a.mp4")["vision_pending"] is None
    lib.run("other", ["b.mp4"])
    assert lib.described() == ["b_0"], "nobody asked for a's pictures: importing another folder leaves them alone"


def test_owed_clips_are_done_wherever_they_are_and_unknown_ones_only_in_this_folder(lib):
    lib.imported_before_the_column("old", ["x.mp4"])
    lib.stopped_import("card", ["a.mp4"])

    lib.run("other", ["n.mp4"])
    assert lib.described() == ["a_0", "n_0"]

    lib.run("old")
    assert lib.described() == ["x_0"]


def test_a_limit_does_not_become_the_whole_folder(lib):
    lib.imported_before_the_column("card", ["x.mp4", "y.mp4"])
    lib.stopped_import("other", ["a.mp4"])
    lib.run("card", ["n.mp4"], "--limit", "1")
    assert lib.described() == ["a_0", "n_0"]


def test_a_refresh_does_not_describe_its_own_files_twice(lib):
    lib.stopped_import("card", ["a.mp4"])
    lib.stopped_import("other", ["b.mp4"])
    lib.run("card", (), "--refresh")
    assert lib.described() == ["b_0", "a_0"]


def test_a_model_that_does_not_answer_does_not_stop_the_import(lib):
    lib.stopped_import("card", ["a.mp4"])
    lib.installed = None  # Ollama is not running
    code, out = lib.run("card", ["b.mp4"])
    assert code == 0
    assert ("import", "b.mp4") in lib.log and lib.described() == ["b_0"]
    assert "Catch-up: 1 of 1 clip(s) still have frames without a description" in out
    assert "Ollama does not answer" in out
    assert lib.media("a.mp4")["vision_pending"] == 1


def test_a_model_that_keeps_failing_is_not_asked_for_ever(lib):
    lib.frames.update({"a.mp4": 12, "b.mp4": 12, "c.mp4": 12})
    lib.stopped_import("card", ["a.mp4", "b.mp4", "c.mp4"])
    lib.broken = {"ALL"}
    code, out = lib.run("card")
    assert code == 0, "the import itself had nothing to do and nothing went wrong in it"
    assert len(lib.described()) == 24, "two clips in a row, then it stops"
    assert "keeps failing" in out
    assert {lib.media(n)["vision_pending"] for n in ("a.mp4", "b.mp4", "c.mp4")} == {1}


def test_ollama_going_away_leaves_the_rest_owed(lib, monkeypatch):
    lib.stopped_import("card", ["a.mp4", "b.mp4", "c.mp4"])
    lib.broken = {"b_0", "c_0"}
    monkeypatch.setattr(lib.ingest.vis, "is_model_installed", lambda name: None if "b_0" in lib.described() else True)
    code, out = lib.run("card")
    assert code == 0
    assert lib.described() == ["a_0", "b_0"], "no need to wait for the next clip to fail as well"
    assert [lib.media(n)["vision_pending"] for n in ("a.mp4", "b.mp4", "c.mp4")] == [0, 1, 1]


@pytest.mark.parametrize("other", ["owed", "new"])
def test_a_picture_the_model_cannot_describe_is_tried_once_more_and_then_left(lib, other):
    """Otherwise every import would start with it. Given up only when the model has
    described something else in the same run: then it is the picture."""
    lib.stopped_import("card", ["a.mp4"] + (["b.mp4"] if other == "owed" else []))
    lib.broken = {"a_0"}
    lib.run("card", ["n.mp4"] if other == "new" else ())
    assert lib.media("a.mp4")["vision_pending"] == 0
    lib.run("card")
    assert lib.described() == []


def test_alone_and_failing_it_stays_owed(lib):
    lib.stopped_import("card", ["a.mp4"])
    lib.broken = {"a_0"}
    lib.run("card")
    assert lib.media("a.mp4")["vision_pending"] == 1, "one failure says nothing about whose fault it is"


def test_an_error_in_the_extra_work_does_not_stop_the_import(lib, monkeypatch):
    lib.stopped_import("card", ["a.mp4"])
    monkeypatch.setattr(lib.ingest, "_store_missing_descriptions",
                        lambda *a: (_ for _ in ()).throw(RuntimeError("database is locked")))
    code, out = lib.run("card", ["b.mp4"])
    assert code == 0 and "database is locked" in out
    assert lib.descriptions()[("b.mp4", 0)] == "picture b_0"


def test_pictures_that_are_gone_are_not_counted(lib):
    lib.stopped_import("card", ["a.mp4", "b.mp4"])
    (lib.root / "thumbs" / "a_0.jpg").unlink()
    assert [c["filename"] for c in lib.db.missing_descriptions()] == ["b.mp4"]
    lib.run("card")
    assert lib.described() == ["b_0"]


# ── the server: scan, time limit, live progress ──────────────────────────────

@pytest.fixture
def scan(lib, fastapi_client, monkeypatch):
    from routers import ingest as ri
    monkeypatch.setenv("ARKIV_INGEST_ROOTS", str(lib.root))
    monkeypatch.setattr(ri, "_probe_durations", lambda paths: [10.0 for _ in paths])

    def go(folder, **body):
        r = fastapi_client.post("/api/ingest/scan", json=dict(body, path=str(lib.root / folder)))
        assert r.status_code == 200, r.text
        return r.json()
    return go


def test_the_scan_says_what_comes_first_and_how_long_it_takes(lib, scan):
    from routers import ingest as ri
    lib.frames["a.mp4"] = 500
    lib.stopped_import("card", ["a.mp4"])
    (lib.root / "card" / "new.mp4").write_bytes(b"x")

    d = scan("card")

    per_frame = lib.ingest.config.INGEST_PER_FRAME_SECONDS
    assert d["new"] == 1
    assert d["catch_up"]["clips"] == 1 and d["catch_up"]["seconds"] == round(500 * per_frame)
    assert d["catch_up"]["budget_s"] > d["estimate"]["budget_s"]
    # the run gets the time the page showed, with it and without it
    folder = lib.root / "card"
    assert round(ri._ingest_limits(folder, catch_up=True)[1]) == d["catch_up"]["budget_s"]
    assert round(ri._ingest_limits(folder)[1]) == d["estimate"]["budget_s"]
    assert scan("card", refresh=True)["catch_up"]["clips"] == 0


def test_the_options_reach_the_import(lib):
    from reqopts import _ingest_cmd_opts
    from routers.ingest import IngestRequest
    assert "--no-catch-up" not in _ingest_cmd_opts(IngestRequest(path="x"))
    assert "--no-catch-up" in _ingest_cmd_opts(IngestRequest(path="x", catch_up=False))


def test_the_page_hears_about_it_and_its_counts_stay_those_of_the_import(lib, monkeypatch, tmp_path):
    from tests.test_ingest_reconcile import _page_after
    lib.frames["a.mp4"] = 2
    lib.stopped_import("card", ["a.mp4", "b.mp4"])
    lib.broken = {"b_0"}
    monkeypatch.setattr(lib.ingest, "_STAGE_EVENTS", True)
    real = lib.ingest.vis.describe_frames

    def one_by_one(paths, model=None):
        import progress
        for i, _ in enumerate(paths):
            progress.report(stage="frames", done=i, total=len(paths))
        return real(paths, model)
    monkeypatch.setattr(lib.ingest.vis, "describe_frames", one_by_one)
    _, out = lib.run("card", ["n.mp4"])

    sent = _page_after(monkeypatch, tmp_path, out)

    steps = [m for m in sent if m["type"] == "catch_up"]
    assert [(m["filename"], m["index"], m["total"], m["frame"], m["frames"]) for m in steps[:-1]] == [
        ("a.mp4", 1, 2, 0, 2), ("a.mp4", 1, 2, 0, 2), ("a.mp4", 1, 2, 1, 2),
        ("b.mp4", 2, 2, 0, 1), ("b.mp4", 2, 2, 0, 1)]
    assert steps[-1]["status"] == "end"
    assert sent[-1]["type"] == "complete"
    assert sent[-1]["catch_up"] == {"total": 2, "done": 1, "reason": ""}
    assert (sent[-1]["ok"], sent[-1]["skipped"], sent[-1]["failed"], sent[-1]["not_reached"]) == (1, 2, 0, 0)
    assert sent[-1]["undescribed"] == 0, "b was given up"


def test_the_page_hears_how_many_clips_stay_without_a_description(lib, monkeypatch, tmp_path):
    """The run says "imported 2" either way."""
    from tests.test_ingest_reconcile import _page_after
    lib.broken = {"ALL"}
    monkeypatch.setattr(lib.ingest, "_STAGE_EVENTS", True)
    code, out = lib.run("card", ["a.mp4", "b.mp4"])
    assert code == 1
    end = _page_after(monkeypatch, tmp_path, out, returncode=1)[-1]
    assert (end["ok"], end["failed"], end["undescribed"], end["catch_up"]) == (2, 0, 2, None)


def test_a_clip_whose_description_failed_is_not_counted_as_described(lib, monkeypatch, tmp_path):
    from tests.test_ingest_reconcile import _page_after
    lib.broken = {"b_0"}
    monkeypatch.setattr(lib.ingest, "_STAGE_EVENTS", True)
    code, out = lib.run("card", ["a.mp4", "b.mp4", "c.mp4"], "--skip-failed")
    assert code == 0
    sent = [m for m in _page_after(monkeypatch, tmp_path, out) if m["type"] == "stage" and m["stage"] == "vision"]
    assert [(m["filename"], m.get("missing", False), m["counts"]["vision"]) for m in sent] == [
        ("a.mp4", False, 1), ("b.mp4", False, 2), ("b.mp4", True, 1), ("c.mp4", False, 2)]


def test_the_run_ends_on_the_page_even_when_the_library_cannot_be_read(lib, monkeypatch, tmp_path):
    from tests.test_ingest_reconcile import _page_after
    import routers.ingest as routes

    def broken():
        raise OSError("disk is gone")
    monkeypatch.setattr(routes.db, "vision_pending_count", broken)
    end = _page_after(monkeypatch, tmp_path, "")[-1]
    assert (end["type"], end["undescribed"]) == ("complete", None)


def test_runs_with_little_time_do_only_their_own_files(lib, fastapi_client, monkeypatch):
    """The folder watcher (ten minutes per file), one clip analysed again (ten minutes)
    and the import after an upload (time for the uploaded files)."""
    import proctree
    import watch
    from routers import ingest as ri
    lib.stopped_import("card", ["a.mp4"])
    clip = lib.root / "card" / "a.mp4"
    seen = []

    class Done:
        returncode, stdout, stderr, timed_out = 0, "", "", False

    def note(cmd, **kw):
        seen.append([str(c) for c in cmd])
        return Done()
    monkeypatch.setattr(watch, "run_tree", note)
    monkeypatch.setattr(proctree, "run_tree", note)
    monkeypatch.setattr(proctree, "run_tree_watched", note)
    monkeypatch.setattr(ri, "_resolve_media_path", lambda *a, **k: str(clip))

    watch.ingest_file(clip)
    watch.ingest_batch([clip])
    assert fastapi_client.post("/api/media/{0}/reingest".format(lib.media("a.mp4")["id"])).status_code == 200
    ri._bg_ingest(str(clip.parent))

    assert len(seen) == 4 and all("--no-catch-up" in cmd for cmd in seen)


@pytest.mark.parametrize("body, counted", [({}, True), ({"catch_up": False}, False), ({"skip_vision": True}, False)])
def test_the_run_gets_the_time_the_extra_work_needs(lib, fastapi_client, monkeypatch, body, counted):
    """Both ways to start an import. Without it the extra work runs into the time limit."""
    import asyncio
    import proctree
    from reqopts import _ingest_cmd_opts
    from routers import ingest as ri
    folder, asked = lib.root / "card", []
    folder.mkdir()

    def limits(target, limit=0, recursive=False, refresh=False, catch_up=False):
        asked.append(catch_up)
        return 300, 300

    class Child:
        returncode, stdout, stderr = 0, "", ""

    real_exec = asyncio.create_subprocess_exec

    async def child(*cmd, **kw):
        return await real_exec(sys.executable, "-c", "pass", **kw)

    async def nobody(msg):
        pass
    monkeypatch.setenv("ARKIV_INGEST_ROOTS", str(lib.root))
    monkeypatch.setattr(ri, "_ingest_limits", limits)
    monkeypatch.setattr(proctree, "run_tree_watched", lambda *a, **k: Child())
    monkeypatch.setattr(ri.ingest_ws, "broadcast", nobody)
    monkeypatch.setattr(ri.asyncio, "create_subprocess_exec", child)

    assert fastapi_client.post("/api/ingest", json=dict(body, path=str(folder))).status_code == 200
    asyncio.run(ri._run_ingest_with_ws(
        folder, 0, _ingest_cmd_opts(ri.IngestRequest(path=str(folder), **body))))

    assert asked == [counted, counted]
