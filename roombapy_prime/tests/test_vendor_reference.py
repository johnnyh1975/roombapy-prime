"""vendor_reference: the shipped extract of the vendor's value sets.

The module ships in the package and is the source guards compare value
sets against, yet no test loaded it: it stood at 0 % coverage until
0.4.0. These pin what it answers and, above all, that a wrong name is an
error rather than a quiet None -- the property its docstring exists for.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from roombapy_prime import vendor_reference as vr

_REFERENCE = Path(vr.__file__).with_name("vendor_reference.json")


def test_an_enum_maps_member_names_to_wire_values() -> None:
    assert vr.enum_values("DryDurType")["four"] == 4
    assert vr.wire_values("DryDurType") == {2, 3, 4, 5, 6}


def test_an_unknown_enum_is_an_error_not_an_empty_answer() -> None:
    with pytest.raises(vr.VendorReferenceError, match="not in the vendor extract"):
        vr.enum_values("DryDurTyp")
    assert issubclass(vr.VendorReferenceError, LookupError)


def test_has_enum_answers_the_absence_question_without_raising() -> None:
    assert vr.has_enum("DryDurType") is True
    assert vr.has_enum("NoSuchEnumAnywhere") is False


def test_a_capability_gate_names_its_key_path() -> None:
    gate = vr.capability_gate("appType")
    assert gate["keyPath"] == "digiCap.appVer"
    with pytest.raises(vr.VendorReferenceError, match="not a known capability gate"):
        vr.capability_gate("noSuchGate")


def test_the_tables_are_the_documented_size() -> None:
    assert len(vr.writable_settings()) == 27
    commands = vr.command_wire_values()
    assert commands["DOCK"] == "dock"
    assert all(isinstance(v, str) for v in commands.values())


def test_answers_are_copies_the_caller_cannot_corrupt() -> None:
    """The extract is cached; handing out the cached dicts would let one
    caller's edit change every later answer."""
    vr.enum_values("DryDurType")["four"] = 99
    vr.writable_settings().clear()
    assert vr.enum_values("DryDurType")["four"] == 4
    assert len(vr.writable_settings()) == 27


def test_the_extract_is_app_3_2_0s() -> None:
    """What 3.2.0 added, from each section of the file: a capability
    gate, three writable settings, an enum, a member of an old enum and
    a serialiser key."""
    assert vr.capability_gate("sealForce")["keyPath"] == "cap.sealForce"
    assert {"sprayMode", "dryDMode", "sanitizationMode"} <= set(vr.writable_settings())
    assert vr.enum_values("SprayModeOption") == {"ignore": 0, "avoid": 1, "clean": 2}
    assert vr.enum_values("DockPadWashingType")["deepHotWaterWashSupported"] == 4
    assert vr.enum_values("Initiator")["Google"] == "google"
    assert vr.has_enum("IrobotRegionType") is False


class TestTheExtractIsReadAtImport:
    """As vendor_errors_classic (0.8.1): a lookup in an event loop must
    not open a file."""

    def test_a_lookup_after_the_import_opens_no_file(self, monkeypatch):
        import importlib

        module = importlib.reload(vr)

        def no_reading(*_a, **_kw):
            raise AssertionError("the extract was read at a lookup")

        monkeypatch.setattr(type(module._REFERENCE), "read_text", no_reading)
        assert module.enum_values("DryDurType")["four"] == 4

    def test_an_unreadable_extract_does_not_break_the_import(self, monkeypatch):
        import importlib

        def broken(*_a, **_kw):
            raise OSError("gone")

        monkeypatch.setattr(type(vr._REFERENCE), "read_text", broken)
        module = importlib.reload(vr)  # must not raise
        with pytest.raises(OSError):
            module.enum_values("DryDurType")
        monkeypatch.undo()
        importlib.reload(vr)


def test_the_reference_carries_the_app_341_changes():
    """1.0.1: what app 3.4.1 changed in the Kotlin code."""
    data = vr._data()
    assert vr.enum_values("Initiator")["Matter"] == "matter"
    assert data["serializers"]["ResetRequest$Body"] == ["synchronous", "send_wipe"]
    assert "id_multipolys" in data["serializers"]["RoutineCommandDefDTO"]
    assert "type" in data["serializers"]["RoutineRegionDTO"]
