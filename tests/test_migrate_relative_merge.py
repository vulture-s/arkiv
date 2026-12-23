"""--migrate-relative: merging the two rows of one clip must not lose what a person entered.

An upgraded library can hold the same file twice: the old row under its absolute
path (years of ratings, notes, in/out points, people), and a fresh, blank row under
the relative path. The merge moved frames, tags and transcripts, then deleted the
old row — with every other field on it, and its `identities` through the cascade.

Pinned here, both from the live schema so a column or table added later is covered:
  * every column of `media` is carried over or left out on purpose;
  * every table that points at a media id is re-pointed;
and: two different values are reported and kept on record, never silently dropped;
a copy of the library is made before the first change.
"""
import importlib
import json
import sqlite3
from pathlib import Path

import pytest


@pytest.fixture
def lib(tmp_db):
    """A library with one clip stored twice → (db module, kept id, dropped id)."""
    db = importlib.import_module("db")
    config = importlib.import_module("config")
    rel = "shoot/C0001.mp4"
    with db.get_conn() as c:
        ids = []
        for path in (rel, str(Path(config.PROJECT_ROOT) / rel)):
            ids.append(c.execute("INSERT INTO media (path, filename, ext) VALUES (?, 'C0001.mp4', '.mp4')",
                                 (path,)).lastrowid)
    return db, ids[0], ids[1]


def _set(db, media_id, **values):
    with db.get_conn() as c:
        c.execute("UPDATE media SET {0} WHERE id=?".format(", ".join(k + "=?" for k in values)),
                  list(values.values()) + [media_id])


def _only_row(db):
    with db.get_conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM media")]
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    assert len(rows) == 1
    return rows[0]


def _beside(tmp_db, pattern):
    return sorted(tmp_db.parent.glob(tmp_db.name + pattern))


def _record(tmp_db):
    [path] = _beside(tmp_db, ".migrate-relative-*.json")
    return json.loads(path.read_text(encoding="utf-8")), path


# ── fields ──────────────────────────────────────────────────────────────────
def test_fields_a_person_entered_survive_the_merge(lib, tmp_db):
    db, keep, drop = lib
    entered = dict(rating="good", rating_note="usable from 0:12", in_point=1.5, out_point=9.0,
                   camera_id="B", angle="CU")
    _set(db, drop, **entered)
    db.migrate_to_relative()
    row = _only_row(db)
    assert row["id"] == keep and row["path"] == "shoot/C0001.mp4"
    assert {k: row[k] for k in entered} == entered


def test_every_media_column_is_carried_over_or_left_out_on_purpose(lib, tmp_db):
    """From the schema: a column added later fails here until somebody decides."""
    db, keep, drop = lib
    not_carried = {
        "id", "path", "filename", "ext",  # what the surviving row is
        "embed_hash", "embedded_at",      # state of the index, which is keyed by the dropped id
        "has_audio", "hash_algo",         # never empty: the schema gives them a default
    }
    with db.get_conn() as c:
        cols = {r["name"]: (r["type"] or "TEXT").upper() for r in c.execute("PRAGMA table_info(media)")}
    values = {name: (n + 0.5 if typ == "REAL" else n + 1 if typ == "INTEGER" else "value {0}".format(n))
              for n, (name, typ) in enumerate(sorted(cols.items())) if name not in not_carried}
    values["in_point"], values["out_point"] = 1.0, 2.0
    _set(db, drop, embed_hash="indexed under the dropped id", embedded_at="2026-01-01", **values)
    db.migrate_to_relative()
    row = _only_row(db)
    assert {k: row[k] for k in values} == values
    assert row["embed_hash"] is None and row["embedded_at"] is None


def test_two_different_values_are_reported_and_kept_on_record(lib, tmp_db, capsys):
    db, keep, drop = lib
    _set(db, keep, rating="good", camera_id="A", angle="wide")
    _set(db, drop, rating="bad", camera_id="B", angle="wide", rating_note="soft focus")
    db.migrate_to_relative()
    row = _only_row(db)
    assert (row["rating"], row["camera_id"], row["angle"]) == ("good", "A", "wide")
    assert row["rating_note"] is None, "a note about 'bad' must not end up under 'good'"

    out = capsys.readouterr().out
    record, path = _record(tmp_db)
    assert str(path) in out
    for value in ("good", "bad", "soft focus", "'A'", "'B'"):
        assert value in out
    [merged] = record["merged"]
    assert merged["conflicts"] == {
        "rating": {"kept": "good", "dropped": "bad"},
        "rating_note": {"kept": None, "dropped": "soft focus"},
        "camera_id": {"kept": "A", "dropped": "B"},
    }
    assert merged["dropped_row"]["rating_note"] == "soft focus"
    assert (merged["kept_id"], merged["dropped_id"]) == (keep, drop)


@pytest.mark.parametrize("kept, dropped, expected, conflict", [
    ((None, None), (2.0, 8.0), (2.0, 8.0), False),
    ((2.0, None), (2.0, 8.0), (2.0, 8.0), False),
    ((5.0, None), (2.0, 8.0), (5.0, None), True),     # not (5, 8): nobody marked that range
    ((10.0, None), (None, 8.0), (10.0, None), True),  # not (10, 8): ends before it starts
    ((1.0, 4.0), (2.0, 8.0), (1.0, 4.0), True),
])
def test_in_and_out_points_stay_a_pair(lib, tmp_db, kept, dropped, expected, conflict):
    db, keep, drop = lib
    _set(db, keep, in_point=kept[0], out_point=kept[1])
    _set(db, drop, in_point=dropped[0], out_point=dropped[1])
    db.migrate_to_relative()
    row = _only_row(db)
    assert (row["in_point"], row["out_point"]) == expected
    assert bool(_record(tmp_db)[0]["merged"][0]["conflicts"]) is conflict


def test_a_transcript_moves_with_its_language_and_timings(lib, tmp_db):
    db, keep, drop = lib
    _set(db, keep, lang="en", transcript="")
    _set(db, drop, lang="zh", transcript="逐字稿", segments_json='[{"start": 0}]', words_json="[]")
    db.migrate_to_relative()
    row = _only_row(db)
    assert (row["lang"], row["transcript"], row["segments_json"], row["words_json"]) == \
        ("zh", "逐字稿", '[{"start": 0}]', "[]")


# ── tables ──────────────────────────────────────────────────────────────────
def test_every_table_pointing_at_media_is_re_pointed(lib, tmp_db):
    """From the schema, plus one table that does not exist yet."""
    db, keep, drop = lib
    with db.get_conn() as c:
        c.execute("CREATE TABLE added_later (id INTEGER PRIMARY KEY, clip INTEGER NOT NULL "
                  "REFERENCES media(id) ON DELETE CASCADE, note TEXT)")
        targets = [("added_later", "clip")]
        for (table,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            targets += [(table, r["name"]) for r in c.execute("PRAGMA table_info({0})".format(table))
                        if r["name"].endswith("media_id")]
        assert {"frames", "tags", "transcripts", "identities", "trash"} <= {t for t, _ in targets}
        for table, col in targets:
            row = {}
            for r in c.execute("PRAGMA table_info({0})".format(table)).fetchall():
                if r["pk"]:
                    continue
                row[r["name"]] = drop if r["name"] == col else (
                    7 if (r["type"] or "").upper() in ("INTEGER", "REAL") else "x")
            if table == "identities":
                row["start_s"], row["end_s"] = 1.0, 2.0
            c.execute("INSERT INTO {0} ({1}) VALUES ({2})".format(
                table, ", ".join(row), ", ".join("?" * len(row))), list(row.values()))
    db.migrate_to_relative()
    _only_row(db)
    with db.get_conn() as c:
        for table, col in targets:
            ids = [r[0] for r in c.execute("SELECT {0} FROM {1}".format(col, table))]
            assert ids == [keep], table


def test_people_annotations_are_merged_not_stacked(lib, tmp_db):
    db, keep, drop = lib
    db.add_identity(keep, "Ann", 0.0, 5.0)
    db.add_identity(keep, "Bob")
    db.add_identity(drop, "Ann", 4.0, 9.0)    # overlaps → one range
    db.add_identity(drop, "Ann", 20.0, 25.0)  # elsewhere in the clip → stays separate
    db.add_identity(drop, "Bob", 1.0, 2.0)    # already covered by the whole clip
    db.add_identity(drop, "Cat", 3.0, 4.0)
    with db.get_conn() as c:
        c.execute("UPDATE identities SET created_at='2020-01-01 00:00:00' WHERE name='Cat'")
    db.migrate_to_relative()
    with db.get_conn() as c:
        rows = [tuple(r) for r in c.execute(
            "SELECT media_id, name, start_s, end_s FROM identities ORDER BY name, start_s")]
        cat = c.execute("SELECT created_at FROM identities WHERE name='Cat'").fetchone()[0]
    assert rows == [(keep, "Ann", 0.0, 9.0), (keep, "Ann", 20.0, 25.0), (keep, "Bob", None, None),
                    (keep, "Cat", 3.0, 4.0)]
    assert cat == "2020-01-01 00:00:00"


def test_a_tag_typed_by_hand_stays_a_manual_tag(lib, tmp_db):
    """A refresh clears the machine's tags. The same word on both rows must not turn a
    person's tag into one of those."""
    db, keep, drop = lib
    db.add_tag(keep, "sunset", source="auto")
    db.add_tag(drop, "sunset", source="manual")
    db.migrate_to_relative()
    with db.get_conn() as c:
        assert [tuple(r) for r in c.execute("SELECT media_id, name, source FROM tags")] == \
            [(keep, "sunset", "manual")]


def test_described_frames_replace_blank_ones_as_a_whole(lib, tmp_db):
    db, keep, drop = lib
    for i in range(2):
        db.upsert_frame(keep, i, i * 10.0, thumbnail_path="new{0}.jpg".format(i))
    for i in range(3):
        db.upsert_frame(drop, i, i * 7.0, thumbnail_path="old{0}.jpg".format(i), description="seen {0}".format(i))
    db.migrate_to_relative()
    with db.get_conn() as c:
        rows = [tuple(r) for r in c.execute(
            "SELECT media_id, frame_index, timestamp_s, description FROM frames ORDER BY frame_index")]
    assert rows == [(keep, 0, 0.0, "seen 0"), (keep, 1, 7.0, "seen 1"), (keep, 2, 14.0, "seen 2")]


def test_child_rows_that_lose_a_collision_are_kept_on_record(lib, tmp_db):
    db, keep, drop = lib
    db.upsert_frame(keep, 0, 0.0, description="kept frame")
    db.upsert_frame(drop, 0, 0.0, description="other frame")
    db.upsert_transcript(keep, "zh", "留下的", None, None)
    db.upsert_transcript(drop, "zh", "手動改過的", None, None)
    db.upsert_transcript(keep, "en", "", None, None)
    db.upsert_transcript(drop, "en", "only text there is", None, None)
    db.migrate_to_relative()
    with db.get_conn() as c:
        assert [r[0] for r in c.execute("SELECT description FROM frames")] == ["kept frame"]
        assert {r[0]: r[1] for r in c.execute("SELECT lang, transcript FROM transcripts")} == \
            {"zh": "留下的", "en": "only text there is"}
    dropped = _record(tmp_db)[0]["merged"][0]["dropped_children"]
    assert [r["description"] for r in dropped["frames"]] == ["other frame"]
    assert [r["transcript"] for r in dropped["transcripts"]] == ["手動改過的"]


# ── the copy made first ─────────────────────────────────────────────────────
def test_a_readable_copy_is_made_before_the_first_change(lib, tmp_db, capsys):
    db, keep, drop = lib
    _set(db, drop, rating="good")
    db.migrate_to_relative()
    [copy] = _beside(tmp_db, ".pre-migrate-relative-*.bak")
    assert str(copy) in capsys.readouterr().out
    conn = sqlite3.connect(str(copy))
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        rows = conn.execute("SELECT id, rating FROM media ORDER BY id").fetchall()
    finally:
        conn.close()
    assert rows == [(keep, None), (drop, "good")]


def test_a_library_still_being_written_is_copied_whole(lib, tmp_db):
    """The copy goes through SQLite, so rows still in the write-ahead log are in it."""
    db, keep, drop = lib
    other = sqlite3.connect(str(tmp_db))
    try:
        other.execute("PRAGMA journal_mode=WAL")
        other.execute("UPDATE media SET rating_note='still in the WAL' WHERE id=?", (drop,))
        other.commit()
        db.migrate_to_relative()
    finally:
        other.close()
    [copy] = _beside(tmp_db, ".pre-migrate-relative-*.bak")
    conn = sqlite3.connect(str(copy))
    try:
        assert conn.execute("SELECT rating_note FROM media WHERE id=?", (drop,)).fetchone()[0] == "still in the WAL"
    finally:
        conn.close()


def test_no_copy_means_no_change(lib, tmp_db, monkeypatch):
    db, keep, drop = lib

    def no_space(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(db, "backup_db", no_space)
    with pytest.raises(OSError):
        db.migrate_to_relative()
    with db.get_conn() as c:
        assert c.execute("SELECT COUNT(*) FROM media").fetchone()[0] == 2


def test_no_record_means_no_merge(lib, tmp_db, monkeypatch):
    """The dropped values must be on disk before the rows holding them are gone."""
    db, keep, drop = lib
    _set(db, keep, rating="good")
    _set(db, drop, rating="bad")
    real = db.os.replace

    def replace(src, dst):
        if str(dst).endswith(".json"):
            raise OSError(28, "No space left on device")
        return real(src, dst)

    monkeypatch.setattr(db.os, "replace", replace)
    with pytest.raises(OSError):
        db.migrate_to_relative()
    with db.get_conn() as c:
        assert [r[0] for r in c.execute("SELECT rating FROM media ORDER BY id")] == ["good", "bad"]


def test_nothing_to_migrate_makes_no_files_and_a_second_run_is_a_no_op(lib, tmp_db):
    db, keep, drop = lib
    db.migrate_to_relative()
    after_first = sorted(p.name for p in tmp_db.parent.iterdir())
    row = _only_row(db)
    db.migrate_to_relative()
    assert sorted(p.name for p in tmp_db.parent.iterdir()) == after_first
    assert _only_row(db) == row


def test_three_rows_of_one_clip_end_as_one(lib, tmp_db):
    db, keep, drop = lib
    with db.get_conn() as c:
        third = c.execute("INSERT INTO media (path, filename, ext) VALUES (?, 'C0001.mp4', '.mp4')",
                          ("shoot\\C0001.mp4",)).lastrowid
    _set(db, drop, rating="good")
    _set(db, third, camera_id="C")
    db.add_identity(third, "Ann", 1.0, 2.0)
    db.migrate_to_relative()
    row = _only_row(db)
    assert (row["id"], row["rating"], row["camera_id"]) == (keep, "good", "C")
    assert [r["name"] for r in db.get_identity_names()] == ["Ann"]
    assert len(_record(tmp_db)[0]["merged"]) == 2
