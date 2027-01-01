"""roombapy-prime-check, with the real robot objects.

The Classic robot is roombapy's real client without its socket, the Prime robot the real
one on a fake broker, both from the tests of the library.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
import roombapy

from roombapy_prime import ClassicSmartRobot, CloudAccount, Home, _classic_local, classic_robot
from roombapy_prime.tests.test_classic_local import ADDRESS, _mission, _Robot
from roombapy_prime.tests.test_home import CLASSIC, PRIME, _broker_of
from roombapy_prime.tests.test_home import home as home  # noqa: F401 - a fixture
from roombapy_prime.tests.test_watch_reconnect import _Broker, _Conn
from roombapy_prime_tools import _check_advanced, _check_settings, check_robot

SECRET = "local-password"


class _Cleaner(_Robot):
    """Takes settings, and arrives at its dock a moment after it was sent there."""

    #: Commands and settings without effect, and settings that change only once.
    deaf_to: set[str] = set()
    only_once: set[str] = set()

    async def _publish(self, topic: str, payload: str) -> None:
        sent = json.loads(payload)
        if sent.get("command") in self.deaf_to:
            self.answers.pop(sent["command"], None)
        if "state" not in sent:
            await super()._publish(topic, payload)
            if sent["command"] == "dock":
                asyncio.get_running_loop().call_later(0.01, self.report, _mission("charge"))
            return
        self.sent.append(sent)
        new = {name: value for name, value in sent["state"].items() if name not in self.deaf_to}
        if new and self.only_once.isdisjoint(new):
            asyncio.get_running_loop().call_soon(self.report, new)
        elif new and sum(new.keys() <= one.get("state", {}).keys() for one in self.sent) == 1:
            asyncio.get_running_loop().call_soon(self.report, new)

    @property
    def verbs(self) -> list[str]:
        return [one["command"] for one in self.sent if "command" in one]


@pytest.fixture(autouse=True)
def _as_it_was() -> Iterator[None]:
    yield
    _Cleaner.deaf_to, _Cleaner.only_once = set(), set()


@pytest.fixture(autouse=True)
def robots(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[list[_Robot]]:
    made: list[_Robot] = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(_Robot, "made", made)
    monkeypatch.setattr(roombapy, "RoombaClient", _Cleaner)
    monkeypatch.setattr(check_robot, "BETWEEN", 0)
    monkeypatch.setattr(check_robot, "WAIT", 1)
    monkeypatch.setattr(check_robot, "WAY_HOME", 1)
    monkeypatch.setattr(_check_settings, "SETTING", 0.2)
    monkeypatch.setattr(_classic_local, "_KEYS_TIMEOUT", 0.1)
    monkeypatch.setattr(_check_advanced, "HOLD", 0.2)
    yield made


@pytest.fixture
def questions(monkeypatch: pytest.MonkeyPatch) -> dict[str, bool]:
    """The answer to each question, by a word in it. Yes to the others."""
    answers: dict[str, bool] = {}

    def answer(question: str) -> bool:
        return next((yes for word, yes in answers.items() if word in question), True)

    monkeypatch.setattr(check_robot, "confirm", answer)
    return answers


def _args(**given: Any) -> argparse.Namespace:
    return argparse.Namespace(**{
        "no_account": True, "address": ADDRESS, "blid": CLASSIC, "only_read": False,
        "advanced": False, "country_code": "DE", **given})


async def _check(**given: Any) -> dict[str, tuple[str, str]]:
    checks = await check_robot.check(_args(**given), ("user@example.com", SECRET))
    return {one.name: (one.status, one.detail) for one in checks.report.results}


def _settings_sent(robot: _Robot) -> list[dict[str, Any]]:
    return [one["state"] for one in robot.sent if "state" in one]


@pytest.mark.asyncio
async def test_only_read_sends_nothing(
    robots: list[_Robot], capsys: pytest.CaptureFixture[str]
) -> None:
    found = await _check(only_read=True, advanced=True)

    assert {name: status for name, (status, _) in found.items()} == {
        "Opened": "OK", "State": "OK", "State, second time": "OK", "State, watched": "OK",
        "Online": "OK", "History, parts and rooms": "SKIPPED", "Response times": "OK",
        "Settings and chime": "SKIPPED", "Commands": "SKIPPED", "Long connection": "SKIPPED"}
    assert "docked, battery 80 %" in found["State"][1]
    assert robots[0].sent == []
    assert not robots[0].connected
    shown = capsys.readouterr().out
    assert not [text for text in (ADDRESS, CLASSIC, SECRET) if text in shown]


@pytest.mark.asyncio
async def test_settings_are_changed_and_put_back_as_they_were(
    robots: list[_Robot], questions: dict[str, bool]
) -> None:
    questions["drive home"] = False

    found = await _check()

    # The 980 of the recording has no child lock.
    assert {name: found[name][0] for name in (
        "Suction", "Passes", "Child lock", "Stop at a full bin", "Edge cleaning", "Find")} == {
        "Suction": "OK", "Passes": "OK", "Child lock": "SKIPPED", "Stop at a full bin": "OK",
        "Edge cleaning": "OK", "Find": "OK"}
    assert "precondition missing" in found["Child lock"][1]
    # A pair goes out together, for the robot ignores half of it.
    assert _settings_sent(robots[0])[:2] == [
        {"carpetBoost": False, "vacHigh": False}, {"carpetBoost": True, "vacHigh": False}]
    assert all(robots[0].reported.get(name) == _Robot.first[name] for name in (
        "carpetBoost", "vacHigh", "noAutoPasses", "twoPass", "binPause", "openOnly"))
    assert found["Commands"] == ("SKIPPED", "not wanted")
    assert "start" not in robots[0].verbs


@pytest.mark.asyncio
async def test_a_setting_without_effect_is_said_and_sent_back(
    robots: list[_Robot], questions: dict[str, bool]
) -> None:
    questions["drive home"] = False
    _Cleaner.deaf_to = {"binPause"}

    found = await _check()

    assert found["Stop at a full bin"][0] == "FAILED"
    assert "did not report it" in found["Stop at a full bin"][1]
    assert _settings_sent(robots[0])[-3:-1] == [{"binPause": False}, {"openOnly": True}]


@pytest.mark.asyncio
async def test_what_does_not_come_back_is_named(
    robots: list[_Robot], questions: dict[str, bool], capsys: pytest.CaptureFixture[str]
) -> None:
    questions["drive home"] = False
    _Cleaner.only_once = {"binPause"}

    found = await _check()

    assert found["Stop at a full bin, put back"][0] == "FAILED"
    assert "by hand, in the iRobot app: Stop at a full bin: binPause=False" in (
        capsys.readouterr().out)


@pytest.mark.asyncio
async def test_it_drives_after_asking_and_sends_the_robot_home(
    robots: list[_Robot], questions: dict[str, bool]
) -> None:
    questions["put them back"] = False

    found = await _check()

    assert found["Settings and chime"] == ("SKIPPED", "not wanted")
    assert robots[0].verbs == ["start", "pause", "resume", "stop", "dock"]
    assert {found[name][0] for name in (
        "Start", "Pause", "Resume", "Stop", "Dock", "Home again")} == {"OK"}
    assert "run/clean cleaning" in found["Reported on the way"][1]


@pytest.mark.asyncio
async def test_a_robot_that_does_not_pause_is_sent_home_as_well(
    robots: list[_Robot], questions: dict[str, bool], monkeypatch: pytest.MonkeyPatch
) -> None:
    questions["put them back"] = False
    monkeypatch.setattr(check_robot, "WAIT", 0.1)
    monkeypatch.setattr(classic_robot, "_PAUSE_TIMEOUT", 0.02)
    _Cleaner.deaf_to = {"pause"}

    found = await _check()

    assert found["Pause"][0] == "FAILED" and "cleaning" in found["Pause"][1]
    assert "Resume" not in found
    assert robots[0].verbs[-1] == "dock" and found["Dock"][0] == "OK"


@pytest.mark.asyncio
@pytest.mark.parametrize(("first", "settings", "why"), [
    (_mission("run", "clean"), "SKIPPED", "is cleaning"),
    ({"batPct": 20}, None, "battery is at 20 %"),
])
async def test_it_does_not_start_a_robot_that_is_not_ready(
    robots: list[_Robot], questions: dict[str, bool], monkeypatch: pytest.MonkeyPatch,
    first: dict[str, Any], settings: str | None, why: str,
) -> None:
    monkeypatch.setattr(_Robot, "first", {**_Robot.first, **first})

    found = await _check()

    assert found["Commands"][0] == "SKIPPED" and why in found["Commands"][1]
    assert found.get("Settings and chime", (None,))[0] == settings
    assert "start" not in robots[0].verbs


@pytest.mark.asyncio
async def test_without_a_keyboard_nothing_is_changed(robots: list[_Robot]) -> None:
    with patch("builtins.input", side_effect=EOFError):
        found = await _check()
    assert found["Commands"] == ("SKIPPED", "not wanted")
    assert robots[0].sent == []


@pytest.mark.asyncio
async def test_a_robot_that_cannot_be_reached_is_a_result(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(_Robot, "refuse", roombapy.RoombaConnectionError(f"{ADDRESS} is away"))

    found = await _check()

    assert found == {"Opened": ("FAILED", "ShadowConnectionError: [hidden] is away")}
    assert "FINAL REPORT" in capsys.readouterr().out


#: What the Prime robot reports. SYNTHETIC.
_REPORTED = {
    "rw-settings": {"childLock": False, "suctionLevel": 2, "ecoCharge": True, "autoevacFreq": 0},
    "": {"batPct": 100, **_mission("charge")},
}


def _prime_answers(broker: _Broker) -> None:
    """The robot takes what it is told."""
    reported = json.loads(json.dumps(_REPORTED))
    phases = {"start": _mission("run", "clean"), "dock": _mission("charge")}

    def answer(conn: _Conn, topic: str, payload: Any) -> None:
        name = "rw-settings" if "rw-settings" in topic else ""
        if topic.endswith("/cmd"):
            command = json.loads(payload)["command"]
            if command in phases:
                reported[""].update(phases[command])
                conn.deliver(f"$aws/things/{PRIME}/shadow/update/accepted", json.dumps(
                    {"state": {"reported": reported[""]}}).encode())
        elif topic.endswith("/get"):
            conn.deliver(f"{topic}/accepted", json.dumps(
                {"state": {"reported": reported[name]}}).encode())
        elif topic.endswith("/update"):
            new = json.loads(payload)["state"]["desired"]
            reported[name].update(new)
            conn.deliver(f"{topic}/accepted", json.dumps(
                {"state": {"desired": new, "reported": new}}).encode())

    broker.on_publish = answer


@pytest.mark.asyncio
async def test_all_parts_with_a_prime_robot_of_an_account(
    home: Home, questions: dict[str, bool], capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    questions["start, pause"] = False
    _prime_answers(_broker_of(home))
    with patch.object(CloudAccount, "login", AsyncMock(return_value=home.account)):
        found = await _check(no_account=False, address=None, blid=PRIME, advanced=True)

    assert found["Opened"][0] == "OK" and "prime, G185020" in found["Opened"][1]
    assert "docked, battery 100 %" in found["State"][1]
    assert found["History"][1].endswith("1 missions, the newest completed")
    assert found["Rooms"][1].endswith("1 rooms, 1 zones, 1 maps")
    assert "20 reads" in found["Response times"][1]
    assert found["Suction"][1].endswith("confirmed: suction_level=2 to suction_level=1")
    assert found["When the dock empties the bin"][0] == "OK"
    assert found["Long connection"][0] == "OK" and "problems: none" in found["Long connection"][1]
    shown = capsys.readouterr().out
    assert not [text for text in ("Downstairs", "Upstairs", "Hall", PRIME, SECRET) if text in shown]


@pytest.mark.asyncio
@pytest.mark.parametrize(("picked", "sent"), [("1", "Salon"), ("", None)])
async def test_advanced_cleans_the_room_that_was_picked(
    home: Home, robots: list[_Robot], questions: dict[str, bool],  # noqa: F811
    picked: str, sent: str | None,
) -> None:
    questions.update({"put them back": False, "70 more minutes": False})
    robot = home.robot("Upstairs", ClassicSmartRobot)
    home.account._login_result.robots[CLASSIC] = replace(robot._entry, password="local")
    with patch.object(CloudAccount, "login", AsyncMock(return_value=home.account)), \
         patch("builtins.input", return_value=picked):
        found = await _check(no_account=False, advanced=True)

    starts = [one for one in robots[0].sent if one.get("command") == "start"]
    assert len(starts) == (2 if sent else 1) and "regions" not in starts[0]
    assert found["Clean one room"][0] == ("OK" if sent else "SKIPPED")
    if sent:
        assert len(starts[1]["regions"]) == 1
    assert robots[0].verbs[-1] == "dock"


def test_wrong_options_are_refused_before_the_password() -> None:
    with patch("sys.argv", ["check", "--no-account"]), \
         patch.object(check_robot, "resolve_credentials", side_effect=AssertionError), \
         pytest.raises(SystemExit) as ended:
        check_robot.main()
    assert ended.value.code == 2


def test_the_command_saves_the_report_and_prints_a_link_to_share(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setenv("ROOMBA_PASSWORD", SECRET)
    with patch("sys.argv", [
            "check", "--no-account", "--address", ADDRESS, "--blid", CLASSIC, "--only-read"]), \
         pytest.raises(SystemExit) as ended:
        check_robot.main()
    assert ended.value.code == 0
    (saved,) = tmp_path.glob("robot-check-*.md")
    shown = capsys.readouterr().out + saved.read_text()
    assert "issues/new?title=" in shown and ADDRESS not in shown and SECRET not in shown
