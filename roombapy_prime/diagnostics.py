"""Moved to roombapy-prime-tools in 1.0.

The live validation against a real account is a command-line program,
and it can write to the account (`--allow-writes`). Like every other
such tool it now lives in the tools package, so the library that Home
Assistant installs carries none of them:

    pip install --pre roombapy-prime-tools
    roombapy-prime-validate --username user@example.com --country-code US

This module stays until 2.0 to say where the program went. The core
does not import the tools (tests/test_tools_boundary.py), so it cannot
forward to them.
"""
from __future__ import annotations

import sys

MOVED = (
    "roombapy_prime.diagnostics moved to roombapy-prime-tools in 1.0. "
    "Install it with `pip install --pre roombapy-prime-tools` and run "
    "`roombapy-prime-validate`; in code, import from roombapy_prime_tools.diagnostics."
)


def main() -> None:
    """`python -m roombapy_prime.diagnostics`: say where it went."""
    print(MOVED, file=sys.stderr)
    raise SystemExit(2)


def __getattr__(name: str) -> object:
    """Any name the program had (`Report`, `run`, ...): the pointer.

    Importing the module itself still works, so a walk over the
    package's modules does not trip over it. Dunder names stay plain
    AttributeErrors: import machinery and runpy probe for them."""
    if name.startswith("__"):
        raise AttributeError(name)
    raise ImportError(MOVED, name=__name__)


if __name__ == "__main__":
    main()
