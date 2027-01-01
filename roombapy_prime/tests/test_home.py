"""A home with Prime and Classic robots on one account.

The REST clients are the real ones on a fake cloud, the Prime robots run against the
fake broker of test_watch_reconnect.py. The answers are SYNTHETIC; the history, the
parts and the map of the Classic robot are recorded ones of an i3+.
"""
from __future__ import annotations

import asyncio
import json
from contextlib import aclosing
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest

from roombapy_prime import (
    AuthCredentialsError,
    ClassicEphemeralHomeRobot,
    ClassicHomeRobot,
    ClassicSmartHomeRobot,
    CloudAccount,
    CloudErrorReason,
    Home,
    HomeRobot,
    HomeRoom,
    InvalidArgumentError,
    NotSupportedError,
    PrimeHomeRobot,
    RoomRobot,
    ShadowError,
    UnknownRobotError,
    account as account_module,
    open_home,
)
from roombapy_prime.auth import CloudCredentials, LoginResult, RobotLoginEntry
from roombapy_prime.models import CurrentStateShadow, MissionResult, RobotActivity
from roombapy_prime.prime_robot import PrimeRobot
from roombapy_prime.rest import CloudRestClient

from roombapy_prime.tests.test_watch_reconnect import BLID as PRIME, _Cloud, _setup

CLASSIC, UNKNOWN = "CLASSICCLASSIC01", "UNKNOWNUNKNOWN01"
_FIXTURES = Path(__file__).parent / "fixtures"


def _recorded(name: str) -> Any:
    return json.loads((_FIXTURES / f"classic_{name}_i3plus.json").read_text(encoding="utf-8"))


_ROOM = {"room_id": "5", "room_metadata": {"name": "Hall", "region_type": "rid"}}
_ZONE = {"room_id": "5", "room_metadata": {"name": "Rug", "region_type": "zid"}}
_ANSWERS = {
    f"/v1/{CLASSIC}/missionhistory": _recorded("missionhistory"),
    f"/v1/robots/{CLASSIC}/parts": _recorded("parts"),
    f"/v1/{CLASSIC}/pmaps": _recorded("pmaps"),
    f"/v1/{PRIME}/missionhistory": [{"done": "ok", "startTime": 1787562322}],
    f"/v1/robots/{PRIME}/parts": {"robot_id": PRIME, "parts": []},
    "/v1/p2maps": [{"p2map_id": "M1", "name": "Home"}, {"p2map_id": ""}],
    "/v1/p2maps/M1": {"p2map_id": "M1", "rooms_metadata": [_ROOM, _ZONE]},
}


def _login(**robots: RobotLoginEntry) -> LoginResult:
    return LoginResult(
        raw={}, mqtt_endpoint="m.example.invalid", connection_tokens=[],
        credentials=CloudCredentials(
            access_key_id="A", secret_key="B", session_token="C", cognito_id="D"),
        http_base="https://example.invalid", http_base_auth="https://example.invalid",
        robots=robots or {
            PRIME: RobotLoginEntry(name="Rosie", sku="G185020"),
            CLASSIC: RobotLoginEntry(name="Otto", sku="i355640"),
            UNKNOWN: RobotLoginEntry(sku="ZZZ9999"),
        },
    )


def _home_of(*entries: RobotLoginEntry) -> Home:
    return Home(CloudAccount(
        None, "user@example.com", "pw", "DE",  # type: ignore[arg-type]
        _login(**{f"ID{i}": one for i, one in enumerate(entries)})))


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch) -> Home:
    async def answer(_method: str, url: str, **_: Any) -> Any:
        return _ANSWERS[url.split("example.invalid")[1]]

    monkeypatch.setattr(CloudRestClient, "_request", staticmethod(answer))
    return Home(CloudAccount(
        None, "user@example.com", "pw", "DE", _login()))  # type: ignore[arg-type]


def test_a_home_has_robots_of_both_kinds(home: Home) -> None:
    assert [(one.name, one.sku, one.generation, one.can_control) for one in home.robots] == [
        ("Rosie", "G185020", "prime", True), ("Otto", "i355640", "classic", False),
        (UNKNOWN, "ZZZ9999", None, False),
    ]
    assert home.robot("Otto") is home.robot(CLASSIC) is home.robots[1]
    assert CLASSIC not in repr(home.robots)
    assert home.robot("otto ") is home.robot("Otto")


@pytest.mark.parametrize(("login", "kind"), [
    ("login_response_smart_tier.json", ClassicSmartHomeRobot),
    ("login_response_ephemeral.json", ClassicEphemeralHomeRobot),
])
def test_a_recorded_login_makes_a_robot_of_its_kind(login: str, kind: type[HomeRobot]) -> None:
    """An i7 and a 980."""
    (answer,) = json.loads((_FIXTURES / login).read_text())["robots"].values()
    home = _home_of(RobotLoginEntry.from_json(answer))

    robot = home.robot()

    assert type(robot) is kind
    assert hasattr(robot, "clean_rooms") is isinstance(robot, RoomRobot)
    assert robot.generation == "classic"


@pytest.mark.parametrize(("sku", "cap", "kind"), [
    ("G185020", {}, PrimeHomeRobot),
    ("ZZZ9999", {"pmaps": 5}, HomeRobot),
    # A Combo Essential in a recording of Roomba+: maps, but none of rooms.
    ("y014020", {"maps": 4}, ClassicEphemeralHomeRobot),
    ("i355640", {"pmaps": 0, "pose": 1}, ClassicEphemeralHomeRobot),
    ("i355640", {"pmaps": "5", "pose": 1}, ClassicEphemeralHomeRobot),
    # Nothing said, as by a 600: the model decides.
    ("R694020", {}, ClassicEphemeralHomeRobot),
    ("y014020", None, ClassicEphemeralHomeRobot),
    ("i355640", {}, ClassicSmartHomeRobot),
    ("m611020", None, ClassicSmartHomeRobot),
])
def test_the_kind_follows_what_the_robot_can(
    sku: str, cap: dict[str, Any] | None, kind: type[HomeRobot]
) -> None:
    """SYNTHETIC, but for what is said about each."""
    assert type(_home_of(RobotLoginEntry.from_json({"sku": sku, "cap": cap})).robot()) is kind


def test_a_robot_can_be_asked_for_by_its_kind(home: Home) -> None:
    rosie, otto, _ = home.robots

    assert home.robot("Rosie", PrimeHomeRobot) is home.robot("Rosie", RoomRobot) is rosie
    assert home.robot(kind=ClassicHomeRobot) is otto
    with pytest.raises(NotSupportedError, match="No PrimeHomeRobot here: 'Otto' is a ClassicSm"):
        home.robot("Otto", PrimeHomeRobot)
    with pytest.raises(InvalidArgumentError, match="Several"):
        home.robot(kind=RoomRobot)


@pytest.mark.parametrize(("name", "error", "says"), [
    ("Otti", UnknownRobotError, "No robot 'Otti'.*'Rosie', 'Otto'"),
    (None, InvalidArgumentError, "say which"),
])
def test_a_robot_in_doubt_is_an_error(
    home: Home, name: str | None, error: type[Exception], says: str
) -> None:
    with pytest.raises(error, match=says):
        home.robot(name)


def test_the_only_robot_needs_no_name_and_two_of_one_name_an_id() -> None:
    def of(*names: str) -> Home:
        return _home_of(*(RobotLoginEntry(name=one, sku="G185020") for one in names))

    assert of("Rosie").robot().blid == "ID0"
    with pytest.raises(InvalidArgumentError, match="Several"):
        of("Rosie", "Rosie").robot("Rosie")
    assert of("Rosie", "Rosie").robot("ID1").blid == "ID1"
    assert of("ID1", "Rosie").robot("ID1").name == "Rosie"
    assert of("rosie", "Rosie").robot("Rosie").blid == "ID1"
    with pytest.raises(InvalidArgumentError, match="Several"):
        of("rosie", "Rosie").robot("ROSIE")


@pytest.mark.asyncio
async def test_history_parts_and_rooms_read_the_same_for_both_kinds(home: Home) -> None:
    rosie, otto = home.robot("Rosie"), home.robot("Otto")

    assert [(await one.get_missions())[0].result for one in (rosie, otto)] == [
        MissionResult.COMPLETED, MissionResult.COMPLETED]
    assert [len((await one.get_parts()).parts) for one in (rosie, otto)] == [0, 4]
    assert await rosie.get_rooms() == [
        HomeRoom("5", "Hall", False, "M1", "Home"), HomeRoom("5", "Rug", True, "M1", "Home")]
    classic = await otto.get_rooms()
    assert [(one.room_id, one.name, one.is_zone, one.map_name) for one in classic] == [
        ("1", "Salon", False, "Dom"), ("4", "Kuchnia", False, "Dom"), ("5", "Hol", False, "Dom")]
    assert {one.map_id for one in classic} == {_ANSWERS[f"/v1/{CLASSIC}/pmaps"][0]["pmap_id"]}


@pytest.mark.asyncio
async def test_what_a_caller_asks_for_reaches_the_cloud(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[dict[str, str]] = []

    async def answer(_method: str, _url: str, **how: Any) -> Any:
        asked.append(how["query"])
        return []

    monkeypatch.setattr(CloudRestClient, "_request", staticmethod(answer))
    rosie = home.robot("Rosie")
    await rosie.get_missions()
    await rosie.get_missions(limit=7, before=1787562322, include_canceled=True)
    await rosie.get_rooms()

    plain, chosen, maps = asked
    assert "7" in chosen.values() and "1787562322" in chosen.values()
    hides_canceled = "omit_quickly_canceled_not_scheduled"
    assert hides_canceled in plain.values() and hides_canceled not in chosen.values()
    assert PRIME in maps.values()


@pytest.mark.asyncio
@pytest.mark.parametrize("call", [
    "start", "pause", "resume", "stop", "dock", "find", "get_current_state",
])
async def test_what_a_robot_cannot_do_says_so(home: Home, call: str) -> None:
    with pytest.raises(NotSupportedError, match=rf"{call}\(\) (does not|needs).*'Otto'") as caught:
        await getattr(home.robot("Otto"), call)()

    assert caught.value.reason is CloudErrorReason.NOT_SUPPORTED
    with pytest.raises(NotSupportedError):
        await home.robot("Otto", RoomRobot).clean_rooms(["Salon"])
    with pytest.raises(NotSupportedError):
        await anext(home.robot("Otto").watch_current_state())
    for read in ("get_missions", "get_parts"):
        with pytest.raises(NotSupportedError, match="unknown"):
            await getattr(home.robot(UNKNOWN), read)()


@pytest.mark.asyncio
async def test_commands_go_to_one_prime_robot_connected_once(home: Home) -> None:
    robot = MagicMock(spec=PrimeRobot)
    state = CurrentStateShadow()
    for name in ("start", "pause", "resume", "stop", "dock", "clean_rooms", "get_current_state"):
        getattr(robot, name).return_value = state

    async def connect() -> None:
        await asyncio.sleep(0.01)

    robot.connect.side_effect = connect
    build = AsyncMock(return_value=robot)
    home.account.prime_robot = build  # type: ignore[method-assign]
    rosie = home.robot("Rosie")

    got = await asyncio.gather(
        rosie.start(wait=1), rosie.pause(wait=2), rosie.resume(wait=3), rosie.stop(wait=4),
        rosie.dock(wait=5), rosie.get_current_state(),
    )
    await rosie.find()

    assert got == [state] * 6
    build.assert_awaited_once_with(PRIME, auto_refresh=True)
    robot.connect.assert_awaited_once_with()
    for wait, name in enumerate(("start", "pause", "resume", "stop", "dock"), start=1):
        getattr(robot, name).assert_awaited_once_with(wait=wait)
    robot.find.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_rooms_are_cleaned_by_name_or_entry(home: Home) -> None:
    robot, _, broker = await _setup()
    sent: list[dict[str, Any]] = []
    broker.on_publish = lambda _conn, _topic, payload: sent.append(json.loads(payload))
    robot._rest = home.account.prime_rest()
    home.account.prime_robot = AsyncMock(return_value=robot)  # type: ignore[method-assign]
    rosie = home.robot("Rosie")
    _hall, rug = await rosie.get_rooms()

    await rosie.clean_rooms([rug], ordered=True)
    await rosie.clean_rooms(["Hall", rug])

    assert [(one["p2map_id"], one["ordered"], one["regions"]) for one in sent] == [
        ("M1", 1, [{"region_id": "5", "type": "zid"}]),
        ("M1", 0, [{"region_id": "5", "type": "rid"}, {"region_id": "5", "type": "zid"}]),
    ]
    elsewhere = HomeRoom("5", "Hall", False, "M2", "Upstairs")
    for rooms in ([rug, elsewhere], "Hall", []):
        with pytest.raises(InvalidArgumentError):
            await rosie.clean_rooms(rooms)
    assert len(sent) == 2
    await robot.disconnect()


@pytest.mark.asyncio
async def test_a_room_goes_to_its_own_map_when_two_maps_have_one_like_it(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(_ANSWERS, "/v1/p2maps", [{"p2map_id": "M1"}, {"p2map_id": "M2"}])
    monkeypatch.setitem(_ANSWERS, "/v1/p2maps/M2", {"p2map_id": "M2", "rooms_metadata": [_ROOM]})
    robot, _, broker = await _setup()
    sent: list[dict[str, Any]] = []
    broker.on_publish = lambda _conn, _topic, payload: sent.append(json.loads(payload))
    robot._rest = home.account.prime_rest()
    home.account.prime_robot = AsyncMock(return_value=robot)  # type: ignore[method-assign]

    for map_id in ("M1", "M2"):
        (hall,) = [one for one in await home.robot("Rosie").get_rooms()
                   if (one.map_id, one.name) == (map_id, "Hall")]
        await home.robot("Rosie").clean_rooms([hall])

    assert [one["p2map_id"] for one in sent] == ["M1", "M2"]
    await robot.disconnect()


@pytest.mark.asyncio
async def test_a_robot_that_did_not_connect_is_tried_again(home: Home) -> None:
    robot = MagicMock(spec=PrimeRobot)
    robot.connect.side_effect = [ShadowError("no answer"), None]
    home.account.prime_robot = AsyncMock(return_value=robot)  # type: ignore[method-assign]

    with pytest.raises(ShadowError):
        await home.robot("Rosie").find()
    await home.robot("Rosie").find()

    robot.find.assert_awaited_once_with()


# --- all robots at once ---------------------------------------------------


def _two_robots(home: Home, second: Any) -> None:
    """A second Prime robot, `second`, beside Rosie."""
    home.account._login_result.robots["P2"] = RobotLoginEntry(name="Max", sku="G185020")
    home.robots[-1].prime = AsyncMock(return_value=second)  # type: ignore[method-assign]


@pytest.mark.asyncio
async def test_the_states_of_all_robots_with_the_one_that_does_not_answer(home: Home) -> None:
    good, bad = MagicMock(spec=PrimeRobot), MagicMock(spec=PrimeRobot)
    good.get_current_state.return_value = CurrentStateShadow(bat_pct=80)
    bad.get_current_state.side_effect = failure = ShadowError("no answer")
    good.is_online.return_value = False
    home.account.prime_robot = AsyncMock(return_value=good)  # type: ignore[method-assign]
    _two_robots(home, bad)

    rosie, other = await home.get_current_states()

    assert rosie.state is not None
    assert (rosie.robot.name, rosie.state.bat_pct, rosie.error) == ("Rosie", 80, None)
    assert (other.robot.name, other.state, other.error) == ("Max", None, failure)
    assert (rosie.online, other.online) == (False, None)

    good.is_online.side_effect = ShadowError("no answer")
    rosie, _ = await home.get_current_states()
    assert (rosie.state is not None, rosie.online, rosie.error) == (True, None, None)
    assert rosie.robot is home.robot("Rosie")


@pytest.mark.asyncio
async def test_watching_all_robots_outlives_one_that_cannot_be_watched(home: Home) -> None:
    robot, _, broker = await _setup()
    cloud = _Cloud(broker)
    cloud.reported = {"batPct": 80, "cleanMissionStatus": {"phase": "run", "cycle": "clean"}}
    home.account.prime_robot = AsyncMock(return_value=robot)  # type: ignore[method-assign]
    bad = MagicMock(spec=PrimeRobot)
    bad.watch_current_state.side_effect = bad.watch_online.side_effect = ShadowError("refused")
    _two_robots(home, bad)

    async with aclosing(home.watch_current_states()) as reports:
        first = {(one := await anext(reports)).robot.name: one for _ in range(2)}
        # The caller is slow: of two changes only the newest counts.
        cloud.report(broker.live, batPct=79)
        cloud.report(broker.live, batPct=78)
        await asyncio.sleep(0.02)
        later = await anext(reports)

    assert first["Rosie"].state is not None
    assert first["Rosie"].state.activity is RobotActivity.CLEANING
    assert isinstance(first["Max"].error, ShadowError)
    assert later.state is not None and later.state.bat_pct == 78
    await robot.disconnect()


@pytest.mark.asyncio
async def test_a_robot_that_goes_offline_is_reported_again(home: Home) -> None:
    robot, _, broker = await _setup()
    cloud = _Cloud(broker)
    cloud.reported = {"batPct": 80, "connected": True}
    home.account.prime_robot = AsyncMock(return_value=robot)  # type: ignore[method-assign]

    async with asyncio.timeout(2), aclosing(home.watch_current_states()) as reports:
        first = await anext(reports)
        cloud.report(broker.live, "rw-constatus", connected=False)
        second = await anext(reports)
        cloud.report(broker.live, batPct=79)
        third = await anext(reports)

    assert [(one.state and one.state.bat_pct, one.online) for one in (first, second, third)] == [
        (80, True), (80, False), (79, False)]
    await robot.disconnect()


@pytest.mark.asyncio
async def test_a_robot_that_does_not_say_whether_it_is_online_is_followed(home: Home) -> None:
    async def states() -> Any:
        yield CurrentStateShadow(bat_pct=80)

    robot = MagicMock(spec=PrimeRobot)
    robot.watch_current_state = states
    robot.watch_online.side_effect = ShadowError("no such shadow")
    home.account.prime_robot = AsyncMock(return_value=robot)  # type: ignore[method-assign]

    reports = [one async for one in home.watch_current_states()]

    assert [(one.online, one.error) for one in reports] == [(None, None)]


@pytest.mark.asyncio
async def test_leaving_the_loop_ends_every_watch_and_it_ends_when_all_have(home: Home) -> None:
    left: list[str] = []

    async def states(forever: bool) -> Any:
        try:
            yield CurrentStateShadow(bat_pct=80)
            if forever:
                await asyncio.Event().wait()
        finally:
            left.append("closed")

    robot = MagicMock(spec=PrimeRobot)
    robot.watch_current_state = robot.watch_online = lambda: states(True)
    home.account.prime_robot = AsyncMock(return_value=robot)  # type: ignore[method-assign]
    async with aclosing(home.watch_current_states()) as reports:
        await anext(reports)
    assert left == ["closed"] * 2

    robot.watch_current_state = lambda: states(False)
    async with asyncio.timeout(1):
        assert len([one async for one in home.watch_current_states()]) == 1


@pytest.mark.asyncio
async def test_an_unexpected_error_while_watching_reaches_the_caller(home: Home) -> None:
    broken = MagicMock(spec=PrimeRobot)
    broken.watch_current_state.side_effect = ZeroDivisionError
    broken.watch_online.side_effect = ShadowError("refused")
    home.account.prime_robot = AsyncMock(return_value=broken)  # type: ignore[method-assign]

    with pytest.raises(ZeroDivisionError):
        await asyncio.wait_for(anext(home.watch_current_states()), 1)


# --- open_home ------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("access", [
    (None, None, None), ("user@example.com",), ("user@example.com", "", "DE"),
])
async def test_half_a_login_is_an_error_and_not_an_empty_home(access: tuple[Any, ...]) -> None:
    """As from variables of the environment that are not set."""
    with patch.object(account_module, "login", AsyncMock()) as login:
        with pytest.raises(InvalidArgumentError, match="or none of them"):
            async with open_home(*access):
                pass
    login.assert_not_awaited()


@pytest.mark.asyncio
async def test_open_home_makes_a_session_and_closes_everything() -> None:
    fake_login = AsyncMock(return_value=_login())
    with patch.object(account_module, "login", fake_login):
        async with open_home("user@example.com", "pw", "DE", app_id="MINE") as home:
            session = fake_login.await_args.args[0]
            assert not session.closed
            robot = MagicMock(spec=PrimeRobot)
            home.account._prime_robots.add(robot)

    assert session.closed
    robot.disconnect.assert_awaited_once_with()
    assert fake_login.await_args.args[1:] == ("user@example.com", "pw", "DE")
    assert fake_login.await_args.kwargs["app_id"] == "MINE"


@pytest.mark.asyncio
async def test_a_session_of_the_caller_stays_open_and_an_own_one_never_leaks() -> None:
    made: list[aiohttp.ClientSession] = []

    async def refused(session: aiohttp.ClientSession, *_: Any, **__: Any) -> LoginResult:
        made.append(session)
        raise AuthCredentialsError("no")

    async with aiohttp.ClientSession() as mine:
        with patch.object(account_module, "login", AsyncMock(return_value=_login())):
            async with open_home("user@example.com", "pw", "DE", session=mine):
                pass
        assert not mine.closed
    with patch.object(account_module, "login", refused), pytest.raises(AuthCredentialsError):
        async with open_home("user@example.com", "pw", "DE"):
            pass
    assert made[0].closed
