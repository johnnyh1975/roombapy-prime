"""roombapy-prime-check, with the real robot objects.

The Classic robot is roombapy's real client without its socket, the Prime robot the real
one on a fake broker, both from the tests of the library.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
import roombapy

from roombapy_prime import CloudAccount, Home, classic_robot
from roombapy_prime.tests.test_classic_local import ADDRESS, _mission, _Robot
from roombapy_prime.tests.test_home import CLASSIC, PRIME, _broker_of
from roombapy_prime.tests.test_home import home as home  # noqa: F401 - a fixture
from roombapy_prime.tests.test_watch_reconnect import _Conn
from roombapy_prime_tools import check_robot

SECRET = "local-password"


class _Cleaner(_Robot):
    """Arrives at its dock a moment after it was sent there."""

    def report(self, reported: dict[str, Any]) -> None:
        super().report(reported)
        if reported == self.answers["dock"]:
            asyncio.get_running_loop().call_later(0.01, super().report, _mission("charge"))


@pytest.fixture(autouse=True)
def robots(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[_Robot]]:
    made: list[_Robot] = []
    monkeypatch.setattr(_Robot, "made", made)
    monkeypatch.setattr(roombapy, "RoombaClient", _Cleaner)
    monkeypatch.setattr(check_robot, "BETWEEN", 0)
    monkeypatch.setattr(check_robot, "WAIT", 1)
    monkeypatch.setattr(check_robot, "WAY_HOME", 1)
    yield made


def _args(**given: Any) -> argparse.Namespace:
    return argparse.Namespace(**{
        "no_account": True, "address": ADDRESS, "blid": CLASSIC, "move": False, "room": None,
        "country_code": "DE", **given})


async def _check(**given: Any) -> dict[str, tuple[str, str]]:
    report = await check_robot.check(_args(**given), ("user@example.com", SECRET))
    return {one.name: (one.status, one.detail) for one in report.results}


@pytest.mark.asyncio
async def test_a_classic_robot_without_an_account_is_only_read(
    robots: list[_Robot], capsys: pytest.CaptureFixture[str]
) -> None:
    found = await _check()

    assert {name: status for name, (status, _) in found.items()} == {
        "Opened": "OK", "State": "OK", "State, second time": "OK", "State, watched": "OK",
        "Online": "OK", "History, parts and rooms": "SKIPPED", "Commands": "SKIPPED"}
    assert "docked, battery 80 %" in found["State"][1]
    assert robots[0].sent == []
    assert not robots[0].connected
    shown = capsys.readouterr().out
    assert not [text for text in (ADDRESS, CLASSIC, SECRET) if text in shown]


@pytest.mark.asyncio
async def test_it_moves_the_robot_after_asking_and_sends_it_home(robots: list[_Robot]) -> None:
    with patch.object(check_robot, "confirm", return_value=True):
        found = await _check(move=True)

    assert robots[0].verbs == ["start", "pause", "resume", "stop", "dock"]
    assert {found[name][0] for name in (
        "Start", "Pause", "Resume", "Stop", "Dock", "Home again")} == {"OK"}


@pytest.mark.asyncio
async def test_a_robot_that_does_not_pause_is_sent_home_as_well(
    robots: list[_Robot], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(check_robot, "WAIT", 0.1)
    monkeypatch.setattr(classic_robot, "_PAUSE_TIMEOUT", 0.02)
    answer = _Robot._publish

    async def deaf_to_pause(self: _Robot, topic: str, payload: str) -> None:
        self.answers.pop("pause", None)
        await answer(self, topic, payload)

    monkeypatch.setattr(_Robot, "_publish", deaf_to_pause)
    with patch.object(check_robot, "confirm", return_value=True):
        found = await _check(move=True)

    assert found["Pause"][0] == "FAILED" and "cleaning" in found["Pause"][1]
    assert "Resume" not in found
    assert robots[0].verbs[-1] == "dock" and found["Dock"][0] == "OK"


@pytest.mark.asyncio
@pytest.mark.parametrize(("first", "yes", "why"), [
    (_mission("run", "clean"), True, "is cleaning"),
    ({"batPct": 20}, True, "battery is at 20 %"),
    ({}, False, "not confirmed"),
])
async def test_it_does_not_start_a_robot_that_is_not_ready(
    robots: list[_Robot], monkeypatch: pytest.MonkeyPatch,
    first: dict[str, Any], yes: bool, why: str,
) -> None:
    monkeypatch.setattr(_Robot, "first", {**_Robot.first, **first})
    with patch.object(check_robot, "confirm", return_value=yes):
        found = await _check(move=True)

    assert found["Commands"][0] == "SKIPPED" and why in found["Commands"][1]
    assert robots[0].sent == []


@pytest.mark.asyncio
async def test_a_robot_that_cannot_be_reached_is_a_result(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(_Robot, "refuse", roombapy.RoombaConnectionError(f"{ADDRESS} is away"))

    found = await _check()

    assert found == {"Opened": ("FAILED", "ShadowConnectionError: [hidden] is away")}
    assert "FINAL REPORT" in capsys.readouterr().out


def _answer(conn: _Conn, topic: str, _payload: Any) -> None:
    """The robot's side of a request for its state or its settings. SYNTHETIC."""
    if topic.endswith("/get"):
        reported = ({"childLock": False} if "rw-settings" in topic
                    else {"batPct": 100, **_mission("charge")})
        answer = json.dumps({"state": {"reported": reported}}).encode()
        conn.deliver(f"{topic}/accepted", answer)


@pytest.mark.asyncio
async def test_a_prime_robot_of_an_account(
    home: Home, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    _broker_of(home).on_publish = _answer
    with patch.object(CloudAccount, "login", AsyncMock(return_value=home.account)):
        found = await _check(no_account=False, address=None, blid=PRIME)

    assert found["Opened"][0] == "OK" and "prime, G185020, connection cloud" in found["Opened"][1]
    assert "docked, battery 100 %" in found["State"][1]
    assert "child lock False" in found["Settings"][1]
    assert found["History"][1].endswith("1 missions, the newest completed")
    assert found["Rooms"][1].endswith("1 rooms, 1 zones, 1 maps")
    shown = capsys.readouterr().out
    assert not [text for text in ("Downstairs", "Upstairs", "Hall", PRIME, SECRET) if text in shown]


@pytest.mark.parametrize("given", [["--no-account"], ["--room", "Hall"]])
def test_wrong_options_are_refused_before_the_password(given: list[str]) -> None:
    with patch("sys.argv", ["check", *given]), \
         patch.object(check_robot, "resolve_credentials", side_effect=AssertionError), \
         pytest.raises(SystemExit) as ended:
        check_robot.main()
    assert ended.value.code == 2


def test_the_command_prints_a_link_to_share(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ROOMBA_PASSWORD", SECRET)
    with patch("sys.argv", ["check", "--no-account", "--address", ADDRESS, "--blid", CLASSIC]), \
         pytest.raises(SystemExit) as ended:
        check_robot.main()
    assert ended.value.code == 0
    shown = capsys.readouterr().out
    assert "issues/new?title=" in shown and ADDRESS not in shown and SECRET not in shown
