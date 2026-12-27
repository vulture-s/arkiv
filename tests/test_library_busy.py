"""#561: the desktop app asks /api/library/busy before switching library.

Switching restarts the backend, so it must refuse while a long job holds its
single-flight slot. Each slot is flipped directly — the endpoint reads the same
objects the jobs hold, which is the point.
"""
import state
from routers import offload as offload_router


def test_idle_server_is_not_busy(fastapi_client):
    r = fastapi_client.get("/api/library/busy")
    assert r.status_code == 200
    assert r.json() == {"busy": False, "jobs": []}


def test_ingest_slot_makes_it_busy(fastapi_client):
    assert state._acquire_ingest_slot()
    try:
        assert fastapi_client.get("/api/library/busy").json() == {"busy": True, "jobs": ["ingest"]}
    finally:
        state._release_ingest_slot()


def test_offload_and_single_flight_slots_are_reported(fastapi_client):
    assert offload_router._acquire_offload_slot("/Volumes/CARD")
    assert state.proxy_build.acquire()
    try:
        body = fastapi_client.get("/api/library/busy").json()
        assert body["busy"] is True
        assert body["jobs"] == ["offload", "proxy_build"]
    finally:
        offload_router._release_offload_slot("/Volumes/CARD")
        state.proxy_build.release()
    assert fastapi_client.get("/api/library/busy").json()["busy"] is False


def test_model_download_from_the_setup_wizard_blocks_switching(fastapi_client):
    assert state.model_pull.acquire()
    try:
        assert fastapi_client.get("/api/library/busy").json() == {"busy": True, "jobs": ["model_pull"]}
    finally:
        state.model_pull.release()


def test_one_clip_being_described_blocks_switching(fastapi_client):
    """It holds no slot, so the check said "idle" and the restart ended it halfway."""
    assert state.vision_jobs.start(7, stage="describe")
    try:
        assert fastapi_client.get("/api/library/busy").json() == {"busy": True, "jobs": ["vision"]}
    finally:
        state.vision_jobs.finish(7)
    assert fastapi_client.get("/api/library/busy").json()["busy"] is False


def test_a_description_that_could_not_be_saved_ends_the_job(
    fastapi_client, sample_record, monkeypatch
):
    """The write came after the guarded part: when it failed, the clip stayed "being
    described" until the server was restarted, and now no library could be opened."""
    import db
    import pytest
    import routers.media as media_router
    import vision

    rec = sample_record()
    db.upsert(rec)
    with db.get_conn() as conn:
        mid = conn.execute("SELECT id FROM media WHERE path=?", (rec["path"],)).fetchone()[0]
    db.upsert_frame(mid, 0, 0.0, thumbnail_path="t.jpg", description="")
    monkeypatch.setattr(media_router, "_resolve_media_path", lambda p: p)
    monkeypatch.setattr(vision, "describe_frames",
                        lambda paths, model=None: [{"description": "海邊", "tags": ["海"]}])

    def locked(*args, **kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(db, "add_tag", locked)
    with pytest.raises(RuntimeError):
        fastapi_client.post("/api/media/%d/retry-vision" % mid)
    assert fastapi_client.get("/api/library/busy").json() == {"busy": False, "jobs": []}
    assert state.vision_jobs.get(mid)["state"] == "error"
