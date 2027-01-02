"""The settings of a Classic robot on the local network.

roombapy's real client runs, as in test_classic_local.py. The state is the recorded one of a
980. That half a pair gets no answer was seen on an i3 (Roomba+, docs/development/controls.md);
the keys of other models are from recorded states of them."""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from pathlib import Path
from typing import Any, cast

import pytest
import pytest_asyncio
from roombapy import RoombaConnectionError

from roombapy_prime import (
    ErrorReason,
    CommandError,
    Home,
    InvalidArgumentError,
    NotSupportedError,
    ShadowConnectionError,
    _classic_local,
)
from roombapy_prime._classic_settings import _KEYS
from roombapy_prime.models import ClassicSettingsChanges, PadWetnessParam, RobotSettings
from roombapy_prime.models.robot_settings import SETTING_CHOICES
from roombapy_prime.tests.test_classic_local import ADDRESS, _Robot, _STATE
from roombapy_prime.tests.test_classic_local import robots as robots  # noqa: F401 - a fixture
from roombapy_prime.tests.test_classic_local import upstairs as upstairs  # noqa: F401
from roombapy_prime.tests.test_home import home as home  # noqa: F401 - a fixture

_FIXTURES = Path(__file__).parent / "fixtures"
_PAIRS = ({"noAutoPasses", "twoPass"}, {"carpetBoost", "vacHigh"})


class _SettingsRobot(_Robot):
    """Takes settings as the i3 did: half a pair is dropped without a word."""

    written: list[dict[str, Any]] = []
    deaf = False
    #: Seconds until it reports a change.
    echo = 0.0

    async def _publish(self, topic: str, payload: str) -> None:
        if topic != "delta":
            return await super()._publish(topic, payload)
        if not self._connected:
            raise RoombaConnectionError("gone")
        state = json.loads(payload)["state"]
        self.written.append(state)
        if not self.deaf and not any(len(pair & set(state)) == 1 for pair in _PAIRS):
            asyncio.get_running_loop().call_later(self.echo, self.report, state)


@pytest_asyncio.fixture
async def classic(
    upstairs: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811 - the fixture
) -> AsyncGenerator[Any, None]:
    monkeypatch.setattr("roombapy.RoombaClient", _SettingsRobot)
    monkeypatch.setattr(_SettingsRobot, "written", [])
    monkeypatch.setattr(_classic_local, "_SILENCE", 0.02)
    await upstairs.use_local(ADDRESS)
    yield upstairs


@pytest.mark.asyncio
async def test_the_settings_are_read_also_those_that_come_late(classic: Any) -> None:
    settings = await classic.get_current_settings()

    assert (settings.passes, settings.suction_mode) == ("auto", "carpet")
    assert (settings.stop_when_bin_full, settings.clean_edges, settings.schedules_on_hold) == (
        False, True, False)
    assert settings.timezone == "Europe/Berlin"
    # What a 980 does not have is None, and not off.
    assert (settings.child_lock, settings.gentle_mode, settings.lane_overlap) == (None, None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize(("changes", "sent"), [
    ({"stop_when_bin_full": True}, {"binPause": True}),
    ({"clean_edges": False}, {"openOnly": True}),
    ({"passes": "one"}, {"noAutoPasses": True, "twoPass": False}),
    ({"passes": "two"}, {"noAutoPasses": True, "twoPass": True}),
    ({"passes": "auto"}, {"noAutoPasses": False, "twoPass": False}),
    ({"suction_mode": "normal"}, {"carpetBoost": False, "vacHigh": False}),
    ({"suction_mode": "carpet"}, {"carpetBoost": True, "vacHigh": False}),
    ({"suction_mode": "high"}, {"carpetBoost": False, "vacHigh": True}),
    ({"passes": "two", "schedules_on_hold": True},
     {"noAutoPasses": True, "twoPass": True, "schedHold": True}),
])
async def test_a_change_goes_out_in_one_message_and_pairs_together(
    classic: Any, changes: dict[str, Any], sent: dict[str, Any]
) -> None:
    settings = await classic.change_settings(wait=1, **changes)

    assert _SettingsRobot.written == [sent]
    assert {name: getattr(settings, name) for name in changes} == changes


@pytest.mark.asyncio
@pytest.mark.parametrize(("has", "changes", "sent"), [
    ({"gentle": 1}, {"gentle_mode": False}, {"gentle": 0}),
    ({"gentleMode": False}, {"gentle_mode": True}, {"gentleMode": True}),
    ({"padWetness": {"disposable": 1, "reusable": 2, "padPlate": 0}},
     {"pad_wetness": PadWetnessParam(disposable=2)},
     {"padWetness": {"disposable": 2, "reusable": 2}}),
    ({"padWetness": {"disposable": 0, "reusable": 2}}, {"mop_wetness": "wet"},
     {"padWetness": {"disposable": 3, "reusable": 3}}),
    ({"padWetness": {"padPlate": 2}}, {"mop_wetness": "damp"}, {"padWetness": {"padPlate": 1}}),
    ({"padWetness": {"disposable": 0, "reusable": 2}}, {"pad_wetness": PadWetnessParam(reusable=3)},
     {"padWetness": {"disposable": 0, "reusable": 3}}),
    # A Combo Essential has only this one.
    ({"padWetness": {"padPlate": 2}}, {"pad_wetness": PadWetnessParam(pad_plate=1)},
     {"padWetness": {"padPlate": 1}}),
    # As a j7 and a j9 report it.
    ({"openOnly": None}, {"clean_edges": False}, {"openOnly": True}),
    ({"odoaMode": 0}, {"obstacle_avoidance": "docks_only"}, {"odoaMode": 1}),
    ({"chrgLrPtrn": 0}, {"charge_light": "off"}, {"chrgLrPtrn": 2}),
])
async def test_what_models_call_differently_goes_out_as_this_one_says_it(
    classic: Any, monkeypatch: pytest.MonkeyPatch,
    has: dict[str, Any], changes: dict[str, Any], sent: dict[str, Any],
) -> None:
    monkeypatch.setattr(_Robot, "first", {**_STATE, **has})

    settings = await classic.change_settings(wait=1, **changes)

    # As text, for 0 and False are equal here and not for a robot.
    assert json.dumps(_SettingsRobot.written) == json.dumps([sent])
    assert settings == await classic.get_current_settings()


@pytest.mark.asyncio
@pytest.mark.parametrize(("changes", "error", "says"), [
    ({}, InvalidArgumentError, "No setting"),
    ({"suction_level": 3}, InvalidArgumentError, "'suction_level' .* These can: charge_light"),
    ({"stop_when_bin_full": None}, InvalidArgumentError, "stop_when_bin_full=None"),
    ({"clean_edges": "yes"}, InvalidArgumentError, "clean_edges takes True or False, not 'yes'"),
    ({"lane_overlap": True}, InvalidArgumentError, "lane_overlap takes a whole number"),
    ({"mop_wetness": 2}, InvalidArgumentError, "takes 'damp', 'moderate' or 'wet', not 2"),
    ({"passes": "three"}, InvalidArgumentError, "passes takes 'auto', 'one' or 'two', not 'three'"),
    ({"passes": 2}, InvalidArgumentError, "passes takes 'auto', 'one' or 'two', not 2"),
    ({"suction_mode": ["high"]}, InvalidArgumentError, "suction_mode takes 'normal'"),
    ({"two_pass": True}, InvalidArgumentError, "'two_pass' .*; that is passes here"),
    ({"child_lock": True}, NotSupportedError, "does not report child_lock"),
    ({"gentle_mode": True}, NotSupportedError, "does not report gentle_mode"),
])
async def test_what_cannot_be_changed_is_refused_and_nothing_is_sent(
    classic: Any, changes: dict[str, Any], error: type[Exception], says: str
) -> None:
    with pytest.raises(error, match=says):
        await classic.change_settings(**changes)

    assert _SettingsRobot.written == []


@pytest.mark.asyncio
@pytest.mark.parametrize("wrong", [PadWetnessParam(pad_plate=2), PadWetnessParam()])
async def test_the_wetness_is_for_the_pads_of_a_classic_robot(
    classic: Any, monkeypatch: pytest.MonkeyPatch, wrong: Any
) -> None:
    monkeypatch.setattr(_Robot, "first", {**_STATE, "padWetness": {"disposable": 1, "reusable": 1}})

    with pytest.raises(InvalidArgumentError, match="disposable=..., reusable=..."):
        await classic.change_settings(pad_wetness=wrong)


@pytest.mark.asyncio
async def test_a_robot_that_lacks_half_of_a_setting_does_not_have_it(
    classic: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        _Robot, "first", {key: value for key, value in _STATE.items() if key != "twoPass"})

    with pytest.raises(NotSupportedError, match="does not report passes"):
        await classic.change_settings(passes="one")


@pytest.mark.asyncio
async def test_changes_right_after_each_other_all_last(
    classic: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An i3 took 0.65 s to report a change, and the second message carries the other pad."""
    monkeypatch.setattr(_Robot, "first", {**_STATE, "padWetness": {"disposable": 1, "reusable": 1}})
    monkeypatch.setattr(_SettingsRobot, "echo", 0.05)

    await classic.change_settings(passes="two")
    await classic.change_settings(passes="one")
    await asyncio.gather(
        classic.change_settings(pad_wetness=PadWetnessParam(disposable=3), wait=1),
        classic.change_settings(pad_wetness=PadWetnessParam(reusable=3), wait=1))

    settings = await classic.get_current_settings()
    assert settings.passes == "one"
    assert settings.pad_wetness == PadWetnessParam(disposable=3, reusable=3)


@pytest.mark.asyncio
async def test_a_change_that_was_dropped_does_not_hold_up_the_next_for_long(
    classic: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_classic_local, "_ECHO_TIMEOUT", 0.05)
    monkeypatch.setattr(_SettingsRobot, "deaf", True)
    await classic.change_settings(passes="two")
    monkeypatch.setattr(_SettingsRobot, "deaf", False)

    async with asyncio.timeout(1):
        settings = await classic.change_settings(suction_mode="high", wait=1)

    assert (settings.passes, settings.suction_mode) == ("auto", "high")


@pytest.mark.asyncio
async def test_a_connection_that_breaks_off_is_not_the_end_of_what_the_robot_says(
    classic: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """Otherwise a setting would be reported as missing for good."""
    part = {key: _STATE[key] for key in ("batPct", "cleanMissionStatus")}
    monkeypatch.setattr(_Robot, "first", part)
    monkeypatch.setattr(_classic_local, "_SILENCE", 0.1)
    reading = asyncio.ensure_future(classic.get_current_settings())
    await asyncio.sleep(0.05)
    robots[0]._connected = False
    await robots[0]._notify_state(connected=False, error="gone")

    with pytest.raises(ShadowConnectionError, match="broke off"):
        await reading

    robots[0]._connected = True
    await robots[0]._notify_state(connected=True, error=None)
    robots[0].report(_STATE)
    assert await classic.change_settings(stop_when_bin_full=True, wait=1)


@pytest.mark.asyncio
async def test_a_robot_that_never_falls_silent_is_read_all_the_same(
    classic: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """It speaks at every turn of the event loop, so also in the one in which the time is up."""
    monkeypatch.setattr(_classic_local, "_KEYS_TIMEOUT", 0.1)
    clock = asyncio.get_running_loop().time
    falls_silent = clock() + 3

    async def talk() -> None:
        while clock() < falls_silent:
            await asyncio.sleep(0)
            for robot in robots:
                robot.report({"signal": {"rssi": -50}})

    talking = asyncio.ensure_future(talk())
    settings = await classic.get_current_settings()

    assert settings.stop_when_bin_full is False
    assert not talking.done()
    talking.cancel()


@pytest.mark.asyncio
async def test_a_change_that_the_robot_drops_is_an_error_only_with_wait(
    classic: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_SettingsRobot, "deaf", True)

    assert await classic.change_settings(stop_when_bin_full=True) is None
    with pytest.raises(CommandError, match="within 0.05 s: stop_when_bin_full") as caught:
        await classic.change_settings(wait=0.05, stop_when_bin_full=True, clean_edges=False)
    assert caught.value.reason is ErrorReason.ROBOT_DID_NOT_REACT
    with pytest.raises(InvalidArgumentError):
        await classic.change_settings(wait="30", stop_when_bin_full=True)


@pytest.mark.asyncio
async def test_a_change_during_a_lost_connection_is_an_error(
    classic: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    await classic.get_current_settings()

    async def gone(*_args: object) -> None:
        raise RoombaConnectionError("gone")

    monkeypatch.setattr(robots[0], "_publish", gone)
    with pytest.raises(ShadowConnectionError, match="Try again") as caught:
        await classic.change_settings(stop_when_bin_full=True)
    assert caught.value.reason is ErrorReason.PUBLISH_NOT_DELIVERED


@pytest.mark.asyncio
async def test_a_watch_has_the_settings_now_and_after_each_change(
    classic: Any, robots: list[_Robot]  # noqa: F811
) -> None:
    async with aclosing(classic.watch_current_settings()) as reports:
        first: RobotSettings = await anext(reports)
        robots[0].report({"batPct": 50})
        robots[0].report({"ecoCharge": True})
        second = await asyncio.wait_for(anext(reports), 1)

    assert (first.eco_charge, second.eco_charge) == (False, True)


@pytest.mark.asyncio
async def test_a_home_that_closes_ends_the_first_reading(
    classic: Any, home: Home, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    monkeypatch.setattr(_classic_local, "_SILENCE", 60)
    reading = asyncio.ensure_future(classic.get_current_settings())
    await asyncio.sleep(0.1)

    await home.close()

    with pytest.raises(ShadowConnectionError) as caught:
        await asyncio.wait_for(reading, 1)
    assert caught.value.reason is ErrorReason.NOT_CONNECTED


_CHOICES = {"passes", "suction_mode", "obstacle_avoidance", "charge_light"}


def _all_keys() -> set[str]:
    return {*_KEYS.values(), "openOnly", *(
        key for name in _CHOICES for sent in SETTING_CHOICES[name].values() for key in sent)}


def test_the_keys_are_those_of_a_recorded_robot() -> None:
    """Recorded on an i7 and a 980. Roomba+ writes the two that neither of them has."""
    recorded = json.loads((_FIXTURES / "shadow_get_rw_settings_smart_tier.json").read_text())

    assert _all_keys() - {*_STATE, *recorded["state"]["reported"]} == {"odoaMode", "rankOverlap"}


def test_each_setting_is_read_where_it_is_written() -> None:
    """Two tables that have to agree: with another key the change would never be seen."""
    assert set(ClassicSettingsChanges.__annotations__) == {
        *_KEYS, *_CHOICES, "clean_edges", "gentle_mode", "mop_wetness", "pad_wetness"}
    for name, key in _KEYS.items():
        assert getattr(RobotSettings.from_json({key: 1}), name) == 1, name
    for name, choices in SETTING_CHOICES.items():
        for choice, sent in choices.items():
            assert getattr(RobotSettings.from_json(dict(sent)), name) is choice
    assert RobotSettings.from_json({"openOnly": True}).clean_edges is False


def test_what_is_not_known_of_a_setting_is_not_guessed() -> None:
    nothing = RobotSettings.from_json({})
    assert (nothing.passes, nothing.suction_mode, nothing.clean_edges, nothing.charge_light) == (
        None, None, None, None)
    assert RobotSettings.from_json({"noAutoPasses": True}).passes is None
    assert RobotSettings.from_json({"carpetBoost": False}).suction_mode is None
    new = RobotSettings.from_json({"odoaMode": 7, "chrgLrPtrn": True})
    assert (new.obstacle_avoidance, new.charge_light) == (7, True)


@pytest.mark.parametrize(("sent", "gentle"), [
    ({"gentle": 1}, True), ({"gentleMode": False}, False), ({"gentle": 0, "gentleMode": 1}, True),
    ({}, None), ({"gentle": "on"}, None),
])
def test_the_gentle_mode_has_two_names(sent: dict[str, Any], gentle: bool | None) -> None:
    assert RobotSettings.from_json(cast(dict[str, Any], sent)).gentle_mode is gentle
