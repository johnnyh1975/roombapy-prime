"""vendor_reference: the shipped extract of the vendor's value sets.

The module ships in the package and is the source guards compare value
sets against, yet no test loaded it: it stood at 0 % coverage until
0.4.0. These pin what it answers and, above all, that a wrong name is an
error rather than a quiet None -- the property its docstring exists for.
"""
from __future__ import annotations

import json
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


class TestEveryHistoryParserReadsTheWireName:
    """The mission history parsers against the app's serializers. Each
    field that reads from the wire reads at least one name the serializer
    of its object declares. Three sub-events read only the jadx property
    names (mapId/regionId, padDryState, fluidAmount), which no robot
    sends -- the mistake PadWashEvent and RoomEvent had already corrected
    from real data. A field the serializer extract does not name is
    listed with what the parser's own notes say of it."""

    DTO = {
        "MissionHistoryEntry": "MissionHistoryItemResponse",
        "MissionTimelineEvent": "MissionEventDto",
        "RoomEvent": "RoomInfoDto", "TravelEvent": "TravelInfoDto",
        "TraversalEvent": "TraversalInfoDto", "PolygonEvent": "PolygonInfoDto",
        "TentativeLocationEvent": "TentativeLocationInfoDto",
        "EvacEvent": "EvacInfoDto", "ErrorEvent": "ErrorInfoDto",
        "PadWashEvent": "PadWashInfoDto", "PadDryEvent": "PadDryInfoDto",
        "RefillEvent": "RefillInfoDto", "DiscoveryEvent": "DiscoveryInfoDto",
        "MissionCommandRecord": "CommandDTO", "CommandEvent": "CommandInfoDto",
    }

    #: Not in the serializer extract; the parser's notes say why each is read.
    UNVERIFIED = {
        # Guessed names, "deliberately NOT changed" until a real case shows one.
        ("MissionHistoryEntry", "error_code"), ("MissionHistoryEntry", "rank_overlap"),
        ("MissionHistoryEntry", "pad_category"),
        # Real data newer than the extract (app 1.0 and later).
        ("MissionHistoryEntry", "o_mode_stats"), ("MissionHistoryEntry", "odoa_features"),
        # "never observed ... neither confirmed nor disproven".
        ("RoomEvent", "con_passes"), ("MissionCommandRecord", "clean_all"),
        # In the history's own command (fixtures), not in the app's CommandDTO.
        ("MissionCommandRecord", "robot_id"), ("MissionCommandRecord", "user_map_id"),
    }

    @staticmethod
    def _keys_by_field(module_name: str = "mission_history") -> dict[tuple[str, str], set[str]]:
        import ast
        import importlib

        module = importlib.import_module(f"roombapy_prime.models.{module_name}")
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        found: dict[tuple[str, str], set[str]] = {}
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            for method in node.body:
                if not (isinstance(method, ast.FunctionDef) and method.name == "from_json"):
                    continue
                local: dict[str, set[str]] = {}
                for stmt in ast.walk(method):
                    if isinstance(stmt, ast.Assign) and isinstance(stmt.targets[0], ast.Name):
                        local.setdefault(stmt.targets[0].id, set()).update(_gets(stmt.value))
                for call in ast.walk(method):
                    if isinstance(call, ast.Call) and getattr(call.func, "id", None) == "cls":
                        for kw in call.keywords:
                            keys = set(_gets(kw.value))
                            for name in ast.walk(kw.value):
                                if isinstance(name, ast.Name):
                                    keys |= local.get(name.id, set())
                            if keys:
                                found[(node.name, kw.arg)] = keys
        return found

    def test_each_field_reads_a_wire_name(self) -> None:
        serializers = json.loads(_REFERENCE.read_text(encoding="utf-8"))["serializers"]
        wrong = []
        for (model, field), keys in self._keys_by_field().items():
            dto = self.DTO.get(model)
            if dto is None or (model, field) in self.UNVERIFIED:
                continue
            if not keys & set(serializers[dto]):
                wrong.append(f"{model}.{field} reads {sorted(keys)}; {dto} has none")
        assert wrong == []

    def test_every_unverified_field_still_reads_the_wire(self) -> None:
        assert self.UNVERIFIED <= set(self._keys_by_field())


class TestEveryOtherParserReadsAWireName:
    """The same check for the models outside the mission history whose
    serializer the extract holds. Where a field reads a name the extract
    does not declare, the evidence is listed: the extract is the 3.x DTO
    set, and some confirmed names are older or live-only."""

    DTO = {
        "households": {"Household": "HouseholdDto", "HouseholdRobot": "HouseholdRobotDto"},
        "mission_control": {"CommandParams": "CommandParamsDTO"},
        "p2map_info": {"P2MapData": "P2MapData", "P2MapVersion": "P2MapData"},
        "schedules_dnd": {"ScheduleOptions": "ScheduleOptionsDto"},
    }

    #: (model, field) -> where the name it reads is confirmed.
    EVIDENCE = {
        # Live get_user_households() answer (Household docstring).
        ("Household", "owner_cognito_id"): "live", ("Household", "has_precise_location"): "live",
        ("Household", "household_users"): "live",
        # CommandParams$$serializer of app 2.2.4, all 43 keys
        # (EVIDENCE_TRAIL, mission_control.CommandParams); the 3.x DTO
        # carries 17 of them. Several are in Classic shadow recordings too.
        **{("CommandParams", f): "2.2.4 serializer" for f in (
            "adaptive_cleaning", "bin_pause", "capture_mode", "eco_charge", "execute_in_place",
            "gentle_mode", "manual_update", "monitor_mode", "no_koz", "no_auto_passes",
            "no_persistent_pass", "odoa_mode", "open_only", "pad_wash_after", "pad_wash_area",
            "rank_overlap", "room_confine", "rotate", "schedule_hold", "speed", "stream_on_route",
            "timebox_minutes", "translate", "vac_high", "velocity_left", "velocity_right",
        )},
        # Recorded answers of /v1/p2maps (map list and metadata).
        **{("P2MapData", f): "recorded" for f in ("p2mapv_id", "user_p2mapv_id", "robot_id", "sku")},
        ("P2MapVersion", "robot_id"): "recorded", ("P2MapVersion", "sku"): "recorded",
        # Not confirmed by anything: read as None until one shows.
        ("P2MapData", "entity_type"): "none", ("P2MapData", "rooms_metadata"): "none",
        ("P2MapVersion", "entity_type"): "none", ("P2MapVersion", "rooms_metadata"): "none",
        # ScheduleOptions$$serializer of app 2.2.4 (class docstring); the
        # 3.0 ScheduleOptionsDto no longer declares them.
        **{("ScheduleOptions", f): "2.2.4 serializer"
           for f in ("after", "until", "append", "exclude", "reminder")},
    }

    def _fields(self) -> dict[tuple[str, str], tuple[str, set[str]]]:
        found = {}
        for module, dtos in self.DTO.items():
            for (model, field), keys in TestEveryHistoryParserReadsTheWireName._keys_by_field(module).items():
                if model in dtos:
                    found[(model, field)] = (dtos[model], keys)
        return found

    def test_each_field_reads_a_wire_name_or_names_its_evidence(self) -> None:
        serializers = json.loads(_REFERENCE.read_text(encoding="utf-8"))["serializers"]
        wrong = [
            f"{model}.{field} reads {sorted(keys)}; {dto} has none"
            for (model, field), (dto, keys) in self._fields().items()
            if not keys & set(serializers[dto]) and (model, field) not in self.EVIDENCE
        ]
        assert wrong == []

    def test_every_listed_field_still_reads_outside_its_serializer(self) -> None:
        serializers = json.loads(_REFERENCE.read_text(encoding="utf-8"))["serializers"]
        fields = self._fields()
        stale = [
            key for key in self.EVIDENCE
            if key not in fields or fields[key][1] & set(serializers[fields[key][0]])
        ]
        assert stale == []


def _gets(node) -> list[str]:
    import ast

    return [
        sub.args[0].value for sub in ast.walk(node)
        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute)
        and sub.func.attr == "get" and getattr(sub.func.value, "id", None) == "data"
        and sub.args and isinstance(sub.args[0], ast.Constant)
    ]
