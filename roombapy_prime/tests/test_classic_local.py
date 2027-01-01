"""A Classic robot of a home on the local network.

roombapy's real client runs, without its socket: `_Robot` takes what it sends and
answers. The first state and the map are recorded ones of a 980 and an i3+; the answers
to commands are SYNTHETIC, in the order Roomba+ has recorded on real robots.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import sys
from collections.abc import Iterator
from contextlib import aclosing
from typing import Any

import pytest
import roombapy
from roombapy import RoombaAuthError, RoombaClient, RoombaConnectionError

from roombapy_prime import (
    CloudErrorReason,
    CommandError,
    Home,
    HomeRoom,
    InvalidArgumentError,
    NotSupportedError,
    ShadowConnectionError,
    ShadowError,
    _classic_local,
    home as home_module,
)
from roombapy_prime.auth import RobotLoginEntry
from roombapy_prime.models import RobotActivity
from roombapy_prime.tests.test_home import (
    _ANSWERS as _CLOUD_ANSWERS,
    _FIXTURES,
    CLASSIC,
    home as home,  # noqa: F401 - a fixture
)

ADDRESS = "192.0.2.20"
_STATE = json.loads((_FIXTURES / "shadow_get_classic_ephemeral.json").read_text())["state"]["reported"]


def _mission(phase: str, cycle: str = "none", number: int = 432, **more: Any) -> dict[str, Any]:
    return {"cleanMissionStatus": {"phase": phase, "cycle": cycle, "nMssn": number, **more}}


_ANSWERS = {
    "start": _mission("run", "clean", 433), "pause": _mission("stop", "clean", 433),
    "resume": _mission("run", "clean", 433), "stop": _mission("stop"),
    "dock": _mission("hmUsrDock", "dock"),
}


class _Robot(RoombaClient):
    """A real client whose robot lives in this object."""

    made: list[_Robot] = []
    refuse: Exception | None = None
    first: dict[str, Any] = _STATE

    def __init__(self, *access: str) -> None:
        super().__init__(*access)
        self.sent: list[dict[str, Any]] = []
        self.answers = dict(_ANSWERS)
        self.made.append(self)

    async def connect(self) -> None:
        if self.refuse is not None:
            raise self.refuse
        await asyncio.sleep(0)
        self._connected = True
        # In several messages, as a robot sends it.
        loop = asyncio.get_running_loop()
        for delay, (key, value) in enumerate(self.first.items()):
            loop.call_later(0.0001 * delay, self.report, {key: value})

    def report(self, reported: dict[str, Any]) -> None:
        self._handle_message("update", json.dumps({"state": {"reported": reported}}).encode())

    async def _publish(self, _topic: str, payload: str) -> None:
        if not self._connected:
            raise RoombaConnectionError("gone")
        self.sent.append(json.loads(payload))
        answer = self.answers.get(self.sent[-1]["command"])
        if answer:
            asyncio.get_running_loop().call_soon(self.report, answer)

    @property
    def verbs(self) -> list[str]:
        return [one["command"] for one in self.sent]


@pytest.fixture(autouse=True)
def robots(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[_Robot]]:
    made: list[_Robot] = []
    monkeypatch.setattr(_Robot, "made", made)
    monkeypatch.setattr(roombapy, "RoombaClient", _Robot)
    yield made


@pytest.fixture
def otto(home: Home) -> Any:  # noqa: F811 - the fixture
    home.account._login_result.robots[CLASSIC] = RobotLoginEntry(
        name="Otto", sku="i355640", password="local")
    return home.robot("Otto")


@pytest.mark.asyncio
async def test_an_address_makes_a_classic_robot_controllable(
    home: Home, otto: Any, robots: list[_Robot]  # noqa: F811
) -> None:
    assert (otto.connection, home.robot("Rosie").connection) == (None, "cloud")
    with pytest.raises(NotSupportedError, match="use_local"):
        await otto.start()

    await otto.use_local(ADDRESS)
    assert (otto.connection, otto.can_control, robots) == ("local", True, [])

    states = await asyncio.gather(otto.get_current_state(), otto.get_current_state())
    assert [(one.bat_pct, one.activity) for one in states] == [(80, RobotActivity.DOCKED)] * 2
    (robot,) = robots
    assert (robot.address, robot.blid, robot.password) == (ADDRESS, CLASSIC, "local")

    await home.close()
    assert not robot.connected


@pytest.mark.asyncio
async def test_each_command_goes_out_and_waits_for_the_robot(
    otto: Any, robots: list[_Robot]
) -> None:
    await otto.use_local(ADDRESS)

    done = [
        (await getattr(otto, name)(wait=1)).activity
        for name in ("start", "pause", "resume", "stop", "dock")
    ]
    await otto.find()

    assert done == [
        RobotActivity.CLEANING, RobotActivity.PAUSED, RobotActivity.CLEANING,
        RobotActivity.STOPPED, RobotActivity.RETURNING]
    assert robots[0].verbs == ["start", "pause", "resume", "stop", "dock", "find"]
    assert robots[0].sent[0]["initiator"] == "localApp"


@pytest.mark.asyncio
@pytest.mark.parametrize(("pauses", "verbs"), [
    (True, ["pause", "dock"]), (False, ["pause", "stop", "dock"]),
])
async def test_a_cleaning_robot_is_paused_before_it_is_sent_home(
    otto: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch,
    pauses: bool, verbs: list[str],
) -> None:
    """As Roomba+ does it, and stopped when it does not pause."""
    monkeypatch.setattr(home_module, "_PAUSE_TIMEOUT", 0.02)
    await otto.use_local(ADDRESS)
    await otto.start(wait=1)
    robots[0].sent.clear()
    if not pauses:
        del robots[0].answers["pause"]

    await otto.dock()

    assert robots[0].verbs == verbs


@pytest.mark.asyncio
async def test_a_robot_that_does_nothing_is_an_error(otto: Any, robots: list[_Robot]) -> None:
    await otto.use_local(ADDRESS)
    await otto.get_current_state()
    robots[0].answers["start"] = _mission("charge", notReady=15)

    with pytest.raises(CommandError, match=r"not ready: 15 \(Low battery\)") as caught:
        await otto.start(wait=0.02)

    assert caught.value.reason is CloudErrorReason.ROBOT_DID_NOT_REACT


@pytest.mark.asyncio
async def test_errors_are_named_as_for_a_classic_robot(
    otto: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch,
) -> None:
    """2 is the main brush on a Prime robot."""
    monkeypatch.setattr(_Robot, "first", {
        "dock": {"known": True, "state": 353}, "batPct": 80,
        **_mission("stuck", error=2, notReady=15)})
    await otto.use_local(ADDRESS)

    state = await otto.get_current_state()

    status = state.clean_mission_status
    assert status.error_text["label"] == "Brushes need cleaning"
    assert status.not_ready_text["label"] == "Low battery"
    assert state.dock.error_text["label"] == "Bag full"


@pytest.mark.asyncio
async def test_rooms_go_out_as_the_app_sends_them(otto: Any, robots: list[_Robot]) -> None:
    """The keys are those of a j7 in a recording of Roomba+: map, version, type and passes."""
    await otto.use_local(ADDRESS)
    salon, *_ = await otto.get_rooms()

    await otto.clean_rooms(["Kuchnia", salon], ordered=True, wait=1)

    (sent,) = robots[0].sent
    one = (await otto._account.classic_rest().list_maps(CLASSIC))[0]
    passes = {"noAutoPasses": False, "twoPass": False}
    assert {key: sent[key] for key in sent if key != "time"} == {
        "command": "start", "initiator": "localApp", "ordered": 1,
        "pmap_id": one.map_id, "user_pmapv_id": one.map_version,
        "regions": [
            {"region_id": "4", "type": "rid", "params": passes},
            {"region_id": "1", "type": "rid", "params": passes},
        ],
    }
    for rooms in ([], "Salon", ["Garage"], [HomeRoom("1", "Salon", False, "other", None)]):
        with pytest.raises(InvalidArgumentError):
            await otto.clean_rooms(rooms)
    assert len(robots[0].sent) == 1


@pytest.mark.asyncio
async def test_a_zone_of_a_classic_robot_goes_out_as_one_and_is_waited_for(
    otto: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The map is SYNTHETIC: a zone and a room with the same id."""
    monkeypatch.setitem(_CLOUD_ANSWERS, f"/v1/{CLASSIC}/pmaps", [{
        "pmap_id": "M1", "user_pmapv_id": "V1", "active_pmapv_details": {
            "active_pmapv": {"pmap_id": "M1"}, "map_header": {"name": "Home"},
            "regions": [{"id": "5", "name": "Hall"}], "zones": [{"id": "5", "name": "Rug"}]},
    }])
    await otto.use_local(ADDRESS)
    hall, rug = await otto.get_rooms()
    assert (hall.is_zone, rug.is_zone) == (False, True)

    state = await otto.clean_rooms([rug], wait=1)

    assert state.activity is RobotActivity.CLEANING
    (region,) = robots[0].sent[0]["regions"]
    assert (region["region_id"], region["type"]) == ("5", "zid")


@pytest.mark.asyncio
async def test_a_robot_without_passes_gets_none(
    otto: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_classic_local, "_PASSES_TIMEOUT", 0.02)
    monkeypatch.setattr(_Robot, "first", {"batPct": 80, **_mission("charge"), "twoPass": True})
    await otto.use_local(ADDRESS)

    await otto.clean_rooms(["Salon"])

    assert robots[0].sent[0]["regions"] == [{"region_id": "1", "type": "rid"}]


def test_zones_alone_carry_no_version() -> None:
    """Roomba+: a robot takes them without one. SYNTHETIC."""
    from roombapy_prime.models import ClassicMap

    one = ClassicMap.from_json({
        "pmap_id": "M1", "user_pmapv_id": "V1",
        "active_pmapv_details": {
            "regions": [{"id": "5", "name": "Hall"}], "zones": [{"id": "5", "name": "Rug"}]},
    })
    def start(*rooms: str) -> dict[str, Any]:
        return _classic_local.classic_room_start(one, rooms, ordered=False, passes={})

    assert start("Rug") == {
        "ordered": 0, "pmap_id": "M1", "regions": [{"region_id": "5", "type": "zid"}]}
    assert start("Rug", "Hall")["user_pmapv_id"] == "V1"


@pytest.mark.asyncio
async def test_the_state_is_followed_and_each_one_stays_as_it_was(
    otto: Any, robots: list[_Robot]
) -> None:
    await otto.use_local(ADDRESS)
    async with aclosing(otto.watch_current_state()) as states:
        first = await anext(states)
        while first.tz is None:  # The first state is not complete yet.
            first = await anext(states)
        robots[0].report({"signal": {"rssi": -40}})  # Nothing that the state has.
        robots[0].report({"tz": {"ver": 99}, "batPct": 79})
        second = await anext(states)
        assert (first.bat_pct, second.bat_pct) == (80, 79)
        assert first.tz["ver"] == 31

        # A connection that ends for good is an error, not a silent end.
        await robots[0].disconnect()
        with pytest.raises(ShadowConnectionError) as caught:
            await anext(states)
    assert caught.value.reason is CloudErrorReason.NOT_CONNECTED


@pytest.mark.asyncio
async def test_a_classic_robot_is_online_while_it_answers_here(
    home: Home, otto: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    await otto.use_local(ADDRESS)
    monkeypatch.setattr(_Robot, "refuse", RoombaConnectionError("no"))
    assert await otto.is_online() is False
    monkeypatch.setattr(_Robot, "refuse", RoombaAuthError("no"))
    with pytest.raises(ShadowError):
        await otto.is_online()
    monkeypatch.setattr(_Robot, "refuse", None)
    assert await otto.is_online() is True

    robot = robots[-1]
    async with aclosing(otto.watch_online()) as changes:
        seen = [await anext(changes)]
        for connected in (False, True):
            # It waits before the connection changes, as a program does.
            change = asyncio.ensure_future(anext(changes))
            await asyncio.sleep(0.01)
            robot._connected = connected
            await robot._notify_state(connected=connected, error=None)
            seen.append(await asyncio.wait_for(change, 1))
    assert seen == [True, False, True]


@pytest.mark.asyncio
async def test_a_password_refused_later_ends_the_watch_and_is_tried_anew(
    otto: Any, robots: list[_Robot]
) -> None:
    await otto.use_local(ADDRESS)
    await otto.get_current_state()
    async with aclosing(otto.watch_current_state()) as states:
        await anext(states)
        robots[0].auth_error = RoombaAuthError("rejected")
        await robots[0]._notify_state(connected=False, error="rejected")
        with contextlib.suppress(StopAsyncIteration), pytest.raises(ShadowError) as caught:
            while True:
                await asyncio.wait_for(anext(states), 1)
    assert caught.value.reason is CloudErrorReason.CREDENTIALS_REJECTED

    await otto.get_current_state()
    assert len(robots) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(("refusal", "error", "reason"), [
    (RoombaAuthError("no"), ShadowError, CloudErrorReason.CREDENTIALS_REJECTED),
    (RoombaConnectionError("no"), ShadowConnectionError, CloudErrorReason.CONNECTION_FAILED),
])
async def test_a_robot_out_of_reach_is_an_error_of_this_library(
    otto: Any, monkeypatch: pytest.MonkeyPatch,
    refusal: Exception, error: type[Exception], reason: CloudErrorReason,
) -> None:
    monkeypatch.setattr(_Robot, "refuse", refusal)
    await otto.use_local(ADDRESS)

    with pytest.raises(error) as caught:
        await otto.start()
    assert caught.value.reason is reason  # type: ignore[attr-defined]

    monkeypatch.setattr(_Robot, "refuse", None)
    await otto.start()


@pytest.mark.asyncio
async def test_a_silent_robot_and_a_lost_connection(
    otto: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_classic_local, "FIRST_STATE_TIMEOUT", 0.02)
    monkeypatch.setattr(_Robot, "first", {"batPct": 80})
    await otto.use_local(ADDRESS)
    with pytest.raises(ShadowError, match="did not send its state") as caught:
        await otto.get_current_state()
    assert caught.value.reason is CloudErrorReason.TIMEOUT

    robots[0]._connected = False
    with pytest.raises(ShadowConnectionError, match="down"):
        await otto.find()

    async def gone(*_: Any) -> None:
        raise RoombaConnectionError("lost while sending")

    robots[0]._connected = True
    monkeypatch.setattr(robots[0], "_publish", gone)
    with pytest.raises(CommandError) as not_sent:
        await otto.find()
    assert not_sent.value.reason is CloudErrorReason.PUBLISH_NOT_DELIVERED


@pytest.mark.asyncio
async def test_a_client_of_the_caller_is_used_and_left_alone(
    home: Home, otto: Any  # noqa: F811
) -> None:
    mine = _Robot(ADDRESS, CLASSIC, "local")
    await otto.use_local(mine)
    with pytest.raises(ShadowConnectionError, match="call its connect") as caught:
        await otto.find()
    assert caught.value.reason is CloudErrorReason.NOT_CONNECTED

    await mine.connect()
    await otto.find()
    await home.close()

    assert mine.verbs == ["find"]
    assert mine.connected


@pytest.mark.asyncio
async def test_a_new_address_ends_the_old_connection(otto: Any, robots: list[_Robot]) -> None:
    await otto.use_local(ADDRESS)
    await otto.find()
    await otto.use_local("192.0.2.21")
    await otto.find()

    assert [(one.address, one.connected) for one in robots] == [
        (ADDRESS, False), ("192.0.2.21", True)]


@pytest.mark.asyncio
async def test_what_use_local_refuses(
    home: Home, otto: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    with pytest.raises(NotSupportedError):
        await home.robot("Rosie").use_local(ADDRESS)
    with pytest.raises(InvalidArgumentError, match="not the one"):
        await otto.use_local(_Robot(ADDRESS, "0123456789ABCDEF", "local"))
    with pytest.raises(InvalidArgumentError, match="empty"):
        await otto.use_local("")
    home.account._login_result.robots[CLASSIC] = RobotLoginEntry(name="Otto", sku="i355640")
    with pytest.raises(InvalidArgumentError, match="no local password"):
        await otto.use_local(ADDRESS)
    monkeypatch.setitem(sys.modules, "roombapy", None)
    with pytest.raises(ImportError, match=r"roombapy-prime\[local\]"):
        await otto.use_local(ADDRESS)
    assert otto.connection is None
