"""The examples in docs/protocol/ run, and send what the text says."""

from __future__ import annotations

import ast
import json
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from roombapy_prime import (
    AuthConnectionError,
    AuthCredentialsError,
    AuthError,
    AuthRateLimitedError,
    CloudAccount,
    CloudCredentials,
    CloudErrorReason,
    ConnectionToken,
    LoginResult,
    RobotLoginEntry,
)
from roombapy_prime import account as account_module
from roombapy_prime.models import FavoriteV1, RoutineCommand, parse_mission_history
from roombapy_prime.models.mission_control import MissionCommandType
from roombapy_prime.mqtt_client import PrimeMqttClient, ShadowResponse
from roombapy_prime.prime_robot import PrimeRobot
from roombapy_prime.rest import ClassicRestClient, PrimeRestClient

_DOCS = Path(__file__).resolve().parents[2] / "docs" / "protocol"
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
    rest.get_active_map_versions = AsyncMock(return_value=_MAPS)
    rest.get_favorites = AsyncMock(return_value=[FavoriteV1(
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
    _, mqtt = await _run("Simple commands")
    assert mqtt.publish_cmd.await_args.args[1] == "start"


@pytest.mark.asyncio
async def test_clean_rooms_names_the_map_and_both_rooms() -> None:
    _, mqtt = await _run("Clean rooms")
    payload = mqtt.publish_cmd_payload.await_args.args[1]
    assert payload["command"] == "start"
    assert payload["p2map_id"] == "MAP1"
    assert payload["ordered"] == 1
    assert payload["initiator"] == "localApp"
    assert payload["regions"] == [
        {"region_id": "11", "type": "rid"}, {"region_id": "12", "type": "rid"},
    ]


@pytest.mark.asyncio
async def test_choose_how_to_clean_sets_the_mode_on_the_region() -> None:
    from roombapy_prime.models import Region, RegionType

    scope, _ = await _run("Choose how to clean", Region=Region, RegionType=RegionType)
    assert scope["region"].to_json()["params"] == {"operatingMode": 2}


@pytest.mark.asyncio
async def test_run_a_favorite_sends_the_stored_command_with_its_id() -> None:
    _, mqtt = await _run("Run a favorite")
    payload = mqtt.publish_cmd_payload.await_args.args[1]
    assert (payload["favorite_id"], payload["p2map_id"]) == ("FAV1", "MAP1")


@pytest.mark.asyncio
async def test_see_what_the_robot_does_reads_the_status(capsys: pytest.CaptureFixture[str]) -> None:
    _, mqtt = await _run("See what the robot does")
    assert mqtt.get_shadow.await_args.args[0] == "ro-currentstate"
    assert capsys.readouterr().out == "run 6 0\n"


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
    rest.get_mission_history = AsyncMock(return_value=[_MISSION])
    await _run("Read the history", "missions.md", rest=rest, blid="0123456789ABCDEF")
    assert capsys.readouterr().out == "1000 cncl 20 min 90 sq ft\n"


@pytest.mark.asyncio
async def test_read_the_history_of_a_classic_robot_pages_from_the_oldest() -> None:
    recorded = json.loads(_CLASSIC_HISTORY.read_text(encoding="utf-8"))
    classic = MagicMock(spec=ClassicRestClient)
    classic.get_mission_history_page = AsyncMock(return_value=recorded)
    account = MagicMock()
    account.classic_rest.return_value = classic
    scope, _ = await _run(
        "Read the history of a Classic robot", "missions.md",
        account=account, blid="0123456789ABCDEF",
    )
    assert [m.square_feet_covered for m in scope["missions"]] == [78, 112, 228]
    oldest = min(m["startTime"] for m in recorded)
    assert classic.get_mission_history_page.await_args.kwargs["before"] == oldest


@pytest.mark.asyncio
async def test_did_it_finish_tells_a_stop_by_the_user_and_the_errors() -> None:
    scope, _ = await _run(
        "Did it finish?", "missions.md", missions=parse_mission_history([_MISSION])
    )
    assert (scope["finished"], scope["stopped_by_user"], scope["errors"]) == (False, True, [46])


@pytest.mark.asyncio
async def test_rooms_of_a_mission_are_in_order_and_leave_out_the_unfinished() -> None:
    scope, _ = await _run(
        "Rooms of a mission", "missions.md", mission=parse_mission_history([_MISSION])[0]
    )
    assert [room.region_id for room in scope["visits"]] == ["11", "12"]
    assert scope["cleaned"] == {"11"}


@pytest.mark.asyncio
async def test_follow_it_live_ends_with_the_mission(capsys: pytest.CaptureFixture[str]) -> None:
    async def reports() -> AsyncIterator[ShadowResponse]:
        for kind in ("room", "fin", "never read"):
            yield ShadowResponse(topic="t", payload={
                "event": [{"type": kind, "ts": 1100}], "finEvents": [{"type": "start", "ts": 1000}],
            })

    robot = MagicMock(spec=PrimeRobot)
    robot.watch_mission_timeline = reports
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
    (AuthCredentialsError("x", reason=CloudErrorReason.ACCOUNT_LOCKED), "wait ten minutes"),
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
async def test_watch_for_changes_names_the_shadow(capsys: pytest.CaptureFixture[str]) -> None:
    async def updates() -> AsyncIterator[ShadowResponse]:
        yield ShadowResponse(
            topic=f"$aws/things/{_BLID}/shadow/name/ro-currentstate/update/accepted",
            payload={"state": {"reported": {"batPct": 80}}},
        )
        yield ShadowResponse(
            topic=f"$aws/things/{_BLID}/shadow/name/rw-settings/update/accepted",
            payload={"state": {"desired": {"childLock": True}}},
        )

    robot = MagicMock(spec=PrimeRobot)
    robot.watch_named_shadows_updates = updates
    await _run("Watch for changes", "connection.md", robot=robot)
    assert capsys.readouterr().out == "ro-currentstate ['batPct']\nrw-settings []\n"


@pytest.mark.asyncio
async def test_stay_connected_renews_through_the_account(monkeypatch: pytest.MonkeyPatch) -> None:
    connect = AsyncMock()
    monkeypatch.setattr(PrimeMqttClient, "connect", connect)
    account = _account()
    scope, _ = await _run("Stay connected", "connection.md", account=account, blid=_BLID)
    connect.assert_awaited_once()
    assert scope["robot"]._relogin is not None
    await scope["robot"].disconnect()
