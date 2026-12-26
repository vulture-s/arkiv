"""Numbers on the website and in the quickstarts must match the code.

The site kept saying "7 MCP tools" after two more had shipped, and every page gave
~15 GB of model downloads while the setup wizard's own list adds up to ~18. The code
already knows both, so compare the pages with it instead of trusting the next edit.

Static on purpose: pages, config defaults and tool names are read as text / AST, so a
developer's own ARKIV_* overrides cannot change the answer.
"""
import ast
import re
from pathlib import Path

import setup_check

ROOT = Path(__file__).resolve().parents[1]


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def _one(pattern, rel):
    found = re.findall(pattern, _read(rel))
    assert len(found) == 1, "{0}: expected one {1!r}, found {2}".format(rel, pattern, len(found))
    return found[0]


def _mcp_tools():
    """Every function in mcp_server.py that carries @mcp.tool()."""
    names = []
    for node in ast.parse(_read("mcp_server.py")).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                target = dec.func if isinstance(dec, ast.Call) else dec
                if isinstance(target, ast.Attribute) and target.attr == "tool":
                    names.append(node.name)
    return names


def _gb(hint):
    return float(re.search(r"([\d.]+) GB", hint).group(1))


def _ollama_models():
    """{default model name: GB}, from config's defaults and the wizard's size hints."""
    defaults = dict(re.findall(r'"ARKIV_(EMBED|VISION|CHAT)_MODEL",\s*"([^"]+)"', _read("config.py")))
    return {defaults[role.upper()]: _gb(hint) for role, _label, _attr, hint in setup_check.OLLAMA_ROLES}


def _whisper_gb():
    return _gb(re.search(r'"size_hint": "([^"]+)"', _read("setup_check.py")).group(1))


def test_site_names_every_mcp_tool():
    tools = _mcp_tools()
    count, listed = _one(r"(\d+) 個唯讀工具：([a-z_・]+)", "site/src/pages/how-it-works.astro")
    assert sorted(listed.split("・")) == sorted(tools)
    assert int(count) == len(tools)
    assert int(_one(r"MCP 的 (\d+) 個工具", "site/src/pages/faq.astro")) == len(tools)


def test_model_download_total_matches_the_wizard():
    ollama = round(sum(_ollama_models().values()))
    total = round(sum(_ollama_models().values()) + _whisper_gb())
    for rel, pattern in (
        ("site/src/components/Hero.astro", r"約 (\d+) GB 的模型"),
        ("site/src/components/Hero.astro", r"about (\d+) GB of models"),
        ("site/src/pages/index.astro", r"約 (\d+) GB 的 AI 模型"),
        ("site/src/pages/en.astro", r"AI models \(~(\d+) GB, once\)"),
        ("docs/quickstart-mac.md", r"AI models are ~(\d+) GB in\s+(?:> )?total"),
        ("docs/quickstart-windows.md", r"AI models are ~(\d+) GB in\s+(?:> )?total"),
    ):
        assert int(_one(pattern, rel)) == total, rel
    for rel, pattern in (
        ("site/src/pages/limits.astro", r"三個模型合計約 (\d+) GB"),
        ("docs/quickstart-mac.md", r"~(\d+) GB pulled below"),
        ("docs/quickstart-windows.md", r"~(\d+) GB pulled below"),
    ):
        assert int(_one(pattern, rel)) == ollama, rel


def test_wizard_picture_shows_the_models_the_wizard_asks_for():
    row = _one(r"\{\[(\['whisper.*?)\]\.map", "site/src/components/Features.astro")
    shown = {name: float(size) for name, size in re.findall(r"\['([^']+)', '([\d.]+) GB', \d+\]", row)}
    whisper = [size for name, size in shown.items() if name.startswith("whisper")]
    assert whisper == [_whisper_gb()]
    assert {n: s for n, s in shown.items() if not n.startswith("whisper")} == _ollama_models()
