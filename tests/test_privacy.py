"""The extractor never writes secrets: no file writes at all, settings only for the Homewind address.

Static checks on the source, so they run without PySide6. Tokens, passwords, codes and
cloud session data stay in memory; the only thing kept between runs is which Homewind
was used last (``homewind/host``, ``homewind/hostname``, ``homewind/address``).
"""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "homewind_tokenextractor"
ALLOWED_SETTINGS = {"homewind/host", "homewind/hostname", "homewind/address"}
WRITE_MODES = ("w", "a", "x", "+")
WRITE_CALLS = {"write_text", "write_bytes", "dump", "dumps_to_file", "savefig", "save"}
FORBIDDEN_MODULES = {"pickle", "shelve", "dbm", "sqlite3", "keyring", "tempfile"}


def _sources():
    return sorted(SRC.glob("*.py"))


def _calls(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            yield node


def _name(func) -> str:
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ""


def test_no_file_writes():
    problems = []
    for path in _sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for call in _calls(tree):
            name = _name(call.func)
            if name == "open":
                mode = ""
                if len(call.args) > 1 and isinstance(call.args[1], ast.Constant):
                    mode = str(call.args[1].value)
                for kw in call.keywords:
                    if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                        mode = str(kw.value.value)
                if any(flag in mode for flag in WRITE_MODES):
                    problems.append(f"{path.name}:{call.lineno} open(..., {mode!r})")
            elif name in WRITE_CALLS:
                problems.append(f"{path.name}:{call.lineno} {name}()")
    assert problems == []


def test_no_storage_modules():
    problems = []
    for path in _sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module.split(".")[0]]
            for name in names:
                if name in FORBIDDEN_MODULES:
                    problems.append(f"{path.name}:{node.lineno} import {name}")
    assert problems == []


def test_settings_only_hold_the_homewind_address():
    keys = set()
    for path in _sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for call in _calls(tree):
            if _name(call.func) == "setValue":
                assert call.args and isinstance(call.args[0], ast.Constant), (
                    f"{path.name}:{call.lineno} setValue with a computed key"
                )
                keys.add(call.args[0].value)
    assert keys <= ALLOWED_SETTINGS, keys - ALLOWED_SETTINGS
