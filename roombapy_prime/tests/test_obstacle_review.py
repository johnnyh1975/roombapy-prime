"""models.obstacle_review and the mission history's obstacle fields (1.0)."""
from __future__ import annotations

import json
from pathlib import Path

from roombapy_prime.models import MissionHistoryEntry, ObstacleCounts, parse_mission_history

_FIXTURES = Path(__file__).parent / "fixtures"


def test_counts_per_category_and_their_total() -> None:
    counts = ObstacleCounts.from_json({"cables": 1, "socks": 2, "pet_waste": 0, "person": 1})
    assert counts is not None
    assert counts.counts == {"cables": 1, "socks": 2, "pet_waste": 0, "person": 1}
    assert counts.total == 4


def test_an_unknown_category_is_kept_and_a_non_count_left_out() -> None:
    counts = ObstacleCounts.from_json({"new_thing": 3, "flag": True, "odd": "2", "neg": -1})
    assert counts is not None
    assert counts.counts == {"new_thing": 3}
    assert counts.raw == {"new_thing": 3, "flag": True, "odd": "2", "neg": -1}


def test_no_object_is_none() -> None:
    assert ObstacleCounts.from_json(None) is None
    assert ObstacleCounts.from_json([1]) is None


def test_a_history_entry_carries_its_mission_number_and_detections() -> None:
    entry = MissionHistoryEntry.from_json({"nMssn": 412, "odoaFeats": {"shoes": 1}})
    assert entry.mission_number == 412
    assert entry.obstacle_counts is not None and entry.obstacle_counts.total == 1


def test_a_real_classic_history_has_mission_numbers_and_no_detections() -> None:
    """The i3+ has no camera: no odoaFeats, but every record its nMssn."""
    raw = json.loads((_FIXTURES / "classic_missionhistory_i3plus.json").read_text())
    entries = parse_mission_history(raw)
    assert entries and all(isinstance(e.mission_number, int) for e in entries)
    assert all(e.obstacle_counts is None for e in entries)
