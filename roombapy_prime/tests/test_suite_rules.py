"""Rules for the test suites themselves (review R4).

A test that builds a library object with `object.__new__()` and sets
the private attributes it happens to need passes for an object that
`__init__` could never produce. In ha_roomba_plus exactly that hid a
missing attribute which broke presence scheduling on every Prime robot.
Tests here build through the constructor.
"""

from __future__ import annotations

import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_SUITES = (_REPO / "roombapy_prime" / "tests", _REPO / "tools" / "tests")
_BYPASS = re.compile(r"\b(?:object|[A-Z]\w*)\.__new__\(")


def _offenders() -> list[str]:
    found = []
    for suite in _SUITES:
        for path in sorted(suite.rglob("test_*.py")):
            if path.name == Path(__file__).name:
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if _BYPASS.search(line):
                    found.append(f"{path.relative_to(_REPO)}:{number}: {line.strip()}")
    return found


def test_no_test_builds_an_object_around_its_constructor() -> None:
    assert _offenders() == []


def test_the_rule_sees_both_spellings() -> None:
    assert _BYPASS.search("robot = object.__new__(PrimeRobot)")
    assert _BYPASS.search("client = PrimeRestClient.__new__(PrimeRestClient)")
    assert not _BYPASS.search("def __new__(cls, value):")
