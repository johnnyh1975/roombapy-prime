#!/usr/bin/env python3
"""mypy --strict over the examples and the tools, against a baseline.

The library itself is clean under --strict and CI gates it on zero. The
examples are what people copy, so they are held at zero too. The tools
started from 209 findings; their number may only go down. Lower
TOOLS_BASELINE when you fix some -- the check says when you can.

    python scripts/check_typing_baseline.py

Needs the tools installed (`pip install -e ./tools --no-deps`) and the
pinned mypy from the CI typing job.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: Errors under `mypy --strict` per target. A target may never exceed
#: its number; lower it when you fix things.
BASELINES = {
    "examples": 0,
    "tools/roombapy_prime_tools": 209,
}

_FOUND = re.compile(r"Found (\d+) errors? in")
_CLEAN = re.compile(r"Success: no issues found")


def count(output: str) -> int | None:
    """mypy's error count from its summary line, or None if there is none."""
    if _CLEAN.search(output):
        return 0
    m = _FOUND.search(output)
    return int(m.group(1)) if m else None


def run(target: str) -> str:
    result = subprocess.run(
        [sys.executable, "-m", "mypy", "--strict", "--no-incremental", target],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout + result.stderr


def main() -> int:
    failed = False
    for target, baseline in BASELINES.items():
        output = run(target)
        found = count(output)
        if found is None:
            print(f"{target}: could not read a count from mypy:\n{output}")
            failed = True
        elif found > baseline:
            print(output)
            print(f"{target}: {found} errors, baseline {baseline} -- fix the new ones.")
            failed = True
        elif found < baseline:
            print(f"{target}: {found} errors, below the baseline of {baseline}: "
                  f"lower it to {found} in scripts/check_typing_baseline.py.")
            failed = True
        else:
            print(f"{target}: {found} errors, at the baseline.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
