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
from collections.abc import Awaitable, Callable, Iterator
from contextlib import aclosing
from typing import Any

import pytest
import roombapy
from roombapy import RoombaAuthError, RoombaClient, RoombaConnectionError

from roombapy_prime import (
    ClassicEphemeralHomeRobot,
    ClassicSmartHomeRobot,
    CloudErrorReason,
    CommandError,
    Home,
    HomeRoom,
    InvalidArgumentError,
    NotSupportedError,
    ShadowConnectionError,
    ShadowError,
    UnknownRobotError,
    _classic_local,
    home as home_module,
    open_home,
)
from roombapy_prime.auth import RobotLoginEntry
from roombapy_prime.models import RobotActivity
from roombapy_prime.rest import CloudRestClient
from roombapy_prime.tests.test_home import (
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
async def test_a_robot_without_passes_gets_none(
    otto: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_classic_local, "_KEYS_TIMEOUT", 0.02)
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
            robot._connected = connected
            await robot._notify_state(connected=connected, error=None)
            seen.append(await asyncio.wait_for(anext(changes), 1))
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


# --- a robot that is added locally ------------------------------------------


@pytest.mark.asyncio
async def test_a_home_without_an_account_has_the_robots_that_are_added(
    robots: list[_Robot]
) -> None:
    """A 980 from its recording."""
    async with open_home() as home:
        assert (home.has_account, home.robots) == (False, [])
        dusty = await home.add_local(ADDRESS, CLASSIC, "local")

        assert type(dusty) is ClassicEphemeralHomeRobot
        assert home.robots == [dusty] == [home.robot("Roomba")]
        assert (dusty.sku, dusty.generation, dusty.connection, dusty.on_account) == (
            "R980040", "classic", "local", False)
        assert (robots[0].address, robots[0].blid, robots[0].password) == (
            ADDRESS, CLASSIC, "local")
        (report,) = await home.get_current_states()
        assert report.state is not None
        assert (report.robot, report.state.bat_pct, report.online) == (dusty, 80, True)
        await dusty.start(wait=1)

        # Everything from the cloud says that there is none.
        for call in (dusty.get_missions, dusty.get_parts):
            with pytest.raises(NotSupportedError, match="is not on an account"):
                await call()
        with pytest.raises(NotSupportedError, match="no iRobot account"):
            _ = home.account
        with pytest.raises(UnknownRobotError, match="It has: 'Roomba'"):
            home.robot("Rosie")
    assert not robots[0].connected


@pytest.mark.asyncio
async def test_an_added_robot_with_maps_knows_its_rooms_only_with_an_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_Robot, "first", {**_STATE, "cap": {"pmaps": 10}, "sku": "i755640"})
    async with open_home() as home:
        seven = await home.add_local(ADDRESS, CLASSIC, "local")

        assert type(seven) is ClassicSmartHomeRobot
        with pytest.raises(NotSupportedError, match=r"get_rooms\(\) reads iRobot's cloud"):
            await seven.get_rooms()
        with pytest.raises(NotSupportedError, match=r"clean_rooms\(\) reads iRobot's cloud"):
            await seven.clean_rooms(["Salon"])


@pytest.mark.asyncio
async def test_a_robot_of_the_account_that_is_added_stays_one_robot(
    home: Home, otto: Any, robots: list[_Robot]  # noqa: F811
) -> None:
    assert await home.add_local(ADDRESS, CLASSIC) is otto
    assert (len(home.robots), otto.name, otto.connection) == (3, "Otto", "local")
    assert robots[0].password == "local"
    assert (otto.on_account, len(await otto.get_rooms())) == (True, 3)

    other = await home.add_local("192.0.2.21", "0123456789ABCDEF", "pw")
    assert home.robots[-1] is other
    assert (other.on_account, len(home.robots)) == (False, 4)
    with pytest.raises(NotSupportedError, match="is not on an account"):
        await other.get_missions()
    with pytest.raises(NotSupportedError, match="'Rosie'"):
        await home.add_local(ADDRESS, home.robot("Rosie").blid, "pw")


@pytest.mark.asyncio
async def test_a_robot_of_an_unknown_model_that_is_added_is_a_classic_one(
    home: Home  # noqa: F811
) -> None:
    """A model that is not in the tables, on the account."""
    added = await home.add_local(ADDRESS, UNKNOWN, "pw")

    assert home.robot(UNKNOWN) is added
    assert (len(home.robots), added.generation, added.on_account) == (3, "classic", True)


@pytest.mark.asyncio
async def test_a_robot_added_again_has_the_new_address_and_password(
    robots: list[_Robot]
) -> None:
    async with open_home() as home:
        dusty = await home.add_local(ADDRESS, CLASSIC, "old")
        assert await home.add_local("192.0.2.21", CLASSIC, "new") is dusty
        await dusty.use_local("192.0.2.22")
        await dusty.find()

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
        three = await home.add_local(ADDRESS, CLASSIC, "local")

        assert (type(three), three.sku) == (ClassicEphemeralHomeRobot, "i355640")


@pytest.mark.asyncio
@pytest.mark.parametrize("last", ["noAutoPasses", "twoPass"])
async def test_the_first_room_command_waits_for_the_passes(
    otto: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch, last: str
) -> None:
    passes = {"noAutoPasses": True, "twoPass": True}
    monkeypatch.setattr(_Robot, "first", {
        **{key: True for key in passes if key != last}, **_MORE, last: True})
    await otto.use_local(ADDRESS)

    await otto.clean_rooms(["Salon"])

    assert robots[0].sent[0]["regions"][0]["params"] == passes


@pytest.mark.asyncio
async def test_a_client_of_the_caller_can_be_added() -> None:
    mine = _Robot(ADDRESS, CLASSIC, "local")
    async with open_home() as home:
        with pytest.raises(ShadowConnectionError, match="call its connect"):
            await home.add_local(mine)
        assert home.robots == []
        await mine.connect()
        dusty = await home.add_local(mine)
        assert (dusty.sku, dusty.blid) == ("R980040", CLASSIC)
    assert mine.connected


@pytest.mark.asyncio
async def test_a_robot_that_cannot_be_added_leaves_nothing_behind(
    robots: list[_Robot], monkeypatch: pytest.MonkeyPatch
) -> None:
    async with open_home() as home:
        for access in ((ADDRESS, "", "pw"), (ADDRESS, CLASSIC, ""), ("", CLASSIC, "pw")):
            with pytest.raises(InvalidArgumentError):
                await home.add_local(*access)
        assert robots == []

        monkeypatch.setattr(_classic_local, "_KEYS_TIMEOUT", 0.02)
        monkeypatch.setattr(_Robot, "first", {"batPct": 80})
        with pytest.raises(ShadowError, match="what it is") as caught:
            await home.add_local(ADDRESS, CLASSIC, "pw")
        assert caught.value.reason is CloudErrorReason.TIMEOUT
        assert (home.robots, robots[0].connected) == ([], False)

        # Seen on a 600: it has no abilities to tell. The model is enough.
        monkeypatch.setattr(_Robot, "first", {"batPct": 80, "sku": "R694020", "name": "Six"})
        assert type(await home.add_local(ADDRESS, CLASSIC, "pw")) is ClassicEphemeralHomeRobot


@pytest.mark.asyncio
async def test_what_use_local_refuses(
    home: Home, otto: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    with pytest.raises(InvalidArgumentError, match="not the one"):
        await otto.use_local(_Robot(ADDRESS, "0123456789ABCDEF", "local"))
    with pytest.raises(InvalidArgumentError, match="empty"):
        await otto.use_local("")
    home.account._login_result.robots[CLASSIC] = RobotLoginEntry(name="Otto", sku="i355640")
    with pytest.raises(InvalidArgumentError, match="No local password"):
        await otto.use_local(ADDRESS)
    monkeypatch.setitem(sys.modules, "roombapy", None)
    with pytest.raises(ImportError, match=r"roombapy-prime\[local\]"):
        await otto.use_local(ADDRESS)
    assert otto.connection is None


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
    home: Home, otto: Any, robots: list[_Robot],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch, mine: bool,
) -> None:
    client = _Robot(ADDRESS, CLASSIC, "local")
    await client.connect()
    await otto.use_local(client if mine else ADDRESS)
    await otto.get_current_state()
    asked, go = _slow_cloud(monkeypatch)
    command = asyncio.ensure_future(otto.clean_rooms(["Salon"]))
    await asked.wait()

    await home.close()
    go.set()

    with pytest.raises(ShadowConnectionError, match="was closed"):
        await command
    assert [one.connected for one in robots] == [True] + [False] * (len(robots) - 1)
    assert client.sent == []


@pytest.mark.asyncio
async def test_an_older_way_does_not_connect_again(
    otto: Any, robots: list[_Robot], monkeypatch: pytest.MonkeyPatch
) -> None:
    await otto.use_local(ADDRESS)
    asked, go = _slow_cloud(monkeypatch)
    command = asyncio.ensure_future(otto.clean_rooms(["Salon"]))
    await asked.wait()

    await otto.use_local("192.0.2.21")
    await otto.get_current_state()
    go.set()

    with pytest.raises(ShadowConnectionError, match="was closed"):
        await command
    assert [(one.address, one.connected) for one in robots] == [("192.0.2.21", True)]


@pytest.mark.asyncio
@pytest.mark.parametrize("call", [
    lambda home: home.robot("Otto").start(), lambda home: home.robot("Otto").get_current_state(),
    lambda home: home.add_local(ADDRESS, CLASSIC, "pw"),
    lambda home: home.add_local(ADDRESS, "0123456789ABCDEF", "pw"),
], ids=["start", "state", "add-known", "add-new"])
async def test_closing_does_not_wait_for_a_robot_that_does_not_answer(
    home: Home, otto: Any, robots: list[_Robot],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch, call: Callable[[Home], Awaitable[Any]],
) -> None:
    monkeypatch.setattr(_Robot, "gate", asyncio.Event())
    await otto.use_local(ADDRESS)
    calls = [asyncio.ensure_future(call(home)) for _ in range(3)]
    await asyncio.sleep(0.05)
    assert len(robots) == 1

    await asyncio.wait_for(home.close(), 1)

    for ended in await asyncio.gather(*calls, return_exceptions=True):
        assert isinstance(ended, ShadowConnectionError)
        assert ended.reason is CloudErrorReason.NOT_CONNECTED
    assert len(robots) == 1
    for later in (otto.start(), otto.use_local(ADDRESS), call(home)):
        with pytest.raises(ShadowConnectionError, match="was closed"):
            await later


@pytest.mark.asyncio
async def test_a_caller_who_gives_up_is_not_told_that_the_home_was_closed(
    otto: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_Robot, "gate", asyncio.Event())
    await otto.use_local(ADDRESS)
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(otto.start(), 0.01)
    monkeypatch.setattr(_Robot, "gate", None)
    await otto.start()


@pytest.mark.asyncio
@pytest.mark.parametrize("known", [False, True])
async def test_a_robot_added_twice_at_once_has_one_connection(
    robots: list[_Robot], known: bool
) -> None:
    async with open_home() as home:
        if known:
            await home.add_local(ADDRESS, CLASSIC, "pw")
        first, second = await asyncio.gather(
            *(home.add_local(ADDRESS, CLASSIC, "pw") for _ in range(2)))

        assert first is second
        assert home.robots == [first]
        assert sum(one.connected for one in robots) == 1
    assert not any(one.connected for one in robots)


@pytest.mark.asyncio
@pytest.mark.parametrize("gives_up", [False, True])
async def test_a_failed_add_leaves_the_robot_as_it_was(
    home: Home, otto: Any, robots: list[_Robot],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch, gives_up: bool,
) -> None:
    await otto.use_local(ADDRESS)
    await otto.get_current_state()
    if gives_up:
        monkeypatch.setattr(_Robot, "gate", asyncio.Event())
    else:
        monkeypatch.setattr(_Robot, "refuse", RoombaConnectionError("nobody there"))

    with pytest.raises((ShadowConnectionError, TimeoutError)):
        await asyncio.wait_for(home.add_local("192.0.2.99", CLASSIC, "pw"), 0.05)

    monkeypatch.setattr(_Robot, "gate", None)
    monkeypatch.setattr(_Robot, "refuse", None)
    await otto.find()
    assert (robots[-1].address, robots[-1].password, robots[-1].verbs) == (
        ADDRESS, "local", ["find"])


@pytest.mark.asyncio
async def test_a_prime_robot_is_not_added(
    robots: list[_Robot], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_Robot, "first", {"name": "Rosie", "sku": "G185020", "cap": {"pose": 1}})
    async with open_home() as home:
        for known in ({}, {"sku": "G185020"}):
            with pytest.raises(NotSupportedError, match="is a Prime robot"):
                await home.add_local(ADDRESS, CLASSIC, "pw", **known)  # type: ignore[arg-type]
        assert home.robots == []
    assert [one.connected for one in robots] == [False]


@pytest.mark.asyncio
async def test_a_robot_that_left_the_account_stays_while_it_is_controlled_here(
    home: Home, otto: Any  # noqa: F811
) -> None:
    await otto.use_local(ADDRESS)
    del home.account._login_result.robots[CLASSIC]

    assert home.robot("Otto") is otto
    await otto.start(wait=1)
    with pytest.raises(NotSupportedError, match="is not on an account"):
        await otto.get_missions()


# --- robots that are switched off or come later -------------------------------


@pytest.mark.asyncio
async def test_a_robot_that_is_known_is_added_while_it_is_switched_off(
    robots: list[_Robot], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(home_module, "RETRY_FIRST", 0.01)
    monkeypatch.setattr(_classic_local, "RETRY_FIRST", 0.01)
    monkeypatch.setattr(_Robot, "refuse", RoombaConnectionError("switched off"))
    async with open_home() as home:
        seven = await home.add_local(ADDRESS, CLASSIC, "pw", sku="i755640", name="Seven")

        assert robots == []
        assert (type(seven), seven.name, seven.sku) == (ClassicSmartHomeRobot, "Seven", "i755640")
        (report,) = await home.get_current_states()
        assert (report.state, report.online) == (None, False)
        assert isinstance(report.error, ShadowConnectionError)

        async with asyncio.timeout(2), aclosing(home.watch_current_states()) as reports:
            off = await anext(reports)
            monkeypatch.setattr(_Robot, "refuse", None)
            on = await anext(reports)
        assert (off.online, off.error is None) == (False, False)
        assert (on.online, on.error, on.state and on.state.bat_pct) == (True, None, 80)

        again = await home.add_local("192.0.2.21", CLASSIC, "pw", sku="i755640", name="Nr. 7")
        assert (again is seven, seven.name) == (True, "Nr. 7")


@pytest.mark.asyncio
async def test_watching_online_survives_a_robot_that_is_switched_off(
    home: Home, otto: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    monkeypatch.setattr(_classic_local, "RETRY_FIRST", 0.01)
    monkeypatch.setattr(_Robot, "refuse", RoombaConnectionError("switched off"))
    await otto.use_local(ADDRESS)

    async with asyncio.timeout(2), aclosing(otto.watch_online()) as changes:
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
            dusty = await home.add_local(ADDRESS, CLASSIC, "pw")
            assert (await coming).robot is dusty

            await dusty.use_local("192.0.2.21")
            seen = []
            while len(robots) < 2 or not robots[1].connected or seen[-1].state is None:
                seen.append(await anext(reports))
            robots[1].report({"batPct": 12})
            while seen[-1].state is None or seen[-1].state.bat_pct != 12:
                seen.append(await anext(reports))
    assert [one.error for one in seen] == [None] * len(seen)


@pytest.mark.asyncio
async def test_closing_the_home_ends_a_watch_over_a_client_of_the_caller(
    home: Home, otto: Any  # noqa: F811
) -> None:
    mine = _Robot(ADDRESS, CLASSIC, "local")
    await mine.connect()
    await otto.use_local(mine)
    async with asyncio.timeout(1), aclosing(otto.watch_current_state()) as states:
        await anext(states)
        await home.close()
        with pytest.raises(ShadowConnectionError, match="was closed"):
            while True:
                await anext(states)
    assert mine.connected


@pytest.mark.asyncio
async def test_what_is_no_room_of_get_rooms_is_an_error(otto: Any) -> None:
    await otto.use_local(ADDRESS)
    with pytest.raises(InvalidArgumentError, match="not a int"):
        await otto.clean_rooms([5])
