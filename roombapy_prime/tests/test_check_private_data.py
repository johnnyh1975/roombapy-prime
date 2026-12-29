"""scripts/check_private_data.py must be able to fail.

0.9.6: a review found a tester's robot id and robot_id in a docstring,
in tests and in a tool, and the maintainer's own robot id in an
internal document. The check came over from ha_roomba_plus. Values
that must be caught are built from pieces here, so this file passes
the check it tests.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def _guard():
    spec = importlib.util.spec_from_file_location(
        "check_private_data", _SCRIPTS / "check_private_data.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Registered first: the script's dataclass looks its module up.
    sys.modules.setdefault("check_private_data", module)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("line", [
    'blid = "' + "3A7F" + "90C1" + "22B4" + "5D68" + '"',
    "host = " + "192.168" + ".1.50",
    "key=" + "ASIA" + "U3IU" + "YSB7" + "OJ4J" + "SPFJ",
    '"password": ":1:' + "1712" + "345678" + ':' + "AbCdEfGhIjKlMnOp" + '"',
    "us-east-1" + ":4c1d2e3f" + "-4a5b-4c6d-8e9f-0a1b2c3d4e5f",
    '"robot_id": "' + "4C1D2E3F" + "4A5B6C7D" + "8E9F0A1B" + "2C3D4E5F" + '"',
])
def test_a_real_looking_value_is_caught(line: str) -> None:
    assert _guard().categories(line)


@pytest.mark.parametrize("line", [
    'blid = "0123456789ABCDEF"',
    'robots = {"0123456789ABCDE1": {}, "0123456789ABCDE2": {}}',
    "host = 192.0.2.50",
    "key=ASIAEXAMPLEKEY000000",
    '"password": ":1:0000000000:FAKEPASSWORDPLACEHOLDER"',
    'robot_id = "FEDCBA9876543210FEDCBA9876543210"',
    'robot_id = "0123456789ABCDEF0123456789ABCDEF"',
    'blid = "0123456789ABCDEF0123456789ABCDE2"',
    'digest = "0123456789abcdef0123456789abcdef"',
])
def test_a_placeholder_passes(line: str) -> None:
    assert _guard().categories(line) == []


def test_only_added_lines_are_read() -> None:
    diff = (
        "+++ b/x.py\n@@ -1,2 +1,2 @@\n"
        "-old = " + "192.168" + ".0.1\n"
        "+new = " + "192.168" + ".0.2\n"
    )
    findings = _guard().find(_guard().added_lines(diff))
    assert [(f.path, f.line, f.category) for f in findings] == [
        ("x.py", 1, "private IPv4 address"),
    ]
