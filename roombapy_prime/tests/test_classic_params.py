"""How to clean a room, on a Classic robot.

The keys are those that the app and Roomba+ sent in recordings of a j7 and a Braava m6;
`gentleMode` from a schedule of a j7+, `swScrub` and `padWetness` as Roomba+ sends them."""
from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from roombapy_prime import InvalidArgumentError, NotSupportedError
from roombapy_prime.models import CommandParams, OperatingMode, PadWetnessParam
from roombapy_prime.tests.test_classic_local import _STATE, ADDRESS, _Robot
from roombapy_prime.tests.test_classic_local import robots as robots  # noqa: F401 - a fixture
from roombapy_prime.tests.test_classic_local import upstairs as upstairs  # noqa: F401
from roombapy_prime.tests.test_home import home as home  # noqa: F401 - a fixture

_AUTO = {"noAutoPasses": False, "twoPass": False}
_ONE = {"noAutoPasses": True, "twoPass": False}
_TWO = {"noAutoPasses": True, "twoPass": True}


def _reports(monkeypatch: pytest.MonkeyPatch, **more: Any) -> None:
    monkeypatch.setattr(_Robot, "first", {**_STATE, **more})


@pytest.mark.asyncio
@pytest.mark.parametrize(("how", "robot", "sent"), [
    (CommandParams(), _TWO, _TWO),
    (CommandParams(two_pass=True), _AUTO, _TWO),
    (CommandParams(two_pass=False), _AUTO, _ONE),
    (CommandParams(no_auto_passes=False), _TWO, _AUTO),
    (CommandParams(no_auto_passes=True), _TWO, _TWO),
    (CommandParams(no_auto_passes=True, two_pass=True), _AUTO, _TWO),
    (CommandParams(operating_mode=OperatingMode.MOP), _AUTO, {**_AUTO, "operatingMode": 4}),
    # The app sends 6 to a Classic robot, 32 to a Prime robot.
    (CommandParams(operating_mode=OperatingMode.VACUUM_AND_MOP), _AUTO,
     {**_AUTO, "operatingMode": 6}),
    (CommandParams(operating_mode=6), _AUTO, {**_AUTO, "operatingMode": 6}),
    (CommandParams(operating_mode=512), _AUTO, {**_AUTO, "operatingMode": 512}),
    (CommandParams(scrub=1, pad_wetness=PadWetnessParam(reusable=3)), _AUTO,
     {**_AUTO, "swScrub": 1, "padWetness": {"disposable": 3, "reusable": 3}}),
    (CommandParams(pad_wetness=PadWetnessParam(disposable=1, reusable=2)), _AUTO,
     {**_AUTO, "padWetness": {"disposable": 1, "reusable": 2}}),
    (CommandParams(gentle_mode=1), _ONE, {**_ONE, "gentleMode": 1}),
    (CommandParams(gentle_mode=False, scrub=0), _ONE, {**_ONE, "gentleMode": 0, "swScrub": 0}),
])
async def test_how_to_clean_goes_out_with_each_room(
    upstairs: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch,  # noqa: F811
    how: CommandParams, robot: dict[str, bool], sent: dict[str, Any],
) -> None:
    _reports(monkeypatch, **robot)
    await upstairs.use_local(ADDRESS)

    await upstairs.clean_rooms(["Kuchnia", "Salon"], params=[how, None])

    # As text, for 0 and False are equal here and not for a robot.
    first, second = robots[0].sent[0]["regions"]
    assert json.dumps(first["params"], sort_keys=True) == json.dumps(sent, sort_keys=True)
    assert second["params"] == robot


@pytest.mark.asyncio
@pytest.mark.parametrize(("how", "says"), [
    (CommandParams(suction_level=3, edge_only=1), "does not take edge_only, suction_level"),
    (CommandParams(two_pass=True, no_auto_passes=False), "counts only with no_auto_passes=True"),
    (CommandParams(operating_mode=3), r"operating_mode=3 is none of OperatingMode: VACUUM \(2\)"),
    (CommandParams(operating_mode=True), "operating_mode=True"),
    (CommandParams(pad_wetness=PadWetnessParam(pad_plate=2)), "disposable=..., reusable=..."),
    (CommandParams(pad_wetness=PadWetnessParam()), "disposable=..., reusable=..."),
    (CommandParams(two_pass=1), "two_pass takes True or False, not 1"),  # type: ignore[arg-type]
    (CommandParams(gentle_mode=2), "gentle_mode takes 1 or 0, not 2"),
    (CommandParams(scrub=5), "scrub takes 1 or 0, not 5"),
])
async def test_what_a_classic_robot_does_not_take_sends_nothing(
    upstairs: Any, robots: list[_Robot], how: CommandParams, says: str  # noqa: F811
) -> None:
    await upstairs.use_local(ADDRESS)

    with pytest.raises(InvalidArgumentError, match=says):
        await upstairs.clean_rooms(["Kuchnia"], params=how)
    with pytest.raises(InvalidArgumentError, match="2 entries for 1 rooms"):
        await upstairs.clean_rooms(["Kuchnia"], params=[None, None])

    assert [one for robot in robots for one in robot.sent] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("able", "cannot"), [
    # Recorded: a Braava m6, an i7, a j7. SYNTHETIC: a Combo with both bits, one without numbers.
    (4, {"VACUUM", "VACUUM_AND_MOP", "VACUUM_THEN_MOP"}),
    (2, {"MOP", "VACUUM_AND_MOP", "VACUUM_THEN_MOP"}),
    (10, {"MOP", "VACUUM_AND_MOP", "VACUUM_THEN_MOP"}),
    (6, set()), (0, set()), (None, set()),
])
async def test_a_mode_that_the_robot_does_not_have_is_refused(
    upstairs: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch,  # noqa: F811
    able: int | None, cannot: set[str],
) -> None:
    """It would do something else: vacuum where it was told to mop."""
    monkeypatch.setattr(_Robot, "first", {
        key: value for key, value in _STATE.items() if key != "cap"})
    await upstairs.use_local(ADDRESS)
    await upstairs.get_current_state()
    cap = {"pmaps": 5} if able is None else {"pmaps": 5, "oMode": able}
    # Later than the rest: until then it is not known what the robot can do.
    asyncio.get_running_loop().call_later(0.1, robots[0].report, {"cap": cap})
    refused = set()

    for mode in OperatingMode:
        try:
            await upstairs.clean_rooms(["Kuchnia"], params=CommandParams(operating_mode=mode))
        except NotSupportedError as err:
            assert f"cannot {mode.name.lower().replace('_', ' ')}" in str(err)
            refused.add(mode.name)

    assert refused == cannot
    assert len(robots[0].sent) == len(OperatingMode) - len(cannot)


def test_the_number_of_a_command_says_its_mode() -> None:
    assert [OperatingMode.of(one).name for one in (2, 4, 6, 32, 512)] == [
        "VACUUM", "MOP", "VACUUM_AND_MOP", "VACUUM_AND_MOP", "VACUUM_THEN_MOP"]
    with pytest.raises(ValueError, match="3 is not a valid OperatingMode"):
        OperatingMode.of(3)
