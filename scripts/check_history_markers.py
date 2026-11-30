#!/usr/bin/env python3
"""Fail when library code carries development history in its text.

Docstrings and comments say what the code does, what it returns and
what it raises, with the evidence where it matters. When and how that
was found out belongs in CHANGELOG.md. This check keeps the forms that
used to pile up out of the library: "Session 41", "this session",
"NEW (...)", "review finding".

Usage: python scripts/check_history_markers.py [paths...]
(default: the roombapy_prime package without its tests)
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT = ROOT / "roombapy_prime"

_ORDINAL = (
    r"(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|"
    r"eleventh|twelfth|thirteenth|fourteenth|fifteenth|"
    r"(?:twenty|thirty|forty|fifty|sixty)-(?:first|second|third|"
    r"fourth|fifth|sixth|seventh|eighth|ninth))"
)
PATTERNS = {
    "session number": re.compile(r"\bsession \d+", re.I),
    "this session": re.compile(r"\bthis (?:same )?session\b", re.I),
    "ordinal session": re.compile(rf"\b{_ORDINAL} session\b", re.I),
    "earlier session": re.compile(r"\b(?:prior|earlier|previous) sessions?\b", re.I),
    "NEW (...)": re.compile(r"\bNEW \("),
    "review finding": re.compile(r"\breview finding\b", re.I),
}

# A line break inside a comment or docstring must not hide a marker:
# "session\n    # 41" reads as "session 41".
_JOIN = re.compile(r"[ \t]*\n[ \t]*(?:#:?[ \t]*)?")


def find(text: str) -> list[tuple[int, str, str]]:
    """(line, pattern name, matched text) for every marker in `text`."""
    joined = _JOIN.sub(" ", text)
    # map a position in the joined text back to a line of the original
    starts, line, i = [], 1, 0
    for raw in re.finditer(r"\n[ \t]*(?:#:?[ \t]*)?", text):
        starts.append((raw.start() - i, line + 1))
        i += len(raw.group(0)) - 1
        line += 1
    hits = []
    for name, pattern in PATTERNS.items():
        for m in pattern.finditer(joined):
            ln = 1
            for pos, number in starts:
                if pos > m.start():
                    break
                ln = number
            hits.append((ln, name, m.group(0)))
    return sorted(hits)


def files(paths: list[Path]) -> list[Path]:
    out = []
    for path in paths:
        candidates = [path] if path.is_file() else sorted(path.rglob("*.py"))
        out += [p for p in candidates if "tests" not in p.relative_to(path.parent).parts]
    return out


def main(argv: list[str]) -> int:
    paths = [Path(a).resolve() for a in argv] or [DEFAULT]
    failures = 0
    for path in files(paths):
        for line, name, text in find(path.read_text(encoding="utf-8")):
            print(f"{path.relative_to(ROOT)}:{line}: {name}: {text!r}")
            failures += 1
    if failures:
        print(
            f"\n{failures} history marker(s). Say what the code does now; "
            "the history goes in CHANGELOG.md."
        )
        return 1
    print("No history markers in the library code.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
