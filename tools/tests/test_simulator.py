"""The library against simulated robots, iRobot's cloud and AWS IoT.

Here the real client talks TLS, MQTT and signed HTTP. What the robots and the cloud do comes
from recordings and from AWS's documentation: tools/SIMULATORS.md."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import random
import socket
import subprocess
import sys
import time
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import time as clock
from pathlib import Path
from typing import Any

import aiohttp
import aiohttp.connector
import pytest

from roombapy_prime import (
    AuthCredentialsError,
    RoombaError,
    ErrorReason,
    CommandError,
    Home,
    PrimeRobot,
    Robot,
    RobotActivity,
    SmartRobot,
    ShadowError,
    discover_robots,
    open_home,
)
from roombapy_prime._prime_session import PrimeSession
from roombapy_prime.models import (
    FavoriteV1,
    MissionCommandType,
    PadWetnessParam,
    PositionUpdateMessage,
    Region,
    RegionType,
    RoutineCommand,
    SetRoomMetadataV1,
    StatsShadow,
    parse_map_bundle,
)
from roombapy_prime.rest_client import RestClientError

from roombapy_prime_tools.diagnostics import Report, build_issue_url
from roombapy_prime_tools.simulator import _network
from roombapy_prime_tools.simulator import AwsLimits, SimulatedHome, SimulatedRobot, models
from roombapy_prime_tools.simulator._mqtt import NOT_AUTHORIZED, Hello
from roombapy_prime_tools.simulator.classic import SimulatedClassicRobot
from roombapy_prime_tools.simulator.prime import SimulatedPrimeRobot

#: The CI sets it at night.
NIGHT = float(os.environ.get("SIMULATOR_SECONDS") or 0)


@contextlib.asynccontextmanager
async def at_home(sim: SimulatedHome) -> AsyncIterator[Home]:
    """The library in a simulated home, every Classic robot connected locally."""
    async with sim, open_home(sim.username, sim.password, "DE") as home:
        for robot in home.robots:
            if robot.blid in sim.addresses:
                await robot.use_local(sim.addresses[robot.blid])  # type: ignore[attr-defined]
        yield home


def phases(robot: SimulatedRobot) -> list[str]:
    """Fills with what it reports from now on, each phase once."""
    seen: list[str] = []
    report = robot.on_change

    def note(change: dict[str, Any]) -> None:
        if status := change.get("cleanMissionStatus"):
            now = f"{status['phase']}/{status['cycle']}"
            if not seen or seen[-1] != now:
                seen.append(now)
        report(change)

    robot.on_change = note
    return seen


# -- the robots ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_every_robot_does_what_it_is_told() -> None:
    sim = SimulatedHome(models(), speed=300)
    async with at_home(sim) as home:

        async def drive(robot: Robot) -> list[RobotActivity | None]:
            states = [await robot.start(wait=10), await robot.pause(wait=10),
                      await robot.resume(wait=10), await robot.stop(wait=10),
                      await robot.dock(wait=10)]
            return [state.activity for state in states]

        for robot, seen in zip(
                home.robots, await asyncio.gather(*map(drive, home.robots)), strict=True):
            assert seen[0] in (RobotActivity.CLEANING, RobotActivity.RECHARGING), robot.sku
            assert seen[1:] == [RobotActivity.PAUSED, RobotActivity.CLEANING,
                                RobotActivity.STOPPED, RobotActivity.RETURNING], robot.sku
    assert sim.cloud.unanswered == []


@pytest.mark.asyncio
async def test_a_775_goes_to_its_dock_in_the_middle_and_is_never_stuck_by_itself() -> None:
    """The mission of a real one: bin and water after 66 minutes, then on with the room. The
    two minutes in which it was stuck are left out."""
    sim = SimulatedHome(["775"], speed=6000)
    async with at_home(sim) as home:
        seen = phases(sim.robots[0])
        await home.robots[0].start(wait=10)
        async with asyncio.timeout(30):
            while not seen or seen[-1] != "charge/none":
                await asyncio.sleep(0.05)
    assert seen == ["run/clean", "padWash/clean", "run/clean", "evac/evac", "run/clean",
                    "hmPostMsn/clean", "evac/evac", "hmPostMsn/clean", "padWash/clean",
                    "charge/none"]


@pytest.mark.asyncio
async def test_the_dock_stops_drying_the_pad_when_the_robot_leaves() -> None:
    """Recorded on a 505 Combo, 0.1 seconds before it said that it cleans."""
    sim = SimulatedHome(["combo"], speed=300)
    async with at_home(sim) as home:
        dock = sim.robots[0].state["dock"]
        assert dock["pdState"] == 702
        await home.robots[0].start(wait=10)
        assert sim.robots[0].state["dock"]["pdState"] == 701


@pytest.mark.asyncio
async def test_a_980_reports_what_a_real_one_did() -> None:
    """"Reported on the way" of the check program on a R980040 with 2.4.17-138."""
    sim = SimulatedHome(["980"], speed=600)
    async with at_home(sim) as home:
        robot, seen = home.robots[0], phases(sim.robots[0])
        for command in (robot.start, robot.pause, robot.resume, robot.stop, robot.dock):
            await command(wait=10)
    assert seen == ["run/quick", "stop/quick", "run/quick", "stop/none", "hmUsrDock/dock"]


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["i7", "j9", "m6", "980"])
async def test_a_classic_robot_can_be_sent_home_right_after_it_began(model: str) -> None:
    """Recorded on those with maps: half a second at the dock with the mission open."""
    sim = SimulatedHome([model], speed=1)
    robot = sim.robots[0]
    async with at_home(sim) as home:
        (one,) = home.robots
        began = await one.start(wait=10)
        assert began.activity is RobotActivity.CLEANING
        assert (await one.dock(wait=10)).activity is RobotActivity.RETURNING

        await one.stop(wait=10)
        await one.start()
        async with asyncio.timeout(5):
            while robot.mission is None:
                await asyncio.sleep(0.01)
        assert (await one.dock(wait=10)).activity is RobotActivity.RETURNING


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["max", "i7"])
async def test_a_robot_stops_on_its_way_home(model: str) -> None:
    sim = SimulatedHome([model], speed=100)
    async with at_home(sim) as home:
        robot = home.robots[0]
        for command in (robot.start, robot.pause, robot.dock):
            await command(wait=10)

        assert (await robot.stop(wait=5)).activity is RobotActivity.STOPPED

        await asyncio.sleep(0.8)  # It would be home by now.
        assert sim.robots[0].phase == "stop"


@pytest.mark.asyncio
async def test_a_robot_has_the_name_that_it_was_given_last() -> None:
    sim = SimulatedHome(["max"])
    async with at_home(sim) as home:
        robot = home.robot(sim.robots[0].name, PrimeRobot)
        await robot.change_settings(name="Attic", wait=5)
        assert robot.name == "Attic"
        assert home.robot("attic") is robot
        # The login still has the one before, and says nothing new.
        await home.account.relogin()
        assert robot.name == "Attic"

        sim.robots[0].name = "Cellar"
        await home.account.relogin()
        assert robot.name == "Cellar"


@pytest.mark.asyncio
async def test_a_robot_that_joins_the_account_is_followed_and_can_be_controlled() -> None:
    sim = SimulatedHome(["max", "combo"], aws=AwsLimits(connects_per_second=100))
    new = sim.robots[1]
    del sim.cloud.robots[new.blid]
    async with at_home(sim) as home, contextlib.aclosing(home.watch_current_states()) as watch:
        first = await anext(watch)
        sim.cloud.robots[new.blid] = new
        await home.account.relogin()
        async with asyncio.timeout(10):
            second = await anext(watch)
        assert (second.robot.blid, second.is_online, second.error) == (new.blid, True, None)
        # Both on the one connection that the cloud allows.
        for report in (first, second):
            assert (await report.robot.start(wait=10)).activity is RobotActivity.CLEANING
    assert sim.cloud.aws.counts.refused_subscriptions == 0


@pytest.mark.asyncio
async def test_a_setting_for_a_robot_that_is_offline_says_so() -> None:
    sim = SimulatedHome(["max"])
    async with at_home(sim) as home:
        sim.robots[0].offline = True
        await asyncio.sleep(0.3)
        with pytest.raises(CommandError, match="is offline") as caught:
            await home.robots[0].change_settings(eco_charge=True, wait=0.2)
    assert caught.value.reason is ErrorReason.ROBOT_OFFLINE


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["max", "i7"])
async def test_a_robot_that_is_switched_off_says_so_and_does_nothing(model: str) -> None:
    sim = SimulatedHome([model])
    async with at_home(sim) as home:
        robot, simulated = home.robots[0], sim.robots[0]
        assert await robot.is_online() is True

        simulated.offline = True
        await asyncio.sleep(0.3)

        assert await robot.is_online() is False
        simulated.receive({"command": "start", "initiator": "localApp"})
        assert simulated.commands == []
        assert simulated.mission is None
        simulated.offline = False
        simulated.receive({"command": "start", "initiator": "localApp"})
        assert simulated.mission is not None


@pytest.mark.parametrize("kind", ["prime", "classic"])
def test_what_a_robot_does_nothing_about(kind: str) -> None:
    """A Prime robot needs to know who sends a command, a Classic one that cleans has to be
    paused before it goes home and takes settings of a pair only together."""
    async def check() -> None:
        sim = SimulatedHome(["max" if kind == "prime" else "i7"])
        async with sim:
            robot = sim.robots[0]
            if isinstance(robot, SimulatedClassicRobot):
                before = robot.state["noAutoPasses"]
                robot._set({"noAutoPasses": not before})
                assert robot.state["noAutoPasses"] is before
                robot._set({"noAutoPasses": not before, "twoPass": before})
                assert robot.state["noAutoPasses"] is not before
                robot.receive({"command": "start"})
                await asyncio.sleep(0.2)
                assert robot.phase == "run"
                robot.receive({"command": "dock"})
                await asyncio.sleep(0.1)
                assert robot.phase == "run"
            else:
                robot.receive({"command": "start"})
                assert robot.mission is None
                robot.receive({"command": "start", "initiator": "localApp"})
                assert robot.mission is not None
    asyncio.run(check())


@pytest.mark.asyncio
@pytest.mark.parametrize(("model", "counts_finished"), [
    ("i7", True), ("combo", True), ("mini", False), ("essential", False)])
async def test_the_counters_go_up_as_on_the_recorded_robots(
    model: str, counts_finished: bool
) -> None:
    """Recorded: never down, a Mini leaves `nMssnOk` at 0, and an Essential has none."""
    sim = SimulatedHome([model], speed=3000)
    async with sim:
        robot = sim.robots[0]

        def counters() -> dict[str, int]:
            held: Any = robot._stats if isinstance(robot, SimulatedPrimeRobot) else robot.state
            return dict(held["bbmssn"])

        before, number = counters(), robot.status["nMssn"]
        robot.receive({"command": "start", "initiator": "localApp"})
        while not robot.history:
            await asyncio.sleep(0.05)
        after = counters()

        assert robot.status["nMssn"] == number + 1
        assert after["nMssn"] == before["nMssn"] + 1
        assert after.keys() == before.keys()
        assert after.get("nMssnOk", 0) == before.get("nMssnOk", 0) + counts_finished
        if not isinstance(robot, SimulatedPrimeRobot):
            assert before["nMssn"] == number


@pytest.mark.asyncio
async def test_a_mini_sent_home_reports_what_the_recorded_one_did() -> None:
    """The order of prime_mini_ha_room_stopped_sent_home, a recording of Roomba+."""
    sim = SimulatedHome(["mini"], speed=600)
    async with at_home(sim) as home:
        robot, seen = home.robots[0], phases(sim.robots[0])
        await robot.start(wait=10)
        await robot.pause(wait=10)
        await robot.stop(wait=10)
        await robot.dock(wait=10)
        async with asyncio.timeout(10):
            while seen[-1] != "charge/none":
                await asyncio.sleep(0.02)
    assert seen == ["run/clean", "stop/clean", "stop/none", "hmUsrDock/dock", "stop/none", "charge/none"]


@pytest.mark.asyncio
async def test_a_whole_mission_ends_in_the_history_with_its_rooms() -> None:
    sim = SimulatedHome(["max", "j7"], speed=3000)
    async with at_home(sim) as home:

        async def clean(robot: Robot) -> Any:
            rooms = (await robot.list_rooms())[:2]  # type: ignore[attr-defined]
            await robot.clean_rooms(rooms, wait=10)  # type: ignore[attr-defined]
            while not (missions := await robot.list_missions()):
                await asyncio.sleep(0.05)
            return rooms, missions[0]

        async with asyncio.timeout(20):
            for rooms, mission in await asyncio.gather(*map(clean, home.robots)):
                assert mission.result == "completed"
                visited = {event.room.region_id for event in mission.timeline if event.room}
                assert visited == {room.room_id for room in rooms}


@pytest.mark.asyncio
async def test_a_classic_robot_with_an_old_map_version_stays_on_its_dock() -> None:
    sim = SimulatedHome(["i7"], speed=300)
    async with at_home(sim) as home:
        simulated, robot = sim.robots[0], home.robots[0]
        rooms = await robot.list_rooms()  # type: ignore[attr-defined]
        listed = sim.cloud._pmaps(simulated)
        sim.cloud._pmaps = lambda _robot: listed  # type: ignore[method-assign]
        simulated.map_version = "270101T000000"
        with pytest.raises(CommandError) as caught:
            await robot.clean_rooms(rooms[:1], wait=1)  # type: ignore[attr-defined]
    assert caught.value.reason is ErrorReason.ROBOT_DID_NOT_REACT
    assert caught.value.state is not None and caught.value.state.mission.error_code == 224


@pytest.mark.asyncio
async def test_a_robot_that_hangs_ignores_everything() -> None:
    sim = SimulatedHome(["max"], speed=300)
    async with at_home(sim) as home:
        await home.robots[0].start(wait=10)
        sim.robots[0].hangs = True
        with pytest.raises(CommandError) as caught:
            await home.robots[0].stop(wait=1)
    assert caught.value.reason is ErrorReason.ROBOT_DID_NOT_REACT


@pytest.mark.asyncio
async def test_a_classic_robot_takes_one_local_connection() -> None:
    sim = SimulatedHome(["i7"])
    simulated = sim.robots[0]
    async with at_home(sim) as first:
        await first.robots[0].get_current_state()
        async with open_home() as second:
            other = await second.add_local(sim.address(simulated), blid=simulated.blid, password=simulated.password)
            await other.get_current_state()
        assert simulated.evicted >= 1  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_a_wrong_local_password_is_refused() -> None:
    sim = SimulatedHome(["600"])
    async with sim, open_home() as home:
        with pytest.raises(ShadowError) as caught:
            robot = await home.add_local(sim.address(sim.robots[0]), blid=sim.robots[0].blid, password="wrong")
            await robot.get_current_state()
    assert caught.value.reason is ErrorReason.LOCAL_PASSWORD_REJECTED


@pytest.mark.asyncio
@pytest.mark.parametrize(("model", "changes"), [
    ("980", {"passes": "two", "stop_when_bin_full": True}), ("j9", {"clean_edges": False, "suction_mode": "high"}),
    ("m6", {"pad_wetness": PadWetnessParam(disposable=1), "lane_overlap": 67}),
])
async def test_settings_of_a_classic_robot(model: str, changes: dict[str, Any]) -> None:
    async with at_home(SimulatedHome([model])) as home:
        robot = home.robot()
        before = await robot.get_current_settings()
        after = await robot.change_settings(wait=5, **changes)

        for name, value in changes.items():
            now = getattr(after, name)
            assert (now.disposable if name == "pad_wetness" else now) == (
                value.disposable if name == "pad_wetness" else value) and now != getattr(before, name)


@pytest.mark.asyncio
async def test_the_search_finds_the_robots_of_the_simulated_home() -> None:
    sim = SimulatedHome(["max", "i7", "980"])
    sim.add("j7", on_account=False)
    async with sim, open_home(sim.username, sim.password, "DE") as home:
        assert [(one.address, one.name, one.kind) for one in await discover_robots(wait=0.1)] == [
            (sim.address(one), one.name, kind) for one, kind in sorted(
                zip(sim.robots[1:], ("classic_smart", "classic_ephemeral", "classic_smart"), strict=True),
                key=lambda pair: pair[0].name)]
        (only,) = await discover_robots(sim.address(sim.robots[3]), wait=1)
        assert only.blid == sim.robots[3].blid

        sim.robots[2].offline = True
        (found,) = await home.discover_local(wait=0.2)
        assert found.blid == sim.robots[1].blid
        assert (await found.get_current_state()).activity is RobotActivity.DOCKED


@pytest.mark.asyncio
async def test_favorites_and_schedules_of_every_kind_of_robot() -> None:
    sim = SimulatedHome(["max", "i7", "980"], speed=60)
    when = {"day": [1], "hour": 9, "min": 0}
    for one in sim.robots:
        sim.cloud.favorites.append({
            "favorite_id": f"f-{one.blid}", "name": "Evening",
            "commanddefs": [{"command": "start", "robot_id": one.blid}]})
    sim.cloud.schedules.append({"household_schedule_id": "G", "schedules": [{
        "schedule_id": "G_1", "options": {
            "robot_id": sim.robots[0].blid, "enabled": True, "frequency": "WEEKLY", "start": when}}]})
    sim.robots[1].state["cleanSchedule2"] = [
        {"enabled": True, "type": 0, "start": when, "cmd": {"command": "start"}}]
    sim.robots[2].state["cleanSchedule"]["cycle"][1] = "start"

    async with at_home(sim) as home:
        for robot in home.robots:
            state = await robot.run_favorite("evening", wait=10)
            assert state is not None and state.activity is not RobotActivity.DOCKED

            (monday,) = await robot.list_schedules()
            assert (monday.weekdays, str(monday.start), monday.enabled) == ([0], "09:00:00", True)
            await robot.change_schedule(monday, enabled=False)
            assert [one.enabled for one in await robot.list_schedules()] in ([False], [])
            await robot.change_schedule(monday, enabled=True)
            assert [one.enabled for one in await robot.list_schedules()] == [True]

            rooms = {"rooms": (await robot.list_rooms())[:1]} if isinstance(robot, SmartRobot) else {}
            friday = await robot.add_schedule([4], clock(10), **rooms)
            friday = await robot.change_schedule(friday, weekdays=[5], start=clock(11, 30))
            assert [(one.weekdays, one.start) for one in await robot.list_schedules()] == [
                ([0], clock(9)), ([5], clock(11, 30))]
            await robot.remove_schedule(friday)
            assert [one.weekdays for one in await robot.list_schedules()] == [[0]]


@pytest.mark.asyncio
async def test_the_floor_plan_has_the_rooms_of_the_map() -> None:
    sim = SimulatedHome(["max", "i7"], speed=300)
    async with at_home(sim) as home:
        for robot in home.robots:
            assert isinstance(robot, SmartRobot)
            (one,) = await robot.list_maps()
            plan = await robot.get_floor_plan(one)

            assert [(room.room_id, room.name) for room in plan.rooms] == [
                (room.room_id, room.name) for room in one.rooms]
            assert [len(room.corners) for room in plan.rooms] == [4] * len(one.rooms)
            (border,) = plan.borders
            assert max(x for x, _y in border) == 4 * len(one.rooms)


@pytest.mark.asyncio
async def test_settings_rooms_and_the_live_map_of_a_prime_robot() -> None:
    sim = SimulatedHome(["max"], speed=300)
    async with at_home(sim) as home:
        robot = home.robots[0]
        assert isinstance(robot, PrimeRobot)
        assert (await robot.change_settings(child_lock=True, wait=5)).child_lock is True
        rest = home.account.prime_rest()
        (plan,) = await rest.list_maps(robot.blid)
        room = (await robot.list_rooms())[0]
        await rest.edit_map_checked(plan.p2map_id, SetRoomMetadataV1(room_id=room.room_id, name="Den"))
        assert (await robot.list_rooms())[0].name == "Den"
        link = await rest.get_map_link(plan.p2map_id, plan.active_p2mapv_id)
        layers = parse_map_bundle(await rest.download_map_bundle(link.url))
        assert layers["rooms"]["features"][0]["properties"]["name"] == "Den"
        await robot.start(wait=10)
        async with asyncio.timeout(10), contextlib.aclosing(robot.watch_live_map()) as live:
            async for message in live:
                assert isinstance(message, PositionUpdateMessage)
                break


@pytest.mark.asyncio
async def test_a_stuck_robot_can_be_sent_home() -> None:
    """The example of tools/SIMULATORS.md."""
    async with SimulatedHome(["max"], speed=300) as sim:
        async with open_home(sim.username, sim.password, "DE") as home:
            await home.robots[0].start(wait=10)
            sim.robots[0].get_stuck(error=9)
            assert (await home.robots[0].dock(wait=10)).activity is RobotActivity.RETURNING


@pytest.mark.asyncio
async def test_a_stuck_robot_that_is_freed_goes_on_as_the_recorded_one() -> None:
    """A Combo 775 with something in its brushes: lifted once, put down, resumed."""
    async with SimulatedHome(["combo"], speed=60) as sim:
        async with open_home(sim.username, sim.password, "DE") as home:
            robot, simulated = home.robots[0], sim.robots[0]
            assert isinstance(robot, PrimeRobot)
            before = await counters(robot)
            await robot.start(wait=10)
            reported: list[tuple[Any, ...]] = []
            async with asyncio.timeout(20), contextlib.aclosing(robot.watch_mission()) as timeline:
                first = asyncio.ensure_future(anext(timeline))
                await asyncio.sleep(0.3)
                for error in (2, 1, 2):
                    simulated.get_stuck(error)
                    status = (await robot.get_current_state()).clean_mission_status
                    assert status is not None
                    reported.append((status.phase, status.cycle, status.error_code, status.not_ready))
                resumed = (await robot.resume(wait=10)).clean_mission_status
                reports = [await first, *[await anext(timeline) for _ in range(3)]]
            after = await counters(robot)
    assert reported == [("stuck", "clean", 2, 0), ("stuck", "clean", 1, 22), ("stuck", "clean", 2, 0)]
    assert resumed is not None
    assert (resumed.cycle, resumed.error, resumed.not_ready) == ("clean", 0, 0)
    assert [[event.event_type for event in one.event] for one in reports] == [
        ["error", "pause", "room"], ["kidnap", "error", "pause", "room"],
        ["error", "pause", "room"], ["room"]]
    assert [event.event_type for event in reports[3].fin_events][:4] == [
        "cmd", "kidnap", "error", "pause"]
    assert after.bbpause is not None and after.bbpause.pauses[:3] == [2, 1, 2]
    # A mission counts from its beginning, its result from its end.
    assert before.bbmssn is not None and after.bbmssn is not None
    assert after.bbmssn.n_mssn == (before.bbmssn.n_mssn or 0) + 1
    assert after.bbmssn.n_mssn_ok == before.bbmssn.n_mssn_ok


async def counters(robot: PrimeRobot) -> StatsShadow:
    answer = await robot.get_named_shadow("ro-stats")
    return StatsShadow.from_json(answer.payload["state"]["reported"])


@pytest.mark.asyncio
async def test_only_some_robots_tell_the_area_while_they_clean() -> None:
    """Recorded: a 600 does, an i7 does not."""
    sim = SimulatedHome(["600", "i7"], speed=600)
    async with at_home(sim) as home:
        for robot, told in zip(home.robots, (True, False), strict=True):
            await robot.start(wait=10)
            await asyncio.sleep(0.5)
            state = await robot.get_current_state()
            assert state.mission is not None
            assert bool(state.mission.sqft) is told, robot.sku


# -- the cloud and AWS IoT ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_wrong_password_five_times_locks_the_account() -> None:
    sim = SimulatedHome(["max"])
    reasons = []
    async with sim:
        for _attempt in range(6):
            with pytest.raises(AuthCredentialsError) as caught:
                async with open_home(sim.username, "wrong", "DE"):
                    pass
            reasons.append(caught.value.reason)
    assert reasons == [ErrorReason.CREDENTIALS_REJECTED] * 5 + [ErrorReason.ACCOUNT_LOCKED]


@pytest.mark.asyncio
async def test_a_request_after_the_login_expired_logs_in_again() -> None:
    sim = SimulatedHome(["max"])
    async with at_home(sim) as home:
        sim.cloud.expire_logins()
        assert len((await home.robots[0].get_parts()).parts) == 1
    assert sim.cloud.logins == 2


@pytest.mark.asyncio
async def test_a_command_gets_through_after_the_cloud_refused_the_login() -> None:
    """The token still has most of its hour. The first call may fail, the next ones not."""
    sim = SimulatedHome(["max"], speed=300, aws=AwsLimits(connects_per_second=100))
    async with at_home(sim) as home:
        robot = home.robots[0]
        await robot.get_state()
        sim.cloud.expire_logins()
        sim.cloud.aws.drop_all()
        for _ in range(3):
            with contextlib.suppress(RoombaError):
                await robot.get_state()
        assert (await robot.start(wait=10)).activity is RobotActivity.CLEANING
    assert sim.cloud.logins == 2


@pytest.mark.asyncio
async def test_a_watch_goes_on_after_the_cloud_refused_the_login() -> None:
    sim = SimulatedHome(["max"], aws=AwsLimits(connects_per_second=100))
    async with at_home(sim) as home, contextlib.aclosing(home.watch_current_states()) as watch:
        await anext(watch)
        sim.cloud.expire_logins()
        sim.cloud.aws.drop_all()
        sim.robots[0].say({"batPct": 42})
        async with asyncio.timeout(20):
            async for report in watch:
                if report.state and report.state.battery_percent == 42:
                    break
    assert sim.cloud.logins == 2


@pytest.mark.asyncio
async def test_who_watches_hears_of_a_password_that_was_changed() -> None:
    sim = SimulatedHome(["max", "combo"], aws=AwsLimits(connects_per_second=100))
    async with at_home(sim) as home, contextlib.aclosing(home.watch_current_states()) as watch:
        for _robot in home.robots:
            assert (await anext(watch)).is_online
        sim.cloud.password = "another"
        sim.cloud.expire_logins()
        sim.cloud.aws.drop_all()
        refused = []
        async with asyncio.timeout(10):
            async for report in watch:
                if report.error:
                    refused.append(report)
                    if len(refused) == 2:
                        break
    assert {one.robot.name for one in refused} == {one.name for one in home.robots}
    for one in refused:
        assert isinstance(one.error, AuthCredentialsError)
        assert (one.state, one.is_online) == (None, None)


@pytest.mark.asyncio
async def test_a_wrong_signature_is_refused() -> None:
    sim = SimulatedHome(["max"])
    async with at_home(sim) as home:
        rest = home.account.prime_rest()
        rest._credentials = replace(rest._credentials, secret_key="wrong")
        rest._relogin = None
        with pytest.raises(RestClientError) as caught:
            await rest.get_households()
    assert caught.value.status == 403


@pytest.mark.asyncio
async def test_the_cloud_allows_fifty_subscriptions() -> None:
    sim = SimulatedHome(["max"])
    async with at_home(sim) as home:
        mqtt = home.robots[0]._session.mqtt  # type: ignore[attr-defined]
        await home.robots[0].get_current_state()
        for number in range(60):
            with contextlib.suppress(RoombaError):
                await mqtt.subscribe(mqtt.shadow_topic(f"test{number}"), lambda _message: None)
    assert sim.cloud.aws.counts.most_subscriptions == 50
    assert sim.cloud.aws.counts.refused_subscriptions > 0


@pytest.mark.asyncio
async def test_schedules_and_favorites_are_kept() -> None:
    sim = SimulatedHome(["max"])
    async with at_home(sim) as home:
        robot, rest = home.robots[0], home.account.prime_rest()
        command = RoutineCommand(
            command_type=MissionCommandType.START, asset_id=robot.blid,
            map_id=sim.robots[0].map_id, regions=[Region("2", RegionType.RID)])
        await rest.create_favorite(FavoriteV1(name="Kitchen", command_defs=[command]))
        (favorite,) = await rest.list_favorites()
        await robot.run_favorite(favorite, wait=10)  # type: ignore[attr-defined]
        assert sim.robots[0].commands[-1]["regions"][0]["region_id"] == "2"
        sim.cloud.schedules = [{"household_schedule_id": "1", "schedules": [{
            "schedule_id": "2", "options": {
                "name": "Hall", "enabled": True, "robot_id": robot.blid, "frequency": "WEEKLY",
                "start": {"day": [1], "hour": 9, "min": 0}, "commands": []}}]}]
        (schedule,) = await rest.list_schedules()
        await rest.set_schedule_enabled(schedule, False)
        (schedule,) = await rest.list_schedules()
        assert (schedule.name, schedule.enabled, list(schedule.weekdays)) == ("Hall", False, [0])


@pytest.mark.asyncio
async def test_seven_robots_need_two_connections() -> None:
    sim = SimulatedHome(["max", "mini"] * 3 + ["combo"])
    async with at_home(sim) as home:
        await asyncio.gather(*(robot.get_current_state() for robot in home.robots))
        assert sorted(len(one.prefixes) for one in sim.cloud.aws._grants.values()) == [2, 5]


@pytest.mark.asyncio
async def test_a_second_program_with_the_same_client_id_ends_the_first_connection() -> None:
    sim = SimulatedHome(["max"])
    async with at_home(sim) as first, open_home(sim.username, sim.password, "DE") as second:
        await first.robots[0].get_current_state()
        await asyncio.sleep(1.05)  # AWS takes one connection per second for a client id.
        await second.robots[0].get_current_state()
        assert sim.cloud.aws.counts.evicted == 1


@pytest.mark.asyncio
async def test_reading_still_works_when_no_subscription_is_confirmed() -> None:
    sim = SimulatedHome(["max"])
    sim.cloud.aws.faults.silent_subacks = True
    async with at_home(sim) as home:
        async with asyncio.timeout(20):
            state = await home.robots[0].get_current_state()
    assert state.activity is RobotActivity.DOCKED


@pytest.mark.asyncio
async def test_releasing_the_topics_of_another_robot_never_blocks_a_new_token() -> None:
    """The three requests of the deadlock in 1.3.0b2, at different distances. With the code
    before the fix they hang at a distance of a hundredth to a fifth of a second."""
    sim = SimulatedHome(["mini", "max"], aws=AwsLimits(connects_per_second=100))
    names = ["ro-currentstate", "ro-stats", "ro-services", "ro-configinfo", "rw-settings",
             "rw-constatus", "rw-software"]
    async with at_home(sim) as home:
        sim.cloud.aws.faults.latency = 0.05
        one, other = home.robots
        assert isinstance(one, PrimeRobot) and isinstance(other, PrimeRobot)
        for step in range(5):
            await asyncio.gather(*map(other.get_named_shadow, names), other.get_state())
            reading = asyncio.ensure_future(one.get_named_shadow(names[step]))
            await asyncio.sleep(0.1 + 0.02 * step)
            mqtt = one._session.mqtt
            _done, hanging = await asyncio.wait({
                reading, asyncio.ensure_future(other.get_named_shadow("rw-software")),
                asyncio.ensure_future(mqtt.replace_token(mqtt.connection._token)),
            }, timeout=5)
            assert not hanging, f"at step {step}"


@pytest.mark.asyncio
async def test_nothing_hangs_while_connections_break_and_logins_expire(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two seconds in every run, and as long as SIMULATOR_SECONDS says at night. Sessions in
    which no subscription is confirmed come at night only, for they are slow."""
    monkeypatch.setattr(PrimeSession, "_REFRESH_RETRY_SECONDS", 1.0)  # In place of a minute.
    seconds, seed = NIGHT or 2.0, random.randrange(10**6)
    chance = random.Random(seed)
    sim = SimulatedHome(["mini", "max", "combo", "combo-plus", "max", "mini"], speed=300,
                        aws=AwsLimits(connects_per_second=100))
    sim.cloud.limits.login_seconds = 303
    end, read = time.monotonic() + seconds, 0
    async with at_home(sim) as home:
        sim.cloud.aws.faults.latency = 0.01

        async def ask(robot: Robot) -> None:
            nonlocal read
            assert isinstance(robot, PrimeRobot)
            while time.monotonic() < end:
                call = chance.choice([
                    robot.get_current_state, robot.get_current_settings, robot.get_state,
                    robot.start, robot.stop, robot.list_rooms, robot.list_missions,
                    lambda: robot.get_named_shadow(chance.choice(["ro-stats", "rw-software"])),
                ])
                async with asyncio.timeout(60):  # Longer than the library may take for anything.
                    with contextlib.suppress(RoombaError):  # What was broken may fail.
                        await call()
                        read += 1
                await asyncio.sleep(chance.random() / 50)

        async def disturb() -> None:
            expired = False
            while time.monotonic() < end:
                await asyncio.sleep(chance.uniform(0.3, 3))
                match chance.randrange(5 if NIGHT else 4):
                    case 0:
                        sim.cloud.aws.drop_all()
                    case 1:
                        sim.cloud.aws.faults.lost_answers += 1
                    case 2:
                        sim.cloud.aws.faults.latency = chance.choice([0, 0.01, 0.05, 0.1])
                    case 3 if not expired:
                        # Once: within 15 minutes the library logs in for one 403 only.
                        expired = True
                        sim.cloud.expire_logins()
                    case 4:
                        sim.cloud.aws.faults.silent_subacks ^= True

        try:
            await asyncio.gather(disturb(), *map(ask, home.robots), *map(ask, home.robots))
            sim.cloud.aws.faults.lost_answers = 0
            async with asyncio.timeout(60):
                for robot in home.robots:
                    while True:  # A login can end at the moment it was renewed.
                        with contextlib.suppress(RoombaError):
                            await robot.get_current_state()
                            break
                        await asyncio.sleep(0.1)
        except TimeoutError:
            pytest.fail(f"something hangs, with the seed {seed}")
    assert read > seconds * 5, f"seed {seed}"
    assert sim.cloud.aws.counts.refused_subscriptions == 0
    assert sim.cloud.unanswered == []


# -- the command -----------------------------------------------------------------------------------


def _simulate(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "roombapy_prime_tools.simulator", *arguments],
        capture_output=True, text=True, timeout=60, check=False, encoding="utf-8")


@pytest.mark.asyncio
async def test_no_real_robot_and_no_real_cloud_can_be_reached(
    monkeypatch: pytest.MonkeyPatch
) -> None:
    """A program can have the address of its own robot in it, or look up names in its own way."""
    reached: list[bytes] = []

    async def real(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        reached.append(await reader.read(1))
        writer.close()

    with _network.certificates(["localhost"]) as real_cloud:
        # This computer trusts it, as it trusts iRobot's.
        monkeypatch.setenv("SSL_CERT_FILE", str(real_cloud.authority))
        server = await asyncio.start_server(real, "127.0.0.1", 0, ssl=real_cloud.server)
        port = server.sockets[0].getsockname()[1]
        async with SimulatedHome(["980"]):
            for address in ("192.0.2.99", "my-robot.local"):
                with pytest.raises(ConnectionRefusedError, match="no robot of the simulated home"):
                    socket.create_connection((address, 8883), timeout=1)
            # What gets around the addresses ends at the certificate.
            async with aiohttp.ClientSession() as session:
                with pytest.raises(aiohttp.ClientConnectorCertificateError):
                    await session.get(f"https://localhost:{port}/")
    server.close()
    assert not reached


@pytest.mark.asyncio
async def test_afterwards_everything_is_as_it_was() -> None:
    def now() -> tuple[object, ...]:
        connector = aiohttp.connector
        return (socket.getaddrinfo, connector.DefaultResolver, connector._SSL_CONTEXT_VERIFIED,
                os.environ.get("SSL_CERT_FILE"), os.environ.get("ROOMBAPY_PRIME_SIMULATED"))

    before = now()
    with pytest.raises(ZeroDivisionError):
        async with SimulatedHome(["max"]):
            assert now() != before
            with pytest.raises(RuntimeError, match="One at a time"):
                async with SimulatedHome(["mini"]):
                    pass
            raise ZeroDivisionError
    with SimulatedHome(["max"]).in_thread():
        assert now() != before
    assert now() == before


@pytest.mark.asyncio
async def test_it_listens_on_this_computer_only(monkeypatch: pytest.MonkeyPatch) -> None:
    loop = asyncio.get_running_loop()
    listening: list[str] = []
    create_server = loop.create_server

    async def noted(*args: Any, **kwargs: Any) -> asyncio.Server:
        server = await create_server(*args, **kwargs)
        listening.extend(one.getsockname()[0] for one in server.sockets)
        return server

    monkeypatch.setattr(loop, "create_server", noted)
    async with SimulatedHome(["980", "max"]):
        pass
    assert listening == ["127.0.0.1", "127.0.0.1"]


@pytest.mark.asyncio
async def test_a_second_connect_within_a_second_is_closed() -> None:
    """Documented by AWS: one connect per second for a client id."""
    sim = SimulatedHome(["max"])
    async with sim:
        aws = sim.cloud.aws
        hello = Hello(client_id="app", username="", password="", keepalive=20)
        assert await aws.connecting(hello) == NOT_AUTHORIZED
        assert await aws.connecting(hello) is None
        assert aws.counts.throttled_connects == 1


@pytest.mark.asyncio
async def test_a_report_says_that_the_robots_were_simulated() -> None:
    report = Report()
    report.add("State", "OK")
    async with SimulatedHome(["980"]):
        assert "Simulated robots" in report.to_markdown()
        assert "title=Simulated" in build_issue_url(report)
    assert "imulated" not in build_issue_url(report)


def test_a_module_runs_as_with_python_m(tmp_path: Path) -> None:
    """`-P` leaves the folder out of the path, as the installed command does."""
    (tmp_path / "my_module.py").write_text("import sys; print('ran', sys.argv[1:])")
    done = subprocess.run(
        [sys.executable, "-P", "-m", "roombapy_prime_tools.simulator", "980", "--",
         "-m", "my_module", "--its-option"],
        cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert "ran ['--its-option']" in done.stdout, done.stderr


def test_the_command_runs_a_program_unchanged(tmp_path: Path) -> None:
    program = tmp_path / "program.py"
    program.write_text(
        "import asyncio, json, sys\n"
        "from roombapy_prime import open_home\n"
        "async def main():\n"
        "    async with open_home('user@example.com', 'password', 'DE') as home:\n"
        "        state = await home.robots[0].start(wait=10)\n"
        "        print(json.dumps([sys.argv[1:], str(state.activity)]))\n"
        "asyncio.run(main())\n", encoding="utf-8")
    done = _simulate("max", "i7", "--", str(program), "--its-option")
    assert done.returncode == 0, done.stderr
    home = SimulatedHome(["max", "i7"])
    assert f"Account: {home.username}, password {home.password!r}" in done.stdout
    assert f"at {home.address(home.robots[1])}, password {home.robots[1].password}\n" in done.stdout
    assert json.loads(done.stdout.splitlines()[-1]) == [["--its-option"], "cleaning"]


@pytest.mark.parametrize("arguments", [["--list"], ["nothing", "--", "x.py"], ["max"]])
def test_the_command_says_which_robots_there_are(arguments: list[str]) -> None:
    done = _simulate(*arguments)
    assert ("Roomba 980" in done.stdout) is (arguments == ["--list"])
    assert done.returncode == (0 if arguments == ["--list"] else 2)
