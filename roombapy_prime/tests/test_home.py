"""A home with Prime and Classic robots on one account.

The REST clients are the real ones on a fake cloud, the Prime robots run against the
fake broker of test_watch_reconnect.py. The answers are SYNTHETIC; the history, the
parts and the map of the Classic robot are recorded ones of an i3+.
"""
from __future__ import annotations

import asyncio
import copy
import functools
import json
import time
from contextlib import aclosing
from dataclasses import replace
from datetime import time as clock
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest

from roombapy_prime import (
    AuthCredentialsError,
    AuthError,
    ClassicEphemeralRobot,
    ClassicRobot,
    ClassicSmartRobot,
    CloudAccount,
    ErrorReason,
    Home,
    InvalidArgumentError,
    NotSupportedError,
    PrimeRobot,
    Robot,
    RobotKind,
    RobotNotReadyError,
    Room,
    SmartRobot,
    ShadowConnectionError,
    ShadowError,
    UnknownRobotError,
    account as account_module,
    home as home_module,
    open_home,
)
from roombapy_prime._mqtt_connection import MqttConnection
from roombapy_prime._prime_repair import ConnectionRepair
from roombapy_prime._redact import mask_id
from roombapy_prime.auth import CloudCredentials, LoginResult, RobotLoginEntry
from roombapy_prime.models import (
    ClassicMap,
    RobotState,
    MissionResult,
    P2MapData,
    RobotActivity,
)
from roombapy_prime.rest import CloudRestClient

from roombapy_prime.tests.test_watch_reconnect import (
    BLID as PRIME,
    _Broker,
    _Cloud,
    _token,
    _until,
)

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


def _login(prefix: str | None = "irbt", **robots: RobotLoginEntry) -> LoginResult:
    return LoginResult(
        irbt_topic_prefix=prefix, deployment={"irbtTopics": prefix},
        raw={}, mqtt_endpoint="m.example.invalid", connection_tokens=[],
        credentials=CloudCredentials(
            access_key_id="A", secret_key="B", session_token="C", cognito_id="D"),
        http_base="https://example.invalid", http_base_auth="https://example.invalid",
        robots=robots or {
            PRIME: RobotLoginEntry(name="Downstairs", sku="G185020"),
            CLASSIC: RobotLoginEntry(name="Upstairs", sku="i355640"),
            UNKNOWN: RobotLoginEntry(sku="ZZZ9999"),
        },
    )


def _home_of(*entries: RobotLoginEntry) -> Home:
    return Home(CloudAccount(
        None, "user@example.com", "pw", "DE",  # type: ignore[arg-type]
        _login(**{f"ID{i}": one for i, one in enumerate(entries)})))


def _prime_mock(blid: str = PRIME, name: str = "Downstairs") -> MagicMock:
    robot = MagicMock(
        spec=PrimeRobot, blid=blid, connection="cloud", can_control=True, _own_entry=None)
    robot.name = name
    robot._source.return_value = robot
    robot._states = functools.partial(Robot._states, robot)
    return robot


def _put_in(home: Home, *robots: MagicMock) -> None:
    """In the place of the robots that the home would make."""
    listed = home.account._login_result.robots
    for robot in robots:
        listed.setdefault(robot.blid, RobotLoginEntry(name=robot.name, sku="G185020"))
        home._keep(robot)


def _broker_of(home: Home, **token: Any) -> _Broker:
    """The cloud that the real Prime robot of this home connects to."""
    broker = _Broker()
    home.account._login_result.connection_tokens.append(_token(**token))
    client = home.account._connection_for(PRIME)
    client._connection.build = broker.build  # type: ignore[method-assign,assignment]
    client.SUBACK_TIMEOUT_SECONDS = 0.05
    return broker


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch) -> Home:
    async def answer(_method: str, url: str, **_: Any) -> Any:
        return _ANSWERS[url.split("example.invalid")[1]]

    monkeypatch.setattr(CloudRestClient, "_request", staticmethod(answer))
    return Home(CloudAccount(
        None, "user@example.com", "pw", "DE", _login()))  # type: ignore[arg-type]


def test_a_home_has_robots_of_both_kinds(home: Home) -> None:
    assert [(one.name, one.sku, one.kind, one.can_control) for one in home.robots] == [
        ("Downstairs", "G185020", "prime", True), ("Upstairs", "i355640", "classic_smart", False),
        (UNKNOWN, "ZZZ9999", "unknown", False),
    ]
    assert home.robot("Upstairs") is home.robot(CLASSIC) is home.robots[1]
    assert CLASSIC not in repr(home.robots)
    assert home.robot("upstairs ") is home.robot("Upstairs")


@pytest.mark.parametrize(("login", "kind"), [
    ("login_response_smart_tier.json", ClassicSmartRobot),
    ("login_response_ephemeral.json", ClassicEphemeralRobot),
])
def test_a_recorded_login_makes_a_robot_of_its_kind(login: str, kind: type[Robot]) -> None:
    """An i7 and a 980."""
    (answer,) = json.loads((_FIXTURES / login).read_text())["robots"].values()
    home = _home_of(RobotLoginEntry.from_json(answer))

    robot = home.robot()

    assert type(robot) is kind
    assert hasattr(robot, "clean_rooms") is isinstance(robot, SmartRobot)
    assert robot.kind in (RobotKind.CLASSIC_SMART, RobotKind.CLASSIC_EPHEMERAL)


@pytest.mark.parametrize(("sku", "cap", "kind"), [
    ("G185020", {}, PrimeRobot),
    ("ZZZ9999", {"pmaps": 5}, Robot),
    # A Combo Essential in a recording of Roomba+: maps, but none of rooms.
    ("y014020", {"maps": 4}, ClassicEphemeralRobot),
    ("i355640", {"pmaps": 0, "pose": 1}, ClassicEphemeralRobot),
    ("i355640", {"pmaps": "5", "pose": 1}, ClassicEphemeralRobot),
    # Nothing said, as by a 600: the model decides.
    ("R694020", {}, ClassicEphemeralRobot),
    ("y014020", None, ClassicEphemeralRobot),
    ("i355640", {}, ClassicSmartRobot),
    ("m611020", None, ClassicSmartRobot),
    ("e515020", None, ClassicEphemeralRobot),
])
def test_the_kind_follows_what_the_robot_can(
    sku: str, cap: dict[str, Any] | None, kind: type[Robot]
) -> None:
    """SYNTHETIC, but for what is said about each."""
    assert type(_home_of(RobotLoginEntry.from_json({"sku": sku, "cap": cap})).robot()) is kind


def test_a_robot_can_be_asked_for_by_its_kind(home: Home) -> None:
    downstairs, upstairs, _ = home.robots

    assert home.robot("Downstairs", PrimeRobot) is home.robot("Downstairs", SmartRobot) is downstairs
    assert home.robot(of_type=ClassicRobot) is upstairs
    with pytest.raises(NotSupportedError, match="No PrimeRobot here: 'Upstairs' is a ClassicSm"):
        home.robot("Upstairs", PrimeRobot)
    for wanted, of_type in ((0, Robot), ("Upstairs", "SmartRobot"), ("Upstairs", RobotKind.PRIME)):
        with pytest.raises(InvalidArgumentError, match="name or its id, not 0|class, such as"):
            home.robot(wanted, of_type)  # type: ignore[call-overload]
    ephemeral = _home_of(RobotLoginEntry.from_json({"sku": "R980040", "name": "Attic"}))
    with pytest.raises(NotSupportedError, match="'Attic' is a ClassicEphemeralRobot, which keeps no maps"):
        ephemeral.robot("Attic", SmartRobot)
    with pytest.raises(InvalidArgumentError, match="Several") as caught:
        home.robot(of_type=SmartRobot)
    assert caught.value.reason is ErrorReason.ROBOT_AMBIGUOUS


@pytest.mark.parametrize(("name", "error", "says"), [
    ("Upstair", UnknownRobotError, "No robot 'Upstair'.*'Downstairs', 'Upstairs'"),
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

    assert of("Downstairs").robot().blid == "ID0"
    with pytest.raises(InvalidArgumentError, match="Several"):
        of("Downstairs", "Downstairs").robot("Downstairs")
    assert of("Downstairs", "Downstairs").robot("ID1").blid == "ID1"
    assert of("ID1", "Downstairs").robot("ID1").name == "Downstairs"
    assert of("downstairs", "Downstairs").robot("Downstairs").blid == "ID1"
    with pytest.raises(InvalidArgumentError, match="Several"):
        of("downstairs", "Downstairs").robot("DOWNSTAIRS")


@pytest.mark.asyncio
async def test_history_parts_and_rooms_read_the_same_for_both_kinds(home: Home) -> None:
    downstairs, upstairs = home.robot("Downstairs"), home.robot("Upstairs")

    assert [(await one.list_missions())[0].result for one in (downstairs, upstairs)] == [
        MissionResult.COMPLETED, MissionResult.COMPLETED]
    assert [len(await one.list_parts()) for one in (downstairs, upstairs)] == [0, 4]
    assert await downstairs.list_rooms() == [
        Room("5", "Hall", False, "M1", "Home"), Room("5", "Rug", True, "M1", "Home")]
    classic = await upstairs.list_rooms()
    assert [(one.room_id, one.name, one.is_zone, one.map_name) for one in classic] == [
        ("1", "Salon", False, "Dom"), ("4", "Kuchnia", False, "Dom"), ("5", "Hol", False, "Dom")]
    assert {one.map_id for one in classic} == {_ANSWERS[f"/v1/{CLASSIC}/pmaps"][0]["pmap_id"]}


@pytest.mark.asyncio
async def test_maps_read_the_same_for_both_kinds(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(_ANSWERS, "/v1/p2maps/M1", {
        **_ANSWERS["/v1/p2maps/M1"], "active_p2mapv_id": "V1", "user_p2mapv_id": "V2"})
    monkeypatch.setitem(_ANSWERS, "/v1/p2maps/M1/versions/V2", {})
    (recorded,) = _ANSWERS[f"/v1/{CLASSIC}/pmaps"]
    downstairs, upstairs = (home.robot(one, SmartRobot) for one in ("Downstairs", "Upstairs"))

    (prime,), (classic,) = await downstairs.list_maps(), await upstairs.list_maps()

    assert (prime.map_id, prime.name, prime.version) == ("M1", "Home", "V2")
    assert prime.rooms == [Room("5", "Hall", False, "M1", "Home")]
    assert prime.zones == [Room("5", "Rug", True, "M1", "Home")]
    assert (classic.map_id, classic.name) == (recorded["pmap_id"], "Dom")
    assert [one.name for one in classic.rooms] == ["Salon", "Kuchnia", "Hol"]
    assert classic.zones == []
    assert isinstance(prime.stored, P2MapData) and isinstance(classic.stored, ClassicMap)
    assert classic.version == classic.stored.map_version is not None


@pytest.mark.asyncio
async def test_what_was_never_named_has_no_name(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty text on the wire, as in the recorded floor plan of the i3+."""
    path, room = f"/v1/{CLASSIC}/pmaps", {"room_id": "5", "room_metadata": {"name": "", "region_type": "rid"}}
    (classic,) = copy.deepcopy(_ANSWERS[path])
    classic["active_pmapv_details"]["map_header"]["name"] = ""
    classic["active_pmapv_details"]["regions"][0]["name"] = ""
    monkeypatch.setitem(_ANSWERS, path, [classic])
    monkeypatch.setitem(_ANSWERS, "/v1/p2maps", [{"p2map_id": "M1", "name": "", "rooms_metadata": [room]}])
    monkeypatch.setitem(_ANSWERS, "/v1/p2maps/M1", {"p2map_id": "M1", "name": "", "rooms_metadata": [room]})

    for robot in (home.robot(one, SmartRobot) for one in ("Downstairs", "Upstairs")):
        (one,) = await robot.list_maps()
        assert (one.name, one.rooms[0].name, one.rooms[0].map_name) == (None, None, None)


@pytest.mark.asyncio
async def test_what_a_caller_asks_for_reaches_the_cloud(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[dict[str, str]] = []

    async def answer(_method: str, _url: str, **how: Any) -> Any:
        asked.append(how["query"])
        return []

    monkeypatch.setattr(CloudRestClient, "_request", staticmethod(answer))
    downstairs = home.robot("Downstairs")
    await downstairs.list_missions()
    await downstairs.list_missions(limit=7, before=1787562322, include_cancelled=True)
    await downstairs.list_rooms()

    plain, chosen, maps = asked
    assert "7" in chosen.values() and "1787562322" in chosen.values()
    hides_canceled = "omit_quickly_canceled_not_scheduled"
    assert hides_canceled in plain.values() and hides_canceled not in chosen.values()
    assert PRIME in maps.values()


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["Downstairs", "Upstairs"])
@pytest.mark.parametrize(("wrong", "says"), [
    ({"limit": -1}, "limit is how many missions, not -1"),
    ({"limit": True}, "limit is how many missions, not True"),
    ({"before": "2026-08-24"}, "before is the started_at .*, not '2026-08-24'"),
    ({"before": 1.5}, "before is the started_at .*, not 1.5"),
])
async def test_missions_that_cannot_be_asked_for(
    home: Home, monkeypatch: pytest.MonkeyPatch, name: str, wrong: dict[str, Any], says: str
) -> None:
    monkeypatch.setattr(
        CloudRestClient, "_request", staticmethod(AsyncMock(side_effect=AssertionError("asked"))))
    with pytest.raises(InvalidArgumentError, match=says):
        await home.robot(name).list_missions(**wrong)


@pytest.mark.asyncio
@pytest.mark.parametrize("call", [
    "start", "pause", "resume", "stop", "dock", "find", "get_current_state", "is_online",
])
async def test_what_a_robot_cannot_do_says_so(home: Home, call: str) -> None:
    with pytest.raises(NotSupportedError, match=rf"{call}\(\) (does not|needs).*'Upstairs'") as caught:
        await getattr(home.robot("Upstairs"), call)()

    assert caught.value.reason is ErrorReason.NOT_SUPPORTED
    with pytest.raises(NotSupportedError, match=r"^clean_rooms\(\) needs"):
        await home.robot("Upstairs", SmartRobot).clean_rooms(["Salon"])
    # Each names the call that the caller wrote.
    with pytest.raises(NotSupportedError, match=rf"^{call}\(\) .*unknown"):
        await getattr(home.robot(UNKNOWN), call)()
    for robot in (home.robot("Upstairs"), home.robot(UNKNOWN)):
        for watch in ("watch_current_state", "watch_online"):
            with pytest.raises(NotSupportedError, match=rf"^{watch}\(\) "):
                await anext(getattr(robot, watch)())
    for read in ("list_missions", "list_parts"):
        with pytest.raises(NotSupportedError, match=rf"^{read}\(\) .*unknown"):
            await getattr(home.robot(UNKNOWN), read)()


@pytest.mark.asyncio
@pytest.mark.parametrize(("call", "args"), [
    ("get_current_settings", ()), ("change_settings", ()), ("list_schedules", ()),
    ("add_schedule", ([0], clock(9))),
    ("change_schedule", (None,)), ("remove_schedule", (None,)), ("run_favorite", ("Evening",)),
])
async def test_settings_schedules_and_favorites_say_what_they_need(
    home: Home, call: str, args: tuple[Any, ...]
) -> None:
    with pytest.raises(NotSupportedError, match=rf"^{call}\(\) needs"):
        await getattr(home.robot("Upstairs"), call)(*args)
    with pytest.raises(NotSupportedError, match=rf"^{call}\(\) .*unknown"):
        await getattr(home.robot(UNKNOWN), call)(*args)


@pytest.mark.asyncio
async def test_a_robot_connects_once_at_the_first_call(home: Home) -> None:
    broker = _broker_of(home)
    broker.connect_delay = 0.01
    sent: list[str] = []
    broker.on_publish = lambda _conn, _topic, payload: sent.append(json.loads(payload)["command"])
    robot = home.robot("Downstairs", PrimeRobot)
    assert broker.conns == []

    await asyncio.gather(robot.start(), robot.pause(), robot.find())

    assert (sorted(sent), len(broker.conns)) == (["find", "pause", "start"], 1)
    await home.close()
    assert broker.open_connections() == []
    with pytest.raises(ShadowConnectionError, match="This home was closed"):
        await robot.find()
    assert len(broker.conns) == 1


@pytest.mark.asyncio
async def test_rooms_are_cleaned_by_name_or_entry(home: Home) -> None:
    sent: list[dict[str, Any]] = []
    _broker_of(home).on_publish = (
        lambda _conn, _topic, payload: sent.append(json.loads(payload)))
    downstairs = home.robot("Downstairs", SmartRobot)
    _hall, rug = await downstairs.list_rooms()

    await downstairs.clean_rooms([rug], ordered=True)
    await downstairs.clean_rooms(["Hall", rug])

    assert [(one["p2map_id"], one["ordered"], one["regions"]) for one in sent] == [
        ("M1", 1, [{"region_id": "5", "type": "zid"}]),
        ("M1", 0, [{"region_id": "5", "type": "rid"}, {"region_id": "5", "type": "zid"}]),
    ]
    elsewhere = Room("5", "Hall", False, "M2", "Upstairs")
    for rooms in ([elsewhere], [rug, elsewhere], "Hall", [], [5]):
        with pytest.raises(InvalidArgumentError):
            await downstairs.clean_rooms(rooms)  # type: ignore[arg-type]
    assert len(sent) == 2
    await home.close()


@pytest.mark.asyncio
async def test_a_room_goes_to_its_own_map_when_two_maps_have_one_like_it(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(_ANSWERS, "/v1/p2maps", [{"p2map_id": "M1"}, {"p2map_id": "M2"}])
    monkeypatch.setitem(_ANSWERS, "/v1/p2maps/M2", {"p2map_id": "M2", "rooms_metadata": [_ROOM]})
    sent: list[dict[str, Any]] = []
    _broker_of(home).on_publish = (
        lambda _conn, _topic, payload: sent.append(json.loads(payload)))
    downstairs = home.robot("Downstairs", SmartRobot)

    for map_id in ("M1", "M2"):
        (hall,) = [one for one in await downstairs.list_rooms()
                   if (one.map_id, one.name) == (map_id, "Hall")]
        await downstairs.clean_rooms([hall])

    assert [one["p2map_id"] for one in sent] == ["M1", "M2"]
    await home.close()


@pytest.mark.asyncio
async def test_a_robot_that_did_not_connect_is_tried_again(home: Home) -> None:
    broker = _broker_of(home)
    broker.connect_fail = 1

    with pytest.raises(ShadowError):
        await home.robot("Downstairs").find()
    await home.robot("Downstairs").find()

    assert len(broker.open_connections()) == 1
    await home.close()


@pytest.mark.asyncio
async def test_an_expired_token_is_renewed_before_the_first_connection(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    broker = _broker_of(home, expires=int(time.time()) - 60)
    renewed = _login()
    renewed.connection_tokens.append(
        replace(_token(int(time.time()) + 3600), iot_token="renewed"))
    login = AsyncMock(return_value=renewed)
    monkeypatch.setattr(account_module, "login", login)
    client, used = home.account._connection_for(PRIME), []

    def build(timeout: float) -> Any:
        used.append(client._connection.token.iot_token)
        return broker.build(timeout)

    client._connection.build = build  # type: ignore[method-assign]

    await asyncio.gather(home.robot("Downstairs").find(), home.robot("Downstairs").find())

    login.assert_awaited_once()
    assert used == ["renewed"]
    await home.close()


@pytest.mark.asyncio
async def test_with_a_token_each_a_robot_uses_and_renews_its_own(
    monkeypatch: pytest.MonkeyPatch
) -> None:
    def login_with(**seconds: int) -> LoginResult:
        result = _login(**{blid: RobotLoginEntry(name=blid, sku="G185020") for blid in seconds})
        for blid, left in seconds.items():
            result.connection_tokens.append(replace(
                _token(int(time.time()) + left), client_id=f"client of {blid}", devices=[blid]))
        return result

    broker, used = _Broker(), []

    def build(connection: MqttConnection, timeout: float) -> Any:
        used.append(connection.token.client_id)
        return broker.build(timeout)

    monkeypatch.setattr(MqttConnection, "build", build)
    login = AsyncMock(return_value=login_with(P1=3600, P2=3600))
    monkeypatch.setattr(account_module, "login", login)

    async with Home(CloudAccount(
        None, "user@example.com", "pw", "DE", login_with(P1=3600, P2=-60),  # type: ignore[arg-type]
    )) as home:
        await home.robot("P1").find()
        login.assert_not_awaited()
        await home.robot("P2").find()
        login.assert_awaited_once()

    assert used == ["client of P1", "client of P2"]


@pytest.mark.asyncio
async def test_a_login_without_a_token_leaves_the_other_robots_usable(home: Home) -> None:
    assert await home.robot("Upstairs").list_missions()
    with pytest.raises(AuthError, match="no connection_tokens"):
        await home.robot("Downstairs").find()
    await home.close()


async def _renewed(home: Home, monkeypatch: pytest.MonkeyPatch, prefix: str) -> None:
    """A newer login of the account, with this topic prefix."""
    result = _login(prefix)
    result.connection_tokens.append(_token())
    monkeypatch.setattr(account_module, "login", AsyncMock(return_value=result))
    await home.account.relogin()


@pytest.mark.asyncio
async def test_a_topic_prefix_that_the_login_did_not_give_comes_with_the_next(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    home.account._login_result = _login(None)
    broker = _broker_of(home)
    downstairs = home.robot("Downstairs", PrimeRobot)
    with pytest.raises(RobotNotReadyError):
        await downstairs.find()
    for watch in ("watch_mission", "watch_dock", "watch_live_map", "watch_mission_timeline"):
        with pytest.raises(RobotNotReadyError, match=rf"^{watch}\(\) needs a topic prefix"):
            await anext(getattr(downstairs, watch)())

    await _renewed(home, monkeypatch, "irbt")
    await home.robot("Downstairs").find()

    assert broker.live.published[-1][0].startswith("irbt/")
    await home.close()


@pytest.mark.asyncio
async def test_a_new_topic_prefix_is_taken_by_the_robot_and_who_watches_it(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    broker = _broker_of(home)
    robot = home.robot("Downstairs", PrimeRobot)
    robot._repair._FIRST_RECONNECT_BACKOFF = 0.01
    robot._repair._SUBACK_RECHECK_SECONDS = 0.01
    async with aclosing(robot.watch_mission()) as reports:
        coming = asyncio.ensure_future(anext(reports))
        await _until(lambda: bool(broker.conns) and any(
            one.startswith("irbt/") for one in broker.live.subscribed))
        await _renewed(home, monkeypatch, "new")
        await home.account._connection_for(PRIME).reconnect(force=True)
        await _until(lambda: any(one.startswith("new/") for one in broker.live.subscribed))
        await robot.find()

        assert broker.live.published[-1][0].startswith("new/")
        assert (robot.irbt_topic_prefix, robot.topic_prefix_changed) == ("new", False)
        coming.cancel()
        await asyncio.wait({coming})
    await home.close()


@pytest.mark.asyncio
async def test_a_home_closed_while_a_robot_connects_leaves_no_connection(home: Home) -> None:
    broker = _broker_of(home)
    broker.connect_delay = 0.05
    command = asyncio.ensure_future(home.robot("Downstairs").find())
    await _until(lambda: bool(broker.conns))

    await home.close()

    with pytest.raises(ShadowConnectionError):
        await command
    assert broker.open_connections() == []


@pytest.mark.asyncio
async def test_a_robot_that_a_closed_home_looks_up_does_not_connect(home: Home) -> None:
    broker = _broker_of(home)
    await home.close()

    with pytest.raises(ShadowConnectionError, match="This home was closed"):
        await home.robot("Downstairs").find()
    assert broker.conns == []


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["Downstairs", "Upstairs"])
async def test_a_closed_home_says_so_also_for_what_the_cloud_keeps(home: Home, name: str) -> None:
    robot = home.robot(name, SmartRobot)
    await home.close()

    for call in (robot.list_missions, robot.list_parts, robot.list_rooms):
        with pytest.raises(ShadowConnectionError, match="This home was closed"):
            await call()


@pytest.mark.asyncio
async def test_a_closed_home_is_not_followed(home: Home) -> None:
    await home.close()

    with pytest.raises(ShadowConnectionError, match="This home was closed"):
        await anext(home.watch_current_states())


@pytest.mark.asyncio
async def test_a_closed_home_looks_up_no_household(home: Home) -> None:
    robot = home.robot("Downstairs", PrimeRobot)
    await home.close()

    with pytest.raises(ShadowConnectionError, match="This home was closed"):
        await robot.get_household_id()


def test_a_robot_says_whether_it_has_a_history(home: Home) -> None:
    assert [(one.kind, one.has_cloud_data) for one in home.robots] == [
        ("prime", True), ("classic_smart", True), ("unknown", False)]


@pytest.mark.parametrize("sent", [980, ["i3"], {"a": 1}])
def test_a_name_or_model_that_is_no_text_is_as_none(sent: Any) -> None:
    entry = RobotLoginEntry.from_json({"id": "X", "name": sent, "sku": sent})
    other = RobotLoginEntry.from_json({"id": "Y", "name": "Hall", "sku": "G185020"})

    home = _home_of(entry, other)

    assert home.robot("hall").sku == "G185020"
    assert (home.robot("ID0").name, home.robot("ID0").kind) == ("ID0", RobotKind.UNKNOWN)


@pytest.mark.asyncio
async def test_the_live_map_and_the_timeline_connect_by_themselves(home: Home) -> None:
    broker = _broker_of(home)
    robot = home.robot("Downstairs", PrimeRobot)

    async with aclosing(robot.watch_live_map(keep_alive_interval=999)) as positions:
        waiting = asyncio.ensure_future(anext(positions))
        await _until(lambda: bool(broker.conns) and any(
            "livemap" in topic for topic in broker.live.subscribed))
        waiting.cancel()
        await asyncio.wait({waiting})
    await robot.disconnect()
    await robot.request_mission_timeline()

    assert len(broker.conns) == 2
    await home.close()


@pytest.mark.asyncio
async def test_closing_the_home_ends_who_watches_one_robot(home: Home) -> None:
    broker = _broker_of(home)
    _Cloud(broker).reported = {"batPct": 80}
    async with asyncio.timeout(2), aclosing(home.robot("Downstairs").watch_current_state()) as states:
        await anext(states)
        await home.close()
        with pytest.raises(ShadowConnectionError, match="This home was closed"):
            await anext(states)


@pytest.mark.asyncio
async def test_an_account_of_the_caller_stays_open(home: Home) -> None:
    mine = _prime_mock()
    home.account._prime_robots.add(mine)

    await home.close()

    mine.disconnect.assert_not_awaited()


def test_a_robot_without_a_name_is_never_shown_with_its_whole_id(home: Home) -> None:
    nameless = home.robot(UNKNOWN)
    with pytest.raises(UnknownRobotError) as caught:
        home.robot("nobody")

    for text in (repr(nameless), str(caught.value), str(nameless._not_supported("x"))):
        assert UNKNOWN not in text
    assert mask_id(UNKNOWN) in repr(nameless)


def test_a_robot_that_left_the_account_keeps_its_name(home: Home) -> None:
    downstairs = home.robot("Downstairs")
    del home.account._login_result.robots[PRIME]

    assert (downstairs.name, downstairs.sku, downstairs.kind, downstairs.on_account) == (
        "Downstairs", "G185020", "prime", False)
    assert "'Downstairs'" in repr(downstairs)
    assert downstairs not in home.robots


# --- all robots at once ---------------------------------------------------


@pytest.mark.asyncio
async def test_the_states_of_all_robots_with_the_one_that_does_not_answer(home: Home) -> None:
    good, bad = _prime_mock(), _prime_mock("P2", "Max")
    good.get_current_state.return_value = RobotState(bat_pct=80)
    bad.get_current_state.side_effect = failure = ShadowError("no answer")
    good.is_online.return_value = False
    _put_in(home, good, bad)

    downstairs, other = await home.get_current_states()

    assert downstairs.state is not None
    assert (downstairs.robot.name, downstairs.state.bat_pct, downstairs.error) == ("Downstairs", 80, None)
    assert (other.robot.name, other.state, other.error) == ("Max", None, failure)
    assert (downstairs.is_online, other.is_online) == (False, None)

    good.is_online.side_effect = ShadowError("no answer")
    downstairs, _ = await home.get_current_states()
    assert (downstairs.state is not None, downstairs.is_online, downstairs.error) == (True, None, None)
    assert downstairs.robot is home.robot("Downstairs")


@pytest.mark.asyncio
async def test_watching_all_robots_outlives_one_that_cannot_be_watched(home: Home) -> None:
    broker = _broker_of(home)
    cloud = _Cloud(broker)
    cloud.reported = {"batPct": 80, "cleanMissionStatus": {"phase": "run", "cycle": "clean"}}
    bad = _prime_mock("P2", "Max")
    bad.watch_current_state.side_effect = bad.watch_online.side_effect = ShadowError("refused")
    _put_in(home, bad)

    async with aclosing(home.watch_current_states()) as reports:
        first = {(one := await anext(reports)).robot.name: one for _ in range(2)}
        # The caller is slow: of two changes only the newest counts.
        cloud.report(broker.live, batPct=79)
        cloud.report(broker.live, batPct=78)
        await asyncio.sleep(0.02)
        later = await anext(reports)

    assert first["Downstairs"].state is not None
    assert first["Downstairs"].state.activity is RobotActivity.CLEANING
    assert isinstance(first["Max"].error, ShadowError)
    assert later.state is not None and later.state.bat_pct == 78
    await home.close()


@pytest.mark.asyncio
async def test_a_robot_that_goes_offline_is_reported_again(home: Home) -> None:
    broker = _broker_of(home)
    cloud = _Cloud(broker)
    cloud.reported = {"batPct": 80, "connected": True}

    async with asyncio.timeout(2), aclosing(home.watch_current_states()) as reports:
        first = await anext(reports)
        cloud.report(broker.live, "rw-constatus", connected=False)
        second = await anext(reports)
        cloud.report(broker.live, batPct=79)
        third = await anext(reports)

    assert [(one.state and one.state.bat_pct, one.is_online) for one in (first, second, third)] == [
        (80, True), (80, False), (79, False)]
    await home.close()


@pytest.mark.asyncio
async def test_an_outage_of_the_cloud_is_reported_and_its_end_too(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ConnectionRepair, "OUTAGE_AFTER_SECONDS", 0.0)
    broker = _broker_of(home)
    _Cloud(broker).reported = {"batPct": 80, "connected": True}
    robot = home.robot("Downstairs")
    robot._repair._FIRST_RECONNECT_BACKOFF = 0.01

    async with (asyncio.timeout(4), aclosing(home.watch_current_states()) as reports,
                aclosing(robot.watch_online()) as changes):
        seen, online = [await anext(reports)], [await anext(changes)]
        broker.connect_fail = 4
        broker.live.drop()
        # Every attempt fails in the same way, and that is one report.
        for one, other in [await asyncio.gather(anext(reports), anext(changes)) for _ in range(2)]:
            seen.append(one)
            online.append(other)

    assert [(one.state and one.state.battery_percent, one.is_online) for one in seen] == [
        (80, True), (None, None), (80, True)]
    assert [one.error and one.error.reason for one in seen] == [
        None, ErrorReason.CONNECTION_FAILED, None]
    assert online == [True, None, True]
    await home.close()


@pytest.mark.asyncio
async def test_a_short_drop_is_no_report(home: Home) -> None:
    broker = _broker_of(home)
    cloud = _Cloud(broker)
    cloud.reported = {"batPct": 80, "connected": True}
    robot = home.robot("Downstairs")
    robot._repair._FIRST_RECONNECT_BACKOFF = robot._repair._SUBACK_RECHECK_SECONDS = 0.01

    async with asyncio.timeout(4), aclosing(home.watch_current_states()) as reports:
        await anext(reports)
        broker.connect_fail = 1
        broker.live.drop()
        await _until(lambda: len(robot.reconnect_log) >= 1)
        cloud.reported["batPct"] = 79
        cloud.report(broker.live, batPct=79)
        async for report in reports:
            assert report.error is None
            if report.state and report.state.battery_percent == 79:
                break
    await home.close()


@pytest.mark.asyncio
async def test_a_robot_that_does_not_say_whether_it_is_online_is_followed(home: Home) -> None:
    async def states() -> Any:
        yield RobotState(bat_pct=80)
        await asyncio.Event().wait()

    robot = _prime_mock()
    robot.watch_current_state = states
    robot.watch_online.side_effect = ShadowError("no such shadow")
    _put_in(home, robot)

    async with asyncio.timeout(1), aclosing(home.watch_current_states()) as reports:
        report = await anext(reports)

    assert (report.is_online, report.error) == (None, None)


@pytest.mark.asyncio
async def test_leaving_the_loop_or_closing_the_home_ends_every_watch(home: Home) -> None:
    left: list[str] = []

    async def states() -> Any:
        try:
            yield RobotState(bat_pct=80)
            await asyncio.Event().wait()
        finally:
            left.append("closed")

    robot = _prime_mock()
    robot.watch_current_state = robot.watch_online = states
    _put_in(home, robot)
    async with asyncio.timeout(1):
        async with aclosing(home.watch_current_states()) as reports:
            await anext(reports)
        assert left == ["closed"] * 2

        async for _report in home.watch_current_states():
            asyncio.get_running_loop().call_soon(lambda: asyncio.ensure_future(home.close()))
        assert left == ["closed"] * 4


@pytest.mark.asyncio
async def test_a_robot_that_cannot_be_watched_is_tried_again(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def states() -> Any:
        yield RobotState(bat_pct=80)
        await asyncio.Event().wait()

    async def online() -> Any:
        yield True

    monkeypatch.setattr(home_module, "RETRY_FIRST", 0.01)
    robot = _prime_mock()
    robot.watch_online = online
    down, gone = ShadowConnectionError("down"), ShadowError("gone")
    robot.watch_current_state.side_effect = [down, down, gone, states()]
    _put_in(home, robot)

    async with asyncio.timeout(2), aclosing(home.watch_current_states()) as reports:
        seen = [await anext(reports) for _ in range(3)]

    # The same error twice is one report.
    assert [one.error for one in seen] == [down, gone, None]
    assert (seen[2].state and seen[2].state.bat_pct, seen[2].is_online) == (80, True)


@pytest.mark.asyncio
async def test_an_error_waits_for_a_slow_caller(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also when the connection stands again before the caller looks."""
    async def states() -> Any:
        begun.append(1)
        if len(begun) == 1:
            yield RobotState(bat_pct=80)
            await seen_once.wait()
            raise gone
        await asyncio.Event().wait()

    async def online() -> Any:
        yield True
        await asyncio.Event().wait()

    monkeypatch.setattr(home_module, "RETRY_FIRST", 0.01)
    begun: list[int] = []
    seen_once, gone = asyncio.Event(), ShadowError("gone")
    robot = _prime_mock()
    robot.watch_current_state, robot.watch_online = states, online
    _put_in(home, robot)

    async with asyncio.timeout(1), aclosing(home.watch_current_states()) as reports:
        assert (await anext(reports)).error is None
        seen_once.set()
        await _until(lambda: len(begun) == 2)
        await asyncio.sleep(0.01)
        assert (await anext(reports)).error is gone


@pytest.mark.asyncio
@pytest.mark.parametrize("ticks", range(5))
async def test_leaving_that_is_cancelled_ends_every_watch(home: Home, ticks: int) -> None:
    running: set[str] = set()

    def states(name: str) -> Any:
        async def watch() -> Any:
            running.add(name)
            try:
                yield RobotState(bat_pct=80)
                await asyncio.Event().wait()
            finally:
                running.discard(name)
        return watch

    for blid, name in ((PRIME, "Downstairs"), ("P2", "Max")):
        robot = _prime_mock(blid, name)
        robot.watch_current_state, robot.watch_online = states(name), states(name + " online")
        _put_in(home, robot)

    async def follow() -> None:
        async with aclosing(home.watch_current_states()) as reports:
            async for _ in reports:
                pass

    caller = asyncio.ensure_future(follow())
    await _until(lambda: len(running) == 4)
    caller.cancel()
    for _ in range(ticks):
        await asyncio.sleep(0)
    caller.cancel()
    await asyncio.wait({caller})
    await asyncio.sleep(0.01)

    assert running == set()


@pytest.mark.asyncio
@pytest.mark.parametrize("closes", [True, False])
async def test_nothing_runs_on_when_the_loop_has_ended(home: Home, closes: bool) -> None:
    """A watch takes a moment to unsubscribe, and the loop waits for that."""
    running: set[str] = set()

    def states(name: str) -> Any:
        async def watch() -> Any:
            running.add(name)
            try:
                yield RobotState(bat_pct=80)
                await asyncio.Event().wait()
            finally:
                await asyncio.sleep(0.02)
                running.discard(name)
        return watch

    robot = _prime_mock()
    robot.watch_current_state, robot.watch_online = states("state"), states("online")
    _put_in(home, robot)

    async def follow() -> None:
        async for _ in home.watch_current_states():
            pass

    caller = asyncio.ensure_future(follow())
    await _until(lambda: len(running) == 2)
    if closes:
        await home.close()
    else:
        caller.cancel()
    await asyncio.wait({caller})

    assert running == set()


@pytest.mark.asyncio
async def test_a_refused_login_is_not_tried_again(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(home_module, "RETRY_FIRST", 0.001)
    robot = _prime_mock()
    robot.watch_current_state.side_effect = robot.watch_online.side_effect = (
        AuthCredentialsError("no"))
    _put_in(home, robot)

    async with aclosing(home.watch_current_states()) as reports:
        assert isinstance((await anext(reports)).error, AuthCredentialsError)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(anext(reports), 0.05)
    robot.watch_current_state.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("call", ["watch_current_state", "watch_online"])
async def test_an_unexpected_error_while_watching_reaches_the_caller(
    home: Home, call: str
) -> None:
    async def forever() -> Any:
        await asyncio.Event().wait()
        yield

    broken = _prime_mock()
    broken.watch_current_state = broken.watch_online = forever
    setattr(broken, call, MagicMock(side_effect=ZeroDivisionError))
    _put_in(home, broken)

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
@pytest.mark.parametrize("country", ["Germany", "D", "49", 49])
async def test_a_country_is_two_letters(country: Any) -> None:
    with patch.object(account_module, "login", AsyncMock()) as login:
        with pytest.raises(InvalidArgumentError, match='two letters, such as "DE"'):
            async with open_home("user@example.com", "pw", country):
                pass
    login.assert_not_awaited()


@pytest.mark.asyncio
async def test_open_home_makes_a_session_and_closes_everything() -> None:
    fake_login = AsyncMock(return_value=_login())
    with patch.object(account_module, "login", fake_login):
        async with open_home("user@example.com", "pw", "DE", app_id="MINE") as home:
            session = fake_login.await_args.args[0]
            assert not session.closed
            robot = _prime_mock()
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


@pytest.mark.parametrize(("said", "version"), [("lewis+24.29.5", "lewis+24.29.5"), (None, None), (7, None)])
def test_the_software_of_a_robot_is_that_of_the_login(said: Any, version: str | None) -> None:
    home = _home_of(RobotLoginEntry.from_json({"sku": "i355640", "softwareVer": said}))

    assert home.robots[0].software_version == version
