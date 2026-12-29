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
    "device = 4c1d2e3f" + "-4a5b-4c6d-8e9f-0a1b2c3d4e5f",
    '"mission_id": "01M0SG8T2G' + "GQRZE3PP" + "05VF1CRS" + '"',
    '"pmap_id": "q7Rk2TzW' + "xV4mN8pL" + "s1Yc3A" + '"',
    '"serialNumber": "G185020H' + "231107N" + '104233"',
    '"latitude": 52.' + "51861",
    "https://example.com/a?X-Amz-Signature=" + "4c1d2e3f" * 8,
    "-----BEGIN RSA " + "PRIVATE KEY-----",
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
    'device = "11111111-1111-1111-1111-111111111111"',
    '"mission_id": "01M0SG8T2G0123456789ABCDEF"',
    '"pmap_id": "Example-Map_Id-000001A"',
    '"serial_number": "G185020H000000N000000"',
    '"latitude": 0.0',
    "https://example.com/a?X-Amz-Signature=" + "deadbeef" * 8,
    "-----BEGIN PUBLIC KEY-----",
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


@pytest.fixture
def repository(tmp_path, monkeypatch):
    import subprocess

    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=user@example.com", *args],
                       cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    monkeypatch.chdir(tmp_path)
    return tmp_path, git


@pytest.mark.parametrize("mode", ["--all", "--staged"])
@pytest.mark.parametrize(("name", "encoding"), [
    ("Küche.txt", "utf-8"), ("two words.txt", "utf-8"), ("a.txt", "latin-1"), ("a.txt", "utf-16"),
])
def test_no_file_is_passed_over(repository, capsys, mode, name, encoding) -> None:
    folder, git = repository
    (folder / name).write_bytes(("Küche\nhost = " + "192.168" + ".1.50\n").encode(encoding))
    git("add", "-A")
    assert _guard().main([mode]) == 1
    assert f"file={name},line=2::private IPv4 address" in capsys.readouterr().out


def test_a_file_nobody_can_read_is_named(repository, capsys) -> None:
    folder, git = repository
    (folder / "capture.bin").write_bytes(b"\x00\x01\x02")
    (folder / "photo.png").write_bytes(b"\x00\x01\x02")
    git("add", "-A")
    assert _guard().main(["--all"]) == 1
    out = capsys.readouterr().out
    assert "capture.bin" in out and "photo.png" not in out
