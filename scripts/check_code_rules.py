#!/usr/bin/env python3
"""Fail when the code breaks a rule about the code itself (AGENTS.md).

- A function has at most 100 lines, a class 500 without comments and docstrings.
- `except Exception` has a comment that says why; so has every other way to
  catch everything (a bare `except:`, `BaseException`, either in a tuple),
  unless it ends by raising the same error again.
- A text that is not the docstring is a comment, not a loose string.
- Imports follow the layers of docs/ARCHITECTURE.md.
- `PrimeRobot` gets no new method that only calls the REST client.
- Tests build objects through their constructors and do not read source code
  or docstrings.

Usage: python scripts/check_code_rules.py
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIBRARY = "roombapy_prime"
MAX_LINES = 100
#: Without docstrings, comments and blank lines: a class with many small calls is
#: mostly documentation.
MAX_CLASS_LINES = 500

_BASE = {"errors", "_redact", "_deprecation", "ids", "aws_sigv4",
         "vendor_errors", "vendor_errors_classic", "vendor_reference"}
#: What a part of the library may import, by the first part of its name.
#: `__init__` and `rest_client` only pass names on.
LAYERS: dict[str, set[str]] = {
    **{name: set() for name in _BASE}, "diagnostics": set(),
    # For a type only: a CommandError has the last state. `models` must not import it.
    "errors": {"models"},
    "models": {"_redact", "vendor_errors", "vendor_errors_classic"},
    "auth": _BASE,
    "_mqtt_topics": set(), "_mqtt_turns": set(),
    "_mqtt_connection": _BASE | {"auth"},
    "_mqtt_subscriptions": _BASE | {"_mqtt_connection", "_mqtt_turns"},
    "_mqtt_requests": _BASE | {
        "_mqtt_connection", "_mqtt_subscriptions", "_mqtt_topics", "_mqtt_turns"},
    "mqtt_client": _BASE | {
        "auth", "_mqtt_connection", "_mqtt_subscriptions", "_mqtt_requests", "_mqtt_topics",
        "_mqtt_turns"},
    "rest": _BASE | {"auth", "models"},
    "content": _BASE | {"auth", "models", "rest"},
    "obstacle_images": _BASE | {"auth", "models", "rest"},
    "_robot_rest_calls": _BASE | {"auth", "models", "rest"},
    "_commands": _BASE | {"models"}, "_shadow_view": set(),
    "_tasks": set(),
    "_prime_session": _BASE | {"auth", "mqtt_client", "_tasks"},
    "_prime_repair": _BASE | {"_prime_session", "_tasks"},
    "_prime_watch": _BASE | {"mqtt_client", "_prime_session", "_prime_repair", "_tasks"},
    "_prime_live_map": _BASE | {
        "models", "rest", "mqtt_client", "_prime_session", "_prime_repair", "_prime_watch", "_tasks",
    },
    "prime_robot": _BASE | {
        "auth", "models", "rest", "mqtt_client", "_commands", "_robot_rest_calls",
        "_shadow_view", "robots", "_prime_session", "_prime_repair", "_prime_watch", "_prime_live_map",
    },
    "robots": _BASE | {"auth", "models", "rest"},
    "prime_factory": _BASE | {
        "auth", "models", "rest", "mqtt_client", "prime_robot", "robots"},
    "account": _BASE | {"auth", "models", "rest", "mqtt_client", "prime_robot", "prime_factory"},
    "_classic_local": _BASE | {"models", "mqtt_client", "_commands"},
    "classic_robot": _BASE | {
        "auth", "models", "rest", "mqtt_client", "_commands", "_classic_local", "robots"},
    "home": _BASE | {
        "auth", "models", "mqtt_client", "prime_robot", "account", "_commands", "_classic_local",
        "classic_robot", "robots",
    },
}
#: These do more than pass a call on.
_REST_IN_ROBOT = {"get_household_id"}

_FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
_BYPASS = re.compile(r"\b(?:object|[A-Z]\w*)\.__new__\(")
_READS_SOURCE = re.compile(r"\bget(?:source(?:lines)?|doc|comments)\b|\.__doc__\b")
#: Its examples break the rules on purpose.
_OWN_TEST = "roombapy_prime/tests/test_check_code_rules.py"

Finding = tuple[int, str, str]


def long_functions(tree: ast.Module) -> Iterator[Finding]:
    for node in ast.walk(tree):
        if isinstance(node, _FUNCTION):
            lines = (node.end_lineno or node.lineno) - node.lineno + 1
            if lines > MAX_LINES:
                yield node.lineno, "long function", f"{node.name}() has {lines} lines"


def _docstring_lines(node: ast.AST) -> Iterator[int]:
    for one in ast.walk(node):
        if isinstance(one, (*_FUNCTION, ast.ClassDef)) and ast.get_docstring(one, clean=False) is not None:
            yield from range(one.body[0].lineno, (one.body[0].end_lineno or one.body[0].lineno) + 1)


def large_classes(tree: ast.Module, text: str) -> Iterator[Finding]:
    lines = text.splitlines()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            counted = set(range(node.lineno, (node.end_lineno or node.lineno) + 1))
            code = [
                lines[number - 1] for number in counted.difference(_docstring_lines(node))
                if lines[number - 1].strip() and not lines[number - 1].lstrip().startswith("#")
            ]
            if len(code) > MAX_CLASS_LINES:
                yield node.lineno, "large class", f"{node.name} has {len(code)} lines of code"


def _catches_everything(caught: ast.expr | None) -> bool:
    if caught is None:
        return True
    names = caught.elts if isinstance(caught, ast.Tuple) else [caught]
    return any(isinstance(name, ast.Name) and name.id in ("Exception", "BaseException") for name in names)


def silent_catches(tree: ast.Module, text: str) -> Iterator[Finding]:
    lines = text.splitlines()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.ExceptHandler) and _catches_everything(node.type)):
            continue
        last = node.body[-1]
        if isinstance(last, ast.Raise) and last.exc is None:
            continue
        here = lines[node.lineno - 1].partition("#")[2]
        here = re.sub(r"^\s*noqa(?::\s*[A-Z]+\d+)?\s*-*\s*", "", here).strip()
        above = lines[node.lineno - 2].strip()
        if not here and not above.startswith("#"):
            yield node.lineno, "except Exception", "say in a comment why it catches everything"


def loose_strings(tree: ast.Module) -> Iterator[Finding]:
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, *_FUNCTION)):
            continue
        for before, statement in zip(node.body, node.body[1:], strict=False):
            if (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant)
                    and isinstance(statement.value.value, str)
                    # A text below an assignment documents it (PEP 258).
                    and not isinstance(before, (ast.Assign, ast.AnnAssign))):
                yield statement.lineno, "loose string", "nobody sees it; make it a comment"


def wrong_imports(tree: ast.Module, module: str) -> Iterator[Finding]:
    """`module` is the path below the library, such as "rest.prime"."""
    part, *below = module.split(".")
    if part not in LAYERS:
        if part not in ("__init__", "rest_client"):
            yield 1, "layers", f"{part} is not in LAYERS of {Path(__file__).name}"
        return
    for node in ast.walk(tree):
        targets = []
        if isinstance(node, ast.ImportFrom):
            package = [part, *below][:-node.level] if node.level else []
            if node.level:
                targets = ([".".join([*package, node.module])] if node.module
                           else [".".join([*package, alias.name]) for alias in node.names])
            elif (node.module or "").split(".")[0] == LIBRARY:
                targets = [(node.module or "").partition(".")[2]]
        elif isinstance(node, ast.Import):
            targets = [a.name.partition(".")[2] for a in node.names
                       if a.name.split(".")[0] == LIBRARY]
        for target in targets:
            first = target.split(".")[0]
            if first != part and first not in LAYERS[part]:
                yield node.lineno, "layers", f"{part} must not import {first or LIBRARY}"


def new_passthroughs(tree: ast.Module) -> Iterator[Finding]:
    for cls in tree.body:
        if not (isinstance(cls, ast.ClassDef) and cls.name == "PrimeRobot"):
            continue
        for method in cls.body:
            if not isinstance(method, _FUNCTION) or method.name.startswith("_"):
                continue
            source = ast.unparse(method)
            if "self._rest." in source and method.name not in _REST_IN_ROBOT:
                yield method.lineno, "passthrough", f"{method.name}() belongs on the REST client"


def test_habits(text: str, path: str) -> Iterator[Finding]:
    if path == _OWN_TEST:
        return
    for number, line in enumerate(text.splitlines(), 1):
        if _BYPASS.search(line):
            yield number, "constructor bypassed", line.strip()
        if _READS_SOURCE.search(line):
            yield number, "reads source", line.strip()


def check_text(path: str, text: str) -> list[Finding]:
    """What is wrong with one file; `path` is relative to the repository."""
    if "/tests/" in path:
        return list(test_habits(text, path))
    tree = ast.parse(text)
    found = [*long_functions(tree), *large_classes(tree, text), *silent_catches(tree, text), *loose_strings(tree)]
    if path.startswith(f"{LIBRARY}/"):
        module = path.removeprefix(f"{LIBRARY}/").removesuffix(".py").replace("/", ".")
        found += wrong_imports(tree, module)
        if module == "prime_robot":
            found += new_passthroughs(tree)
    return found


def main() -> int:
    failed = False
    for folder in (LIBRARY, "tools", "examples"):
        for file in sorted((ROOT / folder).rglob("*.py")):
            path = file.relative_to(ROOT).as_posix()
            for line, rule, what in check_text(path, file.read_text(encoding="utf-8")):
                failed = True
                print(f"{path}:{line}: {rule}: {what}")
    if not failed:
        print("OK: the code follows its rules.")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
