"""Phase 9.7 G5② — persisted, curated settings overrides.

config.py holds the baked-in defaults (env-driven). This module layers an
operator-editable override on top, persisted in the `settings` table:

    effective(key) = SCHEMA default ← global row ← project row

Only keys declared in SETTINGS_SCHEMA can ever be read or written, so a
malicious/garbage PUT can't poison arbitrary state. Each key carries a type
that PUT coerces + validates against; an out-of-range / wrong-type value is
rejected (422) rather than silently stored.

**"global" is already per-library, and that is the thing to know before reaching
for the project layer.** The `settings` table lives in the library's own database
(`PROJECT_ROOT/.arkiv/project.db`), and one server process serves one library — so
a `global` row is already scoped to this library and nothing else. The project
layer means something DIFFERENT only when several `ARKIV_PROJECT_ROOT`s are
pointed at one `ARKIV_DB_PATH`, which the env vars allow and which nobody was
found doing: on 2026-08-27, all thirteen libraries across four machines kept their
settings in their own `.arkiv/project.db`, and no two shared a file.

Consequence, written down because two of us have now walked up to it from the
other side: **a per-project SETTING does not need the project scope.** Put it in
the schema, set it in the library, done — the library IS the project. The scope
layer is for the shared-database configuration, not for "this library's value".
`test_the_default_database_lives_inside_the_project_root` holds the premise, so if
the default ever moves the DB out of the library this paragraph goes red instead of
quietly becoming false.

Discipline note (no-fake): a setting only belongs here if something actually
consumes it, AT THE SCOPE IT IS OFFERED AT. The pipeline / export paths read
these through `for_project()` or a typed accessor, so a project override reaches
them; the frontend pre-fills its pickers from the same values. We do NOT add a
control that has no downstream effect — and "writable, displayed, never read" is
that same non-effect wearing a source label, which is what the project layer was
until 2026-08-27.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import config
import db
from msgtext import Text

GLOBAL_SCOPE = "global"


def canonical_scope(scope: Optional[str]) -> Optional[str]:
    """One spelling per project, so that a row written is a row found.

    A scope key is a filesystem path, and a path has more than one spelling:
    `~/lib`, `/Users/me/lib`, a symlink pointing at it, and a trailing slash are
    four strings for one project. Measured: with `ARKIV_PROJECT_ROOT` set to a
    symlink, `str(config.PROJECT_ROOT)` and its resolved form differ —
    `_validate_writable_path` computes the canonical form only to check it against
    the system-directory denylist and then returns the path it was given. Meanwhile
    `routers/settings.py` accepts either that string or the registry's own
    spelling. So a row written under one and read under the other simply misses,
    and misses in silence.

    `normcase` rather than a bare `resolve`: on Windows `C:\\x` and `c:\\x` are the
    same directory and would otherwise be two rows. It is a no-op on POSIX, which
    is where two paths differing only in case really are two directories.

    `GLOBAL_SCOPE` and None are not paths and pass through untouched.
    """
    if not scope or scope == GLOBAL_SCOPE:
        return scope
    return os.path.normcase(str(Path(scope).expanduser().resolve(strict=False)))


def current_scope() -> str:
    """The scope key for the library this process is serving.

    Read at call time, not at import: `config.PROJECT_ROOT` is what a test rebinds
    to point at a temp library, and a value frozen at import would make every such
    test read the developer's own project.
    """
    return canonical_scope(str(config.PROJECT_ROOT))


class SettingError(ValueError):
    """Raised on an unknown key, non-editable key, or invalid value."""


# Each entry: group/label for the UI, a `type`, a lazy `default` (callable so a
# test that rebinds config still gets the live default), optional `choices` for
# enums and `min`/`max` for numerics, and `editable` (False = read-only surface).
# `label` is the note the Advanced settings page shows for the key: zh-TW, and the
# dictionary key of its English text (frontend/src/lib/i18n/en/api.js).
def _schema() -> Dict[str, Dict[str, Any]]:
    return {
        # --- Transcription ---
        "transcription.default_mode": {
            "group": "transcription",
            "label": "預設的轉錄品質（0–4，數字越大，處理步驟越多）",
            "type": "int",
            "default": lambda: config.WHISPER_GUARD_DEFAULT_MODE,
            "min": 0,
            "max": 4,
        },
        "transcription.default_language": {
            "group": "transcription",
            "label": "預設的轉錄語言（留空則為中文，不自動偵測）",
            "type": "str",
            "default": lambda: "",
        },
        # --- Vision ---
        "vision.model": {
            "group": "vision",
            "label": "畫面描述使用的模型名稱",
            "type": "str",
            "default": lambda: config.OLLAMA_VISION_MODEL,
        },
        "vision.base_url": {
            "group": "vision",
            "label": "畫面描述使用的模型伺服器網址，OpenAI 相容（留空則使用 Ollama）",
            "type": "str",
            "default": lambda: config.VISION_BASE_URL,
        },
        "vision.num_ctx": {
            "group": "vision",
            "label": "畫面描述模型的上下文長度（num_ctx）",
            "type": "int",
            "default": lambda: config.OLLAMA_VISION_NUM_CTX,
            "min": 512,
            "max": 131072,
        },
        # --- Export defaults ---
        "export.default_dir": {
            "group": "export",
            "label": "預設匯出資料夾（僅在透過 API 匯出中繼資料 CSV 且未指定位置時使用）",
            "type": "str",
            "default": lambda: "",
        },
        "export.subtitle_max_cjk": {
            "group": "export",
            "label": "字幕行寬（每行中文字數上限）",
            "type": "int",
            "default": lambda: config.SUBTITLE_MAX_CJK,
            "min": 8,
            "max": 40,
        },
        # --- Ingest defaults ---
        # A single str rather than a new list type: adding one would ripple through
        # _coerce / _stored_to_typed / _typed_to_stored and the settings UI, for a
        # value that is a handful of short strings. Format is documented in the
        # label because that label IS the UI for editing it.
        "ingest.source_presets": {
            "group": "ingest",
            "label": "匯入來源的捷徑，格式為「標籤|路徑」，以分號分隔，例如 CARD|/Volumes/CARD/DCIM; NAS|/Volumes/home/Videos",
            "type": "str",
            "default": lambda: "",
        },
        "ingest.recursive": {
            "group": "ingest",
            "label": "匯入時預設包含子資料夾",
            "type": "bool",
            "default": lambda: True,
        },
        # Extra folders ingest may read, ADDED to webguard's allowlist (never
        # replacing it — ARKIV_INGEST_ROOTS env is the replace knob). Exists for
        # the Windows NAS user: a UNC folder (\\nas\home\Photos) has no drive
        # letter, so neither the default list nor the network-drive sweep can
        # reach it. Admin-only to write (PUT /api/settings). A local disk root is
        # refused here (422) and again when read, so the J1 bound survives.
        "ingest.extra_roots": {
            "group": "ingest",
            "label": "額外允許匯入的資料夾，每行一個或以分號分隔，例如 \\\\nas\\home\\Photos; D:\\Footage",
            "type": "str",
            "default": lambda: "",
            "validate": lambda v: _validate_extra_roots(v),
        },
        # Phase 11.4: folders / card mount points the folder watcher (watch.py
        # --from-settings, and the login agent from watch_launchd.py) ingests
        # from. A glob in the LAST path segment matches cards by name as they
        # are mounted (/Volumes/SDCARD*, /Volumes/*).
        "watch.roots": {
            "group": "ingest",
            "label": "自動監看的資料夾與記憶卡，每行一個或以分號分隔，最後一段可使用 *，例如 ~/Movies/inbox; /Volumes/SDCARD*",
            "type": "str",
            "default": lambda: "",
            "validate": lambda v: _validate_watch_roots(v),
        },
        # Issue #558. Consumed by ingest Phase 3 (`ingest.proxies_mode`) and by
        # /api/stream, which has to tell a user of a `never` library why the
        # clip has no proxy instead of implying the next ingest will make one.
        "ingest.proxies": {
            "group": "ingest",
            "label": "播放用 proxy：auto 會為瀏覽器無法播放的檔案自動建立；never 不建立，只能用可直接播放原始檔的 macOS App 或 Safari 播放",
            "type": "str",
            "choices": list(config.PROXIES_MODES),
            "default": lambda: config.PROXIES_MODE,
        },
        # Consumed by mcp_server, and only when an MCP client on this computer runs it
        # over stdio (mcp_server._full_paths). An assistant that is to hand a clip to an
        # editor needs to know where the file is; for one that only searches, the folder
        # names on this disk are nobody's business. So it is the user's call, and off.
        "mcp.full_paths": {
            "group": "mcp",
            "label": "在 AI 助理（MCP）的結果中附上完整路徑",
            "type": "bool",
            "default": lambda: False,
        },
    }


def _validate_extra_roots(value: str) -> None:
    """Refuse an `ingest.extra_roots` value that would void the J1 bound (a bare
    local disk root) or that is not a full path. The rule lives in webguard,
    which owns the boundary; imported lazily because webguard sits at the bottom
    of the import graph and must not import settings at module load."""
    import webguard
    for entry in webguard._split_extra_roots(value):
        problem = webguard._extra_root_problem(entry)
        if problem:
            raise SettingError(problem)


def split_watch_roots(value: str) -> List[str]:
    """`watch.roots` → entries, `~` expanded, order kept, duplicates dropped."""
    out: List[str] = []
    for raw in re.split(r"[;\n]", value or ""):
        e = os.path.expanduser(raw.strip())
        if e and e not in out:
            out.append(e)
    return out


def watch_root_problem(entry: str) -> Optional[str]:
    """Why `entry` can't be a watch root, or None. Absolute only (launchd has no
    cwd/shell to resolve against); a glob only in the last segment (a pattern in
    the middle would make the watcher rglob whole trees it was never told about);
    never the filesystem root."""
    if not os.path.isabs(entry):
        return Text("監看路徑必須是完整路徑：{path}", path=entry)
    parent, last = os.path.split(entry.rstrip("/\\"))
    if not last:
        return Text("不可監看整個磁碟的最上層：{path}", path=entry)
    if any(ch in parent for ch in "*?["):
        return Text("* 只能用在路徑的最後一段：{path}", path=entry)
    return None


def _validate_watch_roots(value: str) -> None:
    for entry in split_watch_roots(value):
        problem = watch_root_problem(entry)
        if problem:
            raise SettingError(problem)


# Built once per process; cheap to rebuild but stable across a request.
SETTINGS_SCHEMA: Dict[str, Dict[str, Any]] = _schema()


def _coerce(key: str, raw: Any) -> Any:
    """Coerce + validate a raw value against the key's schema type."""
    spec = SETTINGS_SCHEMA.get(key)
    if spec is None:
        raise SettingError(f"unknown setting key: {key}")
    if not spec.get("editable", True):
        raise SettingError(f"setting is read-only: {key}")
    t = spec["type"]
    if t == "int":
        try:
            v = int(raw)
        except (TypeError, ValueError):
            raise SettingError(Text("「{name}」必須是整數", ("name",), name=spec["label"]))
        lo, hi = spec.get("min"), spec.get("max")
        if lo is not None and v < lo:
            raise SettingError(Text("「{name}」不可小於 {min}", ("name",), name=spec["label"], min=lo))
        if hi is not None and v > hi:
            raise SettingError(Text("「{name}」不可大於 {max}", ("name",), name=spec["label"], max=hi))
        return v
    if t == "bool":
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, str):
            return raw.strip().lower() in ("1", "true", "yes", "on")
        return bool(raw)
    if t == "str":
        v = "" if raw is None else str(raw)
        choices = spec.get("choices")
        if choices is not None and v not in choices:
            raise SettingError(f"{key} must be one of {choices}")
        validate = spec.get("validate")
        if validate is not None:
            validate(v)
        return v
    raise SettingError(f"unsupported setting type: {t}")


def _stored_to_typed(key: str, stored: str) -> Any:
    """Decode a stored (always-TEXT) value back to its typed form."""
    spec = SETTINGS_SCHEMA[key]
    t = spec["type"]
    if t == "int":
        try:
            return int(stored)
        except (TypeError, ValueError):
            return spec["default"]()
    if t == "bool":
        return str(stored).strip().lower() in ("1", "true", "yes", "on")
    return "" if stored is None else str(stored)


def _typed_to_stored(value: Any) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    return str(value)


def _rows_for(scope: str) -> Dict[str, str]:
    scope = canonical_scope(scope)
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT key, value FROM settings WHERE scope = ?", (scope,)
        ).fetchall()
    return {r["key"]: r["value"] for r in rows}


def effective(key: str, project: Optional[str] = None) -> Any:
    """Resolve the effective value: default ← global ← project."""
    if key not in SETTINGS_SCHEMA:
        raise SettingError(f"unknown setting key: {key}")
    value = SETTINGS_SCHEMA[key]["default"]()
    g = _rows_for(GLOBAL_SCOPE)
    if key in g and g[key] is not None:
        value = _stored_to_typed(key, g[key])
    if project:
        p = _rows_for(project)
        if key in p and p[key] is not None:
            value = _stored_to_typed(key, p[key])
    return value


def for_project(key: str, project: Optional[str] = None) -> Any:
    """The effective value for the library this process is serving.

    `effective(key)` with no project answers "the library-wide default", which is
    the right answer for the settings UI and the wrong one for the pipeline. That
    difference was not theoretical: the project layer was writable through the API
    and displayed by `describe()`, and **not one production read passed a project**
    — so a project override could be set, could be shown as `source: "project"`,
    and would never change anything. Measured before this: a project row of 30 for
    `export.subtitle_max_cjk` while the exporter kept using 14.

    Every production read goes through this or a typed helper below, so a new call
    site cannot quietly get the global-only answer by forgetting an argument —
    `effective()` now has exactly one caller outside the tests, and it is this
    function. (The settings UI does not use it either: `describe()` reads the two
    layers directly so it can report which one won.)

    `project` names a DIFFERENT library; None means this one, not "no project".
    """
    return effective(key, project=current_scope() if project is None else project)


def subtitle_max_cjk(project: Optional[str] = None) -> int:
    """Effective caption line width. Equals config.SUBTITLE_MAX_CJK when unset, so
    every subtitle export is unchanged until an operator actually moves it."""
    return for_project("export.subtitle_max_cjk", project)


def vision_model(project: Optional[str] = None) -> str:
    """Effective vision model for an ingest run. Equals config.VISION_MODEL when
    unset, so wiring this in is behavior-preserving until an operator overrides."""
    return for_project("vision.model", project)


def vision_base_url(project: Optional[str] = None) -> str:
    """OpenAI-compatible vision server base URL, or "" for Ollama (the default).
    Equals config.VISION_BASE_URL when unset."""
    return str(for_project("vision.base_url", project) or "").strip().rstrip("/")


def vision_num_ctx(project: Optional[str] = None) -> int:
    """Effective vision num_ctx. Equals config.OLLAMA_VISION_NUM_CTX when unset."""
    return for_project("vision.num_ctx", project)


# The remaining four keys had no typed accessor and were read with a bare
# `effective()` at their call sites — which is exactly how they ended up
# global-only. Giving every key one accessor is what makes "production never
# reads at the wrong scope" a property of the module rather than of whoever
# writes the next call site.

def transcription_default_mode(project: Optional[str] = None) -> int:
    """Effective whisper-guard mode for an ingest run."""
    return for_project("transcription.default_mode", project)


def transcription_default_language(project: Optional[str] = None) -> str:
    """Effective forced language; "" = the preset's hint, else zh (never auto-detected)."""
    return for_project("transcription.default_language", project)


def ingest_source_presets(project: Optional[str] = None) -> str:
    """The raw shortcut string. Thin and scope-aware like every other accessor —
    parsing lives in `source_preset_list` so this one keeps the uniform
    "write a value, read that value back" contract the schema coverage test locks."""
    return str(for_project("ingest.source_presets", project) or "")


def source_preset_list(project: Optional[str] = None) -> List[Dict[str, str]]:
    """[{label, path}] for the ingest source shortcut buttons.

    Deliberately forgiving: a malformed entry is dropped rather than raising.
    This value is typed by hand into a settings field, and a stray semicolon must
    not be able to break the ingest screen — losing one shortcut is recoverable,
    a screen that will not render is not.
    """
    raw = ingest_source_presets(project)
    out: List[Dict[str, str]] = []
    seen = set()
    for chunk in str(raw).split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        label, sep, path = chunk.partition("|")
        label, path = label.strip(), path.strip()
        if not sep:            # no "|" — treat the whole thing as a path
            label, path = "", chunk
        if not path or path in seen:
            continue
        seen.add(path)
        out.append({"label": label or path.rstrip("/").split("/")[-1] or path,
                    "path": path})
    return out


def watch_roots(project: Optional[str] = None) -> str:
    """The raw `watch.roots` string; split with split_watch_roots()."""
    return str(for_project("watch.roots", project) or "")


def ingest_extra_roots(project: Optional[str] = None) -> str:
    """The raw `ingest.extra_roots` string; webguard splits + filters it."""
    return str(for_project("ingest.extra_roots", project) or "")


def ingest_recursive(project: Optional[str] = None) -> bool:
    """Effective "recurse into sub-folders" default for the ingest dialog."""
    return for_project("ingest.recursive", project)


def ingest_proxies(project: Optional[str] = None) -> str:
    """Effective proxy policy for this library: "auto" or "never" (issue #558).

    A stored value outside the choices (hand-edited DB, a value from a newer
    build) reads as "auto" — the safe direction, since "never" is the one that
    takes something away."""
    v = str(for_project("ingest.proxies", project) or "").strip().lower()
    return v if v in config.PROXIES_MODES else "auto"


def mcp_full_paths(project: Optional[str] = None) -> bool:
    """Whether MCP results may carry where a file is on this computer."""
    return for_project("mcp.full_paths", project)


def export_default_dir(project: Optional[str] = None) -> str:
    """Effective export destination; "" means "ask the browser to download"."""
    return for_project("export.default_dir", project)


def describe(project: Optional[str] = None) -> List[Dict[str, Any]]:
    """Effective settings + metadata for every schema key (for GET)."""
    g = _rows_for(GLOBAL_SCOPE)
    p = _rows_for(project) if project else {}
    out: List[Dict[str, Any]] = []
    for key, spec in SETTINGS_SCHEMA.items():
        default = spec["default"]()
        value = default
        source = "default"
        if key in g and g[key] is not None:
            value = _stored_to_typed(key, g[key])
            source = "global"
        if project and key in p and p[key] is not None:
            value = _stored_to_typed(key, p[key])
            source = "project"
        item = {
            "key": key,
            "group": spec["group"],
            "label": spec["label"],
            "type": spec["type"],
            "value": value,
            "default": default,
            "source": source,
            "editable": spec.get("editable", True),
        }
        for opt in ("choices", "min", "max"):
            if opt in spec:
                item[opt] = spec[opt]
        out.append(item)
    return out


def put(values: Dict[str, Any], scope: str = GLOBAL_SCOPE) -> List[str]:
    """Validate + persist a batch of overrides. Returns the keys written.

    Raises SettingError on the first invalid key/value — nothing is written in
    that case (validate-all-then-write), so a bad key can't leave a partial set.
    """
    if not isinstance(values, dict) or not values:
        raise SettingError("values must be a non-empty object")
    scope = canonical_scope(scope)
    coerced = {k: _coerce(k, v) for k, v in values.items()}  # validates all first
    with db.get_conn() as conn:
        for key, val in coerced.items():
            conn.execute(
                "INSERT INTO settings(scope, key, value, updated_at) "
                "VALUES(?, ?, ?, datetime('now')) "
                "ON CONFLICT(scope, key) DO UPDATE SET "
                "value=excluded.value, updated_at=excluded.updated_at",
                (scope, key, _typed_to_stored(val)),
            )
        conn.commit()
    return list(coerced.keys())


def reset(key: str, scope: str = GLOBAL_SCOPE) -> None:
    """Drop an override so the key falls back to the next layer down."""
    if key not in SETTINGS_SCHEMA:
        raise SettingError(f"unknown setting key: {key}")
    scope = canonical_scope(scope)
    with db.get_conn() as conn:
        conn.execute("DELETE FROM settings WHERE scope = ? AND key = ?", (scope, key))
        conn.commit()
