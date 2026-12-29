#!/usr/bin/env python3
"""Fail when the code breaks a rule about the code itself (AGENTS.md).

- A function has at most 100 lines.
- `except Exception` has a comment that says why.
- A text that is not the docstring is a comment, not a loose string.
- Imports follow the layers of docs/ARCHITECTURE.md.
- `PrimeRobot` gets no new method that only calls the REST client.
- Tests build objects through their constructors and do not read source code
  or docstrings.

Older code in tools/ breaks some of them. `code_rules_baseline.json` has the
number for each file; it may only go down.

Usage: python scripts/check_code_rules.py [--write-baseline]
"""

from __future__ import annotations

import ast
import json
import re
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = Path(__file__).with_name("code_rules_baseline.json")
LIBRARY = "roombapy_prime"
MAX_LINES = 100

_BASE = {"errors", "_redact", "_deprecation", "ids", "aws_sigv4",
         "vendor_errors", "vendor_errors_classic", "vendor_reference"}
#: What a part of the library may import, by the first part of its name.
#: `__init__` and `rest_client` only pass names on.
LAYERS: dict[str, set[str]] = {
    **{name: set() for name in _BASE}, "diagnostics": set(),
    "models": {"_redact", "vendor_errors"},
    "auth": _BASE,
    "mqtt_client": _BASE | {"auth"},
    "rest": _BASE | {"auth", "models"},
    "content": _BASE | {"auth", "models", "rest"},
    "obstacle_images": _BASE | {"auth", "models", "rest"},
    "prime_robot": _BASE | {"auth", "models", "rest", "mqtt_client"},
    "prime_factory": _BASE | {"auth", "models", "rest", "mqtt_client", "prime_robot"},
    "account": _BASE | {"auth", "models", "rest", "mqtt_client", "prime_robot", "prime_factory"},
}
#: These do more than pass a call on.
_REST_IN_ROBOT = {"get_household_id"}

_FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
_BYPASS = re.compile(r"\b(?:object|[A-Z]\w*)\.__new__\(")
#: The parser contract asks a parser for its keys, to feed it any value there.
_READS_SOURCE = re.compile(r"\bgetsource(?:lines)?\(|\.__doc__\b")
_MAY_READ_SOURCE = {"roombapy_prime/tests/test_parser_contract.py"}
#: Its examples break the rules on purpose.
_OWN_TEST = "roombapy_prime/tests/test_check_code_rules.py"

Finding = tuple[int, str, str]


def long_functions(tree: ast.Module) -> Iterator[Finding]:
    for node in ast.walk(tree):
        if isinstance(node, _FUNCTION):
            lines = (node.end_lineno or node.lineno) - node.lineno + 1
            if lines > MAX_LINES:
                yield node.lineno, "long function", f"{node.name}() has {lines} lines"


def silent_catches(tree: ast.Module, text: str) -> Iterator[Finding]:
    lines = text.splitlines()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.ExceptHandler) and isinstance(node.type, ast.Name)
                and node.type.id == "Exception"):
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
            if ("self._rest." in source and "warn_deprecated(" not in source
                    and method.name not in _REST_IN_ROBOT):
                yield method.lineno, "passthrough", f"{method.name}() belongs on the REST client"


def test_habits(text: str, path: str) -> Iterator[Finding]:
    if path == _OWN_TEST:
        return
    for number, line in enumerate(text.splitlines(), 1):
        if _BYPASS.search(line):
            yield number, "constructor bypassed", line.strip()
        if _READS_SOURCE.search(line) and path not in _MAY_READ_SOURCE:
            yield number, "reads source", line.strip()


def check_text(path: str, text: str) -> list[Finding]:
    """What is wrong with one file; `path` is relative to the repository."""
    if "/tests/" in path:
        return list(test_habits(text, path))
    tree = ast.parse(text)
    found = [*long_functions(tree), *silent_catches(tree, text), *loose_strings(tree)]
    if path.startswith(f"{LIBRARY}/"):
        module = path.removeprefix(f"{LIBRARY}/").removesuffix(".py").replace("/", ".")
        found += wrong_imports(tree, module)
        if module == "prime_robot":
            found += new_passthroughs(tree)
    return found


def main(argv: list[str]) -> int:
    found: dict[str, list[Finding]] = {}
    for folder in (LIBRARY, "tools", "examples"):
        for file in sorted((ROOT / folder).rglob("*.py")):
            path = file.relative_to(ROOT).as_posix()
            if hits := check_text(path, file.read_text(encoding="utf-8")):
                found[path] = hits
    counts = {path: dict(sorted(Counter(rule for _, rule, _ in hits).items()))
              for path, hits in found.items()}
    if "--write-baseline" in argv:
        BASELINE.write_text(json.dumps(counts, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {BASELINE.name}")
        return 0

    allowed = json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.exists() else {}
    failed = False
    for path, hits in found.items():
        for rule, count in counts[path].items():
            if count > allowed.get(path, {}).get(rule, 0):
                failed = True
                print(f"{path}: {rule} ({count}, allowed {allowed.get(path, {}).get(rule, 0)})")
                for line, name, what in hits:
                    if name == rule:
                        print(f"  {path}:{line}: {what}")
    lower = [f"{path}: {rule}" for path, rules in allowed.items() for rule, count in rules.items()
             if counts.get(path, {}).get(rule, 0) < count]
    if lower:
        print("fewer than the baseline, run with --write-baseline:", *lower, sep="\n  ")
        failed = True
    if not failed:
        left = sum(sum(rules.values()) for rules in counts.values())
        print(f"OK: the code follows its rules ({left} older exceptions in the baseline).")
    return failed


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
