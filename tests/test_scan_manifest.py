"""S1a — /api/ingest/scan returns op-01's MANIFEST panel (counts + sizes by
category + unsupported-stills skip count). Pure aggregation over the scan."""


def test_scan_manifest_categorizes_and_sizes(fastapi_client, tmp_path, monkeypatch):
    # The scan endpoint allowlists ingest roots (J1). pytest's tmp_path isn't
    # under the default roots (esp. on Windows: AppData\Local\Temp), so approve it.
    monkeypatch.setenv("ARKIV_INGEST_ROOTS", str(tmp_path))
    card = tmp_path / "card"; (card / "DCIM").mkdir(parents=True)
    (card / "DCIM" / "A001.MP4").write_bytes(b"v" * (2 * 1048576))   # 2 MB video
    (card / "DCIM" / "A002.MOV").write_bytes(b"v" * (1 * 1048576))   # 1 MB video
    (card / "DCIM" / "VOICE.WAV").write_bytes(b"a" * (1048576 // 2)) # 0.5 MB audio
    (card / "DCIM" / "STILL.CRW").write_bytes(b"r" * 100)            # unsupported raw still
    (card / "DCIM" / "STILL2.crw").write_bytes(b"r" * 100)           # case-insensitive
    (card / "DCIM" / "notes.txt").write_bytes(b"x")                  # neither media nor still — ignored

    r = fastapi_client.post("/api/ingest/scan", json={"path": str(card), "recursive": True})
    assert r.status_code == 200
    m = r.json()["manifest"]

    assert m["video"]["count"] == 2
    assert m["video"]["size_mb"] == 3.0
    assert m["audio"]["count"] == 1
    assert m["audio"]["size_mb"] == 0.5
    assert m["unsupported"]["count"] == 2          # both .crw / .CRW, .txt excluded
    assert m["unsupported"]["by_ext"] == {".crw": 2}
    assert m["total_size_mb"] == 3.5               # video+audio only, stills not counted


def test_scan_manifest_empty_dir(fastapi_client, tmp_path, monkeypatch):
    monkeypatch.setenv("ARKIV_INGEST_ROOTS", str(tmp_path))
    d = tmp_path / "empty"; d.mkdir()
    m = fastapi_client.post("/api/ingest/scan", json={"path": str(d)}).json()["manifest"]
    assert m["video"]["count"] == 0 and m["audio"]["count"] == 0
    assert m["unsupported"]["count"] == 0
    assert m["total_size_mb"] == 0


def test_scan_lists_what_the_import_would_take(fastapi_client, tmp_path, monkeypatch):
    """Without "include subfolders" ingest.py only opens the first level. The scan used
    to list everything below it, so the page announced files that never came."""
    monkeypatch.setenv("ARKIV_INGEST_ROOTS", str(tmp_path))
    (tmp_path / "DCIM").mkdir()
    for name in ("a.mp4", "._a.mp4", "DCIM/b.mp4", "DCIM/._b.mp4", "DCIM/c.wav", "DCIM/still.crw"):
        (tmp_path / name).write_bytes(b"x")

    def scan(**opts):
        d = fastapi_client.post("/api/ingest/scan", json={"path": str(tmp_path), **opts}).json()
        return [f["name"] for f in d["files"]], d["in_subfolders"], d["manifest"]["unsupported"]["count"]

    assert scan() == (["a.mp4"], 2, 0)
    assert scan(recursive=True) == (["b.mp4", "c.wav", "a.mp4"], 0, 1)


def test_processing_again_is_priced_with_the_files_already_in_the_library(
        fastapi_client, tmp_path, monkeypatch):
    """The limit of a run came from the files the library did not know yet. For
    "process again" that is none of them, so the run got the shortest limit there is
    and was stopped after 30 minutes."""
    from routers import ingest as R
    monkeypatch.setenv("ARKIV_INGEST_ROOTS", str(tmp_path))
    for name in ("a.mp4", "b.mp4"):
        (tmp_path / name).write_bytes(b"x")
    monkeypatch.setattr(R, "_unprocessed", lambda paths: [])
    monkeypatch.setattr(R.db, "is_processed", lambda p: True)
    priced = []
    monkeypatch.setattr(R, "_probe_durations",
                        lambda paths, max_probe=500: priced.append(len(paths)) or [3600.0] * len(paths))

    d = fastapi_client.post("/api/ingest/scan", json={"path": str(tmp_path), "refresh": True}).json()

    assert (d["total"], d["new"]) == (2, 0)
    assert d["estimate"]["budget_s"] == round(R._ingest_limits(tmp_path, refresh=True)[1])
    assert priced == [2, 2], "what the page shows and what stops the run cover the same two files"
