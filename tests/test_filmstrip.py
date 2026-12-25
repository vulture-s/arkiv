"""The pictures a clip is laid out as on the main page (filmstrip.py)."""
import pytest
from PIL import Image, ImageDraw

import config
import db
import filmstrip


def _picture(name, seed, shift=0, light=0):
    """A test picture: bars whose place depends on the seed. `shift` moves something
    small in it, `light` makes all of it brighter."""
    im = Image.new("RGB", (320, 180), (40 + light,) * 3)
    draw = ImageDraw.Draw(im)
    for i in range(4):
        x = (seed * 67 + i * 83) % 280
        y = (seed * 41 + i * 59) % 140
        draw.rectangle([x, y, x + 60, y + 50], fill=(150 + light + i * 12,) * 3)
    draw.rectangle([140 + shift, 80, 152 + shift, 92], fill=(230,) * 3)
    im.save(str(config.THUMBNAILS_DIR / name))
    return ".arkiv/thumbnails/" + name


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "project.db")
    monkeypatch.setattr(config, "THUMBNAILS_DIR", tmp_path / "thumbnails")
    monkeypatch.setattr(filmstrip, "_not_before", 0.0)
    config.THUMBNAILS_DIR.mkdir()
    db.init_db()
    return tmp_path


def _clip(name, pictures, marks=None, described=None, **columns):
    db.upsert(dict({"path": name, "filename": name, "ext": ".mp4", "duration_s": 30.0}, **columns))
    with db.get_conn() as conn:
        media_id = conn.execute("SELECT id FROM media WHERE path = ?", (name,)).fetchone()["id"]
    for i, picture in enumerate(pictures):
        db.upsert_frame(media_id=media_id, frame_index=i, timestamp_s=float(i * 5),
                        thumbnail_path=picture, description=(described or {}).get(i, "a room"),
                        looks_like=marks[i] if marks else None)
    return media_id


def _strip(media_id):
    rows = [{"id": media_id}]
    filmstrip.attach(rows)
    return rows[0].get("strip")


def test_a_fixed_camera_keeps_one_picture(library):
    same = [_picture("a%d.jpg" % i, seed=1, shift=i * 6, light=i * 5) for i in range(4)]
    assert filmstrip.alike(same) == [1, 1, 1, 1]


def test_a_shot_that_comes_back_is_a_repeat(library):
    room, street = _picture("room.jpg", 1), _picture("street.jpg", 5)
    again = _picture("room2.jpg", 1, shift=10)
    assert filmstrip.alike([room, street, again]) == [1, 2, 1]


def test_a_picture_that_cannot_be_read_stays_open(library):
    (config.THUMBNAILS_DIR / "broken.jpg").write_bytes(b"not a picture")
    assert filmstrip.alike(
        [_picture("a.jpg", 1), "gone.jpg", "broken.jpg", None, _picture("b.jpg", 1)]) == [1, None, None, None, 1]


def test_two_plain_pictures_are_alike(library):
    """A black frame has no contrast of its own: noise must not tell two apart."""
    for name, shade in (("x.jpg", 3), ("y.jpg", 5)):
        Image.new("RGB", (320, 180), (shade,) * 3).save(str(config.THUMBNAILS_DIR / name))
    assert filmstrip.alike(["x.jpg", "y.jpg"]) == [1, 1]


def test_mark_goes_by_time_not_by_order(library):
    late, early = _picture("late.jpg", 1), _picture("early.jpg", 1, shift=6)
    frames = [{"timestamp_s": 9.0, "thumbnail_path": late}, {"timestamp_s": 1.0, "thumbnail_path": early}]
    filmstrip.mark(frames)
    assert [f["looks_like"] for f in frames] == [1, 1]


def test_strip_is_in_time_order_without_repeats(library):
    clip = _clip("a.mp4", ["p0.jpg", "p1.jpg", "p2.jpg", "p3.jpg"], marks=[1, 1, 3, 4])
    assert _strip(clip) == ["p0.jpg", "p2.jpg", "p3.jpg"]


def test_strip_has_five_at_most_spread_over_the_clip(library):
    clip = _clip("long.mp4", ["p%d.jpg" % i for i in range(20)], marks=list(range(1, 21)))
    assert _strip(clip) == ["p2.jpg", "p6.jpg", "p10.jpg", "p14.jpg", "p18.jpg"]


def test_one_picture_is_no_strip(library):
    assert _strip(_clip("interview.mp4", ["p0.jpg", "p1.jpg"], marks=[1, 1])) is None
    assert _strip(_clip("empty.mp4", [])) is None


def test_a_frame_the_model_could_not_use_is_left_out(library):
    clip = _clip("a.mp4", ["p0.jpg", "p1.jpg", "p2.jpg"], marks=[1, 2, 3],
                 described={0: "[skipped: unusable frame]"})
    assert _strip(clip) == ["p1.jpg", "p2.jpg"]


def test_a_shot_is_shown_by_the_next_frame_when_the_first_is_a_blur(library):
    clip = _clip("a.mp4", ["p%d.jpg" % i for i in range(5)], marks=[1, 1, 1, 4, 5],
                 described={0: "[skipped: unusable frame]"})
    assert _strip(clip) == ["p1.jpg", "p3.jpg", "p4.jpg"]


def test_older_library_shows_all_and_is_compared_in_the_background(library, monkeypatch):
    pictures = [_picture("a%d.jpg" % i, seed=1, shift=i * 6) for i in range(3)] + [_picture("b.jpg", 5)]
    clip = _clip("old.mp4", pictures)
    asked = []
    monkeypatch.setattr(filmstrip, "fill_soon", lambda: asked.append(1))
    assert len(_strip(clip)) == 4 and asked == [1]
    assert filmstrip.fill() == 4
    assert _strip(clip) == ["a0.jpg", "b.jpg"]
    assert asked == [1], "nothing left to compare"


def test_fill_goes_through_more_clips_than_one_batch(library, monkeypatch):
    monkeypatch.setattr(filmstrip, "_CLIPS_AT_ONCE", 2)
    for i in range(5):
        _clip("c%d.mp4" % i, [_picture("c%d.jpg" % i, 1), None])
    assert filmstrip.fill() == 5
    assert filmstrip.fill() == 0


def test_a_picture_that_was_away_is_compared_when_it_is_back(library):
    clip = _clip("nas.mp4", [_picture("a.jpg", 1), "away.jpg"])
    assert filmstrip.fill() == 1
    assert filmstrip.fill() == 0
    assert _strip(clip) == ["a.jpg", "away.jpg"]
    _picture("away.jpg", 1, shift=6)
    assert filmstrip.fill() == 1
    assert _strip(clip) is None


def test_fill_soon_waits_an_hour_when_nothing_is_readable(library, monkeypatch):
    monkeypatch.setattr(filmstrip.time, "monotonic", lambda: 1000.0)
    for marked, wait in ((3, 60.0), (0, 3600.0)):
        monkeypatch.setattr(filmstrip, "fill", lambda: marked)
        filmstrip._filling.acquire()
        filmstrip._fill_quietly()
        assert filmstrip._not_before == 1000.0 + wait


def test_fill_soon_survives_a_failure_and_waits(library, monkeypatch, caplog):
    started = []

    class Now:
        def __init__(self, target, **_):
            self.run = target

        def start(self):
            started.append(1)
            self.run()

    monkeypatch.setattr(filmstrip.threading, "Thread", Now)
    monkeypatch.setattr(filmstrip, "fill", lambda: 1 / 0)
    filmstrip.fill_soon()
    filmstrip.fill_soon()
    assert started == [1], "not again within a minute"
    assert "could not compare" in caplog.text
    monkeypatch.setattr(filmstrip, "_not_before", 0.0)
    filmstrip.fill_soon()
    assert started == [1, 1], "the lock was given back"


def test_a_new_picture_is_compared_again(library):
    clip = _clip("a.mp4", ["p0.jpg"], marks=[1])
    db.upsert_frame(media_id=clip, frame_index=0, timestamp_s=0.0, thumbnail_path="new.jpg")
    assert db.get_frames(clip)[0]["looks_like"] is None


def test_day_totals_count_what_the_filters_let_through(library):
    _clip("a.mp4", [], creation_date="2026-11-08 10:00:00", transcript="hello")
    _clip("b.mp4", [], creation_date="2026-11-08 11:00:00", transcript="")
    _clip("c.mov", [], creation_date="2026-11-09 11:00:00", ext=".wav")
    _clip("d.mp4", [])
    with db.get_conn() as conn:
        conn.execute("UPDATE media SET rating = 'good' WHERE filename IN ('a.mp4', 'd.mp4')")
    totals = {row["shot_date"]: row for row in db.get_shoot_day_totals()}
    assert totals["2026-11-08"] == {"shot_date": "2026-11-08", "clips": 2, "seconds": 60.0, "spoken": 1, "good": 1}
    assert totals["2026-11-09"]["clips"] == 1 and totals["2026-11-09"]["good"] == 0
    assert totals[None]["clips"] == 1 and totals[None]["good"] == 1
    video = {row["shot_date"]: row["clips"] for row in db.get_shoot_day_totals(media_type="video")}
    assert video == {"2026-11-08": 2, None: 1}


def test_the_list_answers_with_strips_and_days(fastapi_client):
    clip = _clip("a.mp4", ["p0.jpg", "p1.jpg"], marks=[1, 2], creation_date="2026-11-08 10:00:00")

    def ask(**params):
        return fastapi_client.get("/api/media", params=params).json()

    by_day = ask(sort="shot_new")
    assert by_day["items"][0]["strip"] == ["p0.jpg", "p1.jpg"]
    assert {"shot_date": "2026-11-08", "clips": 1, "seconds": 30.0, "spoken": 0, "good": 0} in by_day["days"]
    assert "days" not in ask(sort="shot_new", offset=1), "the first page has them all"
    assert "days" not in ask(sort="name")
    assert ask(ids=clip)["items"][0]["strip"]
    assert any(m.get("strip") for m in ask(q="type:video")["items"]), "filters only: nothing was searched for"
