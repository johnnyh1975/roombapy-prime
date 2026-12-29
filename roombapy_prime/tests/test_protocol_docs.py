"""The examples in docs/protocol/ run, and send what the text says."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from roombapy_prime.models import FavoriteV1, RoutineCommand
from roombapy_prime.models.mission_control import MissionCommandType
from roombapy_prime.mqtt_client import PrimeMqttClient, ShadowResponse
from roombapy_prime.prime_robot import PrimeRobot
from roombapy_prime.rest import PrimeRestClient

_COMMANDS = Path(__file__).resolve().parents[2] / "docs" / "protocol" / "commands.md"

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


def _example(heading: str) -> str:
    """The Python blocks of one section, as one program."""
    text = _COMMANDS.read_text(encoding="utf-8")
    section = text.split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]
    blocks = re.findall(r"```python\n(.*?)```", section, re.S)
    assert blocks, heading
    return "\n".join(blocks)


async def _run(heading: str, **names: Any) -> tuple[dict[str, Any], MagicMock]:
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
        _example(heading), str(_COMMANDS), "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT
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
