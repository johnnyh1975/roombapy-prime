#!/usr/bin/env python3
"""Fail when a parser reads a name that neither the app nor a recording has (AGENTS.md, rule 7).

Each field of the models in DTO reads at least one name that the serializer of its object
declares in vendor_reference.json. Where the extract, which is of app 3.x, does not have the
name, EVIDENCE says where it comes from; "none" is a name that nothing confirms.

Usage: python scripts/check_wire_names.py
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / "roombapy_prime" / "models"
REFERENCE = ROOT / "roombapy_prime" / "vendor_reference.json"

#: The serializer of each model, by module.
DTO: dict[str, dict[str, str]] = {
    "mission_history": {
        "MissionHistoryEntry": "MissionHistoryItemResponse",
        "MissionTimelineEvent": "MissionEventDto",
        "RoomEvent": "RoomInfoDto", "TravelEvent": "TravelInfoDto",
        "TraversalEvent": "TraversalInfoDto", "PolygonEvent": "PolygonInfoDto",
        "TentativeLocationEvent": "TentativeLocationInfoDto",
        "EvacEvent": "EvacInfoDto", "ErrorEvent": "ErrorInfoDto",
        "PadWashEvent": "PadWashInfoDto", "PadDryEvent": "PadDryInfoDto",
        "RefillEvent": "RefillInfoDto", "DiscoveryEvent": "DiscoveryInfoDto",
        "MissionCommandRecord": "CommandDTO", "CommandEvent": "CommandInfoDto",
    },
    "households": {"Household": "HouseholdDto", "HouseholdRobot": "HouseholdRobotDto"},
    "mission_control": {"CommandParams": "CommandParamsDTO"},
    "p2map_info": {"P2MapData": "P2MapData", "P2MapVersion": "P2MapData"},
    "schedules_dnd": {"ScheduleOptions": "ScheduleOptionsDto"},
}

#: (model, field) -> where the name it reads is confirmed.
EVIDENCE: dict[tuple[str, str], str] = {
    # Guessed names, and left until a real case shows one.
    ("MissionHistoryEntry", "error_code"): "none", ("MissionHistoryEntry", "rank_overlap"): "none",
    ("MissionHistoryEntry", "pad_category"): "none",
    # Recorded answers, newer than the extract.
    ("MissionHistoryEntry", "o_mode_stats"): "recorded",
    ("MissionHistoryEntry", "odoa_features"): "recorded",
    # Never seen, and nothing speaks against them.
    ("RoomEvent", "con_passes"): "none", ("MissionCommandRecord", "clean_all"): "none",
    # In the command of a recorded history, not in the app's CommandDTO.
    ("MissionCommandRecord", "robot_id"): "recorded",
    ("MissionCommandRecord", "user_map_id"): "recorded",
    # Live get_user_households() answer (Household docstring).
    ("Household", "owner_cognito_id"): "live", ("Household", "has_precise_location"): "live",
    ("Household", "household_users"): "live",
    # CommandParams$$serializer of app 2.2.4, all 43 keys
    # (mission_control.CommandParams); the 3.x DTO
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

Fields = dict[tuple[str, str], set[str]]


def _gets(node: ast.AST) -> set[str]:
    """The keys of every `data.get("key")` in a piece of code."""
    return {
        sub.args[0].value for sub in ast.walk(node)
        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute)
        and sub.func.attr == "get" and getattr(sub.func.value, "id", None) == "data"
        and sub.args and isinstance(sub.args[0], ast.Constant) and isinstance(sub.args[0].value, str)
    }


def _keys_of(method: ast.FunctionDef, model: str) -> Fields:
    found: Fields = {}
    local: dict[str, set[str]] = {}
    for one in ast.walk(method):
        if isinstance(one, ast.Assign) and isinstance(one.targets[0], ast.Name):
            local.setdefault(one.targets[0].id, set()).update(_gets(one.value))
    for call in ast.walk(method):
        if not (isinstance(call, ast.Call) and getattr(call.func, "id", None) == "cls"):
            continue
        for keyword in call.keywords:
            keys = _gets(keyword.value)
            for name in ast.walk(keyword.value):
                if isinstance(name, ast.Name):
                    keys |= local.get(name.id, set())
            if keys and keyword.arg:
                found[(model, keyword.arg)] = keys
    return found


def keys_by_field(source: str) -> Fields:
    """What each `from_json` of a module reads for each field."""
    found: Fields = {}
    for cls in ast.parse(source).body:
        if isinstance(cls, ast.ClassDef):
            for method in cls.body:
                if isinstance(method, ast.FunctionDef) and method.name == "from_json":
                    found.update(_keys_of(method, cls.name))
    return found


def check(
    fields: Fields, dtos: dict[str, str], serializers: dict[str, list[str]],
    evidence: dict[tuple[str, str], str],
) -> list[str]:
    """What is wrong with the fields of one module."""
    wrong = []
    for (model, field), keys in fields.items():
        if model not in dtos:
            continue
        declared = bool(keys & set(serializers[dtos[model]]))
        listed = (model, field) in evidence
        if not declared and not listed:
            wrong.append(f"{model}.{field} reads {sorted(keys)}; {dtos[model]} has none")
        if declared and listed:
            wrong.append(f"{model}.{field} is in {dtos[model]} now; take it out of EVIDENCE")
    return wrong


def main() -> int:
    serializers = json.loads(REFERENCE.read_text(encoding="utf-8"))["serializers"]
    wrong: list[str] = []
    seen: set[tuple[str, str]] = set()
    for module, dtos in DTO.items():
        fields = keys_by_field((MODELS / f"{module}.py").read_text(encoding="utf-8"))
        seen |= set(fields)
        wrong += check(fields, dtos, serializers, EVIDENCE)
    wrong += [f"{model}.{field} is in EVIDENCE and reads nothing" for model, field in EVIDENCE
              if (model, field) not in seen]
    for line in wrong:
        print(line)
    if not wrong:
        print(f"OK: {len(seen)} fields read a name that the app or the evidence has.")
    return int(bool(wrong))


if __name__ == "__main__":
    raise SystemExit(main())
