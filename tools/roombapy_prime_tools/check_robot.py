"""Does the simple interface of the library work with your robot? For every kind of robot.

    roombapy-prime-check                                  a Prime robot, only reads
    roombapy-prime-check --address 192.0.2.20             a Classic robot at its address
    roombapy-prime-check --no-account --address 192.0.2.20 --blid 0123456789ABCDEF
    roombapy-prime-check --move                           also starts it and sends it home

It reads what the robot reports, how long each answer takes, and with `--move`, after
asking, starts, pauses and resumes the robot, stops it and sends it home. It changes no
setting. A Classic robot takes one local connection: turn its entry in Home Assistant off
for the run, and close the iRobot app.

The FINAL REPORT at the end is meant to be shared. It has the model of the robot, and no
names, addresses, ids or passwords.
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
    CommandError,
    Home,
    PrimeRobot,
    Robot,
    RobotActivity,
    RoomRobot,
    __version__,
    open_home,
)
from roombapy_prime.models import CurrentStateShadow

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


class _Checks:
    """The report of one run, without the texts that belong to somebody."""

    def __init__(self, report: Report) -> None:
        self.report = report
        self._private: set[str] = set()

    def hide(self, *texts: str | None) -> None:
        self._private.update(text for text in texts if text)

    def add(self, name: str, status: str, detail: str = "") -> None:
        # Whole words: a robot can be called "on".
        for text in sorted(self._private, key=len, reverse=True):
            detail = re.sub(rf"(?<!\w){re.escape(text)}(?!\w)", "[hidden]", detail)
        self.report.add(name, status, detail)

    async def run(
        self, name: str, work: Callable[[], Awaitable[_T]], tell: Callable[[_T], str]
    ) -> _T | None:
        """The answer of one call, None after an error, which is a result as well."""
        begun = time.monotonic()
        try:
            answer = await work()
            took = time.monotonic() - begun
            self.add(name, "OK", f"{took:.2f} s, {tell(answer)}")
            return answer
        except Exception as err:  # noqa: BLE001 - whatever fails is the result
            took = time.monotonic() - begun
            seen = f" ({_shown(err.state)})" if isinstance(err, CommandError) and err.state else ""
            self.add(name, "FAILED", f"{took:.2f} s, {type(err).__name__}: {err}{seen}")
            return None


def _shown(state: CurrentStateShadow) -> str:
    mission = state.clean_mission_status
    return (
        f"{state.activity or 'unknown'}, battery {state.bat_pct} %, "
        f"phase={mission and mission.phase} cycle={mission and mission.cycle} "
        f"error={mission and mission.error}"
    )


async def _first(states: Any) -> Any:
    async with aclosing(states) as changes:
        async for state in changes:
            return state
    raise RuntimeError("it ended without a state")


async def check_reads(checks: _Checks, home: Home, robot: Robot) -> CurrentStateShadow | None:
    """What the library can read about the robot. Returns its state."""
    state = None
    if robot.can_control:
        state = await checks.run("State", robot.get_current_state, _shown)
        await checks.run("State, second time", robot.get_current_state, _shown)
        await checks.run(
            "State, watched", lambda: _first(robot.watch_current_state()), _shown)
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
        await checks.run(
            "Rooms", robot.get_rooms,
            lambda found: f"{sum(not one.is_zone for one in found)} rooms, "
            f"{sum(one.is_zone for one in found)} zones, "
            f"{len({one.map_id for one in found})} maps")
    def favorites() -> Awaitable[Sequence[object]]:
        if isinstance(robot, ClassicRobot):
            return home.account.classic_rest().list_favorites()
        return home.account.prime_rest().list_favorites()

    await checks.run("Favorites", favorites, lambda found: f"{len(found)} of the account")
    return state


def why_not_move(robot: Robot, state: CurrentStateShadow | None) -> str | None:
    """Why this robot is not to be started now, None if it can be."""
    if not robot.can_control or state is None:
        return "its state could not be read"
    if state.activity is not RobotActivity.DOCKED:
        return f"it has to be on its dock without a mission, and is {state.activity or 'unknown'}"
    if state.bat_pct is None or state.bat_pct < LOWEST_BATTERY:
        return f"its battery is at {state.bat_pct} %, it needs {LOWEST_BATTERY} %"
    return None


async def check_commands(checks: _Checks, robot: Robot, room: str | None) -> None:
    """Start, pause, resume, stop, and home again, whatever happens in between."""
    async def begin() -> CurrentStateShadow:
        if room is None:
            return await robot.start(wait=WAIT)
        if not isinstance(robot, RoomRobot):
            raise ValueError("--room is for robots that keep maps")
        return await robot.clean_rooms([room], wait=WAIT)

    steps: list[tuple[str, Callable[[], Awaitable[CurrentStateShadow]]]] = [
        ("Start" if room is None else "Clean one room", begin),
        ("Pause", lambda: robot.pause(wait=WAIT)),
        ("Resume", lambda: robot.resume(wait=WAIT)),
        ("Stop", lambda: robot.stop(wait=WAIT)),
    ]
    try:
        for name, step in steps:
            if await checks.run(name, step, _shown) is None:
                break  # What comes after it would say nothing.
            await asyncio.sleep(BETWEEN)
    finally:
        await finish(_go_home(checks, robot), "The robot is still being sent home.")


async def _go_home(checks: _Checks, robot: Robot) -> None:
    async def arrive() -> CurrentStateShadow:
        async with asyncio.timeout(WAY_HOME), aclosing(robot.watch_current_state()) as states:
            async for state in states:
                if state.activity is RobotActivity.DOCKED:
                    return state
        raise RuntimeError("the robot's state ended before it was home")

    await checks.run("Dock", lambda: robot.dock(wait=WAIT), _shown)
    if await checks.run("Home again", arrive, _shown) is None:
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


async def check(args: argparse.Namespace, secrets: tuple[str, str]) -> Report:
    """One run."""
    checks = _Checks(Report())
    checks.hide(*secrets, args.address, args.blid)
    begun = time.monotonic()
    try:
        async with _home_with_robot(args, secrets) as (home, robot):
            for one in home.robots:
                checks.hide(one.name, one.blid)
            checks.add(
                "Opened", "OK",
                f"{time.monotonic() - begun:.2f} s, {robot.kind}, {robot.sku}, connection "
                f"{robot.connection}, {len(home.robots)} robots; roombapy-prime {__version__}, "
                f"Python {platform.python_version()}, {platform.system()}")
            state = await check_reads(checks, home, robot)
            if not args.move:
                checks.add("Commands", "SKIPPED", "only with --move")
            elif (why := why_not_move(robot, state)) is not None:
                checks.add("Commands", "SKIPPED", why)
            elif not confirm(
                "\nThe robot will start, pause, go on, stop and drive home, in about two "
                "minutes. Is the floor free?"
            ):
                checks.add("Commands", "SKIPPED", "not confirmed")
            else:
                await check_commands(checks, robot, args.room)
    except Exception as err:  # noqa: BLE001 - that the run ended is the result
        checks.add("Run" if checks.report.results else "Opened", "FAILED", f"{type(err).__name__}: {err}")
    finally:
        checks.report.print_final_summary()
    return checks.report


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
        "--move", action="store_true", help="Also start the robot, after asking.")
    parser.add_argument(
        "--room", metavar="NAME", help="With --move: clean this room in place of the whole house.")
    parser.add_argument("--output", metavar="PATH", help="Save the report to this file.")
    parser.add_argument(
        "--no-issue-link", action="store_true", help="Print no link to open an issue.")
    parser.set_defaults(dump_config=None, open_browser=False)
    args = parser.parse_args()
    if args.no_account and not (args.address and args.blid):
        parser.error("--no-account needs --address and --blid")
    if args.room and not args.move:
        parser.error("--room needs --move")
    if args.no_account:
        secrets = "", os.environ.get("ROOMBA_PASSWORD") or getpass.getpass(
            "Local password of the robot: ")
    else:
        secrets = resolve_credentials(args)

    async def run() -> None:
        save_and_share(args, await check(args, secrets), {})

    raise SystemExit(run_script(run()))


if __name__ == "__main__":
    main()
