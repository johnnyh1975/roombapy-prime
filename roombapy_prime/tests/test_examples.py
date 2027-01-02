"""The programs in examples/ run from the login to the end."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from roombapy import RoombaConnectionError

from roombapy_prime import AuthCredentialsError, AuthTimeoutError, CloudAccount, Home, Room
from roombapy_prime.models import (
    RobotState,
    P2MapVersion,
    RobotSettings,
)
from roombapy_prime.rest import PrimeRestClient
from roombapy_prime.tests.test_classic_local import ADDRESS, _Robot
from roombapy_prime.tests.test_home import _prime_mock, home  # noqa: F401

_EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
pytestmark = pytest.mark.skipif(not _EXAMPLES.is_dir(), reason="needs the repository")


async def _run(name: str, monkeypatch: pytest.MonkeyPatch, *args: str) -> Any:
    monkeypatch.setenv("ROOMBAPY_PRIME_USERNAME", "user@example.com")
    monkeypatch.setenv("ROOMBAPY_PRIME_PASSWORD", "pw")
    monkeypatch.setenv("ROOMBAPY_PRIME_ROBOT", "Downstairs")
    monkeypatch.setattr(sys, "argv", [name, *args])
    spec = importlib.util.spec_from_file_location(f"example_{name}", _EXAMPLES / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return await module.main()


@pytest.fixture
def robot(home: Home, monkeypatch: pytest.MonkeyPatch) -> MagicMock:  # noqa: F811
    """Downstairs, a Prime robot, behind a login that always works."""
    async def states() -> Any:
        yield RobotState(bat_pct=80)

    async def nothing() -> Any:
        return
        yield

    downstairs = _prime_mock()
    downstairs.get_current_state.return_value = RobotState(bat_pct=80)
    downstairs.get_current_settings.return_value = RobotSettings(child_lock=False)
    downstairs.is_online.return_value = False
    downstairs.kind, downstairs.sku = "prime", "G185020"
    downstairs.list_missions.return_value = []
    downstairs.list_rooms.return_value = [Room("5", "Hall", False, "M1", "Home")]
    downstairs.watch_current_state = states
    downstairs.watch_live_map = downstairs.watch_dock = nothing
    monkeypatch.setattr(home.account, "_robot_of_home", lambda _blid: downstairs)
    monkeypatch.setattr(CloudAccount, "login", AsyncMock(return_value=home.account))
    monkeypatch.setattr(Home, "discover_local", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        PrimeRestClient, "list_maps", AsyncMock(return_value=[P2MapVersion(p2map_id="M1")]))
    return downstairs


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "says"), [
    ("home", "Downstairs: 80 %, unknown (offline, its last state)"),
    ("basic_usage", "Battery: 80 %"),
    ("classic_cloud", "kind=classic_smart"),
    ("error_handling", "Downstairs is offline"),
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
    robot.list_rooms.return_value = [Room("5", "Hall", False, "M1", "Home")]

    await _run("clean_regions", monkeypatch)
    assert "room Hall" in capsys.readouterr().out
    robot.clean_rooms.assert_not_awaited()
    await _run("clean_regions", monkeypatch, "--clean", "Hall")
    robot.clean_rooms.assert_awaited_once_with(["Hall"], options=None, wait=60)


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
