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
