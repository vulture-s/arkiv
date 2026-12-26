"""List every user-facing API string the English UI must be able to translate (#634).

The zh-TW text is the key (frontend/src/lib/i18n.js is gettext-style), so the
list is extracted from the code rather than maintained by hand:

  * ApiError(status, "<template>", ...)            — formatted, sent with detail_key
  * api_msg("<template>", ...)                     — formatted, sent with message_key
  * Text("<template>", ...)                        — a reason a router sends on later
  * HTTPException(status, "<fixed text>")          — the detail text itself is the key
  * {"message"/"error": "<fixed text>"} in a JSON body
  * {"label": "<fixed text>"} in settings.py — the notes on the Advanced page
  * module-level *_KEY / *_MESSAGE constants, and the second argument of
    _user_dir_or_400 (templates passed through a variable)
  * Collection(title="<name>")                     — built-in sidebar groups
  * EXTRA below — fixed sentences returned from a helper (no structural marker)
  * every Chinese string in WHOLE_FILES — modules whose texts all go to a page
  * msg("<template>", …) in the desktop shell (SHELL)

`remaining` counts text the frontend cannot translate yet:
  * CJK details built by f-string / .format / + inside a plain HTTPException;
  * any other `raise SomeError(<formatted CJK>)` — its str(exc) tends to reach
    an HTTPException(detail=str(exc)) in a router without a key;
  * a Chinese text in the desktop shell that is not the template of a msg();
  * a path_access_message() call outside health.py / PathAccessError — the
    API must use path_access_error() (ApiError) instead. (#634 R1: a Windows
    share login failure reached the UI through PathAccessError → str(exc).)

    python scripts/i18n_backend_keys.py           # print
    python scripts/i18n_backend_keys.py --write   # refresh the committed JSON
"""
import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "frontend" / "src" / "lib" / "i18n" / "backend-keys.json"
SOURCES = ["reqopts.py", "webguard.py", "health.py", "settings.py", "projects.py",
           "smart_collections.py", "corrections.py"] + sorted(
    str(p.relative_to(ROOT)) for p in (ROOT / "routers").glob("*.py"))
CJK = re.compile(r"[㐀-鿿]")
CJK_RUN = re.compile(r"[㐀-鿿]+")
MSG_FIELDS = ("message", "error")

# Every text in these modules is shown as it is, so any new one is a key:
# setup_check.py = names, notes and size hints on the first-run page;
# color_profiles.py = notes on the camera profiles, reasons a .cube is refused.
WHOLE_FILES = ["setup_check.py", "color_profiles.py"]

# The desktop shell answers the page itself when switching libraries (#561).
SHELL = "src-tauri/src/main.rs"

# Fixed sentences a helper returns into a message field (routers/setup.py
# _friendly → item["message"]; health._file_manager_name / the action verbs →
# path_access params, which the frontend translates as words).
EXTRA = [
    "找不到此模型。若曾以環境變數指定模型名稱，請確認名稱正確。",
    "無法連線至下載伺服器，請確認網路後重試",
    "磁碟空間不足",
    "檔案總管",
    "檔案管理員",
    "匯入",
    "匯出",
    "過卡",
    "加入",
]


def _const(n):
    """The string value of a str constant or implicit concatenation, else None."""
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return n.value
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
        a, b = _const(n.left), _const(n.right)
        if a is not None and b is not None:
            return a + b
    return None


def _has_cjk(n):
    return any(isinstance(x, ast.Constant) and isinstance(x.value, str) and CJK.search(x.value)
               for x in ast.walk(n))


def _is_text(n):
    """Text("<template>", ...) carries its key along, so the page can translate it."""
    return isinstance(n, ast.Call) and getattr(n.func, "id", None) == "Text"


def _bump(remaining, rel):
    remaining[rel] = remaining.get(rel, 0) + 1


def _path_access_ok(tree):
    """ids of path_access_message calls that are allowed (the definition module's
    own helpers, and PathAccessError.__init__ which keeps the OSError)."""
    ok = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.ClassDef) and n.name == "PathAccessError":
            ok.update(id(x) for x in ast.walk(n))
    return ok


def _docstrings(tree):
    return {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and n.body and isinstance(n.body[0], ast.Expr)}


def _scan_whole(tree, rel, keys, remaining):
    skip = _docstrings(tree)
    for n in ast.walk(tree):
        if isinstance(n, ast.JoinedStr) and _has_cjk(n):
            _bump(remaining, rel)
            skip.update(id(x) for x in ast.walk(n))
        elif (isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "format"
                and _has_cjk(n.func)):
            _bump(remaining, rel)
            skip.update(id(x) for x in ast.walk(n.func))
        elif isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "compile":
            skip.update(id(x) for x in ast.walk(n))  # a regex, not a text
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in skip:
            if CJK.search(n.value):
                keys.add(n.value)


def _scan_shell(code, keys, remaining):
    """No Rust parser here: take every `msg("…"`, then any Chinese left outside a
    comment line or the tests is a text the English UI cannot translate."""
    code = re.sub(r"(?m)^\s*//.*$", "", code.split("#[cfg(test)]")[0])
    rest = re.sub(r'\bmsg\(\s*"([^"]*)"', lambda m: keys.add(m.group(1)) or "", code)
    for _ in CJK_RUN.finditer(rest):
        _bump(remaining, SHELL)


def scan():
    keys, remaining = set(EXTRA), {}
    _scan_shell((ROOT / SHELL).read_text(encoding="utf-8"), keys, remaining)
    for rel in WHOLE_FILES:
        _scan_whole(ast.parse((ROOT / rel).read_text(encoding="utf-8")), rel, keys, remaining)
    for rel in SOURCES:
        tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
        pa_ok = _path_access_ok(tree)
        for n in ast.walk(tree):
            if (isinstance(n, ast.Raise) and isinstance(n.exc, ast.Call)
                    and (getattr(n.exc.func, "id", None) or getattr(n.exc.func, "attr", None))
                    not in ("HTTPException", "ApiError")
                    and any(_has_cjk(a) and _const(a) is None and not _is_text(a) for a in n.exc.args)):
                _bump(remaining, rel)
            if (isinstance(n, ast.Call) and getattr(n.func, "id", None) == "path_access_message"
                    and rel != "health.py" and id(n) not in pa_ok):
                _bump(remaining, rel)
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                name = n.targets[0].id
                v = _const(n.value)
                if v and CJK.search(v) and (name.endswith("_KEY") or name.endswith("_MESSAGE")):
                    keys.add(v)
            if isinstance(n, ast.Call):
                fn = getattr(n.func, "id", None) or getattr(n.func, "attr", None)
                args = list(n.args) + [k.value for k in n.keywords if k.arg == "detail"]
                if fn == "ApiError" and len(n.args) >= 2:
                    v = _const(n.args[1])
                    if v:
                        keys.add(v)
                elif fn in ("api_msg", "Text") and n.args:
                    v = _const(n.args[0])
                    if v:
                        keys.add(v)
                elif fn == "Collection":
                    v = next((_const(k.value) for k in n.keywords if k.arg == "title"), None)
                    if v:
                        keys.add(v)
                elif fn == "_user_dir_or_400" and len(n.args) >= 2:
                    v = _const(n.args[1])
                    if v:
                        keys.add(v)
                elif fn == "HTTPException":
                    detail = ([k.value for k in n.keywords if k.arg == "detail"] or n.args[1:2] or [None])[0]
                    if detail is None or not _has_cjk(detail):
                        continue
                    v = _const(detail)
                    if v is not None:
                        keys.add(v)
                    else:
                        _bump(remaining, rel)
                del args
            if isinstance(n, ast.Dict):
                for k, v in zip(n.keys, n.values):
                    if (isinstance(k, ast.Constant) and v is not None
                            and (k.value in MSG_FIELDS or (rel == "settings.py" and k.value == "label"))):
                        c = _const(v)
                        if c and CJK.search(c):
                            keys.add(c)
    return {"keys": sorted(k for k in keys if CJK.search(k)),
            "remaining": dict(sorted(remaining.items()))}


def render(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


if __name__ == "__main__":
    data = scan()
    if "--write" in sys.argv:
        OUT.write_text(render(data), encoding="utf-8")
        print("wrote {0} keys to {1}".format(len(data["keys"]), OUT.relative_to(ROOT)))
    else:
        sys.stdout.write(render(data))
