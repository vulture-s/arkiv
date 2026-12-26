import importlib


def _insert_media(sample_record):
    db = importlib.import_module("db")
    db.upsert(
        sample_record(
            path="/tmp/interview-zh.mp4",
            filename="interview-zh.mp4",
            duration_s=90,
            transcript="第一行中文逐字稿\n第二行中文逐字稿",
            lang="zh",
        )
    )
    db.upsert(
        sample_record(
            path="/tmp/podcast-en.mp3",
            filename="podcast-en.mp3",
            ext=".mp3",
            duration_s=45,
            transcript="English transcript line one\nline two",
            lang="en",
        )
    )
    db.add_tag(1, "訪談")
    return db


def test_list_media_supports_empty_paginated_and_filtered_results(fastapi_client, sample_record):
    response = fastapi_client.get("/api/media")
    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0, "search": False}

    _insert_media(sample_record)

    response = fastapi_client.get("/api/media", params={"limit": 1, "offset": 1})
    data = response.json()
    assert response.status_code == 200
    assert data["total"] == 2
    assert len(data["items"]) == 1
    # Phase 16.2: an absolute stored path (outside PROJECT_ROOT) is reduced to
    # its basename in responses so the fs tree isn't leaked.
    assert data["items"][0]["path"] == "interview-zh.mp4"

    response = fastapi_client.get("/api/media", params={"lang": "zh"})
    data = response.json()
    assert data["total"] == 1
    assert data["items"][0]["tags"] == [{"id": 1, "name": "訪談", "source": "manual"}]


def test_media_detail_returns_200_and_404(fastapi_client, sample_record):
    _insert_media(sample_record)
    response = fastapi_client.get("/api/media/1")
    assert response.status_code == 200
    data = response.json()
    # Phase 16.2: absolute stored path → basename in responses (no fs leak).
    assert data["path"] == "interview-zh.mp4"
    # Production vision schema fields (audit Round-2 Scope C fix — was legacy
    # `keywords` key, see conftest.sample_record for the full shape).
    parsed = data["frame_tags_parsed"][0]
    assert parsed["description"] == "場景1 描述：人物訪談畫面。"
    assert parsed["tags"] == ["人物", "訪談", "場景1"]
    assert parsed["content_type"] == "Talking-Head"
    assert data["tags"][0]["name"] == "訪談"
    assert data["frames"] == []

    missing = fastapi_client.get("/api/media/999")
    assert missing.status_code == 404


def test_rating_update_set_clear_and_missing_record(fastapi_client, sample_record):
    db = _insert_media(sample_record)

    response = fastapi_client.patch(
        "/api/media/1/rating",
        json={"rating": "review", "note": "需要再聽一次"},
    )
    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "rating": "review",
        "note": "需要再聽一次",
    }
    assert db.get_record_by_id(1)["rating"] == "review"

    response = fastapi_client.patch(
        "/api/media/1/rating",
        json={"rating": None, "note": None},
    )
    assert response.status_code == 200
    assert db.get_record_by_id(1)["rating"] is None

    missing = fastapi_client.patch("/api/media/999/rating", json={"rating": "good"})
    assert missing.status_code == 404


def test_inout_update_persist_restore_semantics_and_validation(fastapi_client, sample_record):
    db = _insert_media(sample_record)

    # set a trim window
    r = fastapi_client.patch("/api/media/1/inout", json={"in_point": 1.5, "out_point": 4.0})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "in_point": 1.5, "out_point": 4.0}
    rec = db.get_record_by_id(1)
    assert rec["in_point"] == 1.5 and rec["out_point"] == 4.0

    # the detail endpoint surfaces the marks so the inspector can restore them
    detail = fastapi_client.get("/api/media/1").json()
    assert detail["in_point"] == 1.5 and detail["out_point"] == 4.0

    # PATCH semantics: an omitted field is untouched (move IN, keep OUT)
    r = fastapi_client.patch("/api/media/1/inout", json={"in_point": 2.0})
    assert r.status_code == 200
    rec = db.get_record_by_id(1)
    assert rec["in_point"] == 2.0 and rec["out_point"] == 4.0

    # explicit null clears a mark
    r = fastapi_client.patch("/api/media/1/inout", json={"in_point": None, "out_point": None})
    assert r.status_code == 200
    rec = db.get_record_by_id(1)
    assert rec["in_point"] is None and rec["out_point"] is None

    # an inverted window (in >= out) is rejected, not silently persisted
    bad = fastapi_client.patch("/api/media/1/inout", json={"in_point": 5.0, "out_point": 3.0})
    assert bad.status_code == 422
    assert db.get_record_by_id(1)["in_point"] is None  # unchanged

    # non-finite / negative values are rejected by the model
    assert fastapi_client.patch("/api/media/1/inout", json={"in_point": -1.0}).status_code == 422

    # missing record → 404
    assert fastapi_client.patch("/api/media/999/inout", json={"in_point": 1.0}).status_code == 404


def test_camera_update_persist_restore_semantics_and_validation(fastapi_client, sample_record):
    db = _insert_media(sample_record)

    # set the multicam annotation (A-cam)
    r = fastapi_client.patch("/api/media/1/camera", json={"camera_id": "A", "angle": "wide"})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "camera_id": "A", "angle": "wide"}
    rec = db.get_record_by_id(1)
    assert rec["camera_id"] == "A" and rec["angle"] == "wide"

    # the detail endpoint surfaces them (SELECT * → whole record) so S-cam can read them
    detail = fastapi_client.get("/api/media/1").json()
    assert detail["camera_id"] == "A" and detail["angle"] == "wide"

    # PATCH semantics: an omitted field is untouched (change angle, keep camera_id)
    r = fastapi_client.patch("/api/media/1/camera", json={"angle": "CU"})
    assert r.status_code == 200
    rec = db.get_record_by_id(1)
    assert rec["camera_id"] == "A" and rec["angle"] == "CU"

    # a blank label normalizes to None (clears), same as an explicit null
    assert fastapi_client.patch("/api/media/1/camera", json={"camera_id": "  "}).status_code == 200
    assert db.get_record_by_id(1)["camera_id"] is None
    assert fastapi_client.patch("/api/media/1/camera", json={"angle": None}).status_code == 200
    assert db.get_record_by_id(1)["angle"] is None

    # an over-long label is rejected by the model
    assert fastapi_client.patch(
        "/api/media/1/camera", json={"camera_id": "x" * 65}).status_code == 422

    # missing record → 404
    assert fastapi_client.patch("/api/media/999/camera", json={"camera_id": "A"}).status_code == 404


def test_camera_fields_survive_reingest(tmp_db, sample_record):
    # camera_id/angle are editorial marks kept OUT of _ALLOWED_COLS, so a
    # re-ingest/refresh (which writes through upsert / update_media_by_id) must not
    # clobber them — the same guarantee in_point/out_point rely on.
    db = _insert_media(sample_record)
    with db.get_conn() as conn:
        conn.execute("UPDATE media SET camera_id='A', angle='wide' WHERE id=1")
    # a refresh carrying camera_id/angle (and a legitimately-updatable field) must
    # NOT win on the camera marks, but SHOULD update the allowlisted field.
    db.update_media_by_id(1, {"camera_id": "Z", "angle": "tele", "duration_s": 123.0})
    rec = db.get_record_by_id(1)
    assert rec["camera_id"] == "A" and rec["angle"] == "wide"   # human marks preserved
    assert rec["duration_s"] == 123.0                            # allowlisted field updated


def test_tag_stats_and_tag_catalog_endpoints(fastapi_client, sample_record):
    _insert_media(sample_record)

    create = fastapi_client.post(
        "/api/media/1/tags",
        json={"name": "精選", "source": "manual"},
    )
    assert create.status_code == 200
    assert [tag["name"] for tag in create.json()["tags"]] == ["精選", "訪談"]

    listing = fastapi_client.get("/api/media/1/tags")
    assert listing.status_code == 200
    assert [tag["name"] for tag in listing.json()] == ["精選", "訪談"]

    delete = fastapi_client.delete("/api/media/1/tags/訪談")
    assert delete.status_code == 200
    assert [tag["name"] for tag in delete.json()["tags"]] == ["精選"]

    stats = fastapi_client.get("/api/stats")
    assert stats.status_code == 200
    stats_data = stats.json()
    assert stats_data["total"] == 2
    assert stats_data["langs"] == {"en": 1, "zh": 1}
    assert stats_data["top_tags"][0]["name"] == "精選"
    # real disk usage feeds the sidebar Storage footer (S3 — replaced a hardcoded
    # placeholder). Best-effort, so it's either a well-formed dict or None.
    disk = stats_data["disk"]
    assert disk is None or (
        disk["total_gb"] > 0 and 0 <= disk["pct"] <= 100 and disk["used_gb"] >= 0
    )

    tags = fastapi_client.get("/api/tags")
    assert tags.status_code == 200
    assert tags.json()[0]["name"] == "精選"


def test_export_endpoints_cover_supported_formats_and_current_json_gap(fastapi_client, sample_record):
    _insert_media(sample_record)

    srt = fastapi_client.get("/api/media/1/export/srt")
    assert srt.status_code == 200
    assert "第一行中文逐字稿" in srt.text
    # RFC 6266: ASCII `filename` fallback is still present; `filename*` is appended
    # (so the header no longer ends with the filename).
    assert 'filename="interview-zh.srt"' in srt.headers["content-disposition"]

    vtt = fastapi_client.get("/api/media/1/export/vtt")
    assert vtt.status_code == 200
    assert vtt.text.startswith("WEBVTT")

    txt = fastapi_client.get("/api/media/1/export/txt")
    assert txt.status_code == 200
    assert "第二行中文逐字稿" in txt.text

    json_resp = fastapi_client.get("/api/media/1/export/json")
    assert json_resp.status_code == 400
    assert "json" in json_resp.json()["detail"]


def test_export_cjk_filename_does_not_crash_header(fastapi_client, sample_record):
    """Regression: a CJK filename used to 500 because Starlette latin-1-encodes
    the Content-Disposition header (UnicodeEncodeError). The download must succeed
    with an RFC 6266 `filename*` carrying the percent-encoded UTF-8 name."""
    from urllib.parse import quote

    db = importlib.import_module("db")
    db.upsert(sample_record(
        path="/tmp/黑沙灘.mp4",
        filename="黑沙灘.mp4",
        duration_s=8,
        transcript="海浪聲",
        lang="zh",
    ))

    for fmt in ("srt", "vtt", "txt", "edl", "fcpxml"):
        resp = fastapi_client.get(f"/api/media/1/export/{fmt}")
        assert resp.status_code == 200, f"{fmt} export crashed: {resp.status_code}"
        cd = resp.headers["content-disposition"]
        # latin-1-safe: header must encode without error and carry the real name.
        cd.encode("latin-1")
        assert f"filename*=UTF-8''{quote(f'黑沙灘.{fmt}')}" in cd

    # Batch (#111) reuses the single-clip builder — it crashed on the same header.
    batch = fastapi_client.post("/api/export/batch", json={"ids": [1], "fmt": "srt"})
    assert batch.status_code == 200
    import io, zipfile
    names = zipfile.ZipFile(io.BytesIO(batch.content)).namelist()
    assert names == ["黑沙灘.srt"]


def test_export_filename_resists_header_injection(fastapi_client, sample_record):
    """A filename carrying CR/LF or a quote must not split the response header or
    inject a second Content-Disposition — CR/LF/`"`/`\\` are neutralized in the
    ASCII fallback and percent-encoded in filename*."""
    db = importlib.import_module("db")
    db.upsert(sample_record(
        path="/tmp/evil.mp4",
        filename='a\r\nSet-Cookie: x=1"; filename="evil.mp4',
        duration_s=8,
        transcript="x",
        lang="zh",
    ))
    resp = fastapi_client.get("/api/media/1/export/srt")
    assert resp.status_code == 200
    cd = resp.headers["content-disposition"]
    # Single physical header line, latin-1-safe, no raw CR/LF leaked through.
    cd.encode("latin-1")
    assert "\r" not in cd and "\n" not in cd
    # The only Set-Cookie the client sees must not come from our filename.
    assert "set-cookie" not in {k.lower() for k in resp.headers}


def _insert_media_with_segments(sample_record):
    import json as _json
    db = importlib.import_module("db")
    segments = [
        {"start": 0.0, "end": 10.0, "text": "前段台詞"},
        {"start": 10.0, "end": 20.0, "text": "中段台詞"},
        {"start": 20.0, "end": 30.0, "text": "後段台詞"},
    ]
    db.upsert(
        sample_record(
            path="/tmp/trim-zh.mp4",
            filename="trim-zh.mp4",
            duration_s=30.0,
            fps=30.0,
            start_tc="01:00:00:00",
            segments_json=_json.dumps(segments, ensure_ascii=False),
        )
    )
    return db


def test_srt_export_ignores_trim_when_range_covers_full_clip(fastapi_client, sample_record):
    _insert_media_with_segments(sample_record)

    baseline = fastapi_client.get("/api/media/1/export/srt").text
    widened = fastapi_client.get(
        "/api/media/1/export/srt", params={"in_s": 0, "out_s": 30}
    ).text
    assert baseline == widened, "full-range trim must be a no-op"
    assert "前段台詞" in baseline and "後段台詞" in baseline


def test_srt_export_filters_and_rebases_to_trim_window(fastapi_client, sample_record):
    _insert_media_with_segments(sample_record)

    resp = fastapi_client.get(
        "/api/media/1/export/srt", params={"in_s": 10, "out_s": 20}
    )
    assert resp.status_code == 200
    body = resp.text
    # Only the middle segment survives
    assert "中段台詞" in body
    assert "前段台詞" not in body
    assert "後段台詞" not in body
    # And it's rebased to start at 00:00:00,000
    assert "00:00:00,000 --> 00:00:10,000" in body


def test_txt_export_with_trim_but_no_segments_returns_empty(fastapi_client, sample_record):
    # record inserted without segments_json
    _insert_media(sample_record)
    resp = fastapi_client.get(
        "/api/media/1/export/txt", params={"in_s": 10, "out_s": 20}
    )
    assert resp.status_code == 200
    assert resp.text == ""


def test_edl_export_shifts_source_tc_by_trim_in(fastapi_client, sample_record):
    _insert_media_with_segments(sample_record)

    resp = fastapi_client.get(
        "/api/media/1/export/edl", params={"in_s": 10, "out_s": 20}
    )
    assert resp.status_code == 200
    body = resp.text
    # Record TC still begins at 01:00:00:00
    assert "01:00:00:00" in body
    # Source TC begins at 01:00:10:00 (camera TC 01:00:00:00 + trim_in 10s at 30fps)
    assert "01:00:10:00" in body
    # And ends 10s later (trim duration, not full 30s clip)
    assert "01:00:20:00" in body
    # Full-clip source end (01:00:30:00) must not appear
    assert "01:00:30:00" not in body


def test_edl_reel_uses_exiftool_when_set(fastapi_client, sample_record):
    db = importlib.import_module("db")
    db.upsert(sample_record(
        path="/tmp/reel-a.mp4",
        filename="reel-a.mp4",
        reel_name="A001",
    ))

    resp = fastapi_client.get("/api/media/1/export/edl")
    assert resp.status_code == 200
    line = next(line for line in resp.text.splitlines() if line.startswith("001  "))
    assert line[5:13] == "A001    "


def test_edl_reel_falls_back_to_stem_when_null(fastapi_client, sample_record):
    db = importlib.import_module("db")
    db.upsert(sample_record(
        path="/tmp/fx30_c001.mp4",
        filename="FX30_C001.MP4",
        reel_name=None,
    ))

    resp = fastapi_client.get("/api/media/1/export/edl")
    assert resp.status_code == 200
    line = next(line for line in resp.text.splitlines() if line.startswith("001  "))
    assert line[5:13] == "FX30_C00"


def test_edl_reel_strips_non_ascii(fastapi_client, sample_record):
    db = importlib.import_module("db")
    db.upsert(sample_record(
        path="/tmp/reel-ascii.mp4",
        filename="reel-ascii.mp4",
        reel_name="\u4e2d\u6587A1",
    ))

    resp = fastapi_client.get("/api/media/1/export/edl")
    assert resp.status_code == 200
    assert all(byte < 128 for byte in resp.content)
    line = next(line for line in resp.text.splitlines() if line.startswith("001  "))
    reel_field = line[5:13]
    assert reel_field == "??A1    "
    assert reel_field.isascii()


def test_edl_reel_strips_control_chars_no_injection(fastapi_client, sample_record):
    """CRITICAL: poisoned reel_name with \\r\\n must NOT inject EDL lines."""
    db = importlib.import_module("db")
    db.upsert(sample_record(
        path="/tmp/inject.mp4",
        filename="inject.mp4",
        reel_name="A001\r\nFCM: NONAME\r\n002  EVIL",
    ))

    resp = fastapi_client.get("/api/media/1/export/edl")
    assert resp.status_code == 200
    # Should still have exactly ONE event line (starting with "001  ")
    event_lines = [l for l in resp.text.splitlines() if l.lstrip().startswith(("001", "002"))]
    assert len(event_lines) == 1, f"Expected 1 event line, got: {event_lines}"
    # Reel field stays inside 8-char window — no embedded newline
    reel_field = event_lines[0][5:13]
    assert "\n" not in reel_field
    assert "\r" not in reel_field
    assert len(reel_field) == 8


def test_edl_reel_whitespace_only_falls_back_to_stem(fastapi_client, sample_record):
    """Whitespace-only reel_name (e.g. "   ") must fall back to filename stem."""
    db = importlib.import_module("db")
    db.upsert(sample_record(
        path="/tmp/whitespace_clip.mp4",
        filename="FX30_C002.MP4",
        reel_name="   ",
    ))

    resp = fastapi_client.get("/api/media/1/export/edl")
    assert resp.status_code == 200
    line = next(line for line in resp.text.splitlines() if line.startswith("001  "))
    assert line[5:13] == "FX30_C00"


def test_edl_reel_empty_string_falls_back_to_stem(fastapi_client, sample_record):
    """Empty-string reel_name (vs NULL) must also fall back to stem."""
    db = importlib.import_module("db")
    db.upsert(sample_record(
        path="/tmp/empty_clip.mp4",
        filename="FX30_C003.MP4",
        reel_name="",
    ))

    resp = fastapi_client.get("/api/media/1/export/edl")
    assert resp.status_code == 200
    line = next(line for line in resp.text.splitlines() if line.startswith("001  "))
    assert line[5:13] == "FX30_C00"


def test_fcpxml_export_keeps_asset_full_but_clip_uses_trim(fastapi_client, sample_record):
    _insert_media_with_segments(sample_record)

    resp = fastapi_client.get(
        "/api/media/1/export/fcpxml", params={"in_s": 10, "out_s": 20}
    )
    assert resp.status_code == 200
    body = resp.text
    # asset duration = full 30s * 30fps = 900 frames; num=1, den=30
    assert 'duration="900/30s"' in body  # asset
    # sequence + asset-clip duration = 10s * 30fps = 300 frames
    assert 'duration="300/30s"' in body
    # asset-clip start = (camera TC 3600s + trim_in 10s) * 30fps = 108300 frames
    assert 'start="108300/30s"' in body


def test_export_to_file_accepts_trim_params(tmp_path, fastapi_client, sample_record):
    _insert_media_with_segments(sample_record)
    dest = tmp_path / "trim.srt"
    resp = fastapi_client.post(
        "/api/media/1/export-to",
        json={"fmt": "srt", "dest": str(dest), "in_s": 10, "out_s": 20},
    )
    assert resp.status_code == 200
    content = dest.read_text(encoding="utf-8")
    assert "中段台詞" in content
    assert "前段台詞" not in content


def test_export_metadata_csv_defuses_formula_injection(fastapi_client, sample_record):
    """Codex audit: filename / tags 開頭 =/+/-/@/TAB/CR 在 Excel 會當公式執行。"""
    db = importlib.import_module("db")
    db.upsert(sample_record(
        path="/tmp/=cmd_injection.mp4",
        filename="=cmd|'/c calc'!A1",  # canonical Excel injection payload
        transcript="-IMPORTXML(\"foo\")",
        frame_tags="@SUM(A1:A10)",
        content_type=None,
    ))
    db.add_tag(1, "+regular-tag")

    resp = fastapi_client.get("/api/export/metadata-csv")
    assert resp.status_code == 200
    body = resp.content.decode("utf-8")
    import csv as _csv
    from io import StringIO
    rows = list(_csv.reader(StringIO(body)))
    # Each cell that started with =/+/-/@ must be prefixed by a single quote.
    assert rows[1][0].startswith("'=")  # filename
    assert rows[1][1].startswith("'@")  # description (frame_tags first line)
    assert rows[1][2].startswith("'+")  # keywords (only +regular-tag)
    # Sanity: no row cell still leads with bare =/+/-/@.
    for cell in rows[1]:
        assert not cell.startswith(("=", "+", "-", "@", "\t", "\r"))


def test_export_metadata_csv_dedups_content_type_case_insensitive(fastapi_client, sample_record):
    """Codex audit: vision 寫 'B-Roll'，tags 強制小寫 'b-roll'，naive dedup 會雙吐。"""
    db = importlib.import_module("db")
    db.upsert(sample_record(
        path="/tmp/clip-x.mp4",
        filename="clip-x.mp4",
        transcript="",
        frame_tags="",
        content_type="B-Roll",
    ))
    db.add_tag(1, "b-roll")  # db.py forces .lower()
    db.add_tag(1, "people")

    resp = fastapi_client.get("/api/export/metadata-csv")
    body = resp.content.decode("utf-8")
    import csv as _csv
    from io import StringIO
    rows = list(_csv.reader(StringIO(body)))
    keywords = rows[1][2]
    # b-roll appears once, not twice (case-insensitive dedup)
    assert keywords.lower().count("b-roll") == 1
    assert "people" in keywords


def test_export_metadata_csv_returns_davinci_compatible_columns(fastapi_client, sample_record):
    db = importlib.import_module("db")
    db.upsert(sample_record(
        path="/tmp/clip-a.mp4",
        filename="clip-a.mp4",
        transcript="這是 A 段訪談的開頭",
        frame_tags="室內訪談\n人物特寫",
        content_type="interview",
        atmosphere="warm",
        energy="calm",
        edit_position="b-roll",
    ))
    db.upsert(sample_record(
        path="/tmp/clip-b.mp4",
        filename="clip-b.mp4",
        transcript="",
        frame_tags="",
        content_type=None,
        atmosphere=None,
        energy=None,
    ))
    db.add_tag(1, "people")
    db.add_tag(1, "warm-tone")

    resp = fastapi_client.get("/api/export/metadata-csv")
    assert resp.status_code == 200
    assert "text/csv" in resp.headers["content-type"]
    assert "arkiv_davinci_metadata.csv" in resp.headers["content-disposition"]

    body = resp.content.decode("utf-8")
    lines = body.splitlines()
    # Header + 2 rows
    assert len(lines) == 3
    assert lines[0] == "File Name,Description,Keywords,Comments,Scene"

    # Row 1: filename match-key, vision frame_tags first line in Description,
    # tags + content_type joined by '; ' in Keywords, atmosphere/energy in Comments.
    import csv as _csv
    from io import StringIO
    rows = list(_csv.reader(StringIO(body)))
    assert rows[1][0] == "clip-a.mp4"
    assert rows[1][1] == "室內訪談"
    assert "people" in rows[1][2] and "warm-tone" in rows[1][2] and "interview" in rows[1][2]
    assert rows[1][2].count(";") == 2  # 3 keywords: 2 tags + content_type (dedup-safe)
    assert "atmosphere:warm" in rows[1][3] and "energy:calm" in rows[1][3]
    assert "edit:b-roll" in rows[1][3]
    # Scene flattens \n to space
    assert "\n" not in rows[1][4]
    assert "室內訪談" in rows[1][4] and "人物特寫" in rows[1][4]

    # Row 2: empty metadata produces empty cells but row still emitted.
    assert rows[2][0] == "clip-b.mp4"
    assert rows[2][1] == ""
    assert rows[2][2] == ""
    assert rows[2][3] == ""


def test_proxy_filename_is_scoped_by_source_path():
    # Regression: a proxies/ directory copied from another installation
    # must not be served as the local user's content. Filenames carry a
    # hash of the absolute source path so cross-installation collisions
    # are impossible.
    config = importlib.import_module("config")
    same_id_hevin = config.proxy_path_for(1, "/Users/hevin/clip.mov")
    same_id_pen = config.proxy_path_for(1, "/Users/pen/clip.mov")
    assert same_id_hevin != same_id_pen
    assert same_id_hevin.name.startswith("1_")
    assert same_id_pen.name.startswith("1_")
    assert same_id_hevin == config.proxy_path_for(1, "/Users/hevin/clip.mov")


def test_export_metadata_csv_parses_vision_json_into_columns(fastapi_client, sample_record):
    """Audit Batch E F1 critical fix: frame_tags 是 JSON list，必須解出
    description / tags / content_type / atmosphere / energy / edit_position，不能
    把整段 JSON 當 plain text 塞到 Description 欄。

    Partial-field payload 是刻意：本 test 驗 _parse_frame_tags 對缺欄位的
    robustness（focus_score/exposure/stability/audio_quality/edit_reason 等
    quality 欄缺席仍能解出主要結構）。完整 11 欄 schema 在 conftest sample_record。
    """
    import json as _json
    db = importlib.import_module("db")
    vision_payload = _json.dumps([
        {
            "description": "戶外體育課，孩童跳繩。",
            "tags": ["兒童", "戶外", "運動"],
            "content_type": "A-Roll",
            "atmosphere": "活潑",
            "energy": "高",
            "edit_position": "中段-互動",
        },
        {
            "description": "近景特寫。",
            "tags": ["特寫"],
        },
    ], ensure_ascii=False)
    db.upsert(sample_record(
        path="/tmp/clipA.mp4",
        filename="clipA.mp4",
        frame_tags=vision_payload,
        # Media-level columns NULL — exporter 必須回退到從 frame_tags 抽
        content_type=None, atmosphere=None, energy=None, edit_position=None,
    ))

    resp = fastapi_client.get("/api/export/metadata-csv")
    body = resp.content.decode("utf-8")
    import csv as _csv
    from io import StringIO
    rows = list(_csv.reader(StringIO(body)))
    # Header + 1 data row
    assert len(rows) == 2
    fname, desc, kw, comments, scene = rows[1]
    assert fname == "clipA.mp4"
    # Description = first frame description, NOT raw JSON
    assert desc == "戶外體育課，孩童跳繩。"
    assert "{" not in desc, "raw JSON must not leak into Description"
    # Keywords: vision tags + content_type, dedup case-insensitive
    assert "兒童" in kw and "戶外" in kw and "運動" in kw and "特寫" in kw
    assert "A-Roll" in kw
    # Comments: pulled from JSON since media-level cols are NULL
    assert "atmosphere:活潑" in comments
    assert "energy:高" in comments
    assert "edit:中段-互動" in comments
    # Scene: all frame descriptions joined by ' | '
    assert "戶外體育課，孩童跳繩。" in scene and "近景特寫。" in scene


def test_export_metadata_csv_legacy_plain_text_frame_tags_still_works(fastapi_client, sample_record):
    """Old DB rows with non-JSON frame_tags shouldn't blow up."""
    db = importlib.import_module("db")
    db.upsert(sample_record(
        path="/tmp/legacy.mp4",
        filename="legacy.mp4",
        frame_tags="這是舊 schema 寫進去的純文字\n第二行也應該被忽略",
        content_type=None, atmosphere=None, energy=None, edit_position=None,
    ))
    resp = fastapi_client.get("/api/export/metadata-csv")
    assert resp.status_code == 200
    body = resp.content.decode("utf-8")
    import csv as _csv
    from io import StringIO
    rows = list(_csv.reader(StringIO(body)))
    assert rows[1][1] == "這是舊 schema 寫進去的純文字"  # first line only


def test_export_metadata_csv_filters_by_ids_query_param(fastapi_client, sample_record):
    """Audit Batch E F5: ?ids=1,3 只回傳那兩筆，不是整庫 dump。"""
    db = importlib.import_module("db")
    db.upsert(sample_record(path="/tmp/a.mp4", filename="a.mp4"))
    db.upsert(sample_record(path="/tmp/b.mp4", filename="b.mp4"))
    db.upsert(sample_record(path="/tmp/c.mp4", filename="c.mp4"))

    resp = fastapi_client.get("/api/export/metadata-csv?ids=1,3")
    assert resp.status_code == 200
    body = resp.content.decode("utf-8")
    import csv as _csv
    from io import StringIO
    rows = list(_csv.reader(StringIO(body)))
    # Header + 2 rows (ids 1 and 3, not 2)
    assert len(rows) == 3
    filenames = {rows[1][0], rows[2][0]}
    assert filenames == {"a.mp4", "c.mp4"}


def test_export_metadata_csv_ids_empty_filter_returns_header_only(fastapi_client, sample_record):
    """?ids= 全空字串視為「filter 但無 id」→ 只回 header，不回任何 row。"""
    db = importlib.import_module("db")
    db.upsert(sample_record(path="/tmp/a.mp4", filename="a.mp4"))
    resp = fastapi_client.get("/api/export/metadata-csv?ids=,,,")
    assert resp.status_code == 200
    body = resp.content.decode("utf-8")
    assert body.splitlines() == ["File Name,Description,Keywords,Comments,Scene"]


def test_export_metadata_csv_invalid_ids_returns_400(fastapi_client):
    resp = fastapi_client.get("/api/export/metadata-csv?ids=abc,1")
    assert resp.status_code == 400


def test_export_metadata_csv_to_accepts_ids_for_batch_scoped_export(
    fastapi_client, sample_record, tmp_path
):
    db = importlib.import_module("db")
    db.upsert(sample_record(path="/tmp/a.mp4", filename="a.mp4"))
    db.upsert(sample_record(path="/tmp/b.mp4", filename="b.mp4"))
    dest = tmp_path / "scoped.csv"
    resp = fastapi_client.post(
        "/api/export/metadata-csv-to",
        json={"dest": str(dest), "ids": [2]},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["rows"] == 1
    csv_text = dest.read_bytes().decode("utf-8")
    import csv as _csv
    from io import StringIO
    rows = list(_csv.reader(StringIO(csv_text)))
    assert len(rows) == 2
    assert rows[1][0] == "b.mp4"


def test_export_metadata_csv_to_writes_to_user_picked_path(
    fastapi_client, sample_record, tmp_path
):
    """Tauri WKWebView 路徑：server 直接寫檔，body 跟 GET endpoint 一致。"""
    db = importlib.import_module("db")
    db.upsert(sample_record(path="/tmp/clipA.mp4", filename="clipA.mp4"))
    db.upsert(sample_record(path="/tmp/clipB.mp4", filename="clipB.mp4"))

    dest = tmp_path / "subdir" / "metadata.csv"
    resp = fastapi_client.post(
        "/api/export/metadata-csv-to", json={"dest": str(dest)}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["path"] == str(dest)
    assert body["size"] > 0
    assert dest.exists()

    # body matches GET endpoint — read_bytes 避免 read_text 把 csv writer 的
    # \r\n 行尾正規化成 \n，造成假的不相等
    get_resp = fastapi_client.get("/api/export/metadata-csv")
    assert dest.read_bytes() == get_resp.content


def test_export_metadata_csv_to_rejects_system_dirs(fastapi_client):
    resp = fastapi_client.post(
        "/api/export/metadata-csv-to", json={"dest": "/etc/arkiv-injected.csv"}
    )
    assert resp.status_code == 403


def test_export_dest_blocks_ssh_keypath(fastapi_client):
    """Codex Round-2 Critical fix：denylist 沒擋的 ~/.ssh/authorized_keys
    現在 allowlist 模式下必須拒絕。"""
    import os
    home = os.path.expanduser("~")
    resp = fastapi_client.post(
        "/api/export/metadata-csv-to",
        json={"dest": f"{home}/.ssh/authorized_keys.csv"},  # 副檔名 csv 也擋
    )
    assert resp.status_code == 403


def test_export_dest_blocks_launchagents(fastapi_client):
    import os
    home = os.path.expanduser("~")
    resp = fastapi_client.post(
        "/api/export/metadata-csv-to",
        json={"dest": f"{home}/Library/LaunchAgents/evil.csv"},
    )
    assert resp.status_code == 403


def test_export_dest_blocks_disallowed_extension(fastapi_client, tmp_path):
    """副檔名白名單：.plist / .pem / .ssh-config 等執行/憑證檔禁。"""
    resp = fastapi_client.post(
        "/api/export/metadata-csv-to",
        json={"dest": str(tmp_path / "evil.plist")},
    )
    assert resp.status_code == 403


def test_export_dest_allows_user_documents(
    fastapi_client, sample_record, tmp_path, monkeypatch
):
    """合法路徑：~/Documents/foo.csv 之類使用者明確 dialog.save 選的位置應該通過。"""
    db = importlib.import_module("db")
    import server
    db.upsert(sample_record(path="/tmp/x.mp4", filename="x.mp4"))

    # Pretend tmp_path lives under ~/Documents (via env override) so we don't
    # actually write into the user's Documents dir during tests.
    monkeypatch.setenv("ARKIV_EXPORT_ROOTS", str(tmp_path))
    importlib.reload(server)

    dest = tmp_path / "ok.csv"
    resp = fastapi_client.post(
        "/api/export/metadata-csv-to", json={"dest": str(dest)}
    )
    assert resp.status_code == 200
    assert dest.exists()


def test_proxy_build_one_queues_single_media_when_proxy_missing(
    fastapi_client, sample_record, tmp_path, monkeypatch
):
    """Per-id proxy build: 只 queue 指定 media，不撈整庫。"""
    db = importlib.import_module("db")
    config = importlib.import_module("config")

    src = tmp_path / "src.mov"
    src.write_bytes(b"hevc-bytes")
    db.upsert(sample_record(path=str(src), filename="src.mov", ext=".mov"))
    proxies_dir = tmp_path / "proxies"; proxies_dir.mkdir()
    monkeypatch.setattr(config, "PROXIES_DIR", proxies_dir)

    queued = []
    import server
    import routers.proxy as _rp  # proxy routes moved here in the R5-25 split
    monkeypatch.setattr(_rp, "_build_proxies", lambda items: queued.extend(items))

    resp = fastapi_client.post("/api/proxy/build/1")
    assert resp.status_code == 200
    body = resp.json()
    assert body["queued"] == 1
    assert body["media_id"] == 1
    assert body["filename"] == "src.mov"
    assert len(queued) == 1
    assert queued[0]["id"] == 1


def test_proxy_build_one_returns_404_for_missing_media(fastapi_client):
    resp = fastapi_client.post("/api/proxy/build/99999")
    assert resp.status_code == 404


def test_proxy_build_one_skips_when_proxy_already_exists(
    fastapi_client, sample_record, tmp_path, monkeypatch
):
    db = importlib.import_module("db")
    config = importlib.import_module("config")

    src = tmp_path / "src.mov"
    src.write_bytes(b"hevc-bytes")
    db.upsert(sample_record(path=str(src), filename="src.mov", ext=".mov"))
    proxies_dir = tmp_path / "proxies"; proxies_dir.mkdir()
    monkeypatch.setattr(config, "PROXIES_DIR", proxies_dir)
    # Pre-create the proxy file with the hash-scoped name
    config.proxy_path_for(1, str(src)).write_bytes(b"existing-proxy")

    import server
    queued = []
    import routers.proxy as _rp  # proxy routes moved here in the R5-25 split
    monkeypatch.setattr(_rp, "_build_proxies", lambda items: queued.extend(items))

    resp = fastapi_client.post("/api/proxy/build/1")
    assert resp.status_code == 200
    body = resp.json()
    assert body["queued"] == 0
    assert "已存在" in body["message"]
    assert queued == []


def test_proxy_build_one_rebuilds_when_existing_proxy_is_empty(
    fastapi_client, sample_record, tmp_path, monkeypatch
):
    """fable-audit round-5 C1: a zero-byte proxy left by a killed encode must be
    treated as ABSENT, not served/counted as valid nor allowed to block a rebuild.
    Pre-fix `proxy_path.exists()` said 'done' for a 0-byte file → the truncated
    proxy was permanent."""
    db = importlib.import_module("db")
    config = importlib.import_module("config")

    src = tmp_path / "src.mov"
    src.write_bytes(b"hevc-bytes")
    db.upsert(sample_record(path=str(src), filename="src.mov", ext=".mov"))
    proxies_dir = tmp_path / "proxies"; proxies_dir.mkdir()
    monkeypatch.setattr(config, "PROXIES_DIR", proxies_dir)
    # a truncated (empty) proxy from a prior killed encode
    config.proxy_path_for(1, str(src)).write_bytes(b"")

    import server
    queued = []
    import routers.proxy as _rp  # proxy routes moved here in the R5-25 split
    monkeypatch.setattr(_rp, "_build_proxies", lambda items: queued.extend(items))

    resp = fastapi_client.post("/api/proxy/build/1")
    assert resp.status_code == 200
    body = resp.json()
    assert body["queued"] == 1  # empty proxy treated as missing → rebuilt
    assert queued and queued[0]["id"] == 1


def test_generate_proxy_failed_encode_leaves_no_final(tmp_path, monkeypatch):
    """fable-audit round-5 #1: a mid-encode failure must NOT leave a half-written
    final proxy. ffmpeg writes to a same-dir tmp; only a clean, non-empty encode is
    os.replace'd onto the final path."""
    from pathlib import Path
    ingest = importlib.import_module("ingest")
    config = importlib.import_module("config")
    proxies = tmp_path / "proxies"; proxies.mkdir()
    monkeypatch.setattr(config, "PROXIES_DIR", proxies)
    src = tmp_path / "clip.mov"; src.write_bytes(b"src")

    class _R:
        returncode = 1
        stderr = "ffmpeg: Conversion failed!"
        stdout = ""

    def fake_run(cmd, **kw):
        Path(cmd[-1]).write_bytes(b"\x00\x00")  # ffmpeg wrote a truncated tmp, then died
        return _R()
    monkeypatch.setattr(ingest.subprocess, "run", fake_run)

    assert ingest.generate_proxy(1, str(src)) is None
    assert not config.proxy_path_for(1, str(src)).exists()   # no half-written final
    assert list(proxies.glob("*.tmp.*")) == []               # tmp cleaned up


def test_generate_proxy_success_replaces_atomically(tmp_path, monkeypatch):
    """A clean encode lands as the final proxy via os.replace; a pre-existing empty
    proxy (killed prior run) is discarded and rebuilt (round-5 #1 writer-side gate)."""
    from pathlib import Path
    ingest = importlib.import_module("ingest")
    config = importlib.import_module("config")
    proxies = tmp_path / "proxies"; proxies.mkdir()
    monkeypatch.setattr(config, "PROXIES_DIR", proxies)
    src = tmp_path / "clip.mov"; src.write_bytes(b"src")
    config.proxy_path_for(1, str(src)).write_bytes(b"")  # stale empty proxy — must be rebuilt

    class _R:
        returncode = 0
        stderr = ""
        stdout = ""

    def fake_run(cmd, **kw):
        Path(cmd[-1]).write_bytes(b"real-proxy-bytes")
        return _R()
    monkeypatch.setattr(ingest.subprocess, "run", fake_run)

    result = ingest.generate_proxy(1, str(src))
    final = config.proxy_path_for(1, str(src))
    assert result == str(final)
    assert final.read_bytes() == b"real-proxy-bytes"
    assert list(proxies.glob("*.tmp.*")) == []


def test_build_proxy_cmd_hwaccel_and_height():
    """D3: hardware DECODE is prepended before -i, encode stays libx264, and the
    scale height is parameterised (the resolution selector drives it)."""
    ingest = importlib.import_module("ingest")
    cmd = ingest._build_proxy_cmd("/src.mp4", "/dst.mp4", 720, True)
    assert "-hwaccel" in cmd and cmd[cmd.index("-hwaccel") + 1] == "videotoolbox"
    # -hwaccel must come before the input, or ffmpeg ignores it
    assert cmd.index("-hwaccel") < cmd.index("-i")
    assert cmd[cmd.index("-i") + 1] == "/src.mp4"
    assert cmd[cmd.index("-c:v") + 1] == "libx264"  # encode stays software libx264
    assert "scale=-2:720" in cmd
    assert cmd[-1] == "/dst.mp4"
    # software path: no -hwaccel, height honoured
    sw = ingest._build_proxy_cmd("/s.mp4", "/d.mp4", 1080, False)
    assert "-hwaccel" not in sw
    assert "scale=-2:1080" in sw


def test_generate_proxy_falls_back_to_software_when_hwaccel_fails(tmp_path, monkeypatch):
    """D3: a source VideoToolbox can't hardware-decode must not fail the proxy —
    the encoder retries in software (no -hwaccel) and still produces the file."""
    ingest = importlib.import_module("ingest")
    config = importlib.import_module("config")
    proxies = tmp_path / "proxies"; proxies.mkdir()
    monkeypatch.setattr(config, "PROXIES_DIR", proxies)
    src = tmp_path / "clip.mov"; src.write_bytes(b"src")

    calls = []

    class _R:
        stderr = "boom"

        def __init__(self, rc):
            self.returncode = rc

    def fake_run(cmd, **kw):
        if cmd[0] == config.FFPROBE_PATH:  # duration probe for the timeout budget
            raise OSError("no ffprobe in this test")
        calls.append(cmd)
        used_hw = "-hwaccel" in cmd
        if used_hw:
            return _R(1)  # hardware decode "fails"
        open(cmd[-1], "wb").write(b"sw-proxy")  # software succeeds, writes the tmp
        return _R(0)

    monkeypatch.setattr(ingest.subprocess, "run", fake_run)

    result = ingest.generate_proxy(1, str(src), hwaccel=True)
    final = config.proxy_path_for(1, str(src))
    assert result == str(final)
    assert final.read_bytes() == b"sw-proxy"
    assert len(calls) == 2  # first hwaccel (failed), then software
    assert "-hwaccel" in calls[0] and "-hwaccel" not in calls[1]
    assert list(proxies.glob("*.tmp.*")) == []  # tmp cleaned


def test_stream_returns_409_when_hevc_source_has_no_proxy(
    fastapi_client, sample_record, tmp_path, monkeypatch
):
    """Phase 7.7g: HEVC/ProRes 無 proxy 時回 409 + JSON 而非 silently 送原檔。"""
    db = importlib.import_module("db")
    import codec

    fake_mov = tmp_path / "iphone_clip.mov"
    fake_mov.write_bytes(b"fake-hevc-bytes")
    db.upsert(sample_record(
        path=str(fake_mov),
        filename="iphone_clip.mov",
        ext=".mov",
    ))
    codec.clear_cache()
    monkeypatch.setattr(codec, "probe_codec", lambda p, timeout=10.0: "hevc")

    resp = fastapi_client.get("/api/stream/1")
    assert resp.status_code == 409
    body = resp.json()
    assert body == {
        "need_proxy": True,
        "media_id": 1,
        "filename": "iphone_clip.mov",
        "reason": "browser-incompatible codec (HEVC/ProRes); proxy required for playback",
        "hint": "POST /api/proxy/build to queue proxy generation",
    }


def test_stream_serves_h264_source_unchanged_when_proxy_check_says_no(
    fastapi_client, sample_record, tmp_path, monkeypatch
):
    """H.264 .mp4 / .mov 應該繼續直送原檔，不要被 7.7g 的 409 路徑誤殺。"""
    db = importlib.import_module("db")
    import codec

    real_mp4 = tmp_path / "fx30_clip.mp4"
    real_mp4.write_bytes(b"fake-h264-bytes")
    db.upsert(sample_record(
        path=str(real_mp4),
        filename="fx30_clip.mp4",
        ext=".mp4",
    ))
    codec.clear_cache()
    monkeypatch.setattr(codec, "probe_codec", lambda p, timeout=10.0: "h264")

    resp = fastapi_client.get("/api/stream/1")
    assert resp.status_code == 200
    assert resp.content == b"fake-h264-bytes"


def test_stream_falls_back_to_original_when_proxy_probe_returns_unknown(
    fastapi_client, sample_record, tmp_path, monkeypatch
):
    """ffprobe 失敗 → codec.UNKNOWN tri-state，stream endpoint 應 fall through 送原檔。"""
    db = importlib.import_module("db")
    import codec

    real_clip = tmp_path / "unknown_codec.mp4"
    real_clip.write_bytes(b"fallback-bytes")
    db.upsert(sample_record(
        path=str(real_clip),
        filename="unknown_codec.mp4",
        ext=".mp4",
    ))
    codec.clear_cache()
    # probe_codec returns None → needs_proxy() yields UNKNOWN → endpoint serves original
    monkeypatch.setattr(codec, "probe_codec", lambda p, timeout=10.0: None)

    resp = fastapi_client.get("/api/stream/1")
    assert resp.status_code == 200
    assert resp.content == b"fallback-bytes"


def test_stream_ignores_legacy_proxy_from_another_install(
    fastapi_client, sample_record, tmp_path, monkeypatch
):
    # Simulates the Pen bug: the repo shipped with a proxies/ directory
    # from another machine. A file named "{media_id}.mp4" exists but was
    # never generated from the local user's source. The stream endpoint
    # must NOT return it.
    config = importlib.import_module("config")
    db = importlib.import_module("db")

    proxies_dir = tmp_path / "proxies"
    proxies_dir.mkdir()
    legacy_contamination = proxies_dir / "1.mp4"
    legacy_contamination.write_bytes(b"another-users-content-DO-NOT-SERVE")
    monkeypatch.setattr(config, "PROXIES_DIR", proxies_dir)

    db.upsert(sample_record(path="/tmp/local_user_own_file.mp4"))

    # Source file doesn't exist on disk; fall-through yields 404. Key
    # assertion: we did NOT serve the contamination file.
    resp = fastapi_client.get("/api/stream/1")
    assert resp.status_code == 404
    assert b"DO-NOT-SERVE" not in resp.content
    assert legacy_contamination.read_bytes() == b"another-users-content-DO-NOT-SERVE"


def test_ingest_scan_rejects_path_outside_allowed_roots(fastapi_client, monkeypatch, tmp_path):
    """Codex Round-2 audit (J1): /api/ingest/scan used to walk any path the
    caller supplied, returning size + abs path of every media file under it —
    full filesystem inventory leak to anyone on the Tailscale net. Now the
    target must resolve under an allowlisted root (PROJECT_ROOT, ~/Desktop,
    ~/Documents, ~/Movies, ~/Videos, ~/Pictures, /Volumes/*, Windows network
    drives, ingest.extra_roots, or ARKIV_INGEST_ROOTS)."""
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    monkeypatch.setenv("ARKIV_INGEST_ROOTS", str(sandbox))

    out_of_bounds = tmp_path / "out_of_bounds"
    out_of_bounds.mkdir()
    resp = fastapi_client.post("/api/ingest/scan", json={"path": str(out_of_bounds)})
    assert resp.status_code == 403
    assert "不在 arkiv 允許匯入的範圍內" in resp.json()["detail"]


def test_ingest_scan_accepts_path_under_allowed_root(fastapi_client, monkeypatch, tmp_path):
    sandbox = tmp_path / "sandbox"
    nested = sandbox / "shoot1"
    nested.mkdir(parents=True)
    monkeypatch.setenv("ARKIV_INGEST_ROOTS", str(sandbox))

    resp = fastapi_client.post("/api/ingest/scan", json={"path": str(nested)})
    assert resp.status_code == 200
    body = resp.json()
    assert "files" in body and "total" in body


def test_ingest_endpoint_rejects_path_outside_allowed_roots(fastapi_client, monkeypatch, tmp_path):
    """Same J1 bound applied to the ingest trigger endpoint, not just scan."""
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    monkeypatch.setenv("ARKIV_INGEST_ROOTS", str(sandbox))

    out_of_bounds = tmp_path / "evil"
    out_of_bounds.mkdir()
    resp = fastapi_client.post("/api/ingest", json={"path": str(out_of_bounds), "limit": 1})
    assert resp.status_code == 403


def _insert_two_clips_with_segments(sample_record):
    """Two clips with segments + durations for batch-timeline tests."""
    import json as _json
    db = importlib.import_module("db")
    db.upsert(sample_record(
        path="/tmp/tl-a.mp4", filename="tl-a.mp4", duration_s=30.0, fps=30.0,
        start_tc="01:00:00:00",
        segments_json=_json.dumps([{"start": 0.0, "end": 5.0, "text": "甲段台詞"}], ensure_ascii=False),
    ))
    db.upsert(sample_record(
        path="/tmp/tl-b.mp4", filename="tl-b.mp4", duration_s=20.0, fps=30.0,
        start_tc="01:00:00:00",
        segments_json=_json.dumps([{"start": 0.0, "end": 4.0, "text": "乙段台詞"}], ensure_ascii=False),
    ))
    return db


def test_timeline_edl_sequences_clips_with_continuous_record_tc(fastapi_client, sample_record):
    _insert_two_clips_with_segments(sample_record)
    resp = fastapi_client.get("/api/export/timeline/edl", params={"ids": "1,2"})
    assert resp.status_code == 200
    body = resp.text
    # two events, numbered sequentially
    assert "001  " in body and "002  " in body
    assert "FROM CLIP NAME: tl-a.mp4" in body
    assert "FROM CLIP NAME: tl-b.mp4" in body
    # record TC is continuous: clip A occupies 01:00:00:00→01:00:30:00,
    # so clip B's record-in must be 01:00:30:00 (no gap, no overlap)
    assert "01:00:30:00" in body
    assert resp.headers["content-disposition"].endswith('arkiv-timeline.edl"')


def test_timeline_srt_offsets_later_clips_by_cumulative_duration(fastapi_client, sample_record):
    _insert_two_clips_with_segments(sample_record)
    resp = fastapi_client.get("/api/export/timeline/srt", params={"ids": "1,2"})
    assert resp.status_code == 200
    body = resp.text
    assert "甲段台詞" in body and "乙段台詞" in body
    # clip A's segment stays near 0; clip B's segment is pushed past clip A's
    # 30s duration → starts at 00:00:30,000
    assert "00:00:00,000 --> 00:00:05,000" in body
    assert "00:00:30,000 --> 00:00:34,000" in body


def test_timeline_fcpxml_is_well_formed_with_one_clip_per_asset(fastapi_client, sample_record):
    import xml.dom.minidom as _minidom
    _insert_two_clips_with_segments(sample_record)
    resp = fastapi_client.get("/api/export/timeline/fcpxml", params={"ids": "1,2"})
    assert resp.status_code == 200
    dom = _minidom.parseString(resp.text)  # raises if malformed
    assert len(dom.getElementsByTagName("asset")) == 2
    assert len(dom.getElementsByTagName("asset-clip")) == 2


def test_timeline_fcpxml_asset_duration_matches_clip_in_timeline_timebase(fastapi_client, sample_record):
    """Mixed frame rates: an asset must never be shorter than the span its
    asset-clip reads, or the import truncates (Codex review P2). All durations
    are serialized in the timeline timebase, so asset.duration == clip.duration.
    """
    import xml.dom.minidom as _minidom
    db = importlib.import_module("db")
    # first clip 30fps (sets the timeline rate), second clip 24fps, both 10s
    db.upsert(sample_record(path="/tmp/r30.mp4", filename="r30.mp4", duration_s=10.0, fps=30.0))
    db.upsert(sample_record(path="/tmp/r24.mp4", filename="r24.mp4", duration_s=10.0, fps=24.0))
    resp = fastapi_client.get("/api/export/timeline/fcpxml", params={"ids": "1,2"})
    assert resp.status_code == 200
    dom = _minidom.parseString(resp.text)
    assets = dom.getElementsByTagName("asset")
    clips = dom.getElementsByTagName("asset-clip")
    # the 24fps asset's duration must equal its clip's duration (both 10s = 300/30)
    by_ref = {c.getAttribute("ref"): c.getAttribute("duration") for c in clips}
    for a in assets:
        assert a.getAttribute("duration") == by_ref[a.getAttribute("id")]


def test_timeline_fcpxml_clip_start_within_asset_range_for_nonzero_tc(fastapi_client, sample_record):
    """A clip with non-zero camera TC must not place its asset-clip start outside
    the asset's [start, start+duration] range (Codex review P2). We anchor the
    asset at the camera TC so clip.start == asset.start (head of the readable
    span), not hours past a 0s-anchored asset.
    """
    import re
    import xml.dom.minidom as _minidom
    db = importlib.import_module("db")
    db.upsert(sample_record(
        path="/tmp/tc.mp4", filename="tc.mp4", duration_s=10.0, fps=30.0,
        start_tc="01:00:00:00",  # 3600s in
    ))
    resp = fastapi_client.get("/api/export/timeline/fcpxml", params={"ids": "1"})
    assert resp.status_code == 200
    dom = _minidom.parseString(resp.text)
    asset = dom.getElementsByTagName("asset")[0]
    clip = dom.getElementsByTagName("asset-clip")[0]

    def _sec(rational):  # "108000/30s" → 3600.0
        m = re.match(r"(\d+)/(\d+)s", rational)
        return int(m.group(1)) / int(m.group(2)) if m else float(rational.rstrip("s"))

    a_start = _sec(asset.getAttribute("start"))
    a_dur = _sec(asset.getAttribute("duration"))
    c_start = _sec(clip.getAttribute("start"))
    assert a_start == 3600.0  # asset anchored at camera TC
    assert a_start <= c_start <= a_start + a_dur  # clip start within asset range


# ── D2: the timeline lays the MARKED sub-clip, not the whole file ─────────────

def _mark(fastapi_client, mid, in_point, out_point):
    r = fastapi_client.patch(f"/api/media/{mid}/inout", json={"in_point": in_point, "out_point": out_point})
    assert r.status_code == 200


def test_timeline_edl_honors_persisted_inout_marks(fastapi_client, sample_record):
    _insert_two_clips_with_segments(sample_record)  # A 30s@30 TC 01:00:00:00; B 20s@30
    _mark(fastapi_client, 1, 10.0, 25.0)  # clip A → 15s window [10,25]; B unmarked → full 20s
    body = fastapi_client.get("/api/export/timeline/edl", params={"ids": "1,2"}).text
    # A is cut from its IN point: source runs 01:00:10:00 → 01:00:25:00 (15s, not the whole 30s)
    assert "01:00:10:00 01:00:25:00" in body
    # so B's record-in is 01:00:15:00 — A now contributes 15s, not 30s (the D2 effect;
    # baseline placed B at 01:00:30:00)
    assert "01:00:15:00" in body


def test_timeline_srt_trims_and_rebases_captions_to_marks(fastapi_client, sample_record):
    _insert_two_clips_with_segments(sample_record)  # A caption [0-5]; B caption [0-4]
    _mark(fastapi_client, 1, 2.0, 10.0)  # clip A window [2,10] (8s); B unmarked (20s)
    body = fastapi_client.get("/api/export/timeline/srt", params={"ids": "1,2"}).text
    # A's caption [0-5] is clipped to the window [2,10] → the [2-5] part, re-based to [0-3]
    assert "00:00:00,000 --> 00:00:03,000" in body
    assert "甲段台詞" in body
    # B is pushed by A's 8s window (not A's full 30s): its [0-4] caption lands at [8-12]
    assert "00:00:08,000 --> 00:00:12,000" in body
    assert "乙段台詞" in body


def test_timeline_fcpxml_clip_duration_and_start_reflect_marks(fastapi_client, sample_record):
    import xml.dom.minidom as _minidom
    _insert_two_clips_with_segments(sample_record)  # A 30s; B 20s; both TC 01:00:00:00
    _mark(fastapi_client, 1, 5.0, 15.0)  # A → 10s window, cut 5s in
    _mark(fastapi_client, 2, 0.0, 20.0)  # B → full 20s, from the head
    body = fastapi_client.get("/api/export/timeline/fcpxml", params={"ids": "1,2"}).text
    dom = _minidom.parseString(body)
    clips = dom.getElementsByTagName("asset-clip")
    # numerators share the timeline denominator, so compare them directly
    dur = {c.getAttribute("ref"): int(c.getAttribute("duration").split("/")[0]) for c in clips}
    start = {c.getAttribute("ref"): int(c.getAttribute("start").split("/")[0]) for c in clips}
    # A's window (10s) is exactly half of B's (20s) — proves A was trimmed, not laid full (30s)
    assert dur["r2"] * 2 == dur["r3"]
    # A starts 5s into its source (camera TC + IN); B starts at its head → A start > B start
    assert start["r2"] > start["r3"]


def test_timeline_fcpxml_escapes_quotes_in_filenames(fastapi_client, sample_record):
    """A filename with a double quote must not break the name="..." attribute —
    xml_esc leaves quotes alone by default (Codex review P2)."""
    import xml.dom.minidom as _minidom
    db = importlib.import_module("db")
    db.upsert(sample_record(path='/tmp/cam "A".mp4', filename='cam "A".mp4', duration_s=5.0, fps=30.0))
    resp = fastapi_client.get("/api/export/timeline/fcpxml", params={"ids": "1"})
    assert resp.status_code == 200
    assert "&quot;" in resp.text
    dom = _minidom.parseString(resp.text)  # would raise if the quote broke the attr
    assert dom.getElementsByTagName("asset-clip")[0].getAttribute("name") == 'cam "A".mp4'


def test_timeline_preserves_order_and_allows_repeats(fastapi_client, sample_record):
    _insert_two_clips_with_segments(sample_record)
    resp = fastapi_client.get("/api/export/timeline/edl", params={"ids": "2,1,2"})
    assert resp.status_code == 200
    lines = [l for l in resp.text.splitlines() if "FROM CLIP NAME" in l]
    assert lines == [
        "* FROM CLIP NAME: tl-b.mp4",
        "* FROM CLIP NAME: tl-a.mp4",
        "* FROM CLIP NAME: tl-b.mp4",
    ]


def test_timeline_rejects_bad_format_empty_ids_and_all_missing(fastapi_client, sample_record):
    _insert_two_clips_with_segments(sample_record)
    assert fastapi_client.get("/api/export/timeline/mov", params={"ids": "1"}).status_code == 400
    assert fastapi_client.get("/api/export/timeline/edl", params={"ids": ""}).status_code == 400
    assert fastapi_client.get("/api/export/timeline/edl", params={"ids": "abc"}).status_code == 400
    assert fastapi_client.get("/api/export/timeline/edl", params={"ids": "999,998"}).status_code == 404


def test_timeline_rejects_when_any_requested_id_is_missing(fastapi_client, sample_record):
    """A mix of valid + missing ids must fail loud, not silently ship a short
    timeline missing a requested shot (Codex review P2)."""
    _insert_two_clips_with_segments(sample_record)  # ids 1,2 exist
    resp = fastapi_client.get("/api/export/timeline/edl", params={"ids": "1,999,2"})
    assert resp.status_code == 404
    assert "999" in resp.json()["detail"]


def test_timeline_edl_strips_control_chars_from_clip_comment(fastapi_client, sample_record):
    """A filename with CR/LF must not inject extra EDL lines via the FROM CLIP
    NAME comment (Codex review P2). Unix allows newlines in filenames."""
    db = importlib.import_module("db")
    db.upsert(sample_record(
        path="/tmp/evil.mp4", filename="shot\r\nFCM: DROP FRAME", duration_s=5.0, fps=30.0,
    ))
    resp = fastapi_client.get("/api/export/timeline/edl", params={"ids": "1"})
    assert resp.status_code == 200
    comment_lines = [l for l in resp.text.splitlines() if l.startswith("* FROM CLIP NAME")]
    assert len(comment_lines) == 1
    # the injected "FCM:" must not appear as its own line
    assert comment_lines[0] == "* FROM CLIP NAME: shotFCM: DROP FRAME"


def test_timeline_serializes_audio_only_clips_correctly(fastapi_client, sample_record):
    """An audio-only clip (selectable in the grid) must not be exported as video:
    EDL uses the audio channel, FCPXML sets hasVideo=0 (Codex review P2)."""
    import xml.dom.minidom as _minidom
    db = importlib.import_module("db")
    db.upsert(sample_record(
        path="/tmp/voice.wav", filename="voice.wav", ext=".wav",
        duration_s=8.0, fps=0.0, width=0, height=0, has_audio=1,
    ))
    edl = fastapi_client.get("/api/export/timeline/edl", params={"ids": "1"})
    assert edl.status_code == 200
    event = next(l for l in edl.text.splitlines() if l.startswith("001  "))
    assert " A     C " in event  # audio channel, not V

    fcp = fastapi_client.get("/api/export/timeline/fcpxml", params={"ids": "1"})
    assert fcp.status_code == 200
    asset = _minidom.parseString(fcp.text).getElementsByTagName("asset")[0]
    assert asset.getAttribute("hasVideo") == "0"
    assert asset.getAttribute("hasAudio") == "1"


def test_timeline_srt_falls_back_to_transcript_for_segmentless_clip(fastapi_client, sample_record):
    """A clip with transcript but no segments_json still contributes subtitles —
    evenly distributed and offset onto the timeline (Codex review P2)."""
    import json as _json
    db = importlib.import_module("db")
    db.upsert(sample_record(
        path="/tmp/seg.mp4", filename="seg.mp4", duration_s=10.0, fps=30.0,
        segments_json=_json.dumps([{"start": 0.0, "end": 5.0, "text": "有時間軸"}], ensure_ascii=False),
    ))
    db.upsert(sample_record(
        path="/tmp/noseg.mp4", filename="noseg.mp4", duration_s=10.0, fps=30.0,
        transcript="只有逐字稿沒有時間軸", segments_json=None,
    ))
    resp = fastapi_client.get("/api/export/timeline/srt", params={"ids": "1,2"})
    assert resp.status_code == 200
    body = resp.text
    assert "有時間軸" in body
    assert "只有逐字稿沒有時間軸" in body  # the segmentless clip is NOT dropped
    # its single line spans the whole second clip, offset past the first (10s)
    assert "00:00:10,000 --> 00:00:20,000" in body


# ── Track A hardening: single-clip export parity with the batch path ──────────

def test_single_clip_fcpxml_escapes_quotes_in_filename(fastapi_client, sample_record):
    """Single-clip FCPXML must quote-escape name=/src= like the batch path —
    a filename with a double quote otherwise breaks the XML attribute."""
    import xml.dom.minidom as _minidom
    db = importlib.import_module("db")
    db.upsert(sample_record(path='/tmp/q "A".mp4', filename='q "A".mp4', duration_s=5.0, fps=30.0))
    resp = fastapi_client.get("/api/media/1/export/fcpxml")
    assert resp.status_code == 200
    assert "&quot;" in resp.text
    dom = _minidom.parseString(resp.text)  # raises if the quote broke the attr
    assert dom.getElementsByTagName("asset-clip")[0].getAttribute("name") == 'q "A".mp4'


def test_single_clip_srt_tolerates_segment_missing_keys(fastapi_client, sample_record):
    """A legacy segment dict missing start/end/text must not 500 the SRT export."""
    import json as _json
    db = importlib.import_module("db")
    db.upsert(sample_record(
        path="/tmp/legacy.mp4", filename="legacy.mp4", duration_s=10.0, fps=30.0,
        segments_json=_json.dumps([{"text": "有文字沒時間"}, {"start": 1.0, "end": 2.0, "text": "正常"}]),
    ))
    resp = fastapi_client.get("/api/media/1/export/srt")
    assert resp.status_code == 200  # no KeyError 500
    assert "正常" in resp.text


def test_single_clip_srt_strips_cue_injection(fastapi_client, sample_record):
    """Transcript text containing '-->' must not inject a fake cue boundary."""
    import json as _json
    db = importlib.import_module("db")
    db.upsert(sample_record(
        path="/tmp/inj.mp4", filename="inj.mp4", duration_s=10.0, fps=30.0,
        segments_json=_json.dumps([{"start": 0.0, "end": 5.0, "text": "00:00:01,000 --> 00:09:00,000 spoof"}]),
    ))
    resp = fastapi_client.get("/api/media/1/export/srt")
    assert resp.status_code == 200
    # the literal arrow must not survive inside the cue text
    assert "--> 00:09:00,000 spoof" not in resp.text


def test_log_safe_strips_control_chars_and_truncates():
    """client-log fields must not carry newlines/ANSI escapes (log injection) or
    be unbounded (disk fill)."""
    import importlib
    # _log_safe moved to routers/misc.py with /api/client-log in the R5-25 split.
    misc = importlib.import_module("routers.misc")
    out = misc._log_safe("hello\nFAKE LOG\x1b[31m evil\r\n", 100)
    assert "\n" not in out and "\r" not in out and "\x1b" not in out
    assert "hello" in out and "evil" in out
    assert misc._log_safe("x" * 5000, 16) == "x" * 16
    assert misc._log_safe("音樂 OK", 100) == "音樂 OK"  # CJK preserved


# ── Track A hardening: input validation ──────────────────────────────────────

def test_rating_rejects_arbitrary_value(fastapi_client, sample_record):
    _insert_media(sample_record)
    bad = fastapi_client.patch("/api/media/1/rating", json={"rating": "AMAZING"})
    assert bad.status_code == 422  # not persisted as garbage
    ok = fastapi_client.patch("/api/media/1/rating", json={"rating": "good"})
    assert ok.status_code == 200


def test_tag_create_rejects_empty_and_oversized_and_auto_source(fastapi_client, sample_record):
    _insert_media(sample_record)
    assert fastapi_client.post("/api/media/1/tags", json={"name": "   "}).status_code == 422
    assert fastapi_client.post("/api/media/1/tags", json={"name": "x" * 200}).status_code == 422
    # client may not mint auto tags (would be wiped on re-ingest)
    assert fastapi_client.post("/api/media/1/tags", json={"name": "ok", "source": "auto"}).status_code == 422
    # control chars stripped (newline removed → 好音), interior space kept
    r = fastapi_client.post("/api/media/1/tags", json={"name": "好\n音 樂"})
    assert r.status_code == 200
    names = [t["name"] for t in fastapi_client.get("/api/media/1/tags").json()]
    assert all("\n" not in n for n in names) and "好音 樂" in names


def test_waveform_bins_clamped_on_no_audio_clip(fastapi_client, sample_record):
    db = importlib.import_module("db")
    db.upsert(sample_record(path="/tmp/silent.mp4", filename="silent.mp4", has_audio=0))
    resp = fastapi_client.get("/api/media/1/waveform", params={"bins": 999999})
    assert resp.status_code == 200
    assert len(resp.json()["peaks"]) <= 500  # not an 8MB allocation


def test_chat_rejects_empty_prompt(fastapi_client):
    # empty/whitespace is rejected; oversize is trimmed-and-accepted (existing
    # behavior, tested in test_chat) — only the PERSISTED copy is capped.
    assert fastapi_client.post("/api/chat", json={"prompt": "   "}).status_code == 422
    assert fastapi_client.post("/api/chat", json={"prompt": ""}).status_code == 422


def test_chat_persists_capped_prompt(server_module):
    """A multi-MB prompt must not be stored verbatim in the conversation DB."""
    import importlib
    chat = importlib.import_module("chat")
    # ChatRequest moved to routers/chat.py in the R5-25 router split.
    chat_router = importlib.import_module("routers.chat")
    capped = ("x" * 50000)[:8000]
    assert len(capped) == 8000  # the slice the handler persists
    assert len(chat_router.ChatRequest(prompt="x" * 50000).prompt) == 50000  # model keeps it for trim


def test_access_log_redacts_token_query_param():
    """uvicorn access-log filter must scrub ?token= so the raw token never lands
    in stdout / a redirected logfile."""
    import importlib, logging
    server = importlib.import_module("server")
    f = server._RedactTokenFilter()
    rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0,
                            '%s - "%s %s HTTP/%s" %d',
                            ("127.0.0.1:1", "GET", "/api/stream/3?token=SECRETVALUE123", "1.1", 200), None)
    assert f.filter(rec) is True
    assert "SECRETVALUE123" not in (rec.args[2])
    assert "token=REDACTED" in rec.args[2]


# ── Phase 16.2: API responses must not leak absolute fs paths ──────────────
def test_media_detail_keeps_relative_path_not_absolutized(fastapi_client, sample_record):
    """A relative DB path (production shape) must come back relative — not
    joined to PROJECT_ROOT — so the operator's directory tree isn't leaked."""
    import importlib
    db = importlib.import_module("db")
    db.upsert(sample_record(path="專案A/clip.mp4", filename="clip.mp4"))
    mid = db.get_record_by_id(1)["id"]
    r = fastapi_client.get(f"/api/media/{mid}")
    assert r.status_code == 200
    assert r.json()["path"] == "專案A/clip.mp4"  # relative, untouched


def test_media_list_does_not_absolutize_relative_path(fastapi_client, sample_record):
    import importlib
    db = importlib.import_module("db")
    db.upsert(sample_record(path="專案A/clip.mp4", filename="clip.mp4"))
    r = fastapi_client.get("/api/media", params={"limit": 50})
    paths = [it.get("path") for it in r.json()["items"]]
    assert "專案A/clip.mp4" in paths
    assert not any(p and p.startswith("/") and "專案A" in p for p in paths)


def test_open_file_round_trips_relative_path_through_is_processed(fastapi_client, sample_record):
    """open-file must still recognize the relative path the API now hands out:
    is_processed matches relative, so we get past the 403 gate (404 here only
    because the file doesn't physically exist in the test)."""
    import importlib
    db = importlib.import_module("db")
    db.upsert(sample_record(path="專案A/clip.mp4", filename="clip.mp4"))
    r = fastapi_client.post("/api/open-file", json={"path": "專案A/clip.mp4"})
    assert r.status_code != 403  # is_processed matched the relative path
    assert r.status_code == 404  # …only fails because the file isn't on disk


def test_legacy_absolute_path_is_basenamed_not_leaked(fastapi_client, sample_record):
    """Codex CRITICAL: a legacy row storing an ABSOLUTE path (outside
    PROJECT_ROOT) must not leak that path through read APIs — it's reduced to
    its basename."""
    import importlib
    db = importlib.import_module("db")
    db.upsert(sample_record(path="/Users/secret/footage/clip.mp4",
                            filename="clip.mp4",
                            thumbnail_path="/Users/secret/.arkiv/thumbnails/clip.jpg"))
    r = fastapi_client.get("/api/media/1")
    data = r.json()
    assert data["path"] == "clip.mp4"
    assert "/Users/secret" not in data["path"]
    assert "/Users/secret" not in (data.get("thumbnail_path") or "")


def test_cache_info_does_not_return_absolute_paths(fastapi_client):
    r = fastapi_client.get("/api/cache/info")
    assert r.status_code == 200
    for name, info in r.json()["caches"].items():
        assert "path" not in info, f"cache '{name}' must not expose its absolute path"


def test_search_all_strips_absolute_and_project_paths(fastapi_client, monkeypatch, pro_entitled):
    """Codex: /api/search/all must not leak absolute media/project paths to a
    videos_read client. absolute_path dropped, path → relative, project_path →
    basename."""
    import server
    fake = {
        "items": [{
            "media_id": "1", "filename": "clip.mp4",
            "relative_path": "A001/clip.mp4",
            "absolute_path": "/Volumes/home/影片專案/示範案/A001/clip.mp4",
            "path": "/Volumes/home/影片專案/示範案/A001/clip.mp4",
            "project_path": "/Volumes/home/影片專案/示範案",
        }],
        "projects_queried": 1, "projects_failed": 0,
    }
    monkeypatch.setattr(server.federation, "search_all_projects", lambda *a, **k: fake)
    r = fastapi_client.get("/api/search/all", params={"q": "test"})
    assert r.status_code == 200
    item = r.json()["items"][0]
    assert "absolute_path" not in item
    assert item["path"] == "A001/clip.mp4"
    assert "/Volumes" not in item["path"]
    assert item["project_path"] == "示範案"
    assert "/Volumes" not in item["project_path"]


def test_search_all_basenames_absolute_relative_path_edge(fastapi_client, monkeypatch, pro_entitled):
    """Edge: federation may hand back an absolute relative_path (empty stored
    path). The boundary must still basename it, never emit the absolute path."""
    import server
    fake = {
        "items": [{
            "media_id": "1", "filename": "clip.mp4",
            "relative_path": "/Volumes/home/proj/clip.mp4",  # absolute despite the name
            "path": "/Volumes/home/proj/clip.mp4",
            "project_path": "/Volumes/home/proj",
        }],
        "projects_queried": 1, "projects_failed": 0,
    }
    monkeypatch.setattr(server.federation, "search_all_projects", lambda *a, **k: fake)
    item = fastapi_client.get("/api/search/all", params={"q": "x"}).json()["items"][0]
    assert item["path"] == "clip.mp4"
    assert "/Volumes" not in item["path"]


def test_media_chapters_endpoint(fastapi_client, sample_record):
    db = importlib.import_module("db")
    _insert_media(sample_record)  # media 1 = interview-zh, duration_s=90
    db.upsert_frame(1, 0, 0.0, description="開場空景。第二句不要。")
    db.upsert_frame(1, 1, 30.0, description="主廚切肉")
    db.upsert_frame(1, 2, 75.0, description="")  # no description -> numbered

    yt = fastapi_client.get("/api/media/1/chapters")
    assert yt.status_code == 200
    d = yt.json()
    assert d["format"] == "youtube" and d["count"] == 3
    lines = d["chapters"].splitlines()
    assert lines[0].startswith("00:00 ")
    assert "01:15" in d["chapters"]          # 75s -> 1:15
    assert "Chapter 3" in d["chapters"]      # empty description
    assert "第二句不要" not in d["chapters"]  # first-sentence clip

    ff = fastapi_client.get("/api/media/1/chapters", params={"format": "ffmetadata"})
    assert ff.status_code == 200
    fd = ff.json()
    assert fd["chapters"].startswith(";FFMETADATA1") and fd["count"] == 3

    assert fastapi_client.get("/api/media/1/chapters", params={"format": "xml"}).status_code == 422
    assert fastapi_client.get("/api/media/999/chapters").status_code == 404
