"""The programs in examples/ run from the login to the end."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from roombapy import RoombaConnectionError

from roombapy_prime import AuthCredentialsError, AuthTimeoutError, CloudAccount, Home
from roombapy_prime.models import (
    CurrentStateShadow,
    P2MapVersion,
    RobotSettings,
    RoomMetadataEntry,
)
from roombapy_prime.prime_robot import PrimeRobot
from roombapy_prime.rest import PrimeRestClient
from roombapy_prime.tests.test_classic_local import ADDRESS, _Robot
from roombapy_prime.tests.test_home import PRIME, home  # noqa: F401

_EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
pytestmark = pytest.mark.skipif(not _EXAMPLES.is_dir(), reason="needs the repository")


async def _run(name: str, monkeypatch: pytest.MonkeyPatch, *args: str) -> Any:
    monkeypatch.setenv("ROOMBAPY_PRIME_USERNAME", "user@example.com")
    monkeypatch.setenv("ROOMBAPY_PRIME_PASSWORD", "pw")
    monkeypatch.setenv("ROOMBAPY_PRIME_ROBOT", "Rosie")
    monkeypatch.setattr(sys, "argv", [name, *args])
    spec = importlib.util.spec_from_file_location(f"example_{name}", _EXAMPLES / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return await module.main()


@pytest.fixture
def robot(home: Home, monkeypatch: pytest.MonkeyPatch) -> MagicMock:  # noqa: F811
    """Rosie, a Prime robot, behind a login that always works."""
    async def states() -> Any:
        yield CurrentStateShadow(bat_pct=80)

    async def nothing() -> Any:
        return
        yield

    rosie = MagicMock(spec=PrimeRobot, blid=PRIME)
    rosie.get_current_state.return_value = CurrentStateShadow(bat_pct=80)
    rosie.get_current_settings.return_value = RobotSettings(child_lock=False)
    rosie.is_online.return_value = False
    rosie.watch_current_state = states
    rosie.watch_live_map = rosie.watch_dock = nothing
    monkeypatch.setattr(home.account, "prime_robot", AsyncMock(return_value=rosie))
    monkeypatch.setattr(CloudAccount, "login", AsyncMock(return_value=home.account))
    monkeypatch.setattr(
        PrimeRestClient, "list_maps", AsyncMock(return_value=[P2MapVersion(p2map_id="M1")]))
    return rosie


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "says"), [
    ("home", "Rosie: 80 %, unknown (offline, its last state)"),
    ("basic_usage", "Battery: 80 %"),
    ("classic_cloud", "generation=classic"),
    ("error_handling", "Rosie is offline"),
    ("favorites_and_history", "Recent mission history"),
    ("maintenance", "part(s)"),
    ("maps", "Map M1"),
    ("settings", "child_lock"),
    ("watching", "Watching"),
])
async def test_an_example_that_reads(
    robot: MagicMock, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    name: str, says: str,
) -> None:
    monkeypatch.setattr(PrimeRestClient, "get_favorites", AsyncMock(return_value=[]))

    await _run(name, monkeypatch)

    assert says in capsys.readouterr().out
    sent = {"start", "stop", "dock", "clean_rooms", "change_settings"}
    assert not any(call[0] in sent for call in robot.method_calls)


@pytest.mark.asyncio
async def test_a_classic_robot_without_an_account(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("roombapy.RoombaClient", _Robot)
    with pytest.raises(SystemExit):
        await _run("classic_local", monkeypatch)
    for name, value in (("ADDRESS", ADDRESS), ("BLID", "0123456789ABCDEF"), ("PASSWORD", "pw")):
        monkeypatch.setenv(f"ROOMBA_{name}", value)

    await _run("classic_local", monkeypatch)
    assert capsys.readouterr().out == "Roomba (R980040): 80 %, docked\n"

    monkeypatch.setattr(_Robot, "refuse", RoombaConnectionError("no"))
    with pytest.raises(SystemExit):
        await _run("classic_local", monkeypatch)
    assert "did not answer" in capsys.readouterr().err


@pytest.mark.asyncio
async def test_rooms_are_cleaned_only_with_the_flag(
    robot: MagicMock, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    room = RoomMetadataEntry(room_id="5", name="Hall")
    monkeypatch.setattr(PrimeRestClient, "get_rooms", AsyncMock(return_value=[room]))

    await _run("clean_regions", monkeypatch)
    assert "room Hall" in capsys.readouterr().out
    robot.clean_rooms.assert_not_awaited()
    await _run("clean_regions", monkeypatch, "--clean", "Hall")
    robot.clean_rooms.assert_awaited_once_with(["Hall"], on_map=None, ordered=False, wait=60)


@pytest.mark.asyncio
async def test_a_command_is_sent_after_a_yes(
    robot: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    for answer in ("n", "y"):
        monkeypatch.setattr("builtins.input", lambda _text, answer=answer: answer)
        await _run("mission_control", monkeypatch, "dock")
    robot.dock.assert_awaited_once_with(wait=60)


@pytest.mark.asyncio
@pytest.mark.parametrize(("failure", "attempts"), [
    (AuthCredentialsError("no"), 1), (AuthTimeoutError("late"), 3),
])
async def test_only_a_login_that_may_work_later_is_repeated(
    monkeypatch: pytest.MonkeyPatch, failure: Exception, attempts: int
) -> None:
    login = AsyncMock(side_effect=failure)
    monkeypatch.setattr(CloudAccount, "login", login)
    monkeypatch.setattr("asyncio.sleep", AsyncMock())

    assert await _run("error_handling", monkeypatch) == 1
    assert login.await_count == attempts
