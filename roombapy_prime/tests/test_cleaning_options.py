"""How to clean a room, on a Classic and on a Prime robot.

Classic: the keys are those that the app and Roomba+ sent in recordings of a j7 and a Braava
m6; `gentleMode` from a schedule of a j7+, `swScrub` and `padWetness` as Roomba+ sends them.
Prime: the keys of `RegionParamsDTO` in `vendor_reference.json`, the numbers from recordings."""
from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from roombapy_prime import (
    ErrorReason,
    InvalidArgumentError,
    NotSupportedError,
    RobotLoginEntry,
)
from roombapy_prime.auth import RobotCapabilities
from roombapy_prime.models import CleaningOptions, CommandParams, OperatingMode
from roombapy_prime.tests.test_classic_local import _STATE, ADDRESS, _Robot
from roombapy_prime.tests.test_classic_local import robots as robots  # noqa: F401 - a fixture
from roombapy_prime.tests.test_classic_local import upstairs as upstairs  # noqa: F401
from roombapy_prime.tests.test_commands import _account_has, _home
from roombapy_prime.tests.test_commands import fake as fake  # noqa: F401 - a fixture
from roombapy_prime.tests.test_home import home as home  # noqa: F401 - a fixture

_AUTO = {"noAutoPasses": False, "twoPass": False}
_ONE = {"noAutoPasses": True, "twoPass": False}
_TWO = {"noAutoPasses": True, "twoPass": True}


def _reports(monkeypatch: pytest.MonkeyPatch, **more: Any) -> None:
    monkeypatch.setattr(_Robot, "first", {**_STATE, **more})


@pytest.mark.asyncio
@pytest.mark.parametrize(("how", "robot", "sent"), [
    (CleaningOptions(), _TWO, _TWO),
    (CleaningOptions(passes="two"), _AUTO, _TWO),
    (CleaningOptions(passes="one"), _AUTO, _ONE),
    (CleaningOptions(passes="auto"), _TWO, _AUTO),
    (CleaningOptions(mode="mop"), _AUTO, {**_AUTO, "operatingMode": 4}),
    # The app sends 6 to a Classic robot, 32 to a Prime robot.
    (CleaningOptions(mode=OperatingMode.VACUUM_AND_MOP), _AUTO, {**_AUTO, "operatingMode": 6}),
    (CleaningOptions(mode="vacuum_then_mop"), _AUTO, {**_AUTO, "operatingMode": 512}),
    (CleaningOptions(scrub=True, mop_wetness="wet"), _AUTO,
     {**_AUTO, "swScrub": 1, "padWetness": {"disposable": 3, "reusable": 3}}),
    (CleaningOptions(mop_wetness="damp"), _AUTO,
     {**_AUTO, "padWetness": {"disposable": 1, "reusable": 1}}),
    (CleaningOptions(gentle_mode=True), _ONE, {**_ONE, "gentleMode": 1}),
    (CleaningOptions(gentle_mode=False, scrub=False), _ONE,
     {**_ONE, "gentleMode": 0, "swScrub": 0}),
])
async def test_how_to_clean_goes_out_with_each_room(
    upstairs: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch,  # noqa: F811
    how: CleaningOptions, robot: dict[str, bool], sent: dict[str, Any],
) -> None:
    _reports(monkeypatch, **robot)
    await upstairs.use_local(ADDRESS)

    await upstairs.clean_rooms(["Kuchnia", "Salon"], options=[how, None])

    # As text, for 0 and False are equal here and not for a robot.
    first, second = robots[0].sent[0]["regions"]
    assert json.dumps(first["params"], sort_keys=True) == json.dumps(sent, sort_keys=True)
    assert second["params"] == robot


@pytest.mark.asyncio
@pytest.mark.parametrize(("how", "sent"), [
    (CleaningOptions(mode="vacuum", passes="one"), {"operatingMode": 2, "twoPass": False}),
    (CleaningOptions(mode="vacuum_and_mop", suction_power="high"),
     {"operatingMode": 32, "suctionLevel": 3}),
    (CleaningOptions(mode="mop", passes="two", scrub=True),
     {"operatingMode": 4, "twoPass": True, "swScrub": 1}),
    (CleaningOptions(mode="vacuum_then_mop", suction_power="low", mop_wetness="moderate"),
     {"operatingMode": 512, "suctionLevel": 1,
      "padWetness": {"disposable": 1, "reusable": 1, "padPlate": 2}}),
    (CleaningOptions(suction_power="turbo", scrub=False), {"suctionLevel": 4, "swScrub": 0}),
    (CleaningOptions(), None),
])
async def test_a_prime_robot_gets_its_own_numbers(
    fake: Any, how: CleaningOptions, sent: dict[str, Any] | None,  # noqa: F811
) -> None:
    _account_has(fake, _home())

    await fake.robot.clean_rooms(["Kitchen", "Sofa"], options=[how, None])

    first, second = fake.commands[0]["regions"]
    assert json.dumps(first.get("params"), sort_keys=True) == json.dumps(sent, sort_keys=True)
    assert "params" not in second


@pytest.mark.asyncio
@pytest.mark.parametrize(("how", "says"), [
    (CleaningOptions(passes="auto"), 'takes passes="one" or "two" for a room'),
    (CleaningOptions(gentle_mode=True), 'no gentle_mode. suction_power="low"'),
])
async def test_what_only_a_classic_robot_has_is_not_sent_to_a_prime_robot(
    fake: Any, how: CleaningOptions, says: str,  # noqa: F811
) -> None:
    _account_has(fake, _home())

    with pytest.raises(NotSupportedError, match=says):
        await fake.robot.clean_rooms(["Kitchen"], options=how)

    assert fake.commands == []


@pytest.mark.asyncio
async def test_what_only_a_prime_robot_has_is_not_sent_to_a_classic_robot(
    upstairs: Any, robots: list[_Robot],  # noqa: F811
) -> None:
    await upstairs.use_local(ADDRESS)

    with pytest.raises(NotSupportedError, match="no suction_power. .* gentle_mode=True"):
        await upstairs.clean_rooms(["Kuchnia"], options=CleaningOptions(suction_power="high"))
    with pytest.raises(InvalidArgumentError, match="2 entries for 1 rooms"):
        await upstairs.clean_rooms(["Kuchnia"], options=[None, None])

    assert [one for robot in robots for one in robot.sent] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("options", "says"), [
    ("mop", 'options is a CleaningOptions, such as CleaningOptions\\(mode="mop"\\)'),
    (OperatingMode.MOP, "options is a CleaningOptions"),
    ({"mode": "mop"}, "options is a CleaningOptions"),
    (["mop"], "options is a CleaningOptions"),
    (CommandParams(operating_mode=4), "options is a CleaningOptions"),
    (CleaningOptions(mode="sweep"),  # type: ignore[arg-type]
     "mode takes 'vacuum', 'mop', 'vacuum_and_mop' or 'vacuum_then_mop', not 'sweep'"),
    (CleaningOptions(mode=4), "mode takes .*, not 4"),  # type: ignore[arg-type]
    (CleaningOptions(passes=2), "passes takes 'auto', 'one' or 'two', not 2"),  # type: ignore[arg-type]
    (CleaningOptions(suction_power="max"), "suction_power takes"),  # type: ignore[arg-type]
    (CleaningOptions(mop_wetness=2), "mop_wetness takes"),  # type: ignore[arg-type]
    (CleaningOptions(scrub=1), "scrub takes True or False, not 1"),  # type: ignore[arg-type]
    (CleaningOptions(gentle_mode="on"), "gentle_mode takes True or False"),  # type: ignore[arg-type]
])
async def test_options_that_no_robot_takes_are_refused(
    fake: Any, options: Any, says: str,  # noqa: F811
) -> None:
    _account_has(fake, _home())

    with pytest.raises(InvalidArgumentError, match=says) as caught:
        await fake.robot.clean_rooms(["Kitchen"], options=options)

    assert caught.value.reason is ErrorReason.INVALID_ARGUMENT
    assert fake.commands == []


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
            await upstairs.clean_rooms(["Kuchnia"], options=CleaningOptions(mode=mode))
        except NotSupportedError as err:
            assert f"cannot {mode.name.lower().replace('_', ' ')}" in str(err)
            refused.add(mode.name)

    assert refused == cannot
    assert len(robots[0].sent) == len(OperatingMode) - len(cannot)


@pytest.mark.asyncio
@pytest.mark.parametrize(("able", "modes"), [
    # Recorded: a Combo of the Prime kind, a Braava m6, an i7, a j7, a Combo Essential, a 980.
    (550, ["vacuum", "mop", "vacuum_and_mop", "vacuum_then_mop"]),
    (4, ["mop"]), (2, ["vacuum"]), (10, ["vacuum"]), (32, ["vacuum_and_mop"]), (None, None),
    # SYNTHETIC
    (0, None), ("2", None), (True, None),
])
async def test_the_modes_to_choose_from_are_those_that_are_taken(
    fake: Any, able: Any, modes: list[str] | None  # noqa: F811
) -> None:
    _account_has(fake, _home())
    fake.robot._own_entry = RobotLoginEntry(sku="G185020", cap=RobotCapabilities(o_mode=able))

    assert fake.robot.supported_modes == modes

    for mode in OperatingMode:
        if modes is None or mode in modes:
            await fake.robot.clean_rooms(["Kitchen"], options=CleaningOptions(mode=mode))
        else:
            with pytest.raises(NotSupportedError, match=f"cannot {mode.replace('_', ' ')}"):
                await fake.robot.clean_rooms(["Kitchen"], options=CleaningOptions(mode=mode))
    assert len(fake.commands) == (4 if modes is None else len(modes))
