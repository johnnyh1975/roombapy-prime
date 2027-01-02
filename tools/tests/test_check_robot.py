"""roombapy-prime-check, with the real robot objects.

The Classic robot is roombapy's real client without its socket, the Prime robot the real
one on a fake broker, both from the tests of the library.
"""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import signal
import socket
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from dataclasses import replace
from functools import partial
from itertools import product
from pathlib import Path
from typing import Any, TextIO, cast
from unittest.mock import AsyncMock, patch

import pytest
import roombapy

from roombapy_prime.models import RobotSettings
from roombapy_prime import (
    AuthCredentialsError,
    ClassicSmartRobot,
    CloudAccount,
    RoombaError,
    ErrorReason,
    Home,
    NotSupportedError,
    RobotLoginEntry,
    RobotNotReadyError,
    ShadowConnectionError,
    UnknownRobotError,
    _classic_local,
    _commands,
    classic_robot,
)
from roombapy_prime.tests.test_classic_local import ADDRESS, _mission, _Robot
from roombapy_prime.tests.test_home import _ANSWERS, CLASSIC, PRIME, _broker_of
from roombapy_prime.tests.test_home import home as home  # noqa: F401 - a fixture
from roombapy_prime.tests.test_watch_reconnect import _Broker, _Conn
from roombapy_prime_tools import _check_advanced, _check_settings, _cli, _stop, check_robot
from roombapy_prime_tools._checks import Checks
from roombapy_prime_tools._stop import Screen
from roombapy_prime_tools.diagnostics import Report

SECRET = "local-password"


class _Cleaner(_Robot):
    """Takes settings, and arrives at its dock a moment after it was sent there."""

    #: Commands and settings without effect, and settings that change only once.
    deaf_to: set[str] = set()
    only_once: set[str] = set()
    #: How long a setting takes, and which message with a setting gets lost.
    late = 0.0
    misses = 0

    async def _publish(self, topic: str, payload: str) -> None:
        sent = json.loads(payload)
        if sent.get("command") in self.deaf_to:
            self.answers.pop(sent["command"], None)
        if "state" not in sent:
            await super()._publish(topic, payload)
            if sent["command"] == "dock" and "dock" not in self.deaf_to:
                asyncio.get_running_loop().call_later(0.01, self.report, _mission("charge"))
            return
        self.sent.append(sent)
        if sum("state" in one for one in self.sent) == self.misses:
            return
        new = {name: value for name, value in sent["state"].items() if name not in self.deaf_to}
        if new and self.only_once.isdisjoint(new):
            asyncio.get_running_loop().call_later(self.late, self.report, new)
        elif new and sum(new.keys() <= one.get("state", {}).keys() for one in self.sent) == 1:
            asyncio.get_running_loop().call_later(self.late, self.report, new)

    @property
    def verbs(self) -> list[str]:
        return [one["command"] for one in self.sent if "command" in one]


@pytest.fixture(autouse=True)
def _as_it_was() -> Iterator[None]:
    # A run in the background of a shell starts with Ctrl+C ignored, and so it stays then.
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    yield
    signal.signal(signal.SIGINT, before)
    _Cleaner.deaf_to, _Cleaner.only_once = set(), set()
    _Cleaner.late, _Cleaner.misses = 0.0, 0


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
    # Half of what the check waits for a setting, as outside the tests.
    monkeypatch.setattr(_classic_local, "_ECHO_TIMEOUT", 0.1)
    monkeypatch.setattr(_check_settings, "RESTORE", 0.5)
    monkeypatch.setattr(_check_settings, "RETRY", 0.01)
    monkeypatch.setattr(check_robot, "RETRY", 0.05)
    monkeypatch.setattr(check_robot, "LINGER", 0.2)
    monkeypatch.setattr(check_robot, "SEARCH", 0.3)
    monkeypatch.setattr(_check_advanced, "HOLD", 0.2)
    yield made


@pytest.fixture
def questions(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """What is typed at each question, by a word in it. Yes at the others."""
    answers: dict[str, str] = {}

    def answer(question: str) -> str:
        return next((typed for word, typed in answers.items() if word in question), "y")

    monkeypatch.setattr("builtins.input", answer)
    return answers


def _args(**given: Any) -> argparse.Namespace:
    return argparse.Namespace(**{
        "no_account": True, "address": ADDRESS, "blid": CLASSIC, "only_read": False,
        "advanced": False, "country_code": "DE", "output": None, "no_issue_link": False,
        "dump_config": None, "open_browser": False, **given})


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
        "Opened": "OK", "State": "OK", "State, watched": "OK",
        "Online": "OK", "History, parts and rooms": "SKIPPED",
        "Settings and chime": "SKIPPED", "Commands": "SKIPPED", "Long connection": "SKIPPED"}
    assert "docked, battery 80 %" in found["State"][1]
    assert robots[0].sent == []
    assert not robots[0].connected
    shown = capsys.readouterr().out
    assert not [text for text in (ADDRESS, CLASSIC, SECRET) if text in shown]


@pytest.mark.asyncio
async def test_settings_are_changed_and_put_back_as_they_were(
    robots: list[_Robot], questions: dict[str, str]
) -> None:
    questions["drive home"] = ""

    found = await _check()

    # The 980 of the recording has no child lock.
    assert {name: found[name][0] for name in (
        "Suction", "Passes", "Child lock", "Stop at a full bin", "Edge cleaning", "Find")} == {
        "Suction": "OK", "Passes": "OK", "Child lock": "SKIPPED", "Stop at a full bin": "OK",
        "Edge cleaning": "OK", "Find": "OK"}
    assert "precondition missing" in found["Child lock"][1]
    assert found["Read the settings"][1].split(" s, ")[1] == (
        "Suction: automatic; Passes: automatic; Stop at a full bin: off; Edge cleaning: on; "
        "Save energy on the dock: off; not reported: Child lock")
    # A pair goes out together, for the robot ignores half of it.
    assert _settings_sent(robots[0])[:2] == [
        {"carpetBoost": False, "vacHigh": False}, {"carpetBoost": True, "vacHigh": False}]
    assert all(robots[0].reported.get(name) == _Robot.first[name] for name in (
        "carpetBoost", "vacHigh", "noAutoPasses", "twoPass", "binPause", "openOnly"))
    assert found["Commands"] == ("SKIPPED", "not wanted")
    assert "start" not in robots[0].verbs


@pytest.mark.asyncio
async def test_a_setting_without_effect_is_said_and_sent_back(
    robots: list[_Robot], questions: dict[str, str]
) -> None:
    questions["drive home"] = ""
    _Cleaner.deaf_to = {"binPause"}

    found = await _check()

    assert found["Stop at a full bin"][0] == "FAILED"
    assert "did not report it" in found["Stop at a full bin"][1]
    assert {"binPause": False} in _settings_sent(robots[0])
    assert found["Edge cleaning"][0] == found["Settings as before"][0] == "OK"


@pytest.mark.asyncio
async def test_what_does_not_come_back_is_named_last(
    robots: list[_Robot], questions: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    questions["drive home"] = ""
    _Cleaner.only_once = {"binPause"}

    code = await check_robot._run(_args(), ("", SECRET))

    shown = capsys.readouterr().out
    assert code == 1
    assert shown.rstrip().endswith("It was before:\n  Stop at a full bin: off")
    assert "Stop at a full bin, put back — it was stop_when_bin_full=False; " in shown
    # No other setting is touched after it.
    assert {"openOnly": True} not in _settings_sent(robots[0])


@pytest.mark.asyncio
async def test_it_drives_after_asking_and_sends_the_robot_home(
    robots: list[_Robot], questions: dict[str, str]
) -> None:
    questions["put them back"] = ""

    found = await _check()

    assert found["Settings and chime"] == ("SKIPPED", "not wanted")
    assert robots[0].verbs == ["start", "pause", "resume", "stop", "dock"]
    assert {found[name][0] for name in (
        "Start", "Pause", "Resume", "Stop", "Dock", "Home again")} == {"OK"}
    assert "run/clean cleaning" in found["Reported on the way"][1]


@pytest.mark.asyncio
async def test_a_robot_that_does_not_pause_is_sent_home_as_well(
    robots: list[_Robot], questions: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    questions["put them back"] = ""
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
    robots: list[_Robot], questions: dict[str, str], monkeypatch: pytest.MonkeyPatch,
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

    assert found == {"Opened": (
        "FAILED", "ShadowConnectionError, connection_failed: [hidden] is away")}
    assert "FINAL REPORT" in capsys.readouterr().out


#: What the Prime robot reports. SYNTHETIC.
_REPORTED = {
    "rw-settings": {"childLock": False, "suctionLevel": 2, "ecoCharge": True, "autoevacFreq": 0},
    "": {"batPct": 100, **_mission("charge")},
}


def _prime_answers(broker: _Broker, *, silent: str = "nobody") -> list[dict[str, Any]]:
    """The robot takes what it is told. Returns its commands, as they arrive."""
    commands: list[dict[str, Any]] = []
    reported = json.loads(json.dumps(_REPORTED))
    phases = {"start": _mission("run", "clean"), "dock": _mission("charge")}

    def answer(conn: _Conn, topic: str, payload: Any) -> None:
        name = "rw-settings" if "rw-settings" in topic else ""
        if silent in topic:
            return
        if topic.endswith("/cmd"):
            commands.append(json.loads(payload))
            command = commands[-1]["command"]
            if command in phases:
                reported[""].update(phases[command])
                conn.deliver(f"$aws/things/{PRIME}/shadow/name/ro-currentstate/update/accepted", json.dumps(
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
    return commands


@pytest.mark.asyncio
async def test_all_parts_with_a_prime_robot_of_an_account(
    home: Home, questions: dict[str, str], capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    questions["start, pause"] = ""
    _prime_answers(_broker_of(home))
    with patch.object(CloudAccount, "login", AsyncMock(return_value=home.account)):
        found = await _check(no_account=False, address=None, blid=PRIME, advanced=True)

    assert found["Opened"][0] == "OK" and "prime, G185020" in found["Opened"][1]
    assert "docked, battery 100 %" in found["State"][1]
    assert found["History"][1].endswith("1 missions, the newest completed")
    assert found["Rooms"][1].endswith("1 rooms, 1 zones, 1 maps")
    assert "20 reads" in found["Response times"][1]
    assert found["Suction"][1].endswith("confirmed: suction_power=medium to suction_power=low")
    assert found["When the dock empties the bin"][0] == "OK"
    assert found["Long connection"][0] == "OK" and "problems: none" in found["Long connection"][1]
    shown = capsys.readouterr().out
    assert not [text for text in ("Downstairs", "Upstairs", "Hall", PRIME, SECRET) if text in shown]


@pytest.mark.asyncio
@pytest.mark.parametrize(("picked", "sent"), [("1", "Salon"), ("", None), ("4", None)])
async def test_advanced_cleans_the_room_that_was_picked(
    home: Home, robots: list[_Robot], questions: dict[str, str],  # noqa: F811
    picked: str, sent: str | None,
) -> None:
    questions.update({
        "put them back": "", "70 more minutes": "", "Which one is the robot to clean": picked})
    robot = home.robot("Upstairs", ClassicSmartRobot)
    home.account._login_result.robots[CLASSIC] = replace(robot._entry, password="local")
    with patch.object(CloudAccount, "login", AsyncMock(return_value=home.account)):
        found = await _check(no_account=False, advanced=True)

    starts = [one for one in robots[0].sent if one.get("command") == "start"]
    assert len(starts) == (2 if sent else 1) and "regions" not in starts[0]
    assert found["Clean one room"][0] == ("OK" if sent else "SKIPPED")
    if sent:
        assert len(starts[1]["regions"]) == 1
    assert robots[0].verbs[-1] == "dock"


@pytest.mark.asyncio
@pytest.mark.parametrize("empties", ["during the drive", "during the question"])
async def test_a_room_is_not_cleaned_with_an_empty_battery(
    home: Home, robots: list[_Robot], questions: dict[str, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch, empties: str,
) -> None:
    """Ready for the first drive, and not for the next one."""
    questions.update({"put them back": "", "70 more minutes": ""})
    asked = []

    async def ask(question: str) -> str:
        asked.append(question)
        if empties == "during the question":
            robots[0].report({"batPct": 20})
        return "1"

    async def go_home(*_args: Any) -> None:
        robots[0].report({**_mission("charge"), **({"batPct": 20} if "drive" in empties else {})})

    monkeypatch.setattr(_check_advanced, "ask", ask)
    monkeypatch.setattr(check_robot, "_go_home", go_home)
    robot = home.robot("Upstairs", ClassicSmartRobot)
    home.account._login_result.robots[CLASSIC] = replace(robot._entry, password="local")
    with patch.object(CloudAccount, "login", AsyncMock(return_value=home.account)):
        found = await _check(no_account=False, advanced=True)

    assert found["Clean one room"][0] == "SKIPPED"
    assert "battery is at 20 %" in found["Clean one room"][1]
    assert robots[0].verbs.count("start") == 1
    assert len(asked) == (1 if empties == "during the question" else 0)


def _favorite(name: str, blid: str, region: str) -> dict[str, Any]:
    """SYNTHETIC, with the keys of a stored favorite."""
    return {
        "favorite_id": name, "name": name, "commanddefs": [json.dumps({
            "command": "start", "robot_id": blid, "p2map_id": "M1",
            "regions": [{"region_id": region, "type": "rid"}]})]}


@pytest.mark.asyncio
@pytest.mark.parametrize(("picked", "regions"), [("2", ["6"]), ("", [])])
async def test_advanced_runs_the_favorite_that_was_picked(
    home: Home, questions: dict[str, str], monkeypatch: pytest.MonkeyPatch,  # noqa: F811
    capsys: pytest.CaptureFixture[str], picked: str, regions: list[str],
) -> None:
    questions.update({
        "put them back": "", "70 more minutes": "", "robot to clean": "", "robot to start": picked})
    monkeypatch.setitem(_ANSWERS, "/v1/user/favorites", [
        _favorite("Of another robot", CLASSIC, "9"), _favorite("Lunch", PRIME, "5"),
        _favorite("Supper", PRIME, "6")])
    commands = _prime_answers(_broker_of(home))
    with patch.object(CloudAccount, "login", AsyncMock(return_value=home.account)):
        checks = await check_robot.check(
            _args(no_account=False, address=None, blid=PRIME, advanced=True),
            ("user@example.com", SECRET))

    found = {one.name: (one.status, one.detail) for one in checks.report.results}
    assert found["Favorites to choose from"][1].endswith("2 of 3 are for this robot")
    assert [one["regions"][0]["region_id"] for one in commands if one.get("regions")] == regions
    assert found["Run a favorite"][0] == ("OK" if regions else "SKIPPED")
    assert commands[-1]["command"] == "dock" and not checks.left
    assert "[1] Lunch" in capsys.readouterr().out
    assert "Supper" not in checks.report.to_markdown()


@pytest.mark.asyncio
@pytest.mark.parametrize(("silent", "status", "said"), [
    ("nobody", "OK", "0 without one, problems: none, all answer at the end"),
    ("FEDCBA9876543210", "FAILED", "1 without one"),
])
async def test_the_long_watch_hears_every_prime_robot(
    home: Home, questions: dict[str, str], monkeypatch: pytest.MonkeyPatch,  # noqa: F811
    silent: str, status: str, said: str,
) -> None:
    """Two on one connection, as the cloud gives them one token."""
    questions.update({"put them back": "", "start, pause": ""})
    monkeypatch.setattr(_check_advanced, "HOLD", 0.5)
    home.account._login_result.robots["FEDCBA9876543210"] = RobotLoginEntry(
        name="Attic", sku="G185020")
    both = Home(home.account)
    _prime_answers(_broker_of(both), silent=silent)
    with patch.object(CloudAccount, "login", AsyncMock(return_value=both.account)):
        found = await _check(no_account=False, address=None, blid=PRIME, advanced=True)

    assert found["Long connection"][0] == "OK"
    assert found["Other Prime robots on it"][0] == status
    assert said in found["Other Prime robots on it"][1]


class _Answering(asyncio.DatagramProtocol):
    """A Classic robot that answers roombapy's search. SYNTHETIC: the keys roombapy reads."""

    def __init__(self, blid: str) -> None:
        self.answer = {
            "hostname": f"iRobot-{blid}", "robotname": "Upstairs", "ip": ADDRESS,
            "mac": "aa:bb:cc:dd:ee:ff", "sw": "3.20.7", "sku": "i355640", "cap": {"pmaps": 5}}

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = cast(asyncio.DatagramTransport, transport)

    def datagram_received(self, data: bytes, addr: tuple[str | Any, int]) -> None:
        if data == b"irobotmcs":
            self.transport.sendto(json.dumps(self.answer).encode(), addr)


@pytest.mark.asyncio
@pytest.mark.parametrize(("who", "password", "typed", "status", "why", "state"), [
    (CLASSIC.lower(), "local", "", "OK", "the robot answered", "OK"),
    # Another robot answers; this one is in another network.
    ("FEDCBA9876543210", "local", ADDRESS, "SKIPPED", "its address was typed", "OK"),
    ("FEDCBA9876543210", "local", "", "SKIPPED", "its address is needed", "SKIPPED"),
    (CLASSIC, None, ADDRESS, "SKIPPED", "--no-account", "SKIPPED"),
])
async def test_it_finds_a_classic_robot_of_the_account_by_itself(
    home: Home, robots: list[_Robot], questions: dict[str, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    who: str, password: str | None, typed: str, status: str, why: str, state: str,
) -> None:
    """Through roombapy's real search, with this computer in place of the whole network."""
    questions["Address of the robot"] = typed
    robot = home.robot("Upstairs", ClassicSmartRobot)
    home.account._login_result.robots[CLASSIC] = replace(robot._entry, password=password)
    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: _Answering(who), local_addr=("127.0.0.1", 0))
    monkeypatch.setattr(roombapy.discovery, "UDP_ADDRESS", "127.0.0.1")
    monkeypatch.setattr(roombapy, "RoombaDiscovery", partial(
        roombapy.RoombaDiscovery, port=transport.get_extra_info("sockname")[1], bind_port=0))
    try:
        with patch.object(CloudAccount, "login", AsyncMock(return_value=home.account)):
            found = await _check(no_account=False, address=None, blid=CLASSIC, only_read=True)
    finally:
        transport.close()

    assert found["Search on the network"][0] == status
    assert why in found["Search on the network"][1]
    assert found["State"][0] == state
    assert found["History"][0] == "OK"
    assert ADDRESS not in capsys.readouterr().out


@pytest.mark.asyncio
async def test_a_search_that_cannot_start_leaves_the_rest(
    home: Home, questions: dict[str, str], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    questions["Address of the robot"] = ""
    robot = home.robot("Upstairs", ClassicSmartRobot)
    home.account._login_result.robots[CLASSIC] = replace(robot._entry, password="local")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as taken:
        taken.bind(("127.0.0.1", 0))
        monkeypatch.setattr(roombapy, "RoombaDiscovery", partial(
            roombapy.RoombaDiscovery, port=taken.getsockname()[1]))
        with patch.object(CloudAccount, "login", AsyncMock(return_value=home.account)):
            found = await _check(no_account=False, address=None, blid=CLASSIC, only_read=True)

    assert found["Search on the network"][0] == "SKIPPED"
    assert "UDP port 5678" in found["Search on the network"][1]
    assert found["History"][0] == "OK"


@pytest.mark.asyncio
async def test_a_typed_name_of_the_robot_in_the_network_is_hidden(
    home: Home, questions: dict[str, str], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """An address is recognised anywhere, a name only when somebody typed it."""
    questions["Address of the robot"] = "roomba-of-anna"
    robot = home.robot("Upstairs", ClassicSmartRobot)
    home.account._login_result.robots[CLASSIC] = replace(robot._entry, password="local")
    monkeypatch.setattr(roombapy, "RoombaDiscovery", lambda: nullcontext(
        AsyncMock(get_all=AsyncMock(return_value=set()))))
    checks = Checks(Report())

    assert await check_robot._search(checks, robot) == "roomba-of-anna"
    checks.add("State", "FAILED", checks.told(ShadowConnectionError("no roomba-of-anna here")))
    assert checks.report.results[-1].detail.endswith("no [hidden] here")


@pytest.mark.parametrize("one", [*_check_settings._PRIME, *_check_settings._CLASSIC],
                         ids=lambda one: one.names[0])
def test_the_other_value_of_a_setting_is_another_one(one: _check_settings._Setting) -> None:
    """Otherwise a robot that ignores the setting passes."""
    numbers = {"suction_power": ("low", "medium", "high", "turbo"), "audio_volume": range(0, 101, 10)}
    numbers |= {
        "bin_emptying": ("every_mission", "every_second_mission", "every_return", "150 square feet"),
        "pad_washing": ("every_room", "by_time", "by_area"), "pad_drying_hours": range(2, 7)}
    numbers |= {"passes": ("auto", "one", "two"), "suction_mode": ("normal", "carpet", "high")}
    for now in product(*(numbers.get(name, (False, True)) for name in one.names)):
        assert one.say(*one.other(*now)) != one.say(*now), now


@pytest.mark.asyncio
async def test_a_refused_login_says_what_to_do(capsys: pytest.CaptureFixture[str]) -> None:
    refused = AuthCredentialsError("The password is wrong. (Invalid LoginID)")
    with patch.object(CloudAccount, "login", AsyncMock(side_effect=refused)):
        code = await check_robot._run(
            _args(no_account=False, address=None), ("user@example.com", SECRET))

    shown = capsys.readouterr().out
    assert code == 1
    assert "used the country DE" in shown and "--country-code" in shown
    assert SECRET not in shown and "user@example.com" not in shown


@pytest.mark.asyncio
async def test_it_waits_only_once_for_settings_the_robot_does_not_have(
    robots: list[_Robot], questions: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 980 has no child lock: the reading before and after, and four times putting back."""
    questions["drive home"] = ""
    monkeypatch.setattr(_classic_local, "_KEYS_TIMEOUT", 0.5)

    found = await _check()

    assert float(found["Read the settings"][1].split(" s")[0]) >= 0.5
    assert float(found["Settings as before"][1].split(" s")[0]) < 0.4


@pytest.mark.parametrize("given", [[], ["--address", ADDRESS], ["--blid", CLASSIC]])
def test_wrong_options_are_refused_before_the_password(given: list[str]) -> None:
    with patch("sys.argv", ["check", "--no-account", *given]), \
         patch.object(check_robot, "resolve_credentials", side_effect=AssertionError), \
         pytest.raises(SystemExit) as ended:
        check_robot.main()
    assert ended.value.code == 2


def test_it_says_which_password_it_asks_for(
    robots: list[_Robot], capsys: pytest.CaptureFixture[str]
) -> None:
    with patch("sys.argv", [
            "check", "--no-account", "--address", ADDRESS, "--blid", CLASSIC, "--only-read"]), \
         patch("getpass.getpass", return_value=SECRET), pytest.raises(SystemExit) as ended:
        check_robot.main()

    shown = capsys.readouterr().out
    assert ended.value.code == 0
    assert "not the one of your iRobot account" in shown and "roombapy discover" in shown
    assert SECRET not in shown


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


# ── stopping a run ───────────────────────────────────────────────────────


async def _once(told: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not told():
            await asyncio.sleep(0.005)


def _signals(number: int, times: int) -> None:
    """These, one after the other, as a person presses them."""
    for nth in range(times):
        asyncio.get_running_loop().call_later(0.05 * nth, os.kill, os.getpid(), number)


@pytest.mark.asyncio
@pytest.mark.parametrize(("number", "times"), [
    (signal.SIGINT, 1), (signal.SIGINT, 3), (signal.SIGTERM, 1)])
async def test_however_it_is_stopped_the_setting_is_put_back(
    robots: list[_Robot], questions: dict[str, str], number: int, times: int
) -> None:
    _Cleaner.late = 0.15
    running = asyncio.create_task(_check())
    await _once(lambda: bool(robots and {"carpetBoost": False, "vacHigh": False}
                             in _settings_sent(robots[0])))
    _signals(number, times)

    found = await asyncio.wait_for(running, 20)

    assert robots[0].reported.get("carpetBoost") is True
    assert found["Run"] == ("SKIPPED", "stopped before its end")
    assert "Passes" not in found and "Not as before" not in found
    assert signal.getsignal(signal.SIGTERM) is signal.SIG_DFL


@pytest.mark.asyncio
async def test_who_insists_ends_it_and_is_told_what_is_left(
    robots: list[_Robot], questions: dict[str, str], capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_check_settings, "RESTORE", 60)
    _Cleaner.only_once = {"carpetBoost"}
    running = asyncio.create_task(check_robot._run(_args(), ("", SECRET)))
    await _once(lambda: bool(robots and len(_settings_sent(robots[0])) > 1))
    _signals(signal.SIGINT, 4)

    assert await asyncio.wait_for(running, 20) == 130

    shown = capsys.readouterr().out
    assert "The setting is being put back. To end without that, press Ctrl+C 2 times" in shown
    assert shown.rstrip().endswith("It was before:\n  Suction: automatic")
    (saved,) = Path().glob("robot-check-*.md")
    assert "Suction: automatic" in saved.read_text()


@pytest.mark.asyncio
async def test_a_robot_on_its_way_is_sent_home_before_the_end(
    robots: list[_Robot], questions: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    questions["put them back"] = ""
    monkeypatch.setattr(check_robot, "BETWEEN", 0.3)
    running = asyncio.create_task(_check())
    await _once(lambda: bool(robots and "start" in robots[0].verbs))
    _signals(signal.SIGINT, 2)

    found = await asyncio.wait_for(running, 20)

    assert robots[0].verbs[-1] == "dock" and "resume" not in robots[0].verbs
    assert found["Home again"][0] == "OK" and found["Run"][0] == "SKIPPED"


@pytest.mark.asyncio
async def test_a_lost_connection_does_not_leave_the_robot_outside(
    robots: list[_Robot], questions: dict[str, str]
) -> None:
    questions["put them back"] = ""
    running = asyncio.create_task(_check())
    await _once(lambda: bool(robots and "start" in robots[0].verbs))
    robots[0]._connected = False
    asyncio.get_running_loop().call_later(0.3, setattr, robots[0], "_connected", True)

    found = await asyncio.wait_for(running, 20)

    assert found["Dock"][0] == found["Home again"][0] == "OK"
    assert "Not as before" not in found


@pytest.mark.asyncio
async def test_a_robot_that_does_not_come_home_is_the_last_word(
    robots: list[_Robot], questions: dict[str, str], capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    questions["put them back"] = ""
    monkeypatch.setattr(check_robot, "WAIT", 0.1)
    monkeypatch.setattr(check_robot, "WAY_HOME", 0.3)
    _Cleaner.deaf_to = {"dock"}

    assert await check_robot._run(_args(), ("", SECRET)) == 1

    assert capsys.readouterr().out.rstrip().endswith(
        "ATTENTION: the robot may not be on its dock, please look after it.")


@pytest.mark.asyncio
async def test_the_long_watch_can_be_ended_and_counts(
    robots: list[_Robot], questions: dict[str, str], capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    questions.update({"put them back": "", "start, pause": ""})
    monkeypatch.setattr(_check_advanced, "HOLD", 60)
    running = asyncio.create_task(_check(advanced=True))
    told = ""

    def watching() -> bool:
        nonlocal told
        told += capsys.readouterr().out
        return "ends this part earlier" in told

    await _once(watching)
    await asyncio.sleep(0.05)
    _signals(signal.SIGINT, 1)

    found = await asyncio.wait_for(running, 20)

    assert found["Long connection"][0] == "OK"
    assert "0 of 1 minutes, 1 reports" in found["Long connection"][1]
    assert "Run" not in found


@pytest.mark.asyncio
async def test_a_lost_connection_shows_in_the_long_watch_of_a_prime_robot(
    home: Home, questions: dict[str, str], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """The library connects again by itself, without a word to who watches."""
    questions.update({"put them back": "", "start, pause": ""})
    monkeypatch.setattr(_check_advanced, "HOLD", 1.5)
    broker = _broker_of(home)
    _prime_answers(broker)
    with patch.object(CloudAccount, "login", AsyncMock(return_value=home.account)):
        running = asyncio.create_task(
            _check(no_account=False, address=None, blid=PRIME, advanced=True))
        await asyncio.sleep(0.7)
        assert broker.live is not None
        broker.live.drop()
        found = await asyncio.wait_for(running, 20)

    assert found["Long connection"][0] == "FAILED"
    assert "connection lost" in found["Long connection"][1]


# ── questions ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_the_connection_lives_while_somebody_thinks(
    robots: list[_Robot], monkeypatch: pytest.MonkeyPatch
) -> None:
    """It looks at the robot again after the answer: it may have been started meanwhile."""
    def answer(_question: str) -> str:
        # From the thread of the question: the loop has to run for it.
        asyncio.run_coroutine_threadsafe(_start(), loop).result(5)
        return "y"

    async def _start() -> None:
        robots[0].report(_mission("run", "clean"))

    loop = asyncio.get_running_loop()
    monkeypatch.setattr("builtins.input", answer)

    found = await _check()

    assert "is cleaning" in found["Settings and chime"][1]
    assert "is cleaning" in found["Commands"][1]
    assert robots[0].sent == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("typed", "status"), [("n", "FAILED"), ("", "SKIPPED"), ("y", "OK")])
async def test_only_a_yes_says_that_the_robot_chimed(
    robots: list[_Robot], questions: dict[str, str], typed: str, status: str
) -> None:
    questions.update({"drive home": "", "chime? [y/n]": typed})
    assert (await _check())["Chime heard"][0] == status


@pytest.mark.asyncio
async def test_a_late_robot_does_not_keep_the_other_value(
    robots: list[_Robot], questions: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """What it reports right after the put-back is still from before the change."""
    questions["drive home"] = ""
    monkeypatch.setattr(_check_settings, "SETTING", 0.1)
    _Cleaner.late, _Cleaner.misses = 0.15, 2

    await _check()

    assert robots[0].reported.get("carpetBoost") is True
    assert _settings_sent(robots[0]).count({"carpetBoost": True, "vacHigh": False}) >= 2


# ── which robot ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize(("given", "typed", "result"), [
    ({"blid": "0000000000000000"}, "", "no robot with this id"),
    ({"blid": PRIME, "address": ADDRESS}, "", "is for a Classic robot"),
    ({"blid": None}, "", "no robot chosen"),
    ({"blid": None}, "1", "G185020"),
    ({"blid": None}, "3", "unknown, "),
    ({"blid": None}, "4", "no robot chosen"),
    ({"blid": None, "address": ADDRESS}, "", "i355640"),
])
async def test_the_robot_is_named_and_never_guessed(
    home: Home, robots: list[_Robot], questions: dict[str, str],  # noqa: F811
    given: dict[str, Any], typed: str, result: str,
) -> None:
    _prime_answers(_broker_of(home))
    questions.update({"Which one is to be checked": typed, "": ""})
    entries = home.account._login_result.robots
    entries[CLASSIC] = replace(entries[CLASSIC], password="local")
    with patch.object(CloudAccount, "login", AsyncMock(return_value=home.account)):
        found = await _check(**{"no_account": False, "address": None, "only_read": True, **given})

    assert result in found["Opened"][1]
    assert not [name for name in ("Downstairs", "Upstairs") if name in str(found)]


# ── the report ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("error", [
    UnknownRobotError("No robot 'Anna' in this home. It has: 'Anna', \"Bob's\", …WN01."),
    ShadowConnectionError("Connect call failed ('192.0.2.77', 8883) for Anna@example.com"),
    ShadowConnectionError("[Errno 2] /home/anna/.cache/x and C:\\Users\\anna\\x"),
    ShadowConnectionError("Roomba 2001:db8::77 at aa:bb:cc:dd:ee:ff, 192.0.2.77:8883"),
    ShadowConnectionError("https://maps.example.com/anna?X-Amz-Signature=WN01"),
    ShadowConnectionError("C:\\Users\\Anna Anna\\x is missing"),
    ShadowConnectionError("id wn01wn01wn01wn01 refused"),
    RuntimeError("Anna at 192.0.2.77"),
])
def test_an_error_tells_nothing_about_a_home(error: Exception) -> None:
    told = Checks(Report()).told(error)
    assert type(error).__name__ in told
    assert not [text for text in ("anna", "bob", "wn01", "192.0", "2001", "aa:bb", "amz")
                if text in told.lower()]


def test_known_names_are_hidden_in_any_case() -> None:
    checks = Checks(Report())
    checks.hide("Rosi")
    checks.add("State", "OK", "ROSI is docked, rosin stays")
    assert checks.report.results[0].detail == "[hidden] is docked, rosin stays"


def test_a_name_within_another_leaves_nothing_of_it() -> None:
    checks = Checks(Report())
    checks.hide("Anna", "Anna Smith", "Smith")
    checks.add("State", "OK", "Anna Smith is docked")
    assert checks.report.results[0].detail == "[hidden] is docked"


@pytest.mark.asyncio
@pytest.mark.parametrize(("error", "status"), [
    (NotSupportedError("not with this robot"), "SKIPPED"),
    (RobotNotReadyError("no topic prefix"), "FAILED"),
])
async def test_what_a_robot_does_not_have_is_no_failure(error: RoombaError, status: str) -> None:
    checks = Checks(Report())
    assert await checks.run("Parts", AsyncMock(side_effect=error), str) is None
    assert checks.report.results[0].status == status


@pytest.mark.asyncio
async def test_an_earlier_report_is_kept(robots: list[_Robot]) -> None:
    Path("mine.md").write_text("earlier")
    assert await check_robot._run(_args(only_read=True, output="mine.md"), ("", SECRET)) == 0
    assert Path("mine.md").read_text() == "earlier"
    assert "Opened" in Path("mine-2.md").read_text()


@pytest.mark.asyncio
async def test_a_refused_password_is_a_failure_and_nothing_to_share(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(_Robot, "refuse", roombapy.RoombaAuthError("refused"))
    assert await check_robot._run(_args(), ("", SECRET)) == 1
    shown = capsys.readouterr().out
    assert "local_password_rejected" in shown and "issues/new" not in shown


@pytest.mark.asyncio
async def test_who_cannot_reach_the_robot_is_told_what_to_look_at(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(_Robot, "refuse", roombapy.RoombaConnectionError("away"))
    await check_robot._run(_args(), ("", SECRET))
    assert "turn its entry in Home Assistant off" in capsys.readouterr().out


@pytest.mark.parametrize("output", ["nowhere/report.md", "."])
def test_a_place_that_cannot_be_written_to_is_said_before_the_password(output: str) -> None:
    with patch("sys.argv", ["check", "--output", output]), \
         patch.object(check_robot, "resolve_credentials", side_effect=AssertionError), \
         pytest.raises(SystemExit) as ended:
        check_robot.main()
    assert ended.value.code == 2


def test_on_windows_the_tools_take_the_loop_that_can_carry_mqtt(
    monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Selector(asyncio.SelectorEventLoop):
        pass

    async def loop() -> object:
        return asyncio.get_running_loop()

    monkeypatch.setattr(asyncio, "SelectorEventLoop", _Selector)
    monkeypatch.setattr(_cli.sys, "platform", "win32")
    assert isinstance(_cli.run_and_keep(loop())[1], _Selector)


# ── what a second review found ───────────────────────────────────────────


def test_a_closed_screen_does_not_end_what_is_still_to_be_done() -> None:
    """`| tee` ends with the same Ctrl+C, and a terminal can be closed."""
    reading, writing = os.pipe()
    screen = Screen(os.fdopen(writing, "w", encoding="utf-8"))
    os.close(reading)

    for _ in range(2):
        print("The setting is being put back.", file=cast(TextIO, screen), flush=True)


def test_a_letter_the_console_does_not_have_silences_nothing() -> None:
    console = io.BytesIO()
    screen = Screen(io.TextIOWrapper(console, encoding="cp1252"))

    print("Łazienka", file=cast(TextIO, screen))
    print("is put back", file=cast(TextIO, screen), flush=True)

    assert console.getvalue().split() == [b"?azienka", b"is", b"put", b"back"]


@pytest.mark.asyncio
async def test_without_a_standard_input_a_question_is_a_no(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin", None)

    assert await asyncio.wait_for(_stop.yes("Drive?"), 2) is False


@pytest.mark.asyncio
async def test_what_takes_long_says_that_it_goes_on(
    robots: list[_Robot], questions: dict[str, str], capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    questions["drive home"] = ""
    monkeypatch.setattr(_stop, "FIRST_WORD", 0.05)
    _Cleaner.only_once = {"carpetBoost"}
    await _check()
    assert "... The setting is being put back. Please leave this window open." in (
        capsys.readouterr().out)


@pytest.mark.asyncio
async def test_a_robot_that_leaves_late_is_sent_home_again(
    robots: list[_Robot], questions: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """It says that it is on its dock until it leaves, so the first `dock` proves nothing."""
    questions["put them back"] = ""
    monkeypatch.setattr(check_robot, "WAIT", 0.1)
    monkeypatch.setattr(check_robot, "LINGER", 5)
    monkeypatch.setattr(_commands, "_SETTLE", 0.05)
    _Cleaner.deaf_to = {"start"}
    running = asyncio.create_task(_check())
    await _once(lambda: bool(robots and "dock" in robots[0].verbs))
    await asyncio.sleep(0.2)
    robots[0].report(_mission("run", "clean"))

    found = await asyncio.wait_for(running, 20)

    assert robots[0].verbs.count("dock") == 2
    assert found["Home again"][0] == "OK" and "Not as before" not in found


@pytest.mark.asyncio
async def test_a_robot_that_never_left_is_not_sent_home_again(
    robots: list[_Robot], questions: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    questions["put them back"] = ""
    monkeypatch.setattr(check_robot, "WAIT", 0.1)
    monkeypatch.setattr(_commands, "_SETTLE", 0.05)
    _Cleaner.deaf_to = {"start"}

    found = await _check()

    assert robots[0].verbs == ["start", "dock"]
    assert found["Home again"][0] == "OK" and "Not as before" not in found


@pytest.mark.asyncio
async def test_a_robot_that_does_not_obey_is_not_sent_home_for_ever(
    robots: list[_Robot], questions: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Somebody may have taken it over."""
    questions["put them back"] = ""
    monkeypatch.setattr(check_robot, "WAIT", 0.05)
    monkeypatch.setattr(check_robot, "RETRY", 0.01)
    monkeypatch.setattr(check_robot, "WAY_HOME", 30)
    _Cleaner.deaf_to = {"dock"}

    found = await asyncio.wait_for(_check(), 10)

    assert robots[0].verbs.count("dock") == check_robot.TRIES_HOME
    assert found["Not as before"][0] == "FAILED"


@pytest.mark.asyncio
async def test_a_command_that_cannot_be_sent_moves_nothing(
    robots: list[_Robot], questions: dict[str, str]
) -> None:
    questions["put them back"] = ""
    with patch.object(classic_robot.ClassicRobot, "_command",
                      side_effect=RobotNotReadyError("no topic prefix")):
        found = await _check()
    assert found["Start"][0] == "FAILED"
    assert "Dock" not in found and "Not as before" not in found


@pytest.mark.asyncio
async def test_a_put_back_that_worked_late_is_no_work_for_the_person(
    robots: list[_Robot], questions: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    questions["drive home"] = ""
    monkeypatch.setattr(_check_settings, "RESTORE", 0)
    monkeypatch.setattr(_check_settings, "SETTING", 0.1)
    _Cleaner.late = 0.09
    change, calls = _check_settings._Way.change, 0

    async def late(self: Any, values: Any) -> None:
        nonlocal calls
        calls += 1
        await change(self, values)
        if calls == 2:
            raise TimeoutError

    with patch.object(_check_settings._Way, "change", late):
        found = await _check()

    assert found["Suction, put back"][0] == "FAILED"
    assert found["Settings as before"][0] == "OK" and "Not as before" not in found


def test_what_to_do_about_a_certificate_is_on_the_screen_only(
    capsys: pytest.CaptureFixture[str]
) -> None:
    advice = "run '/Applications/Python 3.13/Install Certificates.command'"
    checks = Checks(Report())
    told = checks.told(RoombaError(advice, reason=ErrorReason.SSL_LOCAL_TRUST_STORE))
    check_robot._last_words(_args(), checks)
    assert "Applications" not in told and "ssl_local_trust_store" in told
    assert advice in capsys.readouterr().out


def test_an_error_of_our_own_says_where() -> None:
    try:
        Checks(Report()).report.summary(1)  # type: ignore[call-arg]
    except TypeError as err:
        assert Checks(Report()).told(err).startswith("TypeError in test_check_robot.py:")


@pytest.mark.asyncio
async def test_an_area_for_the_bin_is_put_back_as_an_area() -> None:
    """`by_area` alone would not say which."""
    robot = AsyncMock()
    robot.get_current_settings.return_value = RobotSettings.from_json({"autoevacFreq": 15})
    way = _check_settings._Way(robot, _check_settings._PRIME)

    before = (await way.read())["bin_emptying"]
    await way.change({"bin_emptying": before})

    robot.change_settings.assert_awaited_once_with(
        wait=_check_settings.SETTING, bin_emptying_square_feet=150)
