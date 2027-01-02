"""roombapy-prime-check --advanced: what takes longer, or not every robot has."""
from __future__ import annotations

import asyncio
import contextlib
import statistics
import time
from collections.abc import AsyncIterator
from contextlib import aclosing

from roombapy_prime import (
    ClassicSmartRobot,
    Home,
    InvalidArgumentError,
    PrimeRobot,
    Robot,
    Room,
    RoomRobot,
)
from roombapy_prime._commands import favorite_command
from roombapy_prime.models import CurrentStateShadow, FavoriteV1

from ._checks import CheckError, Checks, shown
from ._stop import ask

#: Reads of the state for the response times.
READS = 20
#: Longer than the token of a Prime robot lasts, so that it is renewed on the way.
HOLD = 70 * 60.0


async def check_more_reads(checks: Checks, home: Home, robot: Robot) -> None:
    """Response times, and what else the account knows about the robot."""
    if isinstance(robot, PrimeRobot):  # That of a Classic robot is always at hand.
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


async def _pick(question: str, lines: list[str]) -> int | None:
    """Which of these lines the person picks; None without one."""
    for number, line in enumerate(lines, 1):
        print(f"  [{number}] {line}")
    picked = await ask(f"{question} Enter for none: ")
    chosen = int(picked) - 1 if picked and picked.isdecimal() else -1
    return chosen if 0 <= chosen < len(lines) else None


async def choose_favorite(checks: Checks, home: Home, robot: Robot) -> FavoriteV1 | None:
    """The favorite of this robot that the person picks; None without one."""
    def fits(one: FavoriteV1) -> bool:
        try:
            favorite_command(robot.blid, one)
        except InvalidArgumentError:
            return False
        return not one.is_hidden

    if not isinstance(robot, PrimeRobot):
        checks.add(
            "Run a favorite", "SKIPPED", "the library runs favorites of Prime robots only")
        return None
    found = await checks.run(
        "Favorites to choose from", home.account.prime_rest().list_favorites,
        lambda found: f"{sum(map(fits, found))} of {len(found)} are for this robot")
    checks.hide(*(one.name for one in found or ()))
    fitting = [one for one in found or () if fits(one)]
    picked = await _pick(
        "Which one is the robot to start for a moment?",
        [one.name or "(without a name)" for one in fitting]) if fitting else None
    if picked is not None:
        return fitting[picked]
    checks.add("Run a favorite", "SKIPPED", "not wanted" if fitting else "no favorite to start")
    return None


async def choose_room(checks: Checks, robot: Robot) -> Room | None:
    """The room the person picks from the list; None without one."""
    if not isinstance(robot, RoomRobot) or not robot.on_account:
        checks.add("Clean one room", "SKIPPED", "precondition missing: no rooms known")
        return None
    rooms = await checks.run("Rooms to choose from", robot.list_rooms, lambda found: f"{len(found)}")
    checks.hide(*(text for one in rooms or () for text in (one.name, one.map_name, one.map_id)))
    picked = await _pick(
        "Which one is the robot to clean for a moment?",
        [f"{one.name}{' (zone)' if one.is_zone else ''}" for one in rooms]) if rooms else None
    if rooms and picked is not None:
        return rooms[picked]
    checks.add("Clean one room", "SKIPPED", "not wanted" if rooms else "no rooms known")
    return None


async def check_connection(checks: Checks, home: Home, robot: Robot) -> None:
    """Whether the connection holds for more than an hour, for every Prime robot on it."""
    print(f"Watching the robot for {HOLD / 60:.0f} minutes. Ctrl+C ends this part earlier.")
    begun = time.monotonic()
    states, problems = 0, []
    # All Prime robots of an account share one connection and its token.
    others = {one: 0 for one in home.robots if one is not robot and isinstance(
        one, PrimeRobot) and isinstance(robot, PrimeRobot) and one.can_control}
    errors: list[str] = []

    async def watch() -> None:
        nonlocal states
        online: bool | None = True
        async with asyncio.timeout(HOLD), aclosing(home.watch_current_states()) as reports:
            async for one in reports:
                if one.robot in others:
                    others[one.robot] += one.state is not None
                    if one.error is not None:
                        errors.append(str(one.error.reason))
                if one.robot is not robot:
                    continue
                states += one.state is not None
                if one.error is not None:
                    problems.append(str(one.error.reason))
                elif online is not False and one.online is False:
                    problems.append("offline")
                online = one.online

    async def hold() -> CurrentStateShadow:
        known = len(robot.reconnect_log) if isinstance(robot, PrimeRobot) else 0
        drop = _last_drop(robot)
        try:
            await watch()
        except TimeoutError:
            pass
        except asyncio.CancelledError:
            # The end the person was offered, so what was seen so far is the result.
            if (this := asyncio.current_task()) is not None:
                this.uncancel()
        if isinstance(robot, PrimeRobot):
            # The library connects again by itself, and says nothing to who watches.
            if lost := robot.reconnect_log[known:]:
                longest = max(one["total_s"] for one in lost)
                problems.append(f"connected again {len(lost)} times, the longest {longest:.0f} s")
            elif _last_drop(robot) != drop:
                problems.append("connection lost at the end")
        if problems:
            raise CheckError(_held(begun, states, problems))
        return await robot.get_current_state()

    await checks.run(
        "Long connection", hold,
        lambda state: f"{_held(begun, states, problems)}, then {shown(state)}")
    if others:
        await checks.run(
            "Other Prime robots on it", lambda: _still_there(others, errors),
            lambda said: said)


async def _still_there(others: dict[PrimeRobot, int], errors: list[str]) -> str:
    """Whether each of them was heard, and answers now, after the token was renewed."""
    silent = sum(not states for states in others.values())
    said = (f"{len(others)} robots, {sum(others.values())} reports, {silent} without one, "
            f"problems: {', '.join(errors) or 'none'}")
    if silent or errors:
        raise CheckError(said)
    for one in others:
        await one.get_current_state()
    return f"{said}, all answer at the end"


def _last_drop(robot: Robot) -> int | None:
    """Which connection of a Prime robot was the last to break; a planned renewal is none."""
    if not isinstance(robot, PrimeRobot):
        return None
    return robot._session.share.drop_reported_generation  # noqa: SLF001 - the tools pin this exact core version


def _held(begun: float, states: int, problems: list[str]) -> str:
    return (f"{(time.monotonic() - begun) / 60:.0f} of {HOLD / 60:.0f} minutes, {states} reports, "
            f"problems: {', '.join(problems) or 'none'}")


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
