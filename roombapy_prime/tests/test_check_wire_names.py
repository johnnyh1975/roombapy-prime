"""scripts/check_wire_names.py: a parser reads names that the app or a recording has."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_wire_names.py"
_MODEL = """
class Room:
    @classmethod
    def from_json(cls, data):
        name = data.get("{key}")
        return cls(name=name or "-", size=3)
"""


@pytest.fixture(scope="module")
def check():
    spec = importlib.util.spec_from_file_location("check_wire_names", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_parser_reads_a_name_with_evidence(check, capsys):
    assert check.main() == 0, capsys.readouterr().out


@pytest.mark.parametrize(("key", "evidence", "says"), [
    ("room_name", {}, []),
    ("roomName", {}, ["Room.name reads ['roomName']; RoomDto has none"]),
    ("roomName", {("Room", "name"): "recorded"}, []),
    ("room_name", {("Room", "name"): "recorded"},
     ["Room.name is in RoomDto now; take it out of EVIDENCE"]),
])
def test_a_name_without_evidence_is_found(check, key, evidence, says):
    fields = check.keys_by_field(_MODEL.replace("{key}", key))

    assert fields == {("Room", "name"): {key}}
    assert check.check(fields, {"Room": "RoomDto"}, {"RoomDto": ["room_name"]}, evidence) == says
