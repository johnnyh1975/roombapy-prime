"""models.obstacle_review and the mission history's odoaFeats (1.0)."""
from __future__ import annotations

import json
from pathlib import Path

from roombapy_prime.models import MissionHistoryEntry, OdoaFeatures, parse_mission_history

_FIXTURES = Path(__file__).parent / "fixtures"

#: @jamd-pt's Combo j9+ (c975840), 29.11.2026: this object, unchanged,
#: in each of 20 missions in a row.
J9_ODOA_FEATS = {
    "bag": 2, "cables": 2, "cat": 2, "cloth": 2, "curtain": 0, "dog": 2, "liquid": 0,
    "litter_box": 2, "person": 2, "pet_bowl": 2, "pet_waste": 2, "robot": 2,
    "robot_dock": 2, "shoes": 2, "socks": 2, "toys": 2, "unknown": 0,
}


def test_the_values_are_kept_as_they_come() -> None:
    features = OdoaFeatures.from_json(J9_ODOA_FEATS)
    assert features is not None
    assert features.levels == J9_ODOA_FEATS


def test_they_are_not_offered_as_a_count() -> None:
    """Read as detection counts at first; the same values in 20 missions
    say otherwise. Nothing adds them up."""
    assert not hasattr(OdoaFeatures, "total")


def test_an_unknown_category_is_kept_and_a_non_number_left_out() -> None:
    features = OdoaFeatures.from_json({"new_thing": 3, "flag": True, "odd": "2"})
    assert features is not None
    assert features.levels == {"new_thing": 3}
    assert features.raw == {"new_thing": 3, "flag": True, "odd": "2"}


def test_no_object_is_none() -> None:
    assert OdoaFeatures.from_json(None) is None
    assert OdoaFeatures.from_json([1]) is None


def test_a_history_entry_carries_its_mission_number_and_odoa_features() -> None:
    entry = MissionHistoryEntry.from_json({"nMssn": 685, "odoaFeats": J9_ODOA_FEATS})
    assert entry.mission_number == 685
    assert entry.odoa_features is not None and entry.odoa_features.levels["curtain"] == 0


def test_a_real_classic_history_has_mission_numbers_and_no_odoa_features() -> None:
    """The i3+ has no camera: no odoaFeats, but every record its nMssn."""
    raw = json.loads((_FIXTURES / "classic_missionhistory_i3plus.json").read_text())
    entries = parse_mission_history(raw)
    assert entries and all(isinstance(e.mission_number, int) for e in entries)
    assert all(e.odoa_features is None for e in entries)
