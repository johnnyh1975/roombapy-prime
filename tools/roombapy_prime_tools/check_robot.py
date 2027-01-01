"""Test your robot with the library. For every kind of robot, Prime and Classic.

    roombapy-prime-check                                  a Prime robot
    roombapy-prime-check --address 192.0.2.20             a Classic robot at its address
    roombapy-prime-check --no-account --address 192.0.2.20 --blid 0123456789ABCDEF
    roombapy-prime-check --only-read                      changes and moves nothing
    roombapy-prime-check --advanced                       more of each part, see below

Three parts, about five minutes:

  1. Read what the robot reports, and how long each answer takes.
  2. On the dock: change its settings for a moment, see whether the robot takes them, put
     them back, and let it chime. Asks first.
  3. Start, pause, resume, stop and send home. Asks first.

`--advanced` adds response times, maps and schedules to part 1, more settings to part 2, one
room that you choose to part 3, and at the end, if you want, 70 minutes of watching, in which
a Prime robot needs a new token.

A Classic robot takes one local connection: turn its entry in Home Assistant off for the
run, and close the iRobot app.

The FINAL REPORT at the end is meant to be shared, so that your model is listed as tested.
It has the model and the firmware of the robot, and no names, addresses, ids or passwords.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import platform
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import aclosing, asynccontextmanager
from typing import Any, TypeVar

from roombapy_prime import (
    ClassicRobot,
    Home,
    PrimeRobot,
    Robot,
    RobotActivity,
    RoomRobot,
    __version__,
    open_home,
)
from roombapy_prime.models import CurrentStateShadow

from ._check_advanced import check_connection, check_more_reads, choose_room, noted_states
from ._check_settings import check_settings
from ._checks import Checks, shown
from ._cli import (
    add_account_arguments,
    confirm,
    finish,
    pick_robot_interactively,
    resolve_credentials,
    run_script,
    save_and_share,
)
from .diagnostics import Report

_T = TypeVar("_T")

#: How long a command may take until the robot does it.
WAIT = 60.0
#: How long the robot does something before the next command.
BETWEEN = 15.0
#: How long the way home may take.
WAY_HOME = 600.0
LOWEST_BATTERY = 30


async def _first(states: Any) -> Any:
    async with aclosing(states) as changes:
        async for state in changes:
            return state
    raise RuntimeError("it ended without a state")


async def check_reads(checks: Checks, home: Home, robot: Robot) -> CurrentStateShadow | None:
    """What the library can read about the robot. Returns its state."""
    state = None
    if robot.can_control:
        state = await checks.run("State", robot.get_current_state, shown)
        await checks.run("State, second time", robot.get_current_state, shown)
        await checks.run(
            "State, watched", lambda: _first(robot.watch_current_state()), shown)
        await checks.run("Online", robot.is_online, str)
    else:
        checks.add("State", "SKIPPED", "a Classic robot needs --address")
    if isinstance(robot, PrimeRobot):
        await checks.run(
            "Settings", robot.get_current_settings,
            lambda found: f"child lock {found.child_lock}, volume {found.audio_volume}")
    if not robot.on_account:
        checks.add("History, parts and rooms", "SKIPPED", "they need the account")
        return state
    await checks.run(
        "History", lambda: robot.get_missions(limit=10),
        lambda found: f"{len(found)} missions, the newest "
        f"{found[0].result if found else 'does not exist'}")
    await checks.run("Parts", robot.get_parts, lambda found: f"{len(found.parts)} parts")
    if isinstance(robot, RoomRobot):
        rooms = await checks.run(
            "Rooms", robot.get_rooms,
            lambda found: f"{sum(not one.is_zone for one in found)} rooms, "
            f"{sum(one.is_zone for one in found)} zones, "
            f"{len({one.map_id for one in found})} maps")
        checks.hide(*(one.name for one in rooms or []))

    def favorites() -> Awaitable[Sequence[object]]:
        if isinstance(robot, ClassicRobot):
            return home.account.classic_rest().list_favorites()
        return home.account.prime_rest().list_favorites()

    await checks.run("Favorites", favorites, lambda found: f"{len(found)} of the account")
    return state


def _ask(question: str) -> bool:
    """A yes at the keyboard; without one nothing is changed."""
    try:
        return confirm(question)
    except EOFError:
        return False


def why_not(
    robot: Robot, state: CurrentStateShadow | None, lowest_battery: int = 0
) -> str | None:
    """Why this robot is not to be changed or started now, None if it can be."""
    if not robot.can_control or state is None:
        return "precondition missing: its state could not be read"
    if state.activity is not RobotActivity.DOCKED:
        return ("precondition missing: it has to be on its dock without a mission, and is "
                f"{state.activity or 'unknown'}")
    if (state.bat_pct or 0) < lowest_battery:
        return (f"precondition missing: its battery is at {state.bat_pct} %, it needs "
                f"{lowest_battery} %")
    return None


async def check_chime(checks: Checks, robot: Robot) -> None:
    """Whether `find()` can be heard."""
    async def chime() -> bool:
        await robot.find()
        return _ask("Did the robot chime?")

    await checks.run("Find", chime, lambda heard: "heard" if heard else "sent, and not heard")


_Steps = list[tuple[str, Callable[[], Awaitable[CurrentStateShadow]]]]


async def check_commands(checks: Checks, robot: Robot) -> None:
    """Start, pause, resume, stop, and home again."""
    await _drive(checks, robot, [
        ("Start", lambda: robot.start(wait=WAIT)),
        ("Pause", lambda: robot.pause(wait=WAIT)),
        ("Resume", lambda: robot.resume(wait=WAIT)),
        ("Stop", lambda: robot.stop(wait=WAIT)),
    ])


async def check_room(checks: Checks, robot: Robot) -> None:
    """One room, and home from the middle of it."""
    state = await checks.run("State before the room", robot.get_current_state, shown)
    if (why := why_not(robot, state, LOWEST_BATTERY)) is not None:
        checks.add("Clean one room", "SKIPPED", why)
        return
    room = await choose_room(checks, robot)
    if room is not None and isinstance(robot, RoomRobot):
        await _drive(checks, robot, [
            ("Clean one room", lambda: robot.clean_rooms([room], wait=WAIT))])


async def _drive(checks: Checks, robot: Robot, steps: _Steps) -> None:
    """These steps until one fails, and home again, whatever happens."""
    async with noted_states(checks, robot):
        try:
            for name, step in steps:
                if await checks.run(name, step, shown) is None:
                    break  # What comes after it would say nothing.
                await asyncio.sleep(BETWEEN)
        finally:
            await finish(_go_home(checks, robot), "The robot is still being sent home.")


async def _go_home(checks: Checks, robot: Robot) -> None:
    async def arrive() -> CurrentStateShadow:
        async with asyncio.timeout(WAY_HOME), aclosing(robot.watch_current_state()) as states:
            async for state in states:
                if state.activity is RobotActivity.DOCKED:
                    return state
        raise RuntimeError("the robot's state ended before it was home")

    await checks.run("Dock", lambda: robot.dock(wait=WAIT), shown)
    if await checks.run("Home again", arrive, shown) is None:
        print("\nThe robot may not be on its dock. Please look after it.")


@asynccontextmanager
async def _home_with_robot(
    args: argparse.Namespace, secrets: tuple[str, str]
) -> AsyncIterator[tuple[Home, Robot]]:
    """The home, and the robot to check."""
    username, password = secrets
    if args.no_account:
        async with open_home() as home:
            yield home, await home.add_local(args.address, args.blid, password)
        return
    async with open_home(username, password, args.country_code) as home:
        chosen = pick_robot_interactively(home.account.login_result, args.blid)
        if chosen is None:
            raise RuntimeError("No robot chosen. Name one with --blid.")
        robot = home.robot(chosen)
        if args.address and isinstance(robot, ClassicRobot):
            await robot.use_local(args.address)
        yield home, robot


def _may(
    checks: Checks, part: str, args: argparse.Namespace, why: str | None, question: str
) -> bool:
    """Whether a part that changes something is to run. If not, the report says why."""
    if args.only_read:
        why = "--only-read"
    elif why is None and not _ask(question):
        why = "not wanted"
    if why is not None:
        checks.add(part, "SKIPPED", why)
    return why is None


async def check(args: argparse.Namespace, secrets: tuple[str, str]) -> Checks:
    """One run."""
    checks = Checks(Report())
    checks.hide(*secrets, args.address, args.blid)
    begun = time.monotonic()
    try:
        async with _home_with_robot(args, secrets) as (home, robot):
            for one in home.robots:
                checks.hide(one.name, one.blid)
            checks.sku = robot.sku or checks.sku
            checks.add(
                "Opened", "OK",
                f"{time.monotonic() - begun:.2f} s, {robot.kind}, {robot.sku}, firmware "
                f"{robot._entry.software_version}, connection "  # noqa: SLF001 - see above
                f"{robot.connection}, {len(home.robots)} robots; roombapy-prime {__version__}, "
                f"Python {platform.python_version()}, {platform.system()}")
            print("\nPart 1 of 3: read")
            state = await check_reads(checks, home, robot)
            if args.advanced:
                await check_more_reads(checks, home, robot)
            print("\nPart 2 of 3: settings, on the dock")
            if _may(checks, "Settings and chime", args, why_not(robot, state),
                    "Change the settings for a moment, put them back, and let the robot chime?"):
                await check_settings(checks, robot, advanced=args.advanced)
                await check_chime(checks, robot)
            print("\nPart 3 of 3: drive")
            if _may(checks, "Commands", args, why_not(robot, state, LOWEST_BATTERY),
                    "Let the robot start, pause, go on, stop and drive home, in about two "
                    "minutes? The floor has to be free."):
                await check_commands(checks, robot)
                if args.advanced:
                    await check_room(checks, robot)
            if args.advanced and robot.can_control and _may(
                    checks, "Long connection", args, None,
                    "Watch the robot for 70 more minutes, to see whether the connection holds?"):
                await check_connection(checks, home, robot)
    except Exception as err:  # noqa: BLE001 - that the run ended is the result
        checks.add("Run" if checks.report.results else "Opened", "FAILED", f"{type(err).__name__}: {err}")
    finally:
        checks.report.print_final_summary()
        if checks.left:
            print("\nPlease put back by hand, in the iRobot app: " + "; ".join(checks.left))
    return checks


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_account_arguments(parser)
    parser.add_argument(
        "--address", default=os.environ.get("ROOMBA_ADDRESS"),
        help="The address of a Classic robot on your network. Falls back to ROOMBA_ADDRESS.")
    parser.add_argument(
        "--no-account", action="store_true",
        help="Only the local network. Needs --address and --blid, and asks for the local "
        "password of the robot, or takes it from ROOMBA_PASSWORD.")
    parser.add_argument(
        "--only-read", action="store_true", help="Change and move nothing, and ask nothing.")
    parser.add_argument("--advanced", action="store_true", help="More of each part, see above.")
    parser.add_argument(
        "--output", metavar="PATH",
        help="Save the report to this file, in place of robot-check-MODEL.md.")
    parser.add_argument(
        "--no-issue-link", action="store_true", help="Print no link to open an issue.")
    parser.set_defaults(dump_config=None, open_browser=False)
    args = parser.parse_args()
    if args.no_account and not (args.address and args.blid):
        parser.error("--no-account needs --address and --blid")
    if args.no_account:
        secrets = "", os.environ.get("ROOMBA_PASSWORD") or getpass.getpass(
            "Local password of the robot: ")
    else:
        secrets = resolve_credentials(args)

    async def run() -> None:
        checks = await check(args, secrets)
        args.output = args.output or f"robot-check-{re.sub(r'[^A-Za-z0-9]', '', checks.sku)}.md"
        save_and_share(args, checks.report, {})
        print(
            "\nRooms, charging on the way and maps only show in a real cleaning. Roomba+ 4.9.4 "
            "and later\nrecords the last one: Configure > Share the last cleaning.")

    raise SystemExit(run_script(run()))


if __name__ == "__main__":
    main()
