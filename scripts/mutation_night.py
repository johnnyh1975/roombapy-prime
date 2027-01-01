#!/usr/bin/env python3
"""Nightly mutation run over the modules that changed since the last release.

    python scripts/mutation_night.py prepare   # narrows [tool.mutmut] to them; prints how many
    mutmut run
    python scripts/mutation_night.py report    # the survivors as Markdown

A survivor is a hint for somebody who reads it, never a failure: docs/MUTATION_TESTING.md.
`prepare` changes pyproject.toml, so use it in a copy or in the CI."""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from collections import Counter
from itertools import zip_longest
from pathlib import Path

ROOT = Path(__file__).parent.parent
PACKAGE = "roombapy_prime"
#: Generated from the app, or a list of names: nothing a test would notice.
LEFT_OUT = ("tests/", "vendor_", "__init__.py")
SURVIVED, NO_TEST = 0, 33
#: A job summary holds 1 MB; a list this long is not read either.
MOST_ROWS = 400


def changed_modules(root: Path = ROOT) -> list[str]:
    """The modules that differ from the last release tag."""
    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()

    release = git("describe", "--tags", "--abbrev=0", "--match", "v*")
    names = git("diff", "--name-only", "--diff-filter=d", release, "--", PACKAGE).splitlines()
    return [name for name in names if name.endswith(".py")
            and not any(name.removeprefix(f"{PACKAGE}/").startswith(one)
                        or name.endswith("/__init__.py") for one in LEFT_OUT)]


def narrow(config: str, modules: list[str]) -> str:
    """`pyproject.toml` for a run over these modules only."""
    section = "[tool.mutmut]\n"
    if section not in config:
        raise SystemExit("pyproject.toml has no [tool.mutmut]")
    config = re.sub(r"^only_mutate = .*\n", "", config, flags=re.M)  # Narrowed before.
    return config.replace(section, f"{section}only_mutate = {json.dumps(modules)}\n", 1)


def _functions(made: str) -> dict[str, tuple[list[str], str]]:
    """Each function of a mutated module: its lines, and its code with every text for people
    emptied. A text without a blank can be a key, and a wrong key is a fault."""
    found = {}
    for function in ast.walk(ast.parse(made)):
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        name, function.name = function.name, "_"
        if ast.get_docstring(function) is not None:
            del function.body[0]
        lines = ast.unparse(function).splitlines()
        for one in ast.walk(function):
            if isinstance(one, ast.Constant) and isinstance(one.value, str) and " " in one.value:
                one.value = ""
        found[name] = (lines, ast.dump(function))
    return found


def survivors(mutants: Path) -> tuple[list[tuple[str, int, str, str, str]], Counter[str]]:
    """Each survivor that changes more than a text: module, line, function, before, after.
    And how many there are of each outcome."""
    rows, counted = [], Counter[str]()
    for meta in sorted(mutants.rglob("*.py.meta")):
        results = json.loads(meta.read_text(encoding="utf-8"))
        functions = _functions(meta.with_suffix("").read_text(encoding="utf-8"))
        for key, code in results["exit_code_by_key"].items():
            if code not in (SURVIVED, NO_TEST):
                counted["not run" if code is None else "noticed"] += 1
                continue
            name = key.rpartition(".")[2]
            plain = name.rpartition("__mutmut_")[0]
            before, before_code = functions[f"{plain}__mutmut_orig"]
            after, after_code = functions[name]
            if before_code == after_code:
                counted["only a text"] += 1
                continue
            counted["survived" if code == SURVIVED else "no test"] += 1
            old, new = next(pair for pair in zip_longest(before, after, fillvalue="")
                             if pair[0] != pair[1])
            rows.append((
                str(meta.with_suffix("").relative_to(mutants)),
                results.get("source_span_by_key", {}).get(key, [0])[0],
                plain.removeprefix("x").removeprefix("_").strip("ǁ").replace("ǁ", "."),
                old.strip(), new.strip()))
    return sorted(rows), counted


def _around(old: str, new: str) -> tuple[str, str]:
    """Both, cut to what is near the place where they differ: a statement can be long."""
    start = max(0, len(os.path.commonprefix([old, new])) - 60)
    more = "… " if start else ""
    return more + old[start:start + 140], more + new[start:start + 140]


def report(mutants: Path) -> str:
    rows, counted = survivors(mutants)
    if not counted:
        return "# Mutation run\n\nNo results: the run ended before its first mutant.\n"
    said = [
        "# What no test noticed", "",
        f"{counted.total()} changes to the modules changed since the last release: "
        + ", ".join(f"{number} {what}" for what, number in counted.most_common()) + ".", "",
        "A line here is a hint, not a fault. Which ones get a test: "
        "[MUTATION_TESTING.md](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/"
        "MUTATION_TESTING.md#which-survivors-get-a-test).", "",
    ]
    module = ""
    for name, line, function, old, new in rows[:MOST_ROWS]:
        if name != module:
            module = name
            said += ["", f"## {name}", "", "| Line | In | Was | Nobody noticed |", "|---|---|---|---|"]
        cells = (text.replace("|", "\\|").replace("`", "'") for text in _around(old, new))
        said.append(f"| {line} | `{function}` | " + " | ".join(f"`{one}`" for one in cells) + " |")
    if len(rows) > MOST_ROWS:
        said += ["", f"{len(rows) - MOST_ROWS} more are not listed."]
    return "\n".join(said) + "\n"


def main() -> int:
    match sys.argv[1:]:
        case ["prepare"]:
            modules = changed_modules()
            if modules:
                config = ROOT / "pyproject.toml"
                config.write_text(narrow(config.read_text(encoding="utf-8"), modules), encoding="utf-8")
            print(len(modules))
        case ["report"]:
            print(report(ROOT / "mutants"))
        case _:
            print(__doc__)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
