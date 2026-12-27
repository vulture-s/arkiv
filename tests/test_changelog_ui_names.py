"""Release notes may only tell people to use controls that are on screen in that version.

A note once said: turn on 「重跑庫裡已有的檔案」 and import again. That name came with a later
release, so nobody on the version being described could have found it. Reading the notes doesn't
show the mistake, because the sentence is fine; only the interface text does.

What is checked: in the newest section that has entries, a name in 「」 that directly follows a
word asking the reader to find it (開啟、按、選、在 …). Quoted old names, examples and error
messages follow other words, so they are left alone.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 在 counts only as "in 「…」", not as the end of 現在, 正在, 存在, 所在 or 實在.
ASKS = "開啟|打開|關閉|關掉|按下|按鈕|按|點選|點|勾選|選擇|選|切到|切換到|回到|使用|(?<![現正存所實])在"
TOLD = re.compile("(?:" + ASKS + r")「([^「」]{1,60})」")
# 「設定 → 進階」 is a path and 「好／不好」 is a pair: every part has to exist.
PARTS = re.compile(r"\s*(?:→|／)\s*")


def newest_notes(text):
    """The first section with at least one entry: Unreleased, or the release being prepared."""
    for section in re.split(r"(?m)^## ", text)[1:]:
        title, _, body = section.partition("\n")
        if re.search(r"(?m)^\s*- ", body):
            return title.strip(), body
    return "", ""


def interface_text():
    """Source of everything that puts words on screen, without comments."""
    files = [*ROOT.glob("*.py"), *(ROOT / "routers").glob("*.py")]
    for pattern in ("*.svelte", "*.js"):
        files += (ROOT / "frontend" / "src").rglob(pattern)
    files += (ROOT / "src-tauri" / "src").rglob("*.rs")
    kept = []
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        text = re.sub(r"(?s)<!--.*?-->|/\*.*?\*/", "", text)
        kept += [ln for ln in text.splitlines() if not ln.lstrip().startswith(("//", "#"))]
    return "\n".join(kept)


def missing_names(notes, screen):
    out = []
    for quoted in TOLD.findall(notes):
        for part in PARTS.split(quoted):
            if part and part not in screen:
                out.append((quoted, part))
    return out


def test_controls_named_in_the_newest_notes_are_on_screen():
    title, notes = newest_notes((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
    assert notes, "CHANGELOG.md has no section with entries"
    missing = missing_names(notes, interface_text())
    assert not missing, (
        f"CHANGELOG.md 「{title}」 tells people to use names this version doesn't show: "
        + ", ".join(f"「{quoted}」 ({part})" for quoted, part in missing)
    )


def test_a_name_from_another_version_is_reported():
    screen = "<button>{$t('完整重建')}</button> 設定 進階 Refresh"
    notes = (
        "- 更新後請開啟「重跑庫裡已有的檔案」再匯入一次，或對單支素材使用「完整重建」。\n"
        "- 在「設定 → 進階」選「Refresh」。以前寫的「重試視覺」改掉了。\n"
    )
    assert missing_names(notes, screen) == [("重跑庫裡已有的檔案", "重跑庫裡已有的檔案")]
    # 現在 ends in 在, but nothing here is an instruction.
    assert missing_names("- 現在「還要搬哪一個檔」會先記下來。", screen) == []


def test_an_empty_unreleased_section_is_skipped():
    text = "# Changelog\n\n## Unreleased\n\n## v2.0.0 - 2026-01-01\n\n- 按「存檔」。\n\n## v1.0.0\n\n- x\n"
    title, notes = newest_notes(text)
    assert title == "v2.0.0 - 2026-01-01"
    assert missing_names(notes, "") == [("存檔", "存檔")]
