"""arkiv never writes into the folder it is installed in.

That folder is read-only in an .msi install, when the app is started straight from the
.dmg, and for everybody but the person who installed it; on a Mac a new file in there also
breaks the app's signature. Two things did write there: the colour tables, so every S-Log3
clip failed to import, and the timings of an import, so a finished import ended with an
error code.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

import color_profiles
import config

ROOT = Path(__file__).resolve().parent.parent
SLOG3 = "sony-slog3-sgamut3cine"
# The waveform cache was made there up to v1.11.0.
OLD = {"waveforms"}


def _nowhere(tmp_path):
    """A folder that cannot be made on any system or by any user: its parent is a file."""
    (tmp_path / "file").write_text("x", encoding="utf-8")
    return tmp_path / "file" / "folder"


def test_code_only_names_things_below_its_own_folder_that_ship_with_it():
    """`BASE_DIR / "name"`: a name that is not in the repository is a file arkiv makes."""
    listed = subprocess.run(["git", "ls-files"], cwd=str(ROOT), capture_output=True)
    if listed.returncode != 0:
        pytest.skip("not a git checkout")
    files = listed.stdout.decode("utf-8").splitlines()
    shipped = {f.split("/")[0] for f in files}
    code = [f for f in files if f.endswith(".py") and f.split("/")[0] not in ("tests", "scripts", "site")]
    found, made = 0, []
    for name in code:
        for first in re.findall(r"""BASE_DIR\s*/\s*["']([^"'/]+)""", (ROOT / name).read_text(encoding="utf-8")):
            found += 1
            if first not in shipped | OLD:
                made.append("{0}: BASE_DIR / {1!r}".format(name, first))
    assert found > 5, "the pattern no longer matches how the code names its own folder"
    assert not made, "belongs in the library (config._ARKIV_DIR), not beside the code: {0}".format(made)


def test_what_arkiv_makes_is_kept_in_the_library():
    for path in (config.LUTS_DIR, config.IMPORT_TIMINGS_PATH):
        assert config.PROJECT_ROOT in path.parents
        assert config.BASE_DIR not in path.parents


def test_colour_table_of_a_library_that_cannot_be_written_to(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LUTS_DIR", _nowhere(tmp_path))
    monkeypatch.setattr(color_profiles, "_spare_dir", None)
    monkeypatch.setattr(color_profiles, "generate_cube", lambda profile_id: "table of " + profile_id)
    path = Path(color_profiles.lut_file_for(SLOG3))
    assert path.read_text(encoding="utf-8") == "table of " + SLOG3
    assert color_profiles.lut_file_for(SLOG3) == str(path)   # made once
    path.unlink()
    path.parent.rmdir()


def test_timings_that_cannot_be_saved_leave_the_import_finished(tmp_path, monkeypatch, capsys):
    import ingest
    monkeypatch.setattr(config, "IMPORT_TIMINGS_PATH", _nowhere(tmp_path) / "bench_ingest.json")
    ingest._save_import_timings({"files": []})
    assert "Bench log not saved" in capsys.readouterr().out


def test_first_import_into_a_new_library_from_the_command_line(tmp_path):
    """The start in the README. There is no database yet, so nothing may ask it anything
    before it has been made; every other test begins with one that exists."""
    footage = tmp_path / "footage"
    footage.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("ARKIV_")}
    env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    # conftest puts stand-ins in place of the packages the CI machines do not have
    start = ("import os, runpy, sys; sys.path[:0] = sys.argv[1:3]; import conftest; "
             "os.environ['ARKIV_PROJECT_ROOT'] = sys.argv[3]; sys.argv = sys.argv[4:]; "
             "runpy.run_path(sys.argv[0], run_name='__main__')")
    run = subprocess.run([sys.executable, "-c", start, str(ROOT), str(ROOT / "tests"), str(tmp_path / "library"),
                          str(ROOT / "ingest.py"), "--dir", str(footage)],
                         cwd=str(tmp_path), env=env, capture_output=True, timeout=120)
    said = (run.stdout + run.stderr).decode("utf-8", "replace")
    assert "Traceback" not in said, said[-1500:]
    assert (tmp_path / "library" / ".arkiv" / "project.db").is_file()
