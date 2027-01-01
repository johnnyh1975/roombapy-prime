"""A recorded mission of a Prime robot, read as `watch_current_state()` reads it."""

from __future__ import annotations

import json
from itertools import groupby
from pathlib import Path

from roombapy_prime import RobotActivity
from roombapy_prime.models import CurrentStateShadow

_RECORDING = Path(__file__).parent / "fixtures" / "prime_mission_775.json"


def _reports() -> list[CurrentStateShadow]:
    messages = json.loads(_RECORDING.read_text(encoding="utf-8"))["messages"]
    return [CurrentStateShadow.from_json(one["reported"]) for one in messages]


def test_the_activities_of_a_mission_that_got_stuck() -> None:
    """The owner says: four rooms, the bin emptied in the third, stuck in the fourth, lifted,
    freed and resumed, then home."""
    missions = [one for one in _reports() if one.clean_mission_status is not None]

    assert [activity for activity, _ in groupby(one.activity for one in missions)] == [
        RobotActivity.CLEANING, RobotActivity.WASHING_PAD, RobotActivity.CLEANING,
        RobotActivity.EMPTYING_BIN, RobotActivity.CLEANING, RobotActivity.STUCK,
        RobotActivity.CLEANING, RobotActivity.RETURNING, RobotActivity.EMPTYING_BIN,
        RobotActivity.RETURNING, RobotActivity.WASHING_PAD, RobotActivity.DOCKED,
    ]


def test_a_report_without_the_mission_says_nothing_about_it() -> None:
    """Most reports carry one part of the state only."""
    others = [one for one in _reports() if one.clean_mission_status is None]

    assert others
    assert {one.activity for one in others} == {None}
