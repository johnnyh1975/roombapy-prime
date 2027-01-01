"""Test your robot with the library. For every kind of robot, Prime and Classic.

    roombapy-prime-check                                  any robot of your account
    roombapy-prime-check --address 192.0.2.20             a Classic robot that is not found
    roombapy-prime-check --no-account --address 192.0.2.20 --blid 0123456789ABCDEF
    roombapy-prime-check --only-read                      changes and moves nothing
    roombapy-prime-check --advanced                       more of each part, see below

Three parts, about five minutes:

  1. Read what the robot reports, and how long each answer takes.
  2. On the dock: change its settings for a moment, see whether the robot takes them, put
     them back, and let it chime. Asks first.
  3. Start, pause, resume, stop and send home. Asks first.

`--advanced` adds response times, maps and schedules to part 1, more settings to part 2, one
room and one favorite that you choose to part 3, and at the end, if you want, 70 minutes of
watching, in which a Prime robot needs a new token. That watches all Prime robots of the account.

A Classic robot takes one local connection: turn its entry in Home Assistant off for the
run, and close the iRobot app.

Ctrl+C ends the check: what was changed is put back first, the robot is sent home, and the
report is saved.

The FINAL REPORT at the end is meant to be shared, so that your model is listed as tested.
It has the model and the firmware of the robot, and no names, addresses, ids or passwords.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import getpass
import io
import logging
import os
import platform
import re
import sys
import tempfile
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import aclosing, asynccontextmanager
from pathlib import Path
from typing import Any, TextIO, TypeVar, cast

from roombapy_prime import (
    ClassicRobot,
    CloudError,
    CloudErrorReason,
    CommandError,
    Home,
    InvalidArgumentError,
    NotSupportedError,
    PrimeRobot,
    Robot,
    RobotActivity,
    RobotNotReadyError,
    RoomRobot,
    __version__,
    open_home,
)
from roombapy_prime.models import CurrentStateShadow

from ._check_advanced import (
    check_connection,
    check_more_reads,
    choose_favorite,
    choose_room,
    noted_states,
)
from ._check_settings import check_settings
from ._checks import CheckError, Checks, shown
from ._cli import add_account_arguments, resolve_credentials, run_and_keep, save_and_share
from ._stop import Screen, ask, leave, yes
from .diagnostics import Report

_T = TypeVar("_T")

#: How long a command may take until the robot does it.
WAIT = 60.0
#: How long the robot does something before the next command.
BETWEEN = 15.0
#: How long the way home may take.
WAY_HOME = 600.0
#: How often a robot that does not react is sent home: somebody may have taken it over.
TRIES_HOME = 3
#: How long a robot that was not seen leaving may still do so.
LINGER = 60.0
LOWEST_BATTERY = 30
#: How long a Classic robot may take to answer the search on the network.
SEARCH = 5.0
#: Errors before anything was sent, which another try does not change.
_NOTHING_SENT = (RobotNotReadyError, NotSupportedError, InvalidArgumentError)
#: The pause before something is tried again, when the connection was lost.
RETRY = 5.0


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
        if state is not None:
            checks.reached = True
            if isinstance(robot, PrimeRobot):  # That of a Classic robot is always at hand.
                await checks.run("State, second time", robot.get_current_state, shown)
            await checks.run(
                "State, watched", lambda: _first(robot.watch_current_state()), shown)
            await checks.run("Online", robot.is_online, str)
    else:
        checks.add("State", "SKIPPED", "a Classic robot is asked on the local network"
                   if isinstance(robot, ClassicRobot) else "the library does not know this model")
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
        checks.hide(*(
            text for one in rooms or () for text in (one.name, one.map_name, one.map_id)))

    def favorites() -> Awaitable[Sequence[object]]:
        if isinstance(robot, ClassicRobot):
            return home.account.classic_rest().list_favorites()
        return home.account.prime_rest().list_favorites()

    await checks.run("Favorites", favorites, lambda found: f"{len(found)} of the account")
    return state


async def why_not(checks: Checks, robot: Robot, lowest_battery: int = 0) -> str | None:
    """Why this robot is not to be changed or started now, None if it can be."""
    if not robot.can_control:
        return "precondition missing: the library cannot control it here"
    try:
        state = await robot.get_current_state()
    except Exception as err:  # noqa: BLE001 - without its state nothing is started
        return f"precondition missing: its state could not be read: {checks.told(err)}"
    if state.activity is not RobotActivity.DOCKED:
        return ("precondition missing: it has to be on its dock without a mission, and is "
                f"{state.activity or 'unknown'}")
    if lowest_battery and not (
            isinstance(state.bat_pct, int) and state.bat_pct >= lowest_battery):
        return (f"precondition missing: its battery is at {state.bat_pct} %, it needs "
                f"{lowest_battery} %")
    return None


async def check_chime(checks: Checks, robot: Robot) -> None:
    """Whether `find()` can be heard."""
    if await checks.run("Find", lambda: _done(robot.find()), lambda _: "sent") is None:
        return
    heard = await ask("Did the robot chime? [y/n] ")
    if not heard:
        checks.add("Chime heard", "SKIPPED", "no answer")
    elif heard.lower() in ("j", "ja", "y", "yes"):
        checks.add("Chime heard", "OK")
    else:
        checks.add("Chime heard", "FAILED", "the command was sent, and nothing was heard")


async def _done(work: Awaitable[object]) -> bool:
    await work
    return True


_Steps = list[tuple[str, Callable[[], Awaitable[CurrentStateShadow]]]]


async def check_commands(checks: Checks, robot: Robot) -> None:
    """Start, pause, resume, stop, and home again."""
    await _drive(checks, robot, [
        ("Start", lambda: robot.start(wait=WAIT)),
        ("Pause", lambda: robot.pause(wait=WAIT)),
        ("Resume", lambda: robot.resume(wait=WAIT)),
        ("Stop", lambda: robot.stop(wait=WAIT)),
    ])


async def _drive_chosen(
    checks: Checks, robot: Robot, name: str, choose: Callable[[], Awaitable[_T | None]],
    start: Callable[[_T], Awaitable[CurrentStateShadow]],
) -> None:
    """What the person chooses, and home from the middle of it."""
    why = await why_not(checks, robot, LOWEST_BATTERY)
    chosen = await choose() if why is None else None
    if chosen is not None:
        why = await why_not(checks, robot, LOWEST_BATTERY)
    if why is not None:
        checks.add(name, "SKIPPED", why)
    elif chosen is not None:
        await _drive(checks, robot, [(name, lambda: start(chosen))])


async def check_chosen(checks: Checks, home: Home, robot: Robot) -> None:
    """One room and one favorite."""
    await _drive_chosen(
        checks, robot, "Clean one room", lambda: choose_room(checks, robot),
        lambda room: cast(RoomRobot, robot).clean_rooms([room], wait=WAIT))
    if home.has_account:
        await _drive_chosen(
            checks, robot, "Run a favorite", lambda: choose_favorite(checks, home, robot),
            lambda favorite: cast(PrimeRobot, robot).run_favorite(favorite, wait=WAIT))


async def _drive(checks: Checks, robot: Robot, steps: _Steps) -> None:
    """These steps until one fails, and home again, whatever happens."""
    checks.left["home"] = "the robot may not be on its dock, please look after it"
    begun = False
    async with noted_states(checks, robot):
        try:
            for name, step in steps:
                if await checks.run(name, step, shown) is None:
                    break  # What comes after it would say nothing.
                begun = True
                await asyncio.sleep(BETWEEN)
        finally:
            if not begun and isinstance(checks.error, _NOTHING_SENT):
                del checks.left["home"]
            else:
                await checks.stopper.finish(
                    _go_home(checks, robot, begun), "The robot is being sent home.")


async def _go_home(checks: Checks, robot: Robot, begun: bool) -> None:
    """Through a lost connection too: nobody else sends the robot home. One that was not
    seen to begin can still do it, and says until then that it is on its dock."""
    until = time.monotonic() + WAY_HOME

    async def again(work: Callable[[], Awaitable[CurrentStateShadow]]) -> CurrentStateShadow:
        ignored = 0
        while True:
            try:
                async with asyncio.timeout(max(until - time.monotonic(), RETRY)):
                    return await work()
            except Exception as err:  # noqa: BLE001 - whatever it was, it still has to go home
                ignored += (isinstance(err, CommandError)
                            and err.reason is CloudErrorReason.ROBOT_DID_NOT_REACT)
                if (isinstance(err, _NOTHING_SENT) or ignored >= TRIES_HOME
                        or time.monotonic() + RETRY >= until):
                    raise
            await asyncio.sleep(RETRY)

    async def arrive() -> CurrentStateShadow:
        async with aclosing(robot.watch_current_state()) as states:
            async for state in states:
                if state.activity is RobotActivity.DOCKED:
                    return state
        raise CheckError("the robot's state ended before it was home")

    async def left_after_all() -> bool:
        with contextlib.suppress(TimeoutError, CloudError):
            async with asyncio.timeout(LINGER), aclosing(robot.watch_current_state()) as states:
                async for state in states:
                    if state.activity is not RobotActivity.DOCKED:
                        return True
        return False

    while True:
        if await checks.run("Dock", lambda: again(lambda: robot.dock(wait=WAIT)), shown) is None:
            until = time.monotonic() + RETRY  # It may have obeyed all the same.
        if await checks.run("Home again", lambda: again(arrive), shown) is None:
            return
        if begun or not await left_after_all():
            del checks.left["home"]
            return
        begun = True


async def _choose(home: Home, args: argparse.Namespace) -> Robot:
    """The robot of the account to check. It is never guessed: it will be moved."""
    fitting = [one for one in home.robots if not args.address or isinstance(one, ClassicRobot)]
    if args.blid:
        chosen = next((one for one in home.robots if one.blid == args.blid), None)
        if chosen is None:
            raise CheckError("the account has no robot with this id, from --blid or "
                             "ROOMBAPY_PRIME_BLID")
        if chosen not in fitting:
            raise CheckError("--address is for a Classic robot, and --blid names another one")
        return chosen
    if not fitting:
        raise CheckError("the account has no Classic robot, and --address is for one"
                         if args.address else "the account has no robot")
    if len(fitting) == 1:
        return fitting[0]
    print("\nYour robots:")
    for number, one in enumerate(fitting, 1):
        print(f"  [{number}] {one.name}, {one.sku}, {one.kind}")
    picked = await ask(f"Which one is to be checked? [1-{len(fitting)}] ")
    if picked and picked.isdecimal() and 1 <= int(picked) <= len(fitting):
        return fitting[int(picked) - 1]
    raise CheckError("no robot chosen")


async def _search(checks: Checks, robot: ClassicRobot) -> str | None:
    """The address of this robot, as it answers on the local network or as somebody types
    it; None without one."""
    if not robot._entry.password:  # noqa: SLF001 - the tools pin this exact core version
        checks.add("Search on the network", "SKIPPED",
                   "the account does not say the local password of this robot; use --no-account")
        return None
    from roombapy import RoombaDiscovery

    print("Looking for the robot on your network ...")
    try:
        async with RoombaDiscovery() as search:
            answers = await search.get_all(SEARCH)
        why = "the robot did not answer"
    except OSError as err:  # Another program searches, or there is no network.
        answers, why = set(), checks.told(err)
    for one in answers:
        if one.blid.casefold() == robot.blid.casefold():
            checks.hide(one.ip)
            checks.add("Search on the network", "OK", "the robot answered")
            return one.ip
    print("It was not found. The search does not reach a robot in another network, such as a "
          "VLAN of its own.\nYour router shows its address.")
    typed = await ask("Address of the robot, or Enter to read from the account only: ")
    checks.hide(typed)
    checks.add("Search on the network", "SKIPPED",
               f"{why}; " + ("its address was typed" if typed else "its address is needed"))
    return typed or None


@asynccontextmanager
async def _home_with_robot(
    checks: Checks, args: argparse.Namespace, secrets: tuple[str, str]
) -> AsyncIterator[tuple[Home, Robot]]:
    """The home, and the robot to check."""
    username, password = secrets
    if args.no_account:
        async with open_home() as home:
            robot: Robot = await home.add_local(args.address, args.blid, password)
            checks.hide(robot.name)
            yield home, robot
        return
    async with open_home(username, password, args.country_code) as home:
        # Before anything else: an error can name them.
        for one in home.robots:
            checks.hide(one.name, one.blid)
        robot = await _choose(home, args)
        if isinstance(robot, ClassicRobot):
            if args.address and not robot._entry.password:  # noqa: SLF001 - see above
                raise CheckError("the account does not say the local password of this robot; "
                                 "use --no-account")
            args.address = args.address or await _search(checks, robot)
            if args.address:
                await robot.use_local(args.address)
        yield home, robot


async def _may(
    checks: Checks, part: str, args: argparse.Namespace, robot: Robot,
    lowest_battery: int | None, question: str,
) -> bool:
    """Whether a part that changes something is to run. If not, the report says why.
    `lowest_battery` None is for a part that the robot need not be ready for."""
    async def not_ready() -> str | None:
        return None if lowest_battery is None else await why_not(checks, robot, lowest_battery)

    why = "--only-read" if args.only_read else await not_ready()
    if why is None:
        if await yes(f"\n{robot.name} ({robot.sku}): {question}"):
            # Once more: somebody may have started it while the question was open.
            why = await not_ready()
        else:
            why = "not wanted"
    if why is not None:
        checks.add(part, "SKIPPED", why)
    return why is None


async def _parts(checks: Checks, args: argparse.Namespace, home: Home, robot: Robot) -> None:
    print("\nPart 1 of 3: read")
    await check_reads(checks, home, robot)
    if args.advanced:
        await check_more_reads(checks, home, robot)
    print("\nPart 2 of 3: settings, on the dock")
    if await _may(checks, "Settings and chime", args, robot, 0,
                  "Change the settings for a moment, put them back, and let the robot chime?"):
        await check_settings(checks, robot, advanced=args.advanced)
        await check_chime(checks, robot)
    print("\nPart 3 of 3: drive")
    if await _may(checks, "Commands", args, robot, LOWEST_BATTERY,
                  "Let the robot start, pause, go on, stop and drive home, in about two "
                  "minutes? The floor has to be free."):
        await check_commands(checks, robot)
        if args.advanced:
            await check_chosen(checks, home, robot)
    if args.advanced and robot.can_control and await _may(
            checks, "Long connection", args, robot, None,
            "Watch the robot for 70 more minutes, to see whether the connection holds?"):
        await check_connection(checks, home, robot)


async def check(args: argparse.Namespace, secrets: tuple[str, str]) -> Checks:
    """One run. It ends with a report, whatever happens."""
    checks = Checks(Report())
    checks.hide(*secrets, args.address, args.blid)
    begun = time.monotonic()
    try:
        with checks.stopper.listening():
            async with _home_with_robot(checks, args, secrets) as (home, robot):
                checks.sku = robot.sku or checks.sku
                checks.opened = True
                checks.add(
                    "Opened", "OK",
                    f"{time.monotonic() - begun:.2f} s, {robot.kind}, {robot.sku}, firmware "
                    f"{robot._entry.software_version}, connection "  # noqa: SLF001 - see above
                    f"{robot.connection}, {len(home.robots)} robots; roombapy-prime "
                    f"{__version__}, Python {platform.python_version()}, {platform.system()}")
                await _parts(checks, args, home, robot)
    except asyncio.CancelledError:
        checks.stopped = True
        if (this := asyncio.current_task()) is not None:
            this.uncancel()
        checks.add("Run", "SKIPPED", "stopped before its end")
    except Exception as err:  # noqa: BLE001 - that the run ended is the result
        checks.add("Run" if checks.opened else "Opened", "FAILED", checks.told(err))
    for text in checks.left.values():
        checks.add("Not as before", "FAILED", text)
    checks.report.print_final_summary()
    return checks


def _save(args: argparse.Namespace, checks: Checks) -> None:
    """The report as a file that was not there before, and the link to share it."""
    wanted = Path(
        args.output or f"robot-check-{re.sub(r'[^A-Za-z0-9]', '', checks.sku)}.md")
    free, number = wanted, 1
    while free.exists():
        number += 1
        free = wanted.with_stem(f"{wanted.stem}-{number}")
    args.output = str(free)
    args.no_issue_link |= not checks.opened
    try:
        save_and_share(args, checks.report, {})
    except OSError as err:
        print(f"The report could not be saved ({type(err).__name__}); please copy it from above.")


def _last_words(args: argparse.Namespace, checks: Checks) -> None:
    """What the person has to do, as the last thing on the screen."""
    if checks.advice:
        print(f"\n{checks.advice}")
    if checks.refused and not checks.opened:
        print(
            "\nRun the program again and type the e-mail address and the password of your iRobot "
            f"account anew.\nIt used the country {args.country_code}; another one goes behind "
            "--country-code. A password in\nROOMBAPY_PRIME_PASSWORD is used without asking. Each "
            "wrong try counts towards locking the account.")
    if args.address and checks.unreachable and not checks.reached:
        print(
            "\nThe robot could not be reached. Is the address right, and is the robot switched "
            "on? It takes one\nlocal connection: turn its entry in Home Assistant off, close the "
            "iRobot app, and try again.")
    if checks.opened and not checks.stopped:
        print(
            "\nRooms, charging on the way and maps only show in a real cleaning. Roomba+ 4.9.4 "
            "and later\nrecords the last one: Configure > Share the last cleaning.")
    settings = [text for about, text in checks.left.items() if about != "home"]
    if settings:
        print("\nPLEASE PUT BACK BY HAND, in the iRobot app. It was before:")
        for text in settings:
            print(f"  {text}")
    if "home" in checks.left:
        print(f"\nATTENTION: {checks.left['home']}.")


def _local_password() -> str:
    """The one of the robot, which hardly anybody knows."""
    if known := os.environ.get("ROOMBA_PASSWORD"):
        return known
    print(
        "\nThe robot has a password of its own. It is not the one of your iRobot account. Put the "
        "robot on its\ndock, hold its HOME button until it plays tones, and ask it from another "
        "window:\n\n    pip install \"roombapy[cli]\"\n    roombapy discover ADDRESS\n\nSome models "
        "give it only to the account: run this program without --no-account then.\n")
    return getpass.getpass("Local password of the robot, usually :1:...; it is not shown: ")


async def _run(args: argparse.Namespace, secrets: tuple[str, str]) -> int:
    print("The iRobot app has to be closed, and the robot's entry in Home Assistant turned off.")
    checks = await check(args, secrets)
    try:
        _save(args, checks)
    finally:
        _last_words(args, checks)
    _ok, failed, _skipped = checks.report.summary()
    return 130 if checks.stopped else 1 if failed or checks.left else 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_account_arguments(parser)
    parser.add_argument(
        "--address", default=os.environ.get("ROOMBA_ADDRESS"),
        help="The address of a Classic robot, when the search on your network does not find it. "
        "Falls back to ROOMBA_ADDRESS.")
    parser.add_argument(
        "--no-account", action="store_true",
        help="Only the local network. Needs --address and --blid, and asks for the local "
        "password of the robot, or takes it from ROOMBA_PASSWORD.")
    parser.add_argument(
        "--only-read", action="store_true", help="Change and move nothing.")
    parser.add_argument("--advanced", action="store_true", help="More of each part, see above.")
    parser.add_argument(
        "--output", metavar="PATH",
        help="Save the report to this file, in place of robot-check-MODEL.md. A file that "
        "exists is kept, and the report gets a number.")
    parser.add_argument(
        "--no-issue-link", action="store_true", help="Print no link to open an issue.")
    parser.set_defaults(dump_config=None, open_browser=False)
    args = parser.parse_args()
    if args.no_account and not (args.address and args.blid):
        parser.error("--no-account needs --address and --blid")
    if args.output and Path(args.output).is_dir():
        parser.error("--output is a folder; give the name of a file")
    try:  # Before the run, which takes minutes.
        with tempfile.TemporaryFile(dir=Path(args.output or ".").parent):
            pass
    except OSError:
        parser.error("the report cannot be saved here; name another place with --output")
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")  # A console that has no check mark.
    sys.stdout, sys.stderr = cast(TextIO, Screen(sys.stdout)), cast(TextIO, Screen(sys.stderr))
    # What the libraries log has addresses in it, and the report says what went wrong.
    logging.getLogger().addHandler(logging.NullHandler())
    try:
        secrets = ("", _local_password()) if args.no_account else resolve_credentials(args)
    except EOFError:
        parser.error("no keyboard to ask for the password at; set ROOMBA_PASSWORD, or "
                     "ROOMBAPY_PRIME_USERNAME and ROOMBAPY_PRIME_PASSWORD")
    except KeyboardInterrupt:
        raise SystemExit(130) from None

    code, result = run_and_keep(_run(args, secrets))
    leave(code if result is None else result)


if __name__ == "__main__":
    main()
