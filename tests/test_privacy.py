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
WRITE_CALLS = {"write_text", "write_bytes", "dump", "dumps_to_file", "savefig", "save", "FileHandler",
               "RotatingFileHandler", "copyfile", "copy2"}
FORBIDDEN_MODULES = {"pickle", "shelve", "dbm", "sqlite3", "keyring", "tempfile", "shutil"}
# Names that hold secrets. None of them may reach a log call or a settings value.
SECRET_NAMES = {"token", "password", "ssecurity", "service_token", "servicetoken", "cookie", "cookies",
                "json_resp", "text", "content", "code", "otp", "e", "exc", "err"}
LOG_METHODS = {"debug", "info", "warning", "error", "exception", "critical", "log"}


def _sources():
    return sorted(SRC.rglob("*.py"))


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


def _names_in(node) -> set:
    found = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name):
            found.add(sub.id.lower())
        elif isinstance(sub, ast.Attribute):
            found.add(sub.attr.lower())
    return found


def test_log_calls_carry_no_secrets_or_raw_errors():
    """Log calls may show status codes, counts, type names and fixed text only.

    Python prints WARNING and above to stderr when no logging is configured, so a
    log line is output even in the app. ``exc_info`` would print exception text,
    which for ``requests`` errors contains URLs.
    """
    problems = []
    for path in _sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for call in _calls(tree):
            func = call.func
            if not (isinstance(func, ast.Attribute) and func.attr in LOG_METHODS):
                continue
            owner = func.value
            owner_name = owner.id if isinstance(owner, ast.Name) else owner.attr if isinstance(owner, ast.Attribute) else ""
            if "log" not in owner_name.lower():
                continue
            if func.attr == "exception":
                problems.append(f"{path.name}:{call.lineno} .exception() logs the traceback")
            for kw in call.keywords:
                if kw.arg == "exc_info":
                    problems.append(f"{path.name}:{call.lineno} exc_info")
            for arg in call.args:
                if isinstance(arg, ast.JoinedStr):
                    problems.append(f"{path.name}:{call.lineno} f-string in log call")
                    continue
                # type(x).__name__ is fine: only the class name is logged.
                if isinstance(arg, ast.Attribute) and arg.attr == "__name__":
                    continue
                leaked = _names_in(arg) & SECRET_NAMES
                if leaked:
                    problems.append(f"{path.name}:{call.lineno} {sorted(leaked)}")
    assert problems == []


def test_settings_values_are_not_secrets():
    problems = []
    for path in _sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for call in _calls(tree):
            if _name(call.func) == "setValue" and len(call.args) > 1:
                leaked = _names_in(call.args[1]) & SECRET_NAMES
                if leaked:
                    problems.append(f"{path.name}:{call.lineno} {sorted(leaked)}")
    assert problems == []


UI_SINKS = {"emit", "setText", "show_add_error", "_set_error", "print"}


def test_ui_texts_do_not_show_raw_exceptions():
    """Exception text can hold URLs with secrets (Xiaomi login URLs carry the password hash).

    Only ``str(exc)`` of our own exceptions is allowed, and those go through
    ``_safe_message``; f-strings with an exception never reach the UI or stdout.
    """
    problems = []
    for path in _sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for call in _calls(tree):
            if _name(call.func) not in UI_SINKS:
                continue
            for arg in call.args:
                if isinstance(arg, ast.JoinedStr):
                    for value in arg.values:
                        if isinstance(value, ast.FormattedValue):
                            inner = value.value
                            if isinstance(inner, ast.Attribute) and inner.attr == "__name__":
                                continue
                            if _names_in(inner) & {"exc", "e", "err", "error"}:
                                problems.append(f"{path.name}:{call.lineno} exception in f-string")
    assert problems == []
