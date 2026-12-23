"""`shot_date` is what every date filter compares; `creation_date` is what is shown.

It was derived when a clip was inserted, but not when a refresh updated the existing row
by id, so a corrected shoot date showed the new day and was still filed under the old
one. Insert and update now share one derivation, and rows left behind by an earlier
refresh are put right when the library is opened.
"""
import importlib

import pytest


RAW = ["2025:10:03 13:56:20", "2025-10-03T13:56:20+08:00", "2025-10-03", "0000:00:00 00:00:00", "garbage", "", None]


@pytest.fixture
def lib(tmp_db, sample_record):
    db = importlib.import_module("db")
    db.upsert(sample_record(path="/m/a.mp4", creation_date="2024:01:02 03:04:05"))
    with db.get_conn() as c:
        mid = c.execute("SELECT id FROM media").fetchone()["id"]
    return db, mid


def _dates(db, mid):
    with db.get_conn() as c:
        return tuple(c.execute("SELECT creation_date, shot_date FROM media WHERE id=?", (mid,)).fetchone())


def test_a_refresh_moves_the_clip_to_its_new_day(lib):
    db, mid = lib
    db.update_media_by_id(mid, {"creation_date": "2025:11:20 08:00:00"})
    assert _dates(db, mid) == ("2025:11:20 08:00:00", "2025-11-20")
    for day, expected in (("2025-11-20", 1), ("2024-01-02", 0)):
        sql, params = db.shot_window_clause(shot_date=day)
        with db.get_conn() as c:
            assert c.execute("SELECT COUNT(*) FROM media WHERE " + sql, params).fetchone()[0] == expected


@pytest.mark.parametrize("raw", RAW)
def test_insert_and_update_derive_the_same_day(lib, sample_record, raw):
    db, mid = lib
    db.upsert(sample_record(path="/m/b.mp4", creation_date=raw))
    db.update_media_by_id(mid, {"creation_date": raw})
    with db.get_conn() as c:
        inserted = c.execute("SELECT shot_date FROM media WHERE path='/m/b.mp4'").fetchone()[0]
    assert _dates(db, mid)[1] == inserted == db.normalise_shot_date(raw)


def test_an_update_that_does_not_touch_the_date_leaves_the_day(lib):
    db, mid = lib
    db.update_media_by_id(mid, {"codec": "h264"})
    assert _dates(db, mid)[1] == "2024-01-02"


def test_a_caller_cannot_set_the_day_itself(lib):
    db, mid = lib
    db.update_media_by_id(mid, {"codec": "h264", "shot_date": "1999-01-01"})
    assert _dates(db, mid)[1] == "2024-01-02"


def test_days_left_behind_by_an_earlier_refresh_are_repaired_on_open(lib):
    db, mid = lib
    with db.get_conn() as c:
        c.execute("UPDATE media SET creation_date='2025:11:20 08:00:00' WHERE id=?", (mid,))
    assert _dates(db, mid)[1] == "2024-01-02"
    db.init_db()
    assert _dates(db, mid)[1] == "2025-11-20"


def test_the_repair_never_deletes_a_day(lib):
    db, mid = lib
    for raw in (None, "garbage"):
        with db.get_conn() as c:
            c.execute("UPDATE media SET creation_date=? WHERE id=?", (raw, mid))
        db.init_db()
        assert _dates(db, mid)[1] == "2024-01-02"
