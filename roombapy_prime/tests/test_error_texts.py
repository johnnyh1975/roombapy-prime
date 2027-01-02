"""The text beside a number that a robot reports, as an object."""
from __future__ import annotations

import json

import pytest

from roombapy_prime.models import CurrentStateShadow, ErrorText, parse_mission_history


def test_the_text_of_a_state_says_what_it_is_and_what_to_do() -> None:
    """9 is a stuck bumper, and 15 no start with a low battery, in iRobot's tables."""
    state = CurrentStateShadow.from_json(
        {"sku": "i755640", "cleanMissionStatus": {"error": 9, "notReady": 15}}, from_classic=True)
    status = state.clean_mission_status
    assert status is not None and status.error_text and status.not_ready_text

    assert (str(status.error_text), str(status.not_ready_text)) == ("Bumper stuck", "Low battery")
    assert status.error_text.content is not None and "@val" in status.error_text.content
    mine = status.error_text.for_robot("Downstairs").content
    assert mine is not None and "Downstairs" in mine and "@val" not in mine


def test_it_is_the_dictionary_of_1_2_too() -> None:
    (mission,) = parse_mission_history([{"pauseId": 46}], from_classic=False)
    text = mission.error_text
    assert text is not None

    assert (text["title"], text.get("nothing")) == ("Battery too low to clean", None)
    assert json.loads(json.dumps(text)) == dict(text) == text


@pytest.mark.parametrize(("found", "label", "content"), [
    ({"label": "Clog", "title": "Error", "content": "Empty it"}, "Clog", "Empty it"),
    ({"title": "Error"}, "Error", None), ({"content": "Empty it"}, "Empty it", "Empty it"), ({}, "", None),
])
def test_the_label_is_the_closest_there_is(
    found: dict[str, str], label: str, content: str | None
) -> None:
    text = ErrorText(found)
    assert (str(text), text.content) == (label, content)
