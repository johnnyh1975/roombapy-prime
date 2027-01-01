"""roombapy-prime-check --advanced: what takes longer, or not every robot has."""
from __future__ import annotations

import asyncio
import contextlib
import statistics
import time
from collections.abc import AsyncIterator
from contextlib import aclosing

from roombapy_prime import ClassicSmartRobot, Home, PrimeRobot, Robot, Room, RoomRobot
from roombapy_prime.models import CurrentStateShadow

from ._checks import Checks, shown

#: Reads of the state for the response times.
READS = 20
#: Longer than the token of a Prime robot lasts, so that it is renewed on the way.
HOLD = 70 * 60.0


async def check_more_reads(checks: Checks, home: Home, robot: Robot) -> None:
    """Response times, and what else the account knows about the robot."""
    if robot.can_control:
        await checks.run("Response times", lambda: _times(robot), _spread)
    if not robot.on_account:
        return
    account = home.account
    if isinstance(robot, PrimeRobot):
        await checks.run(
            "Maps", lambda: account.prime_rest().list_maps(robot.blid),
            lambda found: f"{len(found)}")
        await checks.run(
            "Schedules", account.prime_rest().list_schedules, lambda found: f"{len(found)}")
    elif isinstance(robot, ClassicSmartRobot):
        await checks.run(
            "Maps", lambda: account.classic_rest().list_maps(robot.blid),
            lambda found: f"{len(found)}")


async def _times(robot: Robot) -> list[float]:
    times = []
    for _ in range(READS):
        begun = time.monotonic()
        await robot.get_current_state()
        times.append(time.monotonic() - begun)
    return times


def _spread(times: list[float]) -> str:
    return (f"{len(times)} reads, median {statistics.median(times):.2f} s, "
            f"slowest {max(times):.2f} s")


async def choose_room(checks: Checks, robot: Robot) -> Room | None:
    """The room the person picks from the list; None without one."""
    if not isinstance(robot, RoomRobot) or not robot.on_account:
        checks.add("Clean one room", "SKIPPED", "precondition missing: no rooms known")
        return None
    rooms = await robot.get_rooms()
    for number, room in enumerate(rooms, 1):
        print(f"  [{number}] {room.name}{' (zone)' if room.is_zone else ''}")
    try:
        picked = input("Which one is the robot to clean for a moment? Enter for none: ").strip()
    except EOFError:
        picked = ""
    if picked.isdigit() and 1 <= int(picked) <= len(rooms):
        return rooms[int(picked) - 1]
    checks.add("Clean one room", "SKIPPED", "not wanted")
    return None


async def check_connection(checks: Checks, home: Home, robot: Robot) -> None:
    """Whether the connection holds for more than an hour."""
    print(f"Watching the robot for {HOLD / 60:.0f} minutes. Ctrl+C ends the check.")
    states, problems = 0, []

    async def hold() -> CurrentStateShadow:
        nonlocal states
        online: bool | None = True
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(HOLD), aclosing(home.watch_current_states()) as reports:
                async for one in reports:
                    if one.robot is not robot:
                        continue
                    states += one.state is not None
                    if one.error is not None:
                        problems.append(str(one.error.reason))
                    elif online is not False and one.online is False:
                        problems.append("offline")
                    online = one.online
        return await robot.get_current_state()

    await checks.run(
        "Long connection", hold,
        lambda state: f"{states} reports, problems: {', '.join(problems) or 'none'}, "
        f"then {shown(state)}")


@contextlib.asynccontextmanager
async def noted_states(checks: Checks, robot: Robot) -> AsyncIterator[None]:
    """Writes down what the robot reports meanwhile: how it names what it does differs
    between models."""
    seen: list[str] = []

    async def note() -> None:
        begun = time.monotonic()
        async with aclosing(robot.watch_current_state()) as states:
            async for state in states:
                mission = state.clean_mission_status
                now = f"{mission and mission.phase}/{mission and mission.cycle} {state.activity}"
                if not seen or not seen[-1].endswith(now):
                    seen.append(f"{time.monotonic() - begun:.0f} s {now}")

    noting = asyncio.ensure_future(note())
    try:
        yield
    finally:
        noting.cancel()
        # It is an extra: the steps have reported what went wrong.
        await asyncio.gather(noting, return_exceptions=True)
        checks.add("Reported on the way", "OK" if seen else "FAILED", "; ".join(seen))
