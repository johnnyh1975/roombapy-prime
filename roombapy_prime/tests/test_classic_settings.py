"""The settings of a Classic robot on the local network.

roombapy's real client runs, as in test_classic_local.py. The state is the recorded one of a
980. That half a pair gets no answer was seen on an i3 (Roomba+, docs/development/controls.md);
the keys of other models are from recorded states of them."""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Any, cast

import pytest
import pytest_asyncio
from roombapy import RoombaConnectionError

from roombapy_prime import (
    CloudErrorReason,
    CommandError,
    Home,
    InvalidArgumentError,
    NotSupportedError,
    ShadowConnectionError,
    _classic_local,
)
from roombapy_prime._classic_settings import _KEYS
from roombapy_prime.models import ClassicSettingsChanges, PadWetnessParam, RobotSettings
from roombapy_prime.tests.test_classic_local import ADDRESS, _Robot, _STATE
from roombapy_prime.tests.test_classic_local import robots as robots  # noqa: F401 - a fixture
from roombapy_prime.tests.test_classic_local import upstairs as upstairs  # noqa: F401
from roombapy_prime.tests.test_home import home as home  # noqa: F401 - a fixture

_PAIRS = ({"noAutoPasses", "twoPass"}, {"carpetBoost", "vacHigh"})


class _SettingsRobot(_Robot):
    """Takes settings as the i3 did: half a pair is dropped without a word."""

    written: list[dict[str, Any]] = []
    deaf = False

    async def _publish(self, topic: str, payload: str) -> None:
        if topic != "delta":
            return await super()._publish(topic, payload)
        if not self._connected:
            raise RoombaConnectionError("gone")
        state = json.loads(payload)["state"]
        self.written.append(state)
        if not self.deaf and not any(len(pair & set(state)) == 1 for pair in _PAIRS):
            asyncio.get_running_loop().call_soon(self.report, state)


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

    assert (settings.no_auto_passes, settings.carpet_boost, settings.vac_high) == (False, True, False)
    assert (settings.bin_pause, settings.open_only, settings.sched_hold) == (False, False, False)
    assert settings.timezone == "Europe/Berlin"
    # What a 980 does not have is None, and not off.
    assert (settings.child_lock, settings.gentle, settings.rank_overlap) == (None, None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize(("changes", "sent"), [
    ({"bin_pause": True}, {"binPause": True}),
    ({"two_pass": True}, {"twoPass": True, "noAutoPasses": False}),
    ({"no_auto_passes": True, "two_pass": True}, {"twoPass": True, "noAutoPasses": True}),
    ({"vac_high": True, "carpet_boost": False}, {"vacHigh": True, "carpetBoost": False}),
    ({"vac_high": True}, {"vacHigh": True, "carpetBoost": True}),
])
async def test_a_change_goes_out_in_one_message_and_pairs_together(
    classic: Any, changes: dict[str, Any], sent: dict[str, Any]
) -> None:
    settings = await classic.change_settings(wait=1, **changes)

    assert _SettingsRobot.written == [sent]
    assert {name: getattr(settings, name) for name in changes} == changes


@pytest.mark.asyncio
@pytest.mark.parametrize(("has", "changes", "sent"), [
    ({"gentle": 1}, {"gentle": False}, {"gentle": 0}),
    ({"gentleMode": False}, {"gentle": True}, {"gentleMode": True}),
    ({"padWetness": {"disposable": 1, "reusable": 2, "padPlate": 0}},
     {"pad_wetness": PadWetnessParam(disposable=2)},
     {"padWetness": {"disposable": 2, "reusable": 2}}),
])
async def test_what_models_call_differently_goes_out_as_this_one_says_it(
    classic: Any, monkeypatch: pytest.MonkeyPatch,
    has: dict[str, Any], changes: dict[str, Any], sent: dict[str, Any],
) -> None:
    monkeypatch.setattr(_Robot, "first", {**_STATE, **has})

    settings = await classic.change_settings(wait=1, **changes)

    assert _SettingsRobot.written == [sent]
    assert settings == await classic.get_current_settings()


@pytest.mark.asyncio
@pytest.mark.parametrize(("changes", "error", "says"), [
    ({}, InvalidArgumentError, "No setting"),
    ({"suction_level": 3}, InvalidArgumentError, "'suction_level' .* These can: bin_pause"),
    ({"bin_pause": None}, InvalidArgumentError, "bin_pause=None"),
    ({"child_lock": True}, NotSupportedError, "does not report child_lock"),
    ({"gentle": True}, NotSupportedError, "does not report gentle"),
])
async def test_what_cannot_be_changed_is_refused_and_nothing_is_sent(
    classic: Any, changes: dict[str, Any], error: type[Exception], says: str
) -> None:
    with pytest.raises(error, match=says):
        await classic.change_settings(**changes)

    assert _SettingsRobot.written == []


@pytest.mark.asyncio
@pytest.mark.parametrize("wrong", [
    PadWetnessParam(pad_plate=2), PadWetnessParam(), 2])
async def test_the_wetness_is_for_the_pads_of_a_classic_robot(
    classic: Any, monkeypatch: pytest.MonkeyPatch, wrong: Any
) -> None:
    monkeypatch.setattr(_Robot, "first", {**_STATE, "padWetness": {"disposable": 1, "reusable": 1}})

    with pytest.raises(InvalidArgumentError, match="disposable=..., reusable=..."):
        await classic.change_settings(pad_wetness=wrong)


@pytest.mark.asyncio
async def test_half_a_pair_without_the_other_is_refused(
    classic: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        _Robot, "first", {key: value for key, value in _STATE.items() if key != "twoPass"})

    with pytest.raises(NotSupportedError, match="only together with twoPass"):
        await classic.change_settings(no_auto_passes=True)


@pytest.mark.asyncio
async def test_a_change_that_the_robot_drops_is_an_error_only_with_wait(
    classic: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_SettingsRobot, "deaf", True)

    assert await classic.change_settings(bin_pause=True) is None
    with pytest.raises(CommandError, match="within 0.05 s: bin_pause") as caught:
        await classic.change_settings(wait=0.05, bin_pause=True, open_only=False)
    assert caught.value.reason is CloudErrorReason.ROBOT_DID_NOT_REACT
    with pytest.raises(InvalidArgumentError):
        await classic.change_settings(wait="30", bin_pause=True)


@pytest.mark.asyncio
async def test_a_change_during_a_lost_connection_is_an_error(
    classic: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    await classic.get_current_settings()

    async def gone(*_args: object) -> None:
        raise RoombaConnectionError("gone")

    monkeypatch.setattr(robots[0], "_publish", gone)
    with pytest.raises(ShadowConnectionError, match="Try again") as caught:
        await classic.change_settings(bin_pause=True)
    assert caught.value.reason is CloudErrorReason.PUBLISH_NOT_DELIVERED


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
    assert caught.value.reason is CloudErrorReason.NOT_CONNECTED


def test_each_setting_is_read_where_it_is_written() -> None:
    """Two tables that have to agree: with another key the change would never be seen."""
    names = set(ClassicSettingsChanges.__annotations__)
    assert names == {*_KEYS, "gentle", "pad_wetness"}
    for name, key in _KEYS.items():
        assert getattr(RobotSettings.from_json({key: 1}), name) == 1, name


@pytest.mark.parametrize(("sent", "gentle"), [
    ({"gentle": 1}, True), ({"gentleMode": False}, False), ({"gentle": 0, "gentleMode": 1}, False),
    ({}, None), ({"gentle": "on"}, None),
])
def test_the_gentle_mode_has_two_names(sent: dict[str, Any], gentle: bool | None) -> None:
    assert RobotSettings.from_json(cast(dict[str, Any], sent)).gentle is gentle
