"""The validation tool is in the package roombapy-prime-tools:

    pip install roombapy-prime-tools
    roombapy-prime-validate --username user@example.com --country-code US

This module only says so, and stays until 2.0. The library does not import the tools, so
it cannot forward to them."""
from __future__ import annotations

import sys

MOVED = (
    "roombapy_prime.diagnostics moved to roombapy-prime-tools in 1.0. "
    "Install it with `pip install --pre roombapy-prime-tools` and run "
    "`roombapy-prime-validate`; in code, import from roombapy_prime_tools.diagnostics."
)


def main() -> None:
    """Say where the tool is."""
    print(MOVED, file=sys.stderr)
    raise SystemExit(2)


def __getattr__(name: str) -> object:
    """Any name the tool had here raises an error that says where it is now. Names with
    two underscores do not: Python's import looks for those."""
    if name.startswith("__"):
        raise AttributeError(name)
    raise ImportError(MOVED, name=__name__)


if __name__ == "__main__":
    main()
