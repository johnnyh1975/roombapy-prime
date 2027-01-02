"""The examples in docs/protocol/ run, and send what the text says."""

from __future__ import annotations

import ast
import asyncio
import io
import json
import re
import tarfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest

from roombapy_prime import (
    Room,
    AuthConnectionError,
    AuthCredentialsError,
    AuthError,
    ClassicSmartRobot,
    AuthRateLimitedError,
    CloudAccount,
    CloudCredentials,
    ErrorReason,
    CommandError,
    ConnectionToken,
    DiscoveredRobot,
    Home,
    PrimeRobot,
    LoginResult,
    RobotKind,
    RobotLoginEntry,
    ShadowConnectionError,
    ShadowError,
    open_home,
    RoombaError,
    InvalidArgumentError,
    RestServerError,
    SmartRobot,
)
from roombapy_prime import account as account_module
from roombapy_prime.models import (
    ClassicMap,
    RobotState,
    FavoriteV1,
    FirmwareItem,
    MissionImageReview,
    MissionTimelineReport,
    PartsCatalog,
    RobotPartsInfo,
    RobotSerialInfo,
    RobotSettings,
    RoutineCommand,
    RoutinesDefaultsResponse,
    TimeEstimates,
    parse_active_map_versions,
    parse_mission_history,
)
from roombapy_prime.models.p2map_info import P2MapData
from roombapy_prime.models.livemap import parse_livemap_message_data
from roombapy_prime.models.mission_control import MissionCommandType
from roombapy_prime.mqtt_client import PrimeMqttClient, RobotChannel, ShadowResponse
from roombapy_prime.rest import ClassicRestClient, PrimeRestClient
from roombapy_prime.tests.test_classic_local import _Robot
from roombapy_prime.tests.test_home import _prime_mock, _put_in

_DOCS = Path(__file__).resolve().parents[2] / "docs" / "protocol"
_CLASSIC_PMAPS = Path(__file__).parent / "fixtures" / "classic_pmaps_i3plus.json"
_CLASSIC_HISTORY = Path(__file__).parent / "fixtures" / "classic_missionhistory_i3plus.json"

# SYNTHETIC: the key names are those of a recorded answer, see
# test_models.py; the rooms are made up.
_MAPS = [{
    "p2map_id": "MAP1",
    "name": "Home",
    "rooms_metadata": [
        {"room_id": "11", "room_metadata": {"name": "Kitchen", "region_type": "rid"}},
        {"room_id": "12", "room_metadata": {"name": "Hall", "region_type": "rid"}},
    ],
}]
_STATE = {"cleanMissionStatus": {"phase": "run", "operatingMode": 6, "error": 0}}


def _example(heading: str, document: str) -> str:
    """The Python blocks of one section, as one program."""
    text = (_DOCS / document).read_text(encoding="utf-8")
    section = text.split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]
    blocks = re.findall(r"```python\n(.*?)```", section, re.S)
    assert blocks, heading
    return "\n".join(blocks)


async def _run(
    heading: str, document: str = "commands.md", **names: Any
) -> tuple[dict[str, Any], MagicMock]:
    """Run a section's example; its variables and the MQTT client it used."""
    mqtt = MagicMock(spec=PrimeMqttClient)
    mqtt.publish_cmd = AsyncMock(return_value=True)
    mqtt.publish_cmd_payload = AsyncMock(return_value=True)
    mqtt.get_shadow = AsyncMock(
        return_value=ShadowResponse(topic="t", payload={"state": {"reported": _STATE}})
    )
    rest = MagicMock(spec=PrimeRestClient)
    rest.list_maps = AsyncMock(return_value=parse_active_map_versions(_MAPS))
    rest._rooms_to_clean = rest.list_rooms = AsyncMock(
        return_value=rest.list_maps.return_value[0].rooms_metadata)
    rest._map_and_rooms = AsyncMock(return_value=(
        P2MapData.from_json(_MAPS[0]), rest.list_maps.return_value[0].rooms_metadata))
    rest.list_favorites = AsyncMock(return_value=[FavoriteV1(
        name="Evening", favorite_id="FAV1",
        command_defs=[RoutineCommand(
            command_type=MissionCommandType.START, asset_id="0123456789ABCDEF", map_id="MAP1",
        )],
    )])
    robot = PrimeRobot(
        blid="0123456789ABCDEF", mqtt_client=mqtt, rest_client=rest, irbt_topic_prefix="prefix",
    )
    scope: dict[str, Any] = {"robot": robot, "rest": rest, **names}
    code = compile(
        _example(heading, document), str(_DOCS / document), "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT
    )
    result = eval(code, scope)  # noqa: S307 - our own document
    if result is not None:
        await result
    return scope, mqtt


@pytest.mark.asyncio
async def test_simple_commands() -> None:
    robot = MagicMock(spec=PrimeRobot)
    await _run("Simple commands", robot=robot)
    robot.start.assert_awaited_once_with(wait=60)


@pytest.mark.asyncio
async def test_clean_rooms_names_the_map_and_both_rooms() -> None:
    _, mqtt = await _run("Clean rooms")
    payload, second = [call.args[1] for call in mqtt.publish_cmd_payload.await_args_list]
    assert (second["p2map_id"], second["regions"]) == ("MAP1", [{"region_id": "11", "type": "rid"}])
    assert payload["command"] == "start"
    assert payload["p2map_id"] == "MAP1"
    assert payload["ordered"] == 1
    assert payload["initiator"] == "localApp"
    assert payload["regions"] == [
        {"region_id": "11", "type": "rid"}, {"region_id": "12", "type": "rid"},
    ]


@pytest.mark.asyncio
async def test_choose_how_to_clean_sets_the_mode_on_each_region() -> None:
    _, mqtt = await _run("Choose how to clean")
    one, two = [call.args[1]["regions"] for call in mqtt.publish_cmd_payload.await_args_list]
    assert [region["params"]["operatingMode"] for region in one] == [2, 2]
    assert [region["params"]["operatingMode"] for region in two] == [2, 4]


@pytest.mark.asyncio
async def test_run_a_favorite_sends_the_stored_command_with_its_id() -> None:
    _, mqtt = await _run("Run a favorite")
    payload = mqtt.publish_cmd_payload.await_args.args[1]
    assert (payload["favorite_id"], payload["p2map_id"]) == ("FAV1", "MAP1")


@pytest.mark.asyncio
async def test_know_whether_it_worked(capsys: pytest.CaptureFixture[str]) -> None:
    robot = MagicMock(spec=PrimeRobot)
    docked = RobotState.from_json({"cleanMissionStatus": {"phase": "charge"}})
    robot.dock = AsyncMock(side_effect=[
        docked, CommandError("busy", state=docked),
        CommandError("no", reason=ErrorReason.PUBLISH_NOT_DELIVERED),
        ShadowError("away"),
    ])
    for _ in range(4):
        await _run("Know whether it worked", robot=robot)
    assert capsys.readouterr().out.splitlines() == [
        "the robot is docked", "the robot did not react, it is docked", "nobody took it",
        "the robot cannot be reached: away",
    ]


# SYNTHETIC: a mission of two rooms, with the keys and the order of events of
# the recorded ones (newest first, not strictly).
_MISSION = {
    "startTime": 1000, "timestamp": 2200, "durationM": 20, "sqft": 90,
    "done": "cncl", "done_raw": "usrEnd",
    "timeline": {"finEvents": [
        {"ts": 1700, "ets": 1710, "type": "error", "error": {"value": 46}},
        {"ts": 1100, "ets": 1600, "type": "room",
         "room": {"rid": "11", "status": 0, "totalArea": 60}},
        {"ts": 1650, "ets": 2100, "type": "room",
         "room": {"rid": "12", "status": 5, "totalArea": 30}},
        {"ts": 1000, "type": "start"},
    ]},
}


@pytest.mark.asyncio
async def test_read_the_history(capsys: pytest.CaptureFixture[str]) -> None:
    rest = MagicMock(spec=PrimeRestClient)
    rest.list_missions = AsyncMock(return_value=parse_mission_history([_MISSION]))
    await _run("Read the history", "missions.md", rest=rest, blid="0123456789ABCDEF")
    assert capsys.readouterr().out == (
        "1970-01-01 00:16:40+00:00 cancelled_by_user 20 min 90 sq ft\n")


@pytest.mark.asyncio
async def test_read_the_history_of_a_classic_robot_pages_from_the_oldest() -> None:
    recorded = json.loads(_CLASSIC_HISTORY.read_text(encoding="utf-8"))
    classic = MagicMock(spec=ClassicRestClient)
    classic.list_missions = AsyncMock(return_value=parse_mission_history(recorded))
    account = MagicMock()
    account.classic_rest.return_value = classic
    scope, _ = await _run(
        "Read the history of a Classic robot", "missions.md",
        home=MagicMock(account=account), blid="0123456789ABCDEF",
    )
    assert [m.square_feet_covered for m in scope["missions"]] == [78, 112, 228]
    oldest = min(m["startTime"] for m in recorded)
    assert classic.list_missions.await_args.kwargs["before"].timestamp() == oldest


@pytest.mark.asyncio
async def test_did_it_finish_tells_a_stop_by_the_user_and_the_errors() -> None:
    scope, _ = await _run(
        "Did it finish?", "missions.md", missions=parse_mission_history([_MISSION])
    )
    assert (scope["finished"], scope["stopped_by_user"], scope["errors"]) == (False, True, [46])


@pytest.mark.asyncio
async def test_rooms_of_a_mission_are_in_order_and_leave_out_the_unfinished() -> None:
    robot = MagicMock(spec=PrimeRobot)
    robot.list_rooms.return_value = [
        Room(one, name, False, None, None) for one, name in (("11", "Hall"), ("12", "Kitchen"))]
    scope, _ = await _run(
        "Rooms of a mission", "missions.md", mission=parse_mission_history([_MISSION])[0], robot=robot
    )
    assert [room.region_id for room in scope["visits"]] == ["11", "12"]
    assert scope["names"] == ["Hall"]


@pytest.mark.asyncio
async def test_follow_it_live_ends_with_the_mission(capsys: pytest.CaptureFixture[str]) -> None:
    async def reports() -> AsyncIterator[MissionTimelineReport]:
        for kind in ("room", "fin", "never read"):
            yield MissionTimelineReport.from_json({
                "event": [{"type": kind, "ts": 1100}], "finEvents": [{"type": "start", "ts": 1000}],
            })

    robot = MagicMock(spec=PrimeRobot)
    robot.watch_mission = reports
    await _run("Follow it live", "missions.md", robot=robot)
    assert capsys.readouterr().out == "room after 1 earlier events\nfin after 1 earlier events\n"


_BLID = "0123456789ABCDEF"


def _account() -> CloudAccount:
    login = LoginResult(
        mqtt_endpoint="mqtt.example.invalid", http_base="https://base.example.invalid",
        http_base_auth="https://auth.example.invalid",
        credentials=CloudCredentials("A", "S", "T", "us-east-1:0"),
        robots={
            _BLID: RobotLoginEntry(name="Downstairs", sku="G185020"),
            "CLASSIC1": RobotLoginEntry(name="Upstairs", sku="i355640"),
            "UNKNOWN1": RobotLoginEntry(name="New", sku="?"),
        },
        connection_tokens=[ConnectionToken("app-client", "tok", "sig", "auth", None, [_BLID])],
        raw={},
    )
    return CloudAccount(MagicMock(), "user@example.com", "secret", "DE", login)


_LOGIN = {"session": None, "username": "user@example.com", "password": "secret"}


@pytest.mark.asyncio
@pytest.mark.parametrize(("error", "advice"), [
    (AuthCredentialsError("x", reason=ErrorReason.ACCOUNT_LOCKED), "wait ten minutes"),
    (AuthCredentialsError("x"), "check user name"),
    (AuthRateLimitedError("x"), "close the iRobot app"),
    (AuthConnectionError("x"), "try again later"),
])
async def test_log_in_tells_the_causes_apart(
    error: AuthError, advice: str,
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(account_module, "login", AsyncMock(side_effect=error))
    with pytest.raises(AuthError):
        await _run("Log in", "connection.md", **_LOGIN)
    assert capsys.readouterr().out.startswith(advice)


@pytest.mark.asyncio
async def test_choose_a_robot_says_which_kind_each_is(capsys: pytest.CaptureFixture[str]) -> None:
    await _run("Choose a robot", "connection.md", account=_account())
    assert capsys.readouterr().out.splitlines() == [
        "Downstairs G185020 prime", "Upstairs i355640 classic", "New ? None",
    ]


@pytest.mark.asyncio
async def test_connect_and_read_asks_whether_the_robot_is_online(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    connect = AsyncMock()
    read = AsyncMock(return_value=ShadowResponse(
        topic="t", payload={"state": {"reported": {"connected": False}}},
    ))
    monkeypatch.setattr(PrimeMqttClient, "connect", connect)
    monkeypatch.setattr(PrimeMqttClient, "get_shadow", read)
    await _run("Connect and read", "connection.md", account=_account(), blid=_BLID)
    connect.assert_awaited_once()
    assert read.await_args is not None and read.await_args.args[0] == "rw-constatus"
    assert capsys.readouterr().out == "robot is online: False\n"


@pytest.mark.asyncio
async def test_watch_for_changes(capsys: pytest.CaptureFixture[str]) -> None:
    async def shadow(name: str) -> AsyncIterator[dict[str, Any]]:
        assert name == "rw-software"
        yield {"softwareVer": "1", "a": None}

    robot = MagicMock(spec=PrimeRobot)
    robot.watch_shadow = shadow
    await _run("Watch for changes", "connection.md", robot=robot)
    assert capsys.readouterr().out == "['a', 'softwareVer']\n"


@pytest.mark.asyncio
async def test_stay_connected_renews_through_the_account(monkeypatch: pytest.MonkeyPatch) -> None:
    connect = AsyncMock()
    monkeypatch.setattr(PrimeMqttClient, "connect", connect)
    account = _account()
    scope, _ = await _run("Stay connected", "connection.md", account=account, blid=_BLID)
    connect.assert_awaited_once()
    assert scope["robot"]._session.relogin is not None
    await scope["robot"].disconnect()


# SYNTHETIC maps, floor plan and answers: keys as in maps.md, rooms made up.
_VERSION = "260719T200542.799"
_SQUARE = [[0.0, 0.0], [2.0, 0.0], [2.0, 1.0], [0.0, 1.0], [0.0, 0.0]]


def _zone(zone_id: str, zone_type: str) -> dict[str, Any]:
    return {
        "type": "Feature", "id": zone_id, "properties": {"type": zone_type},
        "geometry": {"type": "Polygon", "coordinates": [_SQUARE]},
    }


def _floor_plan() -> bytes:
    """An archive like the one `download_map_bundle()` returns."""
    layers = {
        "rooms": [{
            "type": "Feature", "id": "11", "properties": {"name": "Kitchen"},
            "geometry": {"type": "Polygon", "coordinates": [_SQUARE]},
        }],
        "policyZones": [_zone("3", "KeepOutZone"), _zone("4", "NoMopZone")],
    }
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, features in layers.items():
            content = json.dumps({"type": "FeatureCollection", "features": features}).encode()
            member = tarfile.TarInfo(f"{name}.geojson")
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
    return buffer.getvalue()


def _map_rest(
    monkeypatch: pytest.MonkeyPatch, answers: dict[str, Any]
) -> tuple[PrimeRestClient, AsyncMock]:
    """The real client; only the HTTP request is answered here, by the end of its path."""
    rest = _account().prime_rest()

    async def answer(method: str, url: str, **kwargs: Any) -> Any:
        return next(value for end, value in answers.items() if url.endswith(end))

    request = AsyncMock(side_effect=answer)
    monkeypatch.setattr(rest, "_request", request)
    monkeypatch.setattr(rest, "_download_unsigned", AsyncMock(return_value=_floor_plan()))
    return rest, request


_LINK = {"/geojson": {"map_url": "https://example.invalid/plan.tar.gz"}}


@pytest.mark.asyncio
async def test_list_maps_and_rooms_takes_the_names_of_the_version(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rest, _ = _map_rest(monkeypatch, {
        "/v1/p2maps": _MAPS,
        "/p2maps/MAP1": {**_MAPS[0], "user_p2mapv_id": _VERSION},
        f"/versions/{_VERSION}": {"geojson_details": {"regions": [
            {"id": "12", "name": "Corridor"}, {"id": "20", "name": "Rug"},
        ]}},
    })
    robot = PrimeRobot(blid=_BLID, mqtt_client=MagicMock(spec=PrimeMqttClient), rest_client=rest)
    scope, _ = await _run("List maps and rooms", "maps.md", robot=robot)
    assert capsys.readouterr().out == "Home room 12 Corridor\nHome room 20 Rug\n"
    assert (scope["map_id"], scope["version"]) == ("MAP1", _VERSION)


@pytest.mark.asyncio
async def test_read_the_maps_of_a_classic_robot(capsys: pytest.CaptureFixture[str]) -> None:
    pmaps = json.loads(_CLASSIC_PMAPS.read_text(encoding="utf-8"))
    classic = MagicMock(spec=ClassicRestClient)
    classic.list_maps = AsyncMock(return_value=[ClassicMap.from_json(p) for p in pmaps])
    # SYNTHETIC: only the keys the example reads.
    classic.get_pmap_umf = AsyncMock(return_value={"maps": [{"points2d": [], "regions": []}]})
    account = MagicMock()
    account.classic_rest.return_value = classic
    await _run("Read the maps of a Classic robot", "maps.md",
               home=MagicMock(account=account), blid=_BLID)
    assert capsys.readouterr().out == "Dom {'1': 'Salon', '4': 'Kuchnia', '5': 'Hol'}\n"
    classic.get_pmap_umf.assert_awaited_once_with(
        _BLID, pmaps[0]["pmap_id"], pmaps[0]["user_pmapv_id"]
    )


@pytest.mark.asyncio
async def test_read_the_floor_plan_gives_the_outline_of_each_room(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rest, _ = _map_rest(monkeypatch, {
        **_LINK, "/v1/p2maps": _MAPS, "/p2maps/MAP1": {**_MAPS[0], "user_p2mapv_id": _VERSION},
        f"/versions/{_VERSION}": {}})
    robot = PrimeRobot(blid=_BLID, mqtt_client=MagicMock(spec=PrimeMqttClient), rest_client=rest)
    scope, _ = await _run(
        "Read the floor plan", "maps.md", robot=robot, rest=rest, map_id="MAP1", version=_VERSION
    )
    assert capsys.readouterr().out.startswith("11 Kitchen [(")
    assert [tuple(p) for p in scope["outlines"]["Kitchen"]] == [tuple(p) for p in _SQUARE]


@pytest.mark.asyncio
async def test_follow_the_robot_tells_positions_from_maps(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rest, _ = _map_rest(monkeypatch, {})

    async def watch() -> AsyncIterator[Any]:
        for message in (
            {"pos_update": {"cur_path": [7, 1.0, 2.0, 0.5, 5, 1700000000]}},
            {"map_update": {"livemap_url": "https://example.invalid/live.tar.gz"}},
            {"map_update": {}},
        ):
            yield parse_livemap_message_data(message)

    robot = MagicMock(spec=PrimeRobot)
    robot.watch_live_map = watch
    await _run("Follow the robot", "maps.md", robot=robot, rest=rest)
    assert capsys.readouterr().out == (
        "at (1.0, 2.0) facing 0.5\nnew map with ['policyZones', 'rooms']\n"
    )


@pytest.mark.asyncio
async def test_find_dirty_rooms_takes_the_high_scores(monkeypatch: pytest.MonkeyPatch) -> None:
    rest, _ = _map_rest(monkeypatch, {"/clean-score": {
        "clean_score_ranges": [0.6],
        "clean_scores": [{"p2map_id": "MAP1", "regions": [
            {"region_id": "11", "clean_score": 0.0},
            {"region_id": "12", "clean_score": 0.65},
            {"region_id": "13"},
        ]}],
    }})
    scope, _ = await _run("Find dirty rooms", "maps.md", rest=rest, map_id="MAP1")
    assert scope["dirty"] == ["12"]


@pytest.mark.asyncio
async def test_rename_a_room_takes_the_new_version(monkeypatch: pytest.MonkeyPatch) -> None:
    rest, request = _map_rest(monkeypatch, {
        "/versions": {"status": "success", "p2mapv_id": "NEW", "map_url": "https://example.invalid/n"},
    })
    scope, _ = await _run("Rename a room", "maps.md", rest=rest, map_id="MAP1", version=_VERSION)
    assert scope["version"] == "NEW"
    sent = json.dumps(request.await_args.kwargs["body"])
    assert '"11"' in sent and '"Kitchen"' in sent


@pytest.mark.asyncio
async def test_change_keep_out_zones_sends_all_that_remain(monkeypatch: pytest.MonkeyPatch) -> None:
    rest, request = _map_rest(monkeypatch, {
        **_LINK, "/versions": {"status": "success", "p2mapv_id": "NEW"},
    })
    scope, _ = await _run(
        "Change keep-out zones", "maps.md", rest=rest, map_id="MAP1", version=_VERSION
    )
    assert [wall.wall_id for wall in scope["walls"]] == ["3", "4"]
    assert [wall.wall_id for wall in scope["remaining"]] == ["4"]
    sent = request.await_args.kwargs["body"]["edit_cmd"]["params"]["virwall"]
    assert sent[0] == 1 and len(sent) == 2


def _settings_robot(reported: dict[str, Any]) -> tuple[PrimeRobot, AsyncMock]:
    """A robot whose shadows report this and keep what is written."""
    # A copy: a parametrized value is shared, and a second run in one process would
    # start with what the first one wrote.
    reported = dict(reported)
    mqtt = MagicMock(spec=PrimeMqttClient)

    callbacks: list[Any] = []

    async def subscribe(_topic: str, callback: Any) -> None:
        callbacks.append(callback)

    async def never(_generation: int) -> None:
        await asyncio.Event().wait()

    async def read(*args: Any) -> ShadowResponse:
        return ShadowResponse(topic="t", payload={"state": {"reported": dict(reported)}})

    async def write(desired: dict[str, Any], *args: Any) -> ShadowResponse:
        reported.update(desired)
        for callback in callbacks:
            callback(ShadowResponse(
                topic=f"$aws/things/{_BLID}/shadow/name/rw-settings/update/accepted",
                payload={"state": {"reported": desired}},
            ))
        return ShadowResponse(topic="t", payload={"state": {"desired": desired}})

    mqtt.generation = 1
    mqtt.subscribe = AsyncMock(side_effect=subscribe)
    mqtt.wait_for_disconnect = AsyncMock(side_effect=never)
    mqtt.get_shadow = AsyncMock(side_effect=read)
    mqtt.update_shadow = AsyncMock(side_effect=write)
    robot = PrimeRobot(blid=_BLID, mqtt_client=mqtt, rest_client=MagicMock(spec=PrimeRestClient))
    return robot, mqtt.update_shadow


@pytest.mark.asyncio
async def test_read_the_settings(capsys: pytest.CaptureFixture[str]) -> None:
    robot, _ = _settings_robot({"name": "Downstairs", "childLock": False, "audio": {"volume": 0}})
    await _run("Read the settings", "settings.md", robot=robot)
    assert capsys.readouterr().out == "Downstairs False 0\n"


@pytest.mark.asyncio
@pytest.mark.parametrize(("reported", "written", "printed"), [
    ({"childLock": False}, True, "child lock: True\n"), ({}, None, ""),
])
async def test_change_a_setting_only_where_the_robot_has_it(
    reported: dict[str, Any], written: bool | None, printed: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    robot, update = _settings_robot(reported)
    await _run("Change a setting", "settings.md", robot=robot)
    assert capsys.readouterr().out == printed
    assert [call.args[:2] for call in update.await_args_list] == (
        [({"childLock": written}, "rw-settings")] if written is not None else []
    )


@pytest.mark.asyncio
async def test_choose_passes_and_suction() -> None:
    robot, update = _settings_robot({})
    await _run("Choose passes and suction", "settings.md", robot=robot)
    assert update.await_args.args[:2] == ({
        "noAutoPasses": True, "twoPass": True, "carpetBoost": True, "vacHigh": False},
        "rw-settings")


@pytest.mark.asyncio
async def test_settings_of_a_classic_robot() -> None:
    robot = MagicMock(spec=ClassicSmartRobot)
    robot.get_current_settings.return_value = RobotSettings(stop_when_bin_full=True)
    home = MagicMock(spec=Home)
    home.robot.return_value = robot

    await _run("Settings of a Classic robot", "settings.md", home=home)

    robot.change_settings.assert_awaited_once_with(stop_when_bin_full=False, wait=10)


@pytest.mark.asyncio
async def test_ask_what_a_robot_can_do(capsys: pytest.CaptureFixture[str]) -> None:
    robot, _ = _settings_robot({"cap": {"dSpot": 1, "autoevac": 2}})
    await _run("Ask what a robot can do", "settings.md", robot=robot)
    assert capsys.readouterr().out == "can clean a spot: 1\nemptying at the dock, level: 2\n"


# SYNTHETIC: two schedules of one group, keys as in settings.md.
_GROUP = "hh_irbt.hh.0_a_s"


def _schedule(name: str, day: int, suffix: str) -> dict[str, Any]:
    return {"schedule_id": f"{_GROUP}_{suffix}", "options": {
        "robot_id": _BLID, "name": name, "frequency": "WEEKLY", "enabled": True,
        "start": {"day": [day], "hour": 9, "min": 0},
        "commands": [{"command": {
            "command": "start", "p2map_id": "MAP1", "regions": [{"region_id": "12", "type": "rid"}]}}],
        "is_smart_clean_fav": False,
    }}


def _household_robot(
    monkeypatch: pytest.MonkeyPatch, schedules: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], AsyncMock]:
    if schedules is None:
        schedules = [_schedule("Hall", 0, "K1"), _schedule("Kitchen", 1, "K2")]
    rest, request = _map_rest(monkeypatch, {
        "/v1/user/households": {"household_id": "HOME", "household_robots": [{"robot_id": _BLID}]},
        "/households/HOME/settings/dnd": {},
        "/settings/schedule": {"household_schedule_id": _GROUP, "household_schedules": [{
            "household_schedule_id": _GROUP,
            "schedules": schedules,
        }]},
        f"/settings/schedule/{_GROUP}": {}, "/v1/p2maps": _MAPS, "/p2maps/MAP1": _MAPS[0],
    })
    robot = PrimeRobot(blid=_BLID, mqtt_client=MagicMock(spec=PrimeMqttClient), rest_client=rest)
    return {"robot": robot, "rest": rest}, request


def _home_with(robot: MagicMock | None = None) -> Home:
    """With this robot, or with the real object for it."""
    account = _account()
    account.robots.clear()
    account.robots[_BLID] = RobotLoginEntry(name="Downstairs", sku="G185020")
    home = Home(account)
    if robot is not None:
        _put_in(home, robot)
    return home


@pytest.mark.asyncio
async def test_open_a_home(capsys: pytest.CaptureFixture[str]) -> None:
    home = _home_with()
    with patch.object(CloudAccount, "login", AsyncMock(return_value=home.account)):
        await _run("Open a home", "home.md")
    assert capsys.readouterr().out == "Downstairs G185020 prime True\n"


@pytest.mark.asyncio
async def test_from_an_account_to_a_home_starts_the_same_robot_both_ways() -> None:
    """`docs/UPGRADING-1.3.md`: the program of 1.2 and the one of 1.3."""
    text = (_DOCS.parent / "UPGRADING-1.3.md").read_text(encoding="utf-8")
    before, after = re.findall(r"```python\n(.*?)```", text, re.S)
    sent = []

    async def publish(self: RobotChannel, prefix: str, command: str, initiator: str = "") -> bool:
        sent.append(command)
        return True

    for code in (before, after):
        scope = {"aiohttp": aiohttp, "CloudAccount": CloudAccount, "open_home": open_home,
                 "PrimeRobot": PrimeRobot, "MissionCommandType": MissionCommandType,
                 "username": "user@example.com", "password": "hunter2", "blid": _BLID}
        program = compile(code.replace("wait=30", ""), "UPGRADING-1.3.md", "exec",
                          flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
        with (patch.object(CloudAccount, "login", AsyncMock(return_value=_home_with().account)),
              patch.object(LoginResult, "irbt_topic_prefix_for", lambda self, blid: "prefix"),
              patch.object(RobotChannel, "connect", AsyncMock()),
              patch.object(RobotChannel, "publish_cmd", publish)):
            await eval(program, scope)  # noqa: S307 - our own document
    assert sent == ["start", "start"]


@pytest.mark.asyncio
async def test_keep_it_open() -> None:
    account = MagicMock(spec=CloudAccount, robots={})
    session = MagicMock()
    with patch.object(CloudAccount, "login", AsyncMock(return_value=account)) as login:
        scope, _ = await _run("Keep it open", "home.md", session=session)
    assert login.await_args is not None and login.await_args.args[0] is session
    account.close.assert_awaited_once_with()
    with pytest.raises(ShadowConnectionError, match="This home was closed"):
        await scope["home"].add_local("192.0.2.20", blid="0123456789ABCDEF", password="pw")


@pytest.mark.asyncio
async def test_which_kind_of_robot(capsys: pytest.CaptureFixture[str]) -> None:
    scope, _ = await _run(
        "Which kind of robot", "home.md",
        home=_home_with())
    assert capsys.readouterr().out == "Downstairs can be sent to a room\n"
    assert type(scope["robot"]) is PrimeRobot


@pytest.mark.asyncio
async def test_read_any_robot(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rest, _ = _map_rest(monkeypatch, {
        "/missionhistory": [{"startTime": 1000, "done": "ok"}], "/parts": {"parts": [{"part_id": "35", "counter": 12}]},
        "/v1/p2maps": _MAPS, "/p2maps/MAP1": _MAPS[0],
    })
    home = _home_with()
    home.robot("Downstairs", PrimeRobot)._rest = rest
    await _run("Read any robot", "home.md", home=home)
    assert capsys.readouterr().out.splitlines() == [
        "Downstairs 1970-01-01 00:16:40+00:00 completed",
        "Downstairs Home Kitchen", "Downstairs Home Hall", "Downstairs part 35 12 % used",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(("error", "says"), [
    (InvalidArgumentError("no room"), "Nothing was sent: no room"),
    (CommandError("it is stuck"), "The robot did not do it: it is stuck"),
    (AuthCredentialsError("no"), "Log in again: credentials_rejected"),
    (RestServerError("busy", status=503), "Try again later: server_error"),
])
async def test_handle_errors(
    capsys: pytest.CaptureFixture[str], error: RoombaError, says: str
) -> None:
    robot = _prime_mock(_BLID)
    robot.clean_rooms.side_effect = error
    await _run("Handle errors", "home.md", home=_home_with(robot), SmartRobot=SmartRobot)
    assert capsys.readouterr().out == f"{says}\n"


@pytest.mark.asyncio
async def test_control_a_robot_of_a_home(capsys: pytest.CaptureFixture[str]) -> None:
    robot = _prime_mock(_BLID)
    robot.get_current_state.return_value = RobotState(bat_pct=80)
    await _run("Control a robot", "home.md", home=_home_with(robot))
    assert capsys.readouterr().out == "80 None\n"
    robot.clean_rooms.assert_awaited_once_with(["Kitchen"], wait=60)
    robot.dock.assert_awaited_once_with(wait=30)


@pytest.mark.asyncio
async def test_control_a_classic_robot() -> None:
    upstairs = MagicMock(spec=ClassicSmartRobot)
    home = MagicMock(spec=Home)
    home.robot.return_value = upstairs
    await _run("Control a Classic robot", "home.md", home=home)
    upstairs.use_local.assert_awaited_once_with("192.0.2.20")
    upstairs.clean_rooms.assert_awaited_once_with(["Kitchen"], wait=60)


@pytest.mark.asyncio
async def test_find_robots_on_your_network(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    found = DiscoveredRobot("B", "192.0.2.9", "Garage", "R980040", "3.20.7", RobotKind.CLASSIC_EPHEMERAL)
    monkeypatch.setattr("roombapy_prime.discover_robots", AsyncMock(return_value=[found]))
    home = MagicMock(spec=Home, robots=[_prime_mock(), MagicMock(can_control=False)])
    home.robots[1].name = "Upstairs"
    await _run("Find robots on your network", "home.md", home=home)
    home.discover_local.assert_awaited_once_with()
    assert capsys.readouterr().out.splitlines() == [
        "Upstairs cannot be controlled", "Garage R980040 192.0.2.9 classic_ephemeral"]


@pytest.mark.asyncio
async def test_a_robot_without_an_account(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("roombapy.RoombaClient", _Robot)
    await _run("A robot without an account", "home.md")
    assert capsys.readouterr().out == "Roomba R980040 80\nGarage online: True\n"


@pytest.mark.asyncio
async def test_follow_all_robots(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("roombapy_prime.home.RETRY_FIRST", 0.01)
    begun: list[int] = []
    offline, shown = asyncio.Event(), asyncio.Event()
    printed = print

    def show(*args: Any) -> None:
        printed(*args)
        (shown if "offline" in str(args) else offline).set()

    monkeypatch.setattr("builtins.print", show)

    async def states() -> AsyncIterator[RobotState]:
        begun.append(1)
        if len(begun) == 2:
            await home.close()
        yield RobotState(bat_pct=80)
        await shown.wait()
        raise ShadowError("gone")

    async def connection() -> AsyncIterator[bool]:
        yield True
        await offline.wait()
        yield False
        await asyncio.Event().wait()

    robot = _prime_mock(_BLID)
    robot.watch_current_state = states
    robot.watch_online = connection
    home = _home_with(robot)
    await _run("Follow all robots", "home.md", home=home)
    assert capsys.readouterr().out.splitlines() == [
        "Downstairs 80 None", "Downstairs is offline", "Downstairs cannot be watched: gone"]


@pytest.mark.asyncio
async def test_go_deeper_changes_a_setting_and_reads_the_maps() -> None:
    robot = _prime_mock(_BLID)
    scope, _ = await _run("Go deeper", "home.md", home=_home_with(robot))
    robot.change_settings.assert_awaited_once_with(eco_charge=True, wait=10)
    assert scope["maps"] is robot.list_maps.return_value


@pytest.mark.asyncio
async def test_read_the_schedule(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    names, _ = _household_robot(monkeypatch)
    await _run("Read the schedule", "settings.md", **names)
    assert capsys.readouterr().out == (
        "Hall True ['Sun'] 09:00:00 ['Hall']\nKitchen True ['Mon'] 09:00:00 ['Hall']\n")


@pytest.mark.asyncio
@pytest.mark.parametrize(("heading", "day", "change"), [
    ("Turn a schedule on or off", 6, {"enabled": False}),
    ("Change a schedule", 0, {"start": {"day": [0], "hour": 10, "min": 30}}),
])
async def test_changing_a_schedule_sends_the_whole_group(
    monkeypatch: pytest.MonkeyPatch, heading: str, day: int, change: dict[str, Any]
) -> None:
    names, request = _household_robot(
        monkeypatch, [_schedule("Hall", day, "K1"), _schedule("Kitchen", 1, "K2")])
    await _run(heading, "settings.md", **names)
    changed = _schedule("Hall", day, "K1")
    changed["options"].update(change)
    first, *others = [one.kwargs["body"]["schedules"] for one in request.await_args_list if one.args[0] == "PUT"]
    assert first == [changed, _schedule("Kitchen", 1, "K2")]
    if "enabled" in change:
        assert others == []
        return
    # "Change a schedule" mops it in a second step, and has it clean once a month in a third.
    mopped, monthly = (one[0]["options"] for one in others)
    assert mopped["commands"][0]["command"]["regions"] == [
        {"region_id": "12", "type": "rid", "params": {"operatingMode": 4, "twoPass": True}}]
    assert monthly == {**_schedule("Hall", day, "K1")["options"], "frequency": "MONTHLY"}


@pytest.mark.asyncio
async def test_add_a_schedule_and_delete_it_by_the_id_of_the_group(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    names, request = _household_robot(monkeypatch, [_schedule("Regular Schedule", 6, "K1")])

    await _run("Add or delete a schedule", "settings.md", **names)

    created, deleted = (one for one in request.await_args_list if one.args[0] != "GET")
    ((new,),) = created.kwargs["body"].values()
    assert (created.args[0], new["options"]["start"], new["options"]["robot_id"]) == (
        "POST", {"day": [6], "hour": 9, "min": 30}, _BLID)
    ((command,),) = [new["options"]["commands"]]
    assert command["command"]["regions"] == [{"region_id": "12", "type": "rid"}]
    assert (deleted.args[0], deleted.args[1].endswith(f"/{_GROUP}")) == ("DELETE", True)
    assert capsys.readouterr().out == f"{_GROUP}_K1\n"


@pytest.mark.asyncio
async def test_set_quiet_times_sends_minutes(monkeypatch: pytest.MonkeyPatch) -> None:
    names, request = _household_robot(monkeypatch)
    await _run("Set quiet times", "settings.md", **names)
    (sent,) = [call for call in request.await_args_list if call.args[0] == "PUT"]
    assert sent.kwargs["body"] == {"dailyStart": 1320, "dailyEnd": 450}


@pytest.mark.asyncio
async def test_read_battery_and_state(capsys: pytest.CaptureFixture[str]) -> None:
    robot, _ = _settings_robot(
        {"batPct": 72, "cleanMissionStatus": {"phase": "charge", "cycle": "none"}}
    )
    await _run("Read battery and state", "status.md", robot=robot)
    assert capsys.readouterr().out.split() == ["72", "%", "docked"]


@pytest.mark.asyncio
async def test_know_whether_it_is_online(capsys: pytest.CaptureFixture[str]) -> None:
    robot, _ = _settings_robot({"connected": False})
    await _run("Know whether it is online", "status.md", robot=robot)
    assert capsys.readouterr().out.startswith("The robot is offline")


@pytest.mark.asyncio
async def test_follow_the_state_prints_each_state(capsys: pytest.CaptureFixture[str]) -> None:
    async def states() -> AsyncIterator[RobotState]:
        for level in (72, 71):
            yield RobotState.from_json(
                {"batPct": level, "cleanMissionStatus": {"phase": "run", "cycle": "clean"}}
            )

    robot = _prime_mock(_BLID)
    robot.watch_current_state = states
    await _run("Follow the state", "status.md", robot=robot)
    assert capsys.readouterr().out == "72 % cleaning\n71 % cleaning\n"


@pytest.mark.asyncio
async def test_ask_the_dock_names_what_it_can(capsys: pytest.CaptureFixture[str]) -> None:
    # The states a Combo's dock sent while its clean water tank was out.
    robot, _ = _settings_robot({"dock": {"state": 301, "pwState": 671, "pdState": 701, "error": 0}})
    await _run("Ask the dock", "status.md", robot=robot)
    assert capsys.readouterr().out.splitlines() == [
        "DOCK_READY - no text",
        "671 - Clean Water Tank empty or not installed",
        "PAD_DRY_OKAY - no text",
    ]


@pytest.mark.asyncio
async def test_ask_what_a_dock_can_do(capsys: pytest.CaptureFixture[str]) -> None:
    # The levels of a Combo 405: washes cold, dries with unheated air.
    robot, _ = _settings_robot({"dock": {"cap": {"evac": 1, "pd": 2, "pw": 1, "pwo": 1}}})
    await _run("Ask what a dock can do", "status.md", robot=robot)
    assert [line.split()[-1] for line in capsys.readouterr().out.splitlines()] == [
        "True", "False", "False",
    ]


@pytest.mark.asyncio
async def test_read_the_counters(capsys: pytest.CaptureFixture[str]) -> None:
    robot, _ = _settings_robot({"bbmssn": {"nMssn": 276, "nMssnF": 4}, "bbsys": {"hr": 7354}})
    await _run("Read the counters", "status.md", robot=robot)
    assert capsys.readouterr().out.splitlines() == [
        "missions: 276 failed: 4", "switched on for 7354 hours",
    ]


@pytest.mark.asyncio
async def test_look_for_new_firmware_asks_for_the_model(capsys: pytest.CaptureFixture[str]) -> None:
    robot, _ = _settings_robot({"softwareVer": "1.0"})
    rest = MagicMock(spec=PrimeRestClient)
    rest.get_firmware = AsyncMock(
        return_value=[FirmwareItem(version="1.1", release_date="2026-08-01", notes="Fixes")]
    )
    await _run("Look for new firmware", "status.md", robot=robot, rest=rest, sku="W155040")
    rest.get_firmware.assert_awaited_once_with("W155040")
    assert capsys.readouterr().out.splitlines() == ["installed: 1.0", "1.1 2026-08-01 Fixes"]


@pytest.mark.asyncio
async def test_list_favorites_leaves_out_the_deleted(capsys: pytest.CaptureFixture[str]) -> None:
    rest = MagicMock(spec=PrimeRestClient)
    rest.list_favorites = AsyncMock(return_value=[
        FavoriteV1(name="Evening", favorite_id="FAV1",
                   command_defs=[RoutineCommand(
                       command_type=MissionCommandType.START, asset_id=_BLID)]),
        FavoriteV1(name="Old", favorite_id="FAV2", is_deleted=True,
                   command_defs=[RoutineCommand(
                       command_type=MissionCommandType.START, asset_id=_BLID)]),
    ])
    robot = PrimeRobot(blid=_BLID, mqtt_client=MagicMock(spec=PrimeMqttClient), rest_client=rest)
    await _run("List favorites", "favorites.md", robot=robot)
    assert capsys.readouterr().out.splitlines() == ["Evening FAV1"]


@pytest.mark.asyncio
async def test_change_a_favorite_sends_all_of_it() -> None:
    evening = FavoriteV1(name="Evening", favorite_id="FAV1", icon="moon", color="#000000")
    rest = MagicMock(spec=PrimeRestClient)
    rest.list_favorites = AsyncMock(return_value=[evening])
    await _run("Change a favorite", "favorites.md", rest=rest)
    favorite_id, sent = rest.update_favorite.await_args.args
    assert (favorite_id, sent.name, sent.icon, sent.color) == ("FAV1", "Evening", "moon", "#FF0000")


@pytest.mark.asyncio
async def test_create_a_favorite_gives_it_a_command() -> None:
    rest = MagicMock(spec=PrimeRestClient)
    rest.list_maps = AsyncMock(return_value=parse_active_map_versions(_MAPS))
    rest.create_favorite = AsyncMock(return_value={"favorite_id": "FAV3"})
    await _run("Create a favorite", "favorites.md", rest=rest, blid=_BLID)
    body = rest.create_favorite.await_args.args[0].to_json()
    assert body["commanddefs"][0]["command"] == "start"
    assert body["commanddefs"][0]["p2map_id"] == "MAP1"
    assert body["commanddefs"][0]["regions"] == [{"region_id": "11", "type": "rid"}]


@pytest.mark.asyncio
async def test_ask_how_long_a_room_takes_picks_the_settings(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # SYNTHETIC: the form of a recorded answer (N185240), the numbers are made up.
    estimates = [
        {"value": 1200, "unit": "seconds", "params": {"operatingMode": 2, "twoPass": True}},
        {"value": 600, "unit": "seconds", "params": {"operatingMode": 2, "twoPass": False}},
    ]
    rest = MagicMock(spec=PrimeRestClient)
    rest.get_room_times = AsyncMock(return_value=TimeEstimates.from_json({"smart_maps": [{
        "smart_map_id": "MAP1",
        "areas": [{"area_id": "11", "area_type": "region", "estimates": estimates}],
    }]}))
    await _run("Ask how long a room takes", "favorites.md", rest=rest, blid=_BLID)
    assert capsys.readouterr().out == "kitchen: 10 minutes\n"


@pytest.mark.asyncio
async def test_read_the_suggestions_finds_the_usual_settings(
    capsys: pytest.CaptureFixture[str],
) -> None:
    rest = MagicMock(spec=PrimeRestClient)
    rest.get_default_routines = AsyncMock(return_value=RoutinesDefaultsResponse.from_json({
        "routines": [{"name": "Whole Home", "time_estimate_seconds": 1800}],
        "routine_builder_defaults": {"regions": {"15": {
            "type": "rid",
            "operating_mode": 512,
            "by_operating_mode": {"512": {"params": {"suctionLevel": 4}}},
        }}},
    }))
    await _run("Read the suggestions", "favorites.md", rest=rest, map_id="MAP1")
    first, second = capsys.readouterr().out.splitlines()
    assert first == "Whole Home 1800"
    assert second.startswith("15 512") and "suction_level=4" in second


def _parts_rest() -> MagicMock:
    recording = Path(__file__).parent / "fixtures" / "classic_parts_i3plus.json"
    rest = MagicMock(spec=PrimeRestClient)
    rest.get_robot_parts = AsyncMock(
        return_value=RobotPartsInfo.from_json(json.loads(recording.read_text(encoding="utf-8")))
    )
    rest.get_parts_catalog = AsyncMock(return_value=PartsCatalog.from_json(
        {"parts": [{"part_id": "35", "part_name": "Filter"}]}
    ))
    return rest


def _robot_with_parts(rest: MagicMock) -> PrimeRobot:
    robot = _home_with().robot("Downstairs", PrimeRobot)
    robot._rest = rest
    return robot


@pytest.mark.asyncio
async def test_read_the_part_counters(capsys: pytest.CaptureFixture[str]) -> None:
    await _run("Read the counters", "parts.md", robot=_robot_with_parts(_parts_rest()))
    assert capsys.readouterr().out.splitlines()[0] == "139 60 % used, 720 minutes left"


@pytest.mark.asyncio
async def test_name_the_parts_keeps_a_part_without_a_name(
    capsys: pytest.CaptureFixture[str],
) -> None:
    rest = _parts_rest()
    await _run("Name the parts", "parts.md", rest=rest, robot=_robot_with_parts(rest))
    rest.get_parts_catalog.assert_awaited_once_with("G185020", "de-DE", "DE")
    assert capsys.readouterr().out.splitlines()[:2] == ["139 60", "Filter 43"]


@pytest.mark.asyncio
async def test_reset_a_counter_names_the_part() -> None:
    rest = MagicMock(spec=PrimeRestClient)
    await _run("Reset a counter", "parts.md", rest=rest, blid=_BLID)
    rest.reset_robot_parts.assert_awaited_once_with(_BLID, ["35"])


@pytest.mark.asyncio
async def test_read_the_serial_number_prints_the_model(capsys: pytest.CaptureFixture[str]) -> None:
    rest = MagicMock(spec=PrimeRestClient)
    rest.get_serial_number_data = AsyncMock(return_value=RobotSerialInfo(
        name="Downstairs", sku="g185020", family="Roomba Combo", series="G1",
    ))
    await _run("Read the serial number", "parts.md", rest=rest, blid=_BLID)
    assert capsys.readouterr().out == "Downstairs g185020 Roomba Combo G1\n"


@pytest.mark.asyncio
async def test_list_the_photos_of_a_mission(capsys: pytest.CaptureFixture[str]) -> None:
    # SYNTHETIC: the form of the app's sample answers.
    rest = MagicMock(spec=ClassicRestClient)
    rest.get_mission_image_review = AsyncMock(return_value=MissionImageReview.from_json({
        "approval_status": "approved",
        "manifest": {"files": [
            {"type": "image", "name": "1", "image": {"class_label": "socks", "confidence": 0.9}},
        ]},
    }))
    await _run(
        "List the photos of a mission", "obstacle-images.md",
        rest=rest, blid=_BLID, mission_number=7,
    )
    rest.get_mission_image_review.assert_awaited_once_with(_BLID, 7)
    assert capsys.readouterr().out.splitlines() == ["completed until None", "socks 0.9"]


@pytest.mark.asyncio
async def test_name_an_error_of_a_prime_robot_puts_the_name_in() -> None:
    scope, _ = await _run("Name an error of a Prime robot", "error-texts.md")
    assert scope["message"].startswith("Akku")
    assert "Downstairs" in scope["message"]
    assert "@val" not in scope["message"]


@pytest.mark.asyncio
async def test_name_an_error_of_a_classic_robot_goes_by_the_model(
    capsys: pytest.CaptureFixture[str],
) -> None:
    await _run("Name an error of a Classic robot", "error-texts.md")
    assert capsys.readouterr().out == "Main Brushes stuck\n"


@pytest.mark.asyncio
async def test_say_why_it_does_not_start(capsys: pytest.CaptureFixture[str]) -> None:
    await _run("Say why it does not start", "error-texts.md")
    assert capsys.readouterr().out == "Low battery\n"


@pytest.mark.asyncio
async def test_find_the_help_page_needs_no_login(monkeypatch: pytest.MonkeyPatch) -> None:
    from roombapy_prime import content

    ask = AsyncMock(return_value=[{"id": "Error 2"}])
    monkeypatch.setattr(content, "get_help_catalog_raw", ask)
    scope, _ = await _run("Find the help page", "error-texts.md", session=None)
    ask.assert_awaited_once_with(None, "G185020", "de-DE", "DE")
    assert scope["help_id"] == "Error 2"
