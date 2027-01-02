"""A Classic robot of a home on the local network.

roombapy's real client runs, without its socket: `_Robot` takes what it sends and
answers. The first state and the map are recorded ones of a 980 and an i3+. Everything
else is SYNTHETIC; the answers to commands come in the order that Roomba+ has recorded.
"""
from __future__ import annotations

import asyncio
import contextlib
import gc
import json
import sys
import warnings
from collections.abc import Awaitable, Callable, Iterator
from contextlib import aclosing
from typing import Any

import pytest
import roombapy
from roombapy import RoombaAuthError, RoombaClient, RoombaConnectionError

from roombapy_prime import (
    ClassicEphemeralRobot,
    ClassicSmartRobot,
    ErrorReason,
    CommandError,
    Home,
    Room,
    InvalidArgumentError,
    NotSupportedError,
    ShadowConnectionError,
    ShadowError,
    UnknownRobotError,
    _classic_local,
    _commands,
    classic_robot as classic_robot_module,
    home as home_module,
    open_home,
)
from roombapy_prime.auth import RobotLoginEntry
from roombapy_prime.models import RobotActivity
from roombapy_prime.rest import CloudRestClient
from roombapy_prime.tests.test_home import (
    _ANSWERS as _CLOUD_ANSWERS,
    _FIXTURES,
    CLASSIC,
    UNKNOWN,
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
    #: Holds connect() until it is set.
    gate: asyncio.Event | None = None
    first: dict[str, Any] = _STATE

    def __init__(self, *access: str) -> None:
        super().__init__(*access)
        self.sent: list[dict[str, Any]] = []
        self.answers = dict(_ANSWERS)
        self.made.append(self)

    async def connect(self) -> None:
        if self.gate is not None:
            await self.gate.wait()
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
def upstairs(home: Home) -> Any:  # noqa: F811 - the fixture
    home.account._login_result.robots[CLASSIC] = RobotLoginEntry(
        name="Upstairs", sku="i355640", password="local")
    return home.robot("Upstairs")


@pytest.mark.asyncio
async def test_an_address_makes_a_classic_robot_controllable(
    home: Home, upstairs: Any, robots: list[_Robot]  # noqa: F811
) -> None:
    assert (upstairs.connection, home.robot("Downstairs").connection) == (None, "cloud")
    with pytest.raises(NotSupportedError, match="use_local"):
        await upstairs.start()

    await upstairs.use_local(ADDRESS)
    assert (upstairs.connection, upstairs.can_control, robots) == ("local", True, [])

    states = await asyncio.gather(upstairs.get_current_state(), upstairs.get_current_state())
    assert [(one.bat_pct, one.activity) for one in states] == [(80, RobotActivity.DOCKED)] * 2
    (robot,) = robots
    assert (robot.address, robot.blid, robot.password) == (ADDRESS, CLASSIC, "local")

    await home.close()
    assert not robot.connected


@pytest.mark.asyncio
async def test_each_command_goes_out_and_waits_for_the_robot(
    upstairs: Any, robots: list[_Robot]
) -> None:
    await upstairs.use_local(ADDRESS)

    done = [
        (await getattr(upstairs, name)(wait=1)).activity
        for name in ("start", "pause", "resume", "stop", "dock")
    ]
    await upstairs.find()

    assert done == [
        RobotActivity.CLEANING, RobotActivity.PAUSED, RobotActivity.CLEANING,
        RobotActivity.STOPPED, RobotActivity.RETURNING]
    assert robots[0].verbs == ["start", "pause", "resume", "stop", "dock", "find"]
    assert robots[0].sent[0]["initiator"] == "localApp"


def _starts_slowly(robot: _Robot, *, drives: bool = True) -> None:
    """As recorded on robots with maps: the mission is open, and the robot stands at the dock
    still, without the time the mission began."""
    robot.answers["start"] = _mission("charge", "clean", 433)
    if drives:
        answer = robot.report

        def report(reported: dict[str, Any]) -> None:
            answer(reported)
            if reported is robot.answers["start"]:
                asyncio.get_running_loop().call_later(0.02, answer, _ANSWERS["start"])

        robot.report = report  # type: ignore[method-assign]


@pytest.mark.asyncio
async def test_a_start_ends_when_the_robot_drives(
    upstairs: Any, robots: list[_Robot]
) -> None:
    """A robot still at its dock ignores the way home, so the next dock() would be lost."""
    await upstairs.use_local(ADDRESS)
    await upstairs.get_current_state()
    _starts_slowly(robots[0])

    async with asyncio.timeout(1):  # When it drives, and not _SETTLE later.
        assert (await upstairs.start(wait=10)).activity is RobotActivity.CLEANING
        await upstairs.stop(wait=10)
        # The same for a start that nobody waited for.
        await upstairs.start()
        await asyncio.sleep(0.01)
        robots[0].sent.clear()
        await upstairs.dock()

    assert robots[0].verbs == ["pause", "dock"]


@pytest.mark.asyncio
async def test_a_robot_that_stays_at_its_dock_holds_nothing_up(
    upstairs: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_commands, "_SETTLE", 0.05)
    await upstairs.use_local(ADDRESS)
    await upstairs.get_current_state()
    _starts_slowly(robots[0], drives=False)

    async with asyncio.timeout(1):
        assert (await upstairs.start(wait=10)).activity is RobotActivity.RECHARGING
        robots[0].sent.clear()
        await upstairs.dock()

    assert robots[0].verbs == ["dock"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("pauses", "verbs"), [
    (True, ["pause", "dock"]), (False, ["pause", "stop", "dock"]),
])
async def test_a_cleaning_robot_is_paused_before_it_is_sent_home(
    upstairs: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch,
    pauses: bool, verbs: list[str],
) -> None:
    """As Roomba+ does it, and stopped when it does not pause."""
    monkeypatch.setattr(classic_robot_module, "_PAUSE_TIMEOUT", 0.02)
    await upstairs.use_local(ADDRESS)
    await upstairs.start(wait=1)
    robots[0].sent.clear()
    if not pauses:
        del robots[0].answers["pause"]

    await upstairs.dock()

    assert robots[0].verbs == verbs


@pytest.mark.asyncio
async def test_a_connect_that_never_ends_is_an_error(
    upstairs: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_classic_local, "CONNECT_TIMEOUT", 0.05)
    monkeypatch.setattr(_Robot, "gate", asyncio.Event())
    await upstairs.use_local(ADDRESS)

    with pytest.raises(ShadowConnectionError, match="No local connection .* Check its address") as caught:
        await asyncio.wait_for(upstairs.get_current_state(), 2)

    assert caught.value.reason is ErrorReason.TIMEOUT


@pytest.mark.asyncio
async def test_a_robot_that_does_nothing_is_an_error(upstairs: Any, robots: list[_Robot]) -> None:
    await upstairs.use_local(ADDRESS)
    await upstairs.get_current_state()
    robots[0].answers["start"] = _mission("charge", notReady=15)

    with pytest.raises(CommandError, match=r"not ready: 15 \(Low battery\)") as caught:
        await upstairs.start(wait=0.02)

    assert caught.value.reason is ErrorReason.ROBOT_DID_NOT_REACT


@pytest.mark.asyncio
async def test_a_wait_that_is_no_time_does_not_even_pause_it(
    upstairs: Any, robots: list[_Robot]
) -> None:
    await upstairs.use_local(ADDRESS)
    await upstairs.get_current_state()
    robots[0].report(_mission("run"))

    with pytest.raises(InvalidArgumentError, match="wait takes seconds"):
        await upstairs.dock(wait="30")

    assert robots[0].verbs == []


@pytest.mark.asyncio
async def test_a_robot_with_an_error_is_an_error_that_names_it(
    upstairs: Any, robots: list[_Robot]
) -> None:
    await upstairs.use_local(ADDRESS)
    await upstairs.get_current_state()
    robots[0].answers["start"] = _mission("stuck", error=2)

    with pytest.raises(CommandError, match=r"error: 2 \(Brushes need cleaning\)"):
        await upstairs.start(wait=0.02)


@pytest.mark.asyncio
async def test_errors_are_named_as_for_a_classic_robot(
    upstairs: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch,
) -> None:
    """2 is the main brush on a Prime robot."""
    monkeypatch.setattr(_Robot, "first", {
        "dock": {"known": True, "state": 353}, "batPct": 80,
        **_mission("stuck", error=2, notReady=15)})
    await upstairs.use_local(ADDRESS)

    state = await upstairs.get_current_state()

    status = state.clean_mission_status
    assert status.error_text["label"] == "Brushes need cleaning"
    assert status.not_ready_text["label"] == "Low battery"
    assert state.dock.error_text["label"] == "Bag full"


@pytest.mark.asyncio
async def test_rooms_go_out_as_the_app_sends_them(upstairs: Any, robots: list[_Robot]) -> None:
    """The keys are those of a j7 in a recording of Roomba+: map, version, type and passes."""
    await upstairs.use_local(ADDRESS)
    salon, *_ = await upstairs.list_rooms()

    await upstairs.clean_rooms(["Kuchnia", salon], ordered=True, wait=1)

    (sent,) = robots[0].sent
    one = (await upstairs._cloud("").list_maps(CLASSIC))[0]
    passes = {"noAutoPasses": False, "twoPass": False}
    assert {key: sent[key] for key in sent if key != "time"} == {
        "command": "start", "initiator": "localApp", "ordered": 1,
        "pmap_id": one.map_id, "user_pmapv_id": one.map_version,
        "regions": [
            {"region_id": "4", "type": "rid", "params": passes},
            {"region_id": "1", "type": "rid", "params": passes},
        ],
    }
    await upstairs.clean_rooms([salon])
    assert robots[0].sent.pop()["ordered"] == 0
    for rooms in ([], "Salon", ["Garage"], [Room("1", "Salon", False, "other", None)]):
        with pytest.raises(InvalidArgumentError):
            await upstairs.clean_rooms(rooms)
    assert len(robots[0].sent) == 1


@pytest.mark.asyncio
async def test_a_zone_of_a_classic_robot_goes_out_as_one_and_is_waited_for(
    upstairs: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The map is SYNTHETIC: a zone and a room with the same id."""
    monkeypatch.setitem(_CLOUD_ANSWERS, f"/v1/{CLASSIC}/pmaps", [{
        "pmap_id": "M1", "user_pmapv_id": "V1", "active_pmapv_details": {
            "active_pmapv": {"pmap_id": "M1"}, "map_header": {"name": "Home"},
            "regions": [{"id": "5", "name": "Hall"}], "zones": [{"id": "5", "name": "Rug"}]},
    }])
    await upstairs.use_local(ADDRESS)
    hall, rug = await upstairs.list_rooms()
    assert (hall.is_zone, rug.is_zone) == (False, True)

    state = await upstairs.clean_rooms([rug], wait=1)

    assert state.activity is RobotActivity.CLEANING
    (region,) = robots[0].sent[0]["regions"]
    assert (region["region_id"], region["type"]) == ("5", "zid")


@pytest.mark.asyncio
async def test_a_robot_without_passes_gets_none(
    upstairs: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_classic_local, "_KEYS_TIMEOUT", 0.02)
    monkeypatch.setattr(_Robot, "first", {"batPct": 80, **_mission("charge"), "twoPass": True})
    await upstairs.use_local(ADDRESS)

    await upstairs.clean_rooms(["Salon"])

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
        return _classic_local.classic_room_start(one, rooms, ordered=False, params=[{} for _ in rooms])

    assert start("Rug") == {
        "ordered": 0, "pmap_id": "M1", "regions": [{"region_id": "5", "type": "zid"}]}
    assert start("Rug", "Hall")["user_pmapv_id"] == "V1"


@pytest.mark.asyncio
async def test_the_state_is_followed_and_each_one_stays_as_it_was(
    upstairs: Any, robots: list[_Robot]
) -> None:
    await upstairs.use_local(ADDRESS)
    async with aclosing(upstairs.watch_current_state()) as states:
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
    assert caught.value.reason is ErrorReason.NOT_CONNECTED


@pytest.mark.asyncio
async def test_a_classic_robot_is_online_while_it_answers_here(
    home: Home, upstairs: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    await upstairs.use_local(ADDRESS)
    monkeypatch.setattr(_Robot, "refuse", RoombaConnectionError("no"))
    assert await upstairs.is_online() is False
    monkeypatch.setattr(_Robot, "refuse", RoombaAuthError("no"))
    with pytest.raises(ShadowError):
        await upstairs.is_online()
    monkeypatch.setattr(_Robot, "refuse", None)
    assert await upstairs.is_online() is True

    robot = robots[-1]
    async with aclosing(upstairs.watch_online()) as changes:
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
    upstairs: Any, robots: list[_Robot]
) -> None:
    await upstairs.use_local(ADDRESS)
    await upstairs.get_current_state()
    async with aclosing(upstairs.watch_current_state()) as states:
        await anext(states)
        robots[0].auth_error = RoombaAuthError("rejected")
        await robots[0]._notify_state(connected=False, error="rejected")
        with contextlib.suppress(StopAsyncIteration), pytest.raises(ShadowError) as caught:
            while True:
                await asyncio.wait_for(anext(states), 1)
    assert caught.value.reason is ErrorReason.LOCAL_PASSWORD_REJECTED

    await upstairs.get_current_state()
    assert len(robots) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(("refusal", "error", "reason"), [
    (RoombaAuthError("no"), ShadowError, ErrorReason.LOCAL_PASSWORD_REJECTED),
    (RoombaConnectionError("no"), ShadowConnectionError, ErrorReason.CONNECTION_FAILED),
])
async def test_a_robot_out_of_reach_is_an_error_of_this_library(
    upstairs: Any, monkeypatch: pytest.MonkeyPatch,
    refusal: Exception, error: type[Exception], reason: ErrorReason,
) -> None:
    monkeypatch.setattr(_Robot, "refuse", refusal)
    await upstairs.use_local(ADDRESS)

    with pytest.raises(error) as caught:
        await upstairs.start()
    assert caught.value.reason is reason  # type: ignore[attr-defined]

    monkeypatch.setattr(_Robot, "refuse", None)
    await upstairs.start()


@pytest.mark.asyncio
async def test_a_silent_robot_and_a_lost_connection(
    upstairs: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_classic_local, "FIRST_STATE_TIMEOUT", 0.02)
    monkeypatch.setattr(_Robot, "first", {"batPct": 80})
    await upstairs.use_local(ADDRESS)
    with pytest.raises(ShadowError, match="did not send its state .* Try again") as caught:
        await upstairs.get_current_state()
    assert caught.value.reason is ErrorReason.TIMEOUT

    robots[0]._connected = False
    with pytest.raises(ShadowConnectionError, match="down"):
        await upstairs.find()

    async def gone(*_: Any) -> None:
        raise RoombaConnectionError("lost while sending")

    robots[0]._connected = True
    monkeypatch.setattr(robots[0], "_publish", gone)
    with pytest.raises(CommandError) as not_sent:
        await upstairs.find()
    assert not_sent.value.reason is ErrorReason.PUBLISH_NOT_DELIVERED


@pytest.mark.asyncio
async def test_a_client_of_the_caller_is_used_and_left_alone(
    home: Home, upstairs: Any  # noqa: F811
) -> None:
    mine = _Robot(ADDRESS, CLASSIC, "local")
    await upstairs.use_local(client=mine)
    with pytest.raises(ShadowConnectionError, match="call its connect") as caught:
        await upstairs.find()
    assert caught.value.reason is ErrorReason.NOT_CONNECTED

    await mine.connect()
    await upstairs.find()
    await home.close()

    assert mine.verbs == ["find"]
    assert mine.connected


@pytest.mark.asyncio
async def test_a_new_address_ends_the_old_connection(upstairs: Any, robots: list[_Robot]) -> None:
    await upstairs.use_local(ADDRESS)
    await upstairs.find()
    await upstairs.use_local("192.0.2.21")
    await upstairs.find()

    assert [(one.address, one.connected) for one in robots] == [
        (ADDRESS, False), ("192.0.2.21", True)]


# --- a robot that is added locally ------------------------------------------


@pytest.mark.asyncio
async def test_a_home_without_an_account_has_the_robots_that_are_added(
    robots: list[_Robot]
) -> None:
    """A 980 from its recording."""
    async with open_home() as home:
        assert (home.has_account, home.robots) == (False, [])
        garage = await home.add_local(ADDRESS, blid=CLASSIC, password="local")

        assert type(garage) is ClassicEphemeralRobot
        assert home.robots == [garage] == [home.robot("Roomba")]
        assert garage.has_cloud_data is False
        assert (garage.sku, garage.kind, garage.connection, garage.on_account) == (
            "R980040", "classic_ephemeral", "local", False)
        assert (robots[0].address, robots[0].blid, robots[0].password) == (
            ADDRESS, CLASSIC, "local")
        (report,) = await home.get_current_states()
        assert report.state is not None
        assert (report.robot, report.state.bat_pct, report.is_online) == (garage, 80, True)
        await garage.start(wait=1)

        # Everything from the cloud says that there is none.
        for call in (garage.list_missions, garage.list_parts):
            with pytest.raises(NotSupportedError, match="is not on an account"):
                await call()
        with pytest.raises(NotSupportedError, match="no iRobot account"):
            _ = home.account
        with pytest.raises(UnknownRobotError, match="It has: 'Roomba'"):
            home.robot("Downstairs")
    assert not robots[0].connected


@pytest.mark.asyncio
async def test_an_added_robot_with_maps_knows_its_rooms_only_with_an_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_Robot, "first", {**_STATE, "cap": {"pmaps": 10}, "sku": "i755640"})
    async with open_home() as home:
        seven = await home.add_local(ADDRESS, blid=CLASSIC, password="local")

        assert type(seven) is ClassicSmartRobot
        with pytest.raises(NotSupportedError, match=r"list_rooms\(\) reads iRobot's cloud"):
            await seven.list_rooms()
        with pytest.raises(NotSupportedError, match=r"clean_rooms\(\) reads iRobot's cloud"):
            await seven.clean_rooms(["Salon"])


@pytest.mark.asyncio
async def test_a_robot_of_the_account_that_is_added_stays_one_robot(
    home: Home, upstairs: Any, robots: list[_Robot]  # noqa: F811
) -> None:
    assert await home.add_local(ADDRESS, blid=CLASSIC) is upstairs
    assert (len(home.robots), upstairs.name, upstairs.connection) == (3, "Upstairs", "local")
    assert robots[0].password == "local"
    assert (upstairs.on_account, len(await upstairs.list_rooms())) == (True, 3)

    other = await home.add_local("192.0.2.21", blid="0123456789ABCDEF", password="pw")
    assert home.robots[-1] is other
    assert (other.on_account, len(home.robots)) == (False, 4)
    with pytest.raises(NotSupportedError, match="is not on an account"):
        await other.list_missions()
    with pytest.raises(NotSupportedError, match="'Downstairs'"):
        await home.add_local(ADDRESS, blid=home.robot("Downstairs").blid, password="pw")


@pytest.mark.asyncio
async def test_a_robot_that_joins_the_account_before_or_after_is_the_same_one(
    home: Home, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    on_account = home.account._login_result.robots
    entry = on_account.pop(CLASSIC)
    added = await home.add_local(ADDRESS, blid=CLASSIC, password="pw", sku="i355640")
    on_account[CLASSIC] = entry
    assert home.robot(CLASSIC) is added
    assert len(await added.list_missions()) > 0

    # New on the account, and nobody has asked the home for its robots since.
    on_account["0123456789ABCDEF"] = RobotLoginEntry(name="Attic", sku="i355640", password="pw")
    attic = await home.add_local("192.0.2.21", blid="0123456789ABCDEF")
    assert (attic.name, attic.on_account) == ("Attic", True)


@pytest.mark.asyncio
async def test_a_robot_of_an_unknown_model_that_is_added_is_a_classic_one(
    home: Home  # noqa: F811
) -> None:
    """A model that is not in the tables, on the account."""
    added = await home.add_local(ADDRESS, blid=UNKNOWN, password="pw")

    assert home.robot(UNKNOWN) is added
    assert (len(home.robots), added.kind, added.on_account) == (3, "classic_ephemeral", True)


@pytest.mark.asyncio
async def test_a_robot_added_again_has_the_new_address_and_password(
    robots: list[_Robot]
) -> None:
    async with open_home() as home:
        garage = await home.add_local(ADDRESS, blid=CLASSIC, password="old")
        assert await home.add_local("192.0.2.21", blid=CLASSIC, password="new") is garage
        await garage.use_local("192.0.2.22")
        await garage.find()

        assert [(one.address, one.password, one.connected) for one in robots] == [
            (ADDRESS, "old", False), ("192.0.2.21", "new", False), ("192.0.2.22", "new", True)]


#: What a robot sends in between.
_MORE = {f"more{number}": number for number in range(40)}


@pytest.mark.asyncio
@pytest.mark.parametrize("last", ["cap", "sku"])
async def test_an_added_robot_is_known_only_when_it_has_said_all(
    last: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An i3 that says it keeps no maps. By the model alone it would be one that does."""
    said = {"name": "Three", "sku": "i355640", "cap": {"pose": 1}}
    monkeypatch.setattr(_Robot, "first", {
        **{key: value for key, value in said.items() if key != last}, **_MORE, last: said[last]})
    async with open_home() as home:
        three = await home.add_local(ADDRESS, blid=CLASSIC, password="local")

        assert (type(three), three.sku) == (ClassicEphemeralRobot, "i355640")


@pytest.mark.asyncio
@pytest.mark.parametrize("last", ["noAutoPasses", "twoPass"])
async def test_the_first_room_command_waits_for_the_passes(
    upstairs: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch, last: str
) -> None:
    passes = {"noAutoPasses": True, "twoPass": True}
    monkeypatch.setattr(_Robot, "first", {
        **{key: True for key in passes if key != last}, **_MORE, last: True})
    await upstairs.use_local(ADDRESS)

    await upstairs.clean_rooms(["Salon"])

    assert robots[0].sent[0]["regions"][0]["params"] == passes


@pytest.mark.asyncio
async def test_a_client_of_the_caller_can_be_added() -> None:
    mine = _Robot(ADDRESS, CLASSIC, "local")
    async with open_home() as home:
        with pytest.raises(ShadowConnectionError, match="call its connect"):
            await home.add_local(client=mine)
        assert home.robots == []
        await mine.connect()
        garage = await home.add_local(client=mine)
        assert (garage.sku, garage.blid) == ("R980040", CLASSIC)
    assert mine.connected


@pytest.mark.asyncio
async def test_a_robot_that_cannot_be_added_leaves_nothing_behind(
    robots: list[_Robot], monkeypatch: pytest.MonkeyPatch
) -> None:
    async with open_home() as home:
        for access in ((ADDRESS, "", "pw"), (ADDRESS, CLASSIC, ""), ("", CLASSIC, "pw")):
            with pytest.raises(InvalidArgumentError):
                await home.add_local(access[0], blid=access[1], password=access[2])
        assert robots == []

        monkeypatch.setattr(_classic_local, "_KEYS_TIMEOUT", 0.02)
        monkeypatch.setattr(_Robot, "first", {"batPct": 80})
        with pytest.raises(ShadowError, match="what it is") as caught:
            await home.add_local(ADDRESS, blid=CLASSIC, password="pw")
        assert caught.value.reason is ErrorReason.TIMEOUT
        assert (home.robots, robots[0].connected) == ([], False)

        # Seen on a 600: it has no abilities to tell. The model is enough.
        monkeypatch.setattr(_Robot, "first", {"batPct": 80, "sku": "R694020", "name": "Six"})
        assert type(await home.add_local(ADDRESS, blid=CLASSIC, password="pw")) is ClassicEphemeralRobot


@pytest.mark.asyncio
async def test_what_use_local_refuses(
    home: Home, upstairs: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    with pytest.raises(InvalidArgumentError, match="not the one"):
        await upstairs.use_local(client=_Robot(ADDRESS, "0123456789ABCDEF", "local"))
    with pytest.raises(InvalidArgumentError, match="missing"):
        await upstairs.use_local("")
    with pytest.raises(InvalidArgumentError, match="'192.0.2..20' is not an address"):
        await upstairs.use_local("192.0.2..20")
    for address in ("http://192.0.2.20/", "user@192.0.2.20", "192.0.2.20 "):
        with pytest.raises(InvalidArgumentError, match="host name alone"):
            await upstairs.use_local(address)
    mine = _Robot(ADDRESS, CLASSIC, "local")
    with pytest.raises(InvalidArgumentError, match="client="):
        await upstairs.use_local(mine)
    with pytest.raises(InvalidArgumentError, match="not both"):
        await upstairs.use_local(ADDRESS, client=mine)
    home.account._login_result.robots[CLASSIC] = RobotLoginEntry(name="Upstairs", sku="i355640")
    with pytest.raises(InvalidArgumentError, match=r"home\.add_local"):
        await upstairs.use_local(ADDRESS)
    monkeypatch.setitem(sys.modules, "roombapy", None)
    with pytest.raises(ImportError, match=r"roombapy-prime\[local\]"):
        await upstairs.use_local(ADDRESS)
    assert upstairs.connection is None


# --- one connection, and none after the end -----------------------------------


def _slow_cloud(monkeypatch: pytest.MonkeyPatch) -> tuple[asyncio.Event, asyncio.Event]:
    """The cloud answers only when the second event is set; the first says it was asked."""
    answer, asked, go = CloudRestClient._request, asyncio.Event(), asyncio.Event()

    async def request(*args: Any, **kwargs: Any) -> Any:
        asked.set()
        await go.wait()
        return await answer(*args, **kwargs)

    monkeypatch.setattr(CloudRestClient, "_request", staticmethod(request))
    return asked, go


@pytest.mark.asyncio
@pytest.mark.parametrize("mine", [False, True], ids=["address", "client"])
async def test_a_command_that_is_still_busy_does_not_connect_after_the_end(
    home: Home, upstairs: Any, robots: list[_Robot],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch, mine: bool,
) -> None:
    client = _Robot(ADDRESS, CLASSIC, "local")
    await client.connect()
    await upstairs.use_local(**({"client": client} if mine else {"address": ADDRESS}))
    await upstairs.get_current_state()
    asked, go = _slow_cloud(monkeypatch)
    command = asyncio.ensure_future(upstairs.clean_rooms(["Salon"]))
    await asked.wait()

    await home.close()
    go.set()

    with pytest.raises(ShadowConnectionError, match="was closed"):
        await command
    assert [one.connected for one in robots] == [True] + [False] * (len(robots) - 1)
    assert client.sent == []


@pytest.mark.asyncio
async def test_an_older_way_does_not_connect_again(
    upstairs: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch
) -> None:
    await upstairs.use_local(ADDRESS)
    asked, go = _slow_cloud(monkeypatch)
    command = asyncio.ensure_future(upstairs.clean_rooms(["Salon"]))
    await asked.wait()

    await upstairs.use_local("192.0.2.21")
    await upstairs.get_current_state()
    go.set()

    with pytest.raises(ShadowConnectionError, match="was closed"):
        await command
    assert [(one.address, one.connected) for one in robots] == [("192.0.2.21", True)]


@pytest.mark.asyncio
@pytest.mark.parametrize("call", [
    lambda home: home.robot("Upstairs").start(), lambda home: home.robot("Upstairs").get_current_state(),
    lambda home: home.add_local(ADDRESS, blid=CLASSIC, password="pw"),
    lambda home: home.add_local(ADDRESS, blid="0123456789ABCDEF", password="pw"),
], ids=["start", "state", "add-known", "add-new"])
async def test_closing_does_not_wait_for_a_robot_that_does_not_answer(
    home: Home, upstairs: Any, robots: list[_Robot],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch, call: Callable[[Home], Awaitable[Any]],
) -> None:
    monkeypatch.setattr(_Robot, "gate", asyncio.Event())
    await upstairs.use_local(ADDRESS)
    calls = [asyncio.ensure_future(call(home)) for _ in range(3)]
    await asyncio.sleep(0.05)
    assert len(robots) == 1

    await asyncio.wait_for(home.close(), 1)

    for ended in await asyncio.gather(*calls, return_exceptions=True):
        assert isinstance(ended, ShadowConnectionError)
        assert ended.reason is ErrorReason.NOT_CONNECTED
    assert len(robots) == 1
    for later in (upstairs.start(), upstairs.use_local(ADDRESS), call(home)):
        with pytest.raises(ShadowConnectionError, match="was closed"):
            await later


@pytest.mark.asyncio
async def test_closing_before_the_connect_begins_leaves_nothing_behind(
    home: Home, upstairs: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    closings: list[asyncio.Future[None]] = []
    in_time = _classic_local._in_time

    def closed_first(connect: Any) -> Any:
        # Before the task of the connect runs for the first time.
        closings.append(asyncio.ensure_future(upstairs._local.close()))
        return in_time(connect)

    monkeypatch.setattr(_classic_local, "_in_time", closed_first)
    await upstairs.use_local(ADDRESS)
    with warnings.catch_warnings(record=True) as shown:
        warnings.simplefilter("always")
        with pytest.raises(ShadowConnectionError, match="was closed"):
            await upstairs.get_current_state()
        await asyncio.gather(*closings)
        gc.collect()

    # Otherwise "coroutine 'RoombaClient.connect' was never awaited".
    assert [str(one.message) for one in shown] == []


@pytest.mark.asyncio
async def test_a_caller_who_gives_up_is_not_told_that_the_home_was_closed(
    upstairs: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_Robot, "gate", asyncio.Event())
    await upstairs.use_local(ADDRESS)
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(upstairs.start(), 0.01)
    monkeypatch.setattr(_Robot, "gate", None)
    await upstairs.start()


@pytest.mark.asyncio
async def test_giving_up_in_the_moment_of_the_connection_leaves_none_open(
    upstairs: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch
) -> None:
    connect = _Robot.connect

    async def and_cancel(self: _Robot) -> None:
        await connect(self)
        asyncio.get_running_loop().call_soon(call.cancel)

    monkeypatch.setattr(_Robot, "connect", and_cancel)
    await upstairs.use_local(ADDRESS)
    call = asyncio.ensure_future(upstairs.find())

    with pytest.raises(asyncio.CancelledError):
        await call
    assert [one.connected for one in robots] == [False]


@pytest.mark.asyncio
async def test_a_close_that_is_given_up_leaves_no_connection_either(
    home: Home, upstairs: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    connect = _Robot.connect

    async def and_close(self: _Robot) -> None:
        await connect(self)
        closing = asyncio.ensure_future(home.close())
        asyncio.get_running_loop().call_soon(closing.cancel)

    monkeypatch.setattr(_Robot, "connect", and_close)
    await upstairs.use_local(ADDRESS)

    with contextlib.suppress(ShadowConnectionError):
        await upstairs.find()
    await asyncio.sleep(0.01)
    with pytest.raises(ShadowConnectionError, match="closed"):
        await upstairs.find()
    await home.close()
    assert [one.connected for one in robots] == [False]


@pytest.mark.asyncio
async def test_a_robot_that_left_the_account_is_added_as_the_same_object(
    home: Home, upstairs: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """While its address is being changed it is nowhere in the home."""
    await upstairs.use_local(ADDRESS)
    await upstairs.find()
    del home.account._login_result.robots[CLASSIC]
    going, go = asyncio.Event(), asyncio.Event()
    disconnect = robots[0].disconnect

    async def slowly() -> None:
        going.set()
        await go.wait()
        await disconnect()

    monkeypatch.setattr(robots[0], "disconnect", slowly)
    change = asyncio.ensure_future(upstairs.use_local("192.0.2.21"))
    await going.wait()
    adding = asyncio.ensure_future(home.add_local("192.0.2.22", blid=CLASSIC, password="local"))
    await asyncio.sleep(0)
    go.set()

    assert await adding is upstairs
    await change
    await home.close()
    assert not any(one.connected for one in robots)


@pytest.mark.asyncio
@pytest.mark.parametrize("known", [False, True])
async def test_a_robot_added_twice_at_once_has_one_connection(
    robots: list[_Robot], known: bool
) -> None:
    async with open_home() as home:
        if known:
            await home.add_local(ADDRESS, blid=CLASSIC, password="pw")
        first, second = await asyncio.gather(
            *(home.add_local(ADDRESS, blid=CLASSIC, password="pw") for _ in range(2)))

        assert first is second
        assert home.robots == [first]
        assert sum(one.connected for one in robots) == 1
    assert not any(one.connected for one in robots)


@pytest.mark.asyncio
@pytest.mark.parametrize("gives_up", [False, True])
async def test_a_failed_add_leaves_the_robot_as_it_was(
    home: Home, upstairs: Any, robots: list[_Robot],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch, gives_up: bool,
) -> None:
    await upstairs.use_local(ADDRESS)
    await upstairs.get_current_state()
    if gives_up:
        monkeypatch.setattr(_Robot, "gate", asyncio.Event())
    else:
        monkeypatch.setattr(_Robot, "refuse", RoombaConnectionError("nobody there"))

    with pytest.raises((ShadowConnectionError, TimeoutError)):
        await asyncio.wait_for(home.add_local("192.0.2.99", blid=CLASSIC, password="pw"), 0.05)

    monkeypatch.setattr(_Robot, "gate", None)
    monkeypatch.setattr(_Robot, "refuse", None)
    await upstairs.find()
    assert (robots[-1].address, robots[-1].blid, robots[-1].password, robots[-1].verbs) == (
        ADDRESS, CLASSIC, "local", ["find"])


@pytest.mark.asyncio
async def test_a_first_address_that_is_wrong_says_so_and_changes_nothing(
    home: Home, upstairs: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """There is no older connection to go back to."""
    monkeypatch.setattr(_Robot, "refuse", RoombaConnectionError("nobody there"))

    with pytest.raises(ShadowConnectionError, match="nobody there"):
        await home.add_local("192.0.2.99", blid=CLASSIC, password="pw")

    assert upstairs.connection is None


@pytest.mark.asyncio
async def test_a_prime_robot_is_not_added(
    robots: list[_Robot], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_Robot, "first", {"name": "Downstairs", "sku": "G185020", "cap": {"pose": 1}})
    async with open_home() as home:
        for known in ({}, {"sku": "G185020"}):
            with pytest.raises(NotSupportedError, match="is a Prime robot"):
                await home.add_local(ADDRESS, blid=CLASSIC, password="pw", **known)  # type: ignore[arg-type]
        assert home.robots == []
    assert [one.connected for one in robots] == [False]


@pytest.mark.asyncio
async def test_a_robot_that_left_the_account_stays_while_it_is_controlled_here(
    home: Home, upstairs: Any  # noqa: F811
) -> None:
    await upstairs.use_local(ADDRESS)
    del home.account._login_result.robots[CLASSIC]

    assert home.robot("Upstairs") is upstairs
    await upstairs.start(wait=1)
    with pytest.raises(NotSupportedError, match="is not on an account"):
        await upstairs.list_missions()


# --- robots that are switched off or come later -------------------------------


@pytest.mark.asyncio
async def test_a_failed_add_leaves_the_client_of_the_caller_in_use(
    monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = _Robot(ADDRESS, CLASSIC, "local")
    await mine.connect()
    async with open_home() as home:
        garage = await home.add_local(client=mine)
        monkeypatch.setattr(_Robot, "refuse", RoombaConnectionError("nobody there"))
        with pytest.raises(ShadowConnectionError):
            await home.add_local("192.0.2.99", blid=CLASSIC, password="pw")

        await garage.find()
    assert mine.verbs == ["find"]


@pytest.mark.asyncio
async def test_a_robot_that_is_known_is_added_while_it_is_switched_off(
    robots: list[_Robot], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(home_module, "RETRY_FIRST", 0.01)
    monkeypatch.setattr(_classic_local, "RETRY_FIRST", 0.01)
    monkeypatch.setattr(_Robot, "refuse", RoombaConnectionError("switched off"))
    async with open_home() as home:
        seven = await home.add_local(ADDRESS, blid=CLASSIC, password="pw", sku="i755640", name="Seven")

        assert robots == []
        assert (type(seven), seven.name, seven.sku) == (ClassicSmartRobot, "Seven", "i755640")
        (report,) = await home.get_current_states()
        assert (report.state, report.is_online) == (None, False)
        assert isinstance(report.error, ShadowConnectionError)

        async with asyncio.timeout(2), aclosing(home.watch_current_states()) as reports:
            off = await anext(reports)
            monkeypatch.setattr(_Robot, "refuse", None)
            on = await anext(reports)
        assert (off.is_online, off.error is None) == (False, False)
        assert (on.is_online, on.error, on.state and on.state.bat_pct) == (True, None, 80)

        again = await home.add_local("192.0.2.21", blid=CLASSIC, password="pw", sku="i755640", name="Nr. 7")
        assert (again is seven, seven.name) == (True, "Nr. 7")


@pytest.mark.asyncio
async def test_watching_online_survives_a_robot_that_is_switched_off(
    home: Home, upstairs: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    monkeypatch.setattr(_classic_local, "RETRY_FIRST", 0.01)
    monkeypatch.setattr(_Robot, "refuse", RoombaConnectionError("switched off"))
    await upstairs.use_local(ADDRESS)

    async with asyncio.timeout(2), aclosing(upstairs.watch_online()) as changes:
        assert await anext(changes) is False
        coming = asyncio.ensure_future(anext(changes))
        await asyncio.sleep(0.03)  # Still off is no news.
        assert not coming.done()
        monkeypatch.setattr(_Robot, "refuse", None)
        assert await coming is True
        coming = asyncio.ensure_future(anext(changes))
        await asyncio.sleep(0)
        await home.close()
        with pytest.raises(ShadowConnectionError, match="was closed"):
            await coming


@pytest.mark.asyncio
async def test_watching_all_robots_follows_a_new_address_and_a_new_robot(
    robots: list[_Robot]
) -> None:
    async with open_home() as home:
        async with asyncio.timeout(2), aclosing(home.watch_current_states()) as reports:
            # An empty home is no end: a robot can still come.
            coming = asyncio.ensure_future(anext(reports))
            await asyncio.sleep(0.01)
            assert not coming.done()
            garage = await home.add_local(ADDRESS, blid=CLASSIC, password="pw")
            assert (await coming).robot is garage

            await garage.use_local("192.0.2.21")
            seen = []
            while len(robots) < 2 or not robots[1].connected or seen[-1].state is None:
                seen.append(await anext(reports))
            robots[1].report({"batPct": 12})
            while seen[-1].state is None or seen[-1].state.bat_pct != 12:
                seen.append(await anext(reports))
    assert [one.error for one in seen] == [None] * len(seen)


@pytest.mark.asyncio
async def test_closing_the_home_ends_a_watch_over_a_client_of_the_caller(
    home: Home, upstairs: Any  # noqa: F811
) -> None:
    mine = _Robot(ADDRESS, CLASSIC, "local")
    await mine.connect()
    await upstairs.use_local(client=mine)
    async with asyncio.timeout(1), aclosing(upstairs.watch_current_state()) as states:
        await anext(states)
        await home.close()
        with pytest.raises(ShadowConnectionError, match="was closed"):
            while True:
                await anext(states)
    assert mine.connected


@pytest.mark.asyncio
async def test_what_is_no_room_of_get_rooms_is_an_error(upstairs: Any) -> None:
    await upstairs.use_local(ADDRESS)
    with pytest.raises(InvalidArgumentError, match="not a int"):
        await upstairs.clean_rooms([5])


@pytest.mark.asyncio
async def test_nothing_is_left_on_the_client_of_the_caller(
    home: Home, upstairs: Any,  # noqa: F811
) -> None:
    """It goes on after the home, with every callback and every waiter it had before."""
    client = _Robot(ADDRESS, CLASSIC, "local")
    await client.connect()

    def attached() -> dict[str, int]:
        return {name: len(value) for name, value in vars(client).items()
                if isinstance(value, (list, set, dict))
                and ("callback" in name or "queue" in name or "watch" in name)}

    before = attached()
    assert before
    await upstairs.use_local(client=client)
    async with aclosing(upstairs.watch_current_state()) as states:
        await anext(states)
    async with aclosing(upstairs.watch_online()) as changes:
        await anext(changes)
    await upstairs.start(wait=1)
    assert attached() == before

    left_open = upstairs.watch_current_state()
    await anext(left_open)
    assert attached() != before
    await home.close()
    with pytest.raises(ShadowConnectionError):
        await anext(left_open)
    assert attached() == before and client.connected
