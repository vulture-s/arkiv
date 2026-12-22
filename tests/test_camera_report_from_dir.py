"""camera_report --from-dir: the 20-column report straight from files (no library DB).

Used by the standalone DIT app right after an offload, before anything is ingested.
Pins: which files count, ingest's sidecar-merge order, the DB query's sort order,
graceful degradation when ffprobe / ExifTool are missing, the CLI contract, and that
the module stays importable without the database / ingest stack.
"""
import csv
import io
import subprocess
import sys
from pathlib import Path

import pytest

import camera_report
import clipmeta
import config

REPO = Path(__file__).resolve().parents[1]


def _touch(p: Path):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x")
    return p


def _fake_tools():
    calls = {"probe": [], "exif": []}

    def probe(path):
        calls["probe"].append(Path(path).name)
        return {"duration_s": 10.0, "fps": 25.0, "start_tc": "01:00:00:00"}

    def exif(path, fps=None):
        calls["exif"].append((Path(path).name, fps))
        name = Path(path).name
        if name.startswith("C0002"):
            return {"camera_make": "Sony", "camera_model": "", "reel_name": "R2", "iso": 800}
        return {"camera_make": "Sony", "camera_model": "ILCE-7M5", "reel_name": "R1"}

    def sidecar(path):
        # XAVC sidecar fills only what ExifTool left empty (ingest's order).
        return {"camera_make": "SIDECAR-MAKE", "camera_model": "FX30", "lens_model": "FE 20-70mm F4 G"}

    return calls, probe, exif, sidecar


def test_only_video_files_outside_metadata_dirs(tmp_path):
    _touch(tmp_path / "M4ROOT/CLIP/C0001.MP4")
    _touch(tmp_path / "M4ROOT/CLIP/C0002.mov")
    _touch(tmp_path / "DCIM/100MSDCF/A7500001.ARW")        # stills are not clips
    _touch(tmp_path / "DCIM/100MSDCF/A7500001.JPG")
    _touch(tmp_path / "M4ROOT/CLIP/._C0003.MP4")            # AppleDouble
    _touch(tmp_path / "ascmhl/C0004.MP4")                   # manifest folder
    _touch(tmp_path / ".Spotlight-V100/C0005.MP4")
    calls, probe, exif, sidecar = _fake_tools()
    recs, warnings = camera_report.records_from_dir(tmp_path, _probe=probe, _exif=exif, _sidecar=sidecar)
    assert sorted(r["filename"] for r in recs) == ["C0001.MP4", "C0002.mov"]
    assert warnings == []
    # fps from ffprobe is handed to ExifTool (shutter-angle conversion needs it), as in ingest
    assert all(fps == 25.0 for _, fps in calls["exif"])


def test_sidecar_fills_only_empty_fields_and_db_sort_order(tmp_path):
    _touch(tmp_path / "C0002.MP4")
    _touch(tmp_path / "C0001.MP4")
    _, probe, exif, sidecar = _fake_tools()
    recs, _ = camera_report.records_from_dir(tmp_path, _probe=probe, _exif=exif, _sidecar=sidecar)
    assert [r["filename"] for r in recs] == ["C0001.MP4", "C0002.MP4"]   # reel R1 before R2
    c1, c2 = recs
    assert c1["camera_model"] == "ILCE-7M5"          # ExifTool value kept
    assert c2["camera_model"] == "FX30"              # empty → sidecar
    assert c1["camera_make"] == "Sony"               # never overwritten by sidecar
    assert c1["lens_model"] == "FE 20-70mm F4 G"
    assert set(c1) == set(camera_report._REPORT_FIELDS)


def test_rows_render_the_same_20_columns(tmp_path):
    _touch(tmp_path / "C0001.MP4")
    _, probe, exif, sidecar = _fake_tools()
    recs, _ = camera_report.records_from_dir(tmp_path, _probe=probe, _exif=exif, _sidecar=sidecar)
    text = camera_report.render_camera_report_csv("2026-12-20", include_summary=False, rows=recs)
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == camera_report.CAMERA_REPORT_COLS
    row = dict(zip(rows[0], rows[1]))
    assert row["Filename"] == "C0001.MP4"
    assert row["Reel"] == "R1"
    assert row["TC-in"] == "01:00:00:00"
    assert row["TC-out"] == "01:00:10:00"
    assert row["Duration"] == "00:00:10"
    assert row["Camera"] == "Sony ILCE-7M5"
    assert row["Codec"] == "MP4"


def test_empty_rows_is_an_error_not_an_empty_report():
    with pytest.raises(LookupError):
        camera_report.build_camera_report_rows("2026-12-20", rows=[])


def test_missing_tools_degrade_once_and_never_spawn(tmp_path, monkeypatch):
    _touch(tmp_path / "C0001.MP4")
    monkeypatch.setattr(config, "FFPROBE_PATH", str(tmp_path / "no-ffprobe"))
    monkeypatch.setattr(config, "EXIFTOOL_PATH", str(tmp_path / "no-exiftool"))

    def boom(*a, **k):
        raise AssertionError("must not run a tool that is not there (probe retries with a 2 s sleep)")

    monkeypatch.setattr(clipmeta, "probe", boom)
    monkeypatch.setattr(clipmeta, "exiftool_extract", boom)
    recs, warnings = camera_report.records_from_dir(tmp_path)
    assert len(recs) == 1 and recs[0]["start_tc"] is None and recs[0]["camera_model"] is None
    assert len(warnings) == 2
    assert any("ffprobe" in w for w in warnings) and any("exiftool" in w for w in warnings)


def test_cli_from_dir_writes_report(tmp_path, monkeypatch):
    _touch(tmp_path / "card/C0001.MP4")
    _, probe, exif, sidecar = _fake_tools()
    real = camera_report.records_from_dir
    monkeypatch.setattr(camera_report, "records_from_dir",
                        lambda d: real(d, _probe=probe, _exif=exif, _sidecar=sidecar))
    out = tmp_path / "reports/r.csv"
    rc = camera_report.main(["--from-dir", str(tmp_path / "card"), "--output", str(out), "--project", "P"])
    assert rc == 0
    text = out.read_text(encoding="utf-8")
    lines = text.splitlines()
    header_at = lines.index(",".join(camera_report.CAMERA_REPORT_COLS))
    assert lines[header_at + 1].startswith("C0001.MP4,R1,")
    assert text.startswith("Project,P\n")


def test_cli_from_dir_without_clips_fails(tmp_path):
    _touch(tmp_path / "DCIM/100MSDCF/A.ARW")
    assert camera_report.main(["--from-dir", str(tmp_path), "--output", str(tmp_path / "r.csv")]) == 1
    assert not (tmp_path / "r.csv").exists()


def test_cli_from_dir_missing_dir_is_rc3(tmp_path):
    assert camera_report.main(["--from-dir", str(tmp_path / "nope"), "--output", str(tmp_path / "r.csv")]) == 3


def test_cli_still_requires_date_without_from_dir():
    with pytest.raises(SystemExit) as e:
        camera_report.main([])
    assert e.value.code == 2


def test_light_import_no_db_or_ingest_stack():
    # The DIT app bundles camera_report + clipmeta + config + mediatypes only.
    code = ("import sys, camera_report, clipmeta; "
            "bad = {'db', 'ingest', 'transcribe', 'vision', 'frames'} & set(sys.modules); "
            "assert not bad, bad")
    r = subprocess.run([sys.executable, "-c", code], cwd=str(REPO), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    assert r.returncode == 0, r.stderr


def test_ingest_reexports_are_the_clipmeta_functions():
    import ingest
    assert ingest.probe is clipmeta.probe
    assert ingest.exiftool_extract is clipmeta.exiftool_extract
    assert ingest.parse_xavc_sidecar is clipmeta.parse_xavc_sidecar
