"""What the tools share: account arguments, choosing a robot, asking before a
change, and a login whose report never shows the password."""

from __future__ import annotations

import asyncio

import argparse
import functools
import getpass
import inspect
import json
import os
import sys
import webbrowser
from collections.abc import AsyncIterator, Coroutine
from contextlib import asynccontextmanager
from typing import Any, TypeVar

import aiohttp

from roombapy_prime_tools.diagnostics import Report, _redact_raw_capture, build_issue_url
from roombapy_prime._redact import mask_id
from roombapy_prime.auth import is_prime_sku, login
from roombapy_prime.prime_factory import build_prime_robot
from roombapy_prime.account import CloudAccount
from roombapy_prime.prime_robot import PrimeRobot
from roombapy_prime.rest_client import ClassicRestClient, PrimeRestClient


_T = TypeVar("_T")


def add_account_arguments(parser: argparse.ArgumentParser) -> None:
    """Adds `--username`, `--country-code` and `--blid`, each with a variable of the
    environment as its default."""
    parser.add_argument(
        "--username",
        default=os.environ.get("ROOMBAPY_PRIME_USERNAME"),
        help="iRobot account email. Falls back to ROOMBAPY_PRIME_USERNAME, then prompts.",
    )
    parser.add_argument(
        "--country-code",
        default=os.environ.get("ROOMBAPY_PRIME_COUNTRY", "US"),
        help="Two-letter country code of your iRobot account. Falls back to "
        "ROOMBAPY_PRIME_COUNTRY, then defaults to US.",
    )
    parser.add_argument(
        "--blid",
        default=os.environ.get("ROOMBAPY_PRIME_BLID"),
        help="The id of the robot; `roombapy-prime-validate --list-robots` prints it. Falls "
        "back to ROOMBAPY_PRIME_BLID.",
    )


def add_report_arguments(parser: argparse.ArgumentParser) -> None:
    """Adds what `save_and_share()` reads."""
    parser.add_argument("--output", default=None, metavar="PATH", help="Save the report to this file.")
    parser.add_argument(
        "--dump-config", default=None, metavar="PATH",
        help="Save the answers to this file, without credentials. Read it before you share it.",
    )
    parser.add_argument("--no-issue-link", action="store_true", help="Print no link to open an issue.")
    parser.add_argument("--open-browser", action="store_true", help="Open that link in the browser.")


def save_and_share(
    args: argparse.Namespace, report: Report, raw_capture: dict[str, Any], *secrets: str
) -> None:
    """Writes the files the user asked for and prints the link that opens an issue."""
    # Again, in case the report was built without connected_robot().
    report.redact(*secrets)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(report.to_markdown())
        print(f"Report saved to {args.output}")
    if args.dump_config:
        with open(args.dump_config, "w", encoding="utf-8") as f:
            json.dump(
                _redact_raw_capture(raw_capture, list(secrets), report.robot_ids), f,
                indent=2, default=str, ensure_ascii=False,
            )
        print(f"Redacted raw responses saved to {args.dump_config}")
    if not args.no_issue_link:
        issue_url = build_issue_url(report)
        print("\n== Feedback for the maintainers ==")
        print("If you'd like to share this report:")
        print(f"  {issue_url}")
        if args.open_browser:
            webbrowser.open(issue_url)


def field(obj, name: str, default=None):
    """Reads a field of a dict or a typed model.

    Some REST calls return dicts, others models. `getattr()` on a dict gives the
    default without an error, and the report is then full of None."""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


#: What Ctrl+C becomes: the first inside a request, the second at a question.
INTERRUPTS = (KeyboardInterrupt, EOFError, asyncio.CancelledError)


async def finish(work, note: str):
    """The result of `work`, waited for also after a Ctrl+C, which prints `note`."""
    task = asyncio.ensure_future(work)
    while not task.done():
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError:
            print(f"\nInterrupted. {note}")
    return task.result()


def run_script(coro: Coroutine[Any, Any, object]) -> int:
    """Runs a tool and returns its exit code. After an error it says first that what
    was printed above still counts, then shows the traceback."""
    return run_and_keep(coro)[0]


def run_and_keep(coro: Coroutine[Any, Any, _T]) -> tuple[int, _T | None]:
    """`run_script()` for a tool that goes on after the run: `(exit code, result)`, the
    result None when the run failed or was interrupted."""
    import traceback

    try:
        # Windows has another loop by default, which cannot carry an MQTT connection.
        with asyncio.Runner(
                loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None) as runner:
            result = runner.run(coro)
    except KeyboardInterrupt:
        print("\nInterrupted. Anything already reported above still stands.")
        return 130, None
    # The edge of the program: every error gets the same frame.
    except Exception:  # noqa: BLE001
        print("\n" + "=" * 60)
        print("THE RUN ENDED WITH AN ERROR")
        print("=" * 60)
        print(
            "Everything printed ABOVE this line still counts -- including the final\n"
            "report, if you can see one. A failure here does not invalidate results\n"
            "that were already produced.\n\n"
            "The technical detail below is what makes this fixable, so please paste\n"
            "the WHOLE output rather than just this part.\n"
        )
        traceback.print_exc()
        return 1, None
    return 0, result


def pick_robot_interactively(login_result, target_blid: str | None) -> str | None:
    """The robot to use: the one named, the only one, or the one the user picks.

    Says which robots are known to be Prime and offers a single one as the default, but
    never picks on its own: the table of models is not complete, and the next step may
    move the robot. None when the user declines or cannot be asked."""
    robots = getattr(login_result, "robots", None) or {}
    if target_blid or len(robots) <= 1:
        return target_blid or (next(iter(robots), None) if robots else None)

    print(f"\n== This account has {len(robots)} robots ==")
    entries = list(robots.items())
    prime_indexes = []
    for i, (blid, entry) in enumerate(entries, start=1):
        name = field(entry, "name", None) or "(unnamed)"
        sku = field(entry, "sku", None) or "?"
        if is_prime_sku(sku):
            prime_indexes.append(i)
            marker = "Prime/V4 -- this library can talk to it"
        else:
            marker = "not a known Prime SKU -- this library probably cannot talk to it"
        print(f"  [{i}] {name!r}  sku={sku}  id={mask_id(blid)}")
        print(f"      {marker}")

    default = prime_indexes[0] if len(prime_indexes) == 1 else None
    if default is not None:
        prompt = f"Pick one [1-{len(entries)}], or Enter for [{default}]: "
    else:
        prompt = f"Pick one [1-{len(entries)}], or anything else to abort: "
    print("\nThe names shown are the ones you gave the robots in the iRobot app.")

    try:
        choice = input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        return None
    if not choice and default is not None:
        choice = str(default)
    if not choice.isdigit() or not (1 <= int(choice) <= len(entries)):
        return None

    chosen = entries[int(choice) - 1][0]
    print(
        f"\nUsing {mask_id(chosen)}. To skip this question next time, set ROOMBAPY_PRIME_BLID;\n"
        "`roombapy-prime-validate --list-robots` prints the id.\n"
    )
    return chosen


def require_blid(args: argparse.Namespace) -> None:
    """Ends the tool when no robot was named. Not `required=True`, because some
    actions need none."""
    if not args.blid:
        print(
            "Aborted: this tool has to know which robot. Pass --blid or set ROOMBAPY_PRIME_BLID.\n"
            "`roombapy-prime-validate --list-robots` prints the ids of your robots."
        )
        sys.exit(1)


def resolve_credentials(args: argparse.Namespace) -> tuple[str, str]:
    """`(username, password)`; asks for what is missing.

    The password is no argument of the command line, where it would end up in the shell
    history and in pasted output. Call this after checking the arguments, so that
    nobody types a password for a command that cannot run."""
    username = args.username or input("iRobot account email: ")
    password = (
        os.environ.get("ROOMBAPY_PRIME_PASSWORD")
        or getpass.getpass("iRobot account password: ")
    )
    return username, password


def confirm(prompt: str) -> bool:
    """Asks yes or no. Only y, yes, j and ja are a yes; Enter is a no."""
    answer = input(f"{prompt} [y/N] ").strip().lower()
    return answer in ("j", "ja", "y", "yes")


class RobotWithRest:
    """A PrimeRobot that also has the calls of its REST client.

    A name that PrimeRestClient has goes there, with the BLID of the robot filled in
    where the call takes one first; every other name goes to the robot."""

    def __init__(self, robot: PrimeRobot) -> None:
        self._robot = robot
        self._rest = robot._rest  # noqa: SLF001 - the tools pin this exact core version

    def __getattr__(self, name: str) -> object:
        call = None if name.startswith("_") else getattr(PrimeRestClient, name, None)
        if call is None or not inspect.iscoroutinefunction(call):
            return getattr(self._robot, name)
        bound = getattr(self._rest, name)
        params = list(inspect.signature(call).parameters)[1:2]
        if params != ["blid"]:
            return bound
        blid = self._robot.blid

        @functools.wraps(bound)
        async def with_blid(*args: object, **kwargs: object) -> object:
            if "blid" in kwargs or (args and args[0] == blid):
                return await bound(*args, **kwargs)
            if args and args[0] is None:  # robot.get_mission_history(None)
                args = args[1:]
            return await bound(blid, *args, **kwargs)

        return with_blid


def with_rest(robot: object) -> object:
    """`RobotWithRest` for a real PrimeRobot; a test double is returned unchanged."""
    return RobotWithRest(robot) if isinstance(robot, PrimeRobot) else robot


@asynccontextmanager
async def connected_robot(
    username: str, password: str, country_code: str, blid: str,
    report: Report | None = None, print_summary: bool = True,
    connect_mqtt: bool = False,
) -> AsyncIterator[tuple[object, Report]]:
    """Logs in and gives `(robot, report)`.

    However the block ends, the password is taken out of the report, because a report is
    most likely to be pasted after an error. `print_summary=False` is for a tool that
    writes the report to a file first. `connect_mqtt=True` also connects to the robot."""
    report = report if report is not None else Report()
    async with aiohttp.ClientSession() as session:
        try:
            # One login: its robots are shown first, then the factory gets it.
            login_result = await login(session, username, password, country_code)
            report.know_robots(login_result)
            chosen = pick_robot_interactively(login_result, blid)
            if chosen is None:
                raise RuntimeError(
                    "No robot chosen -- aborting rather than picking one. Pass --blid or set "
                    "ROOMBAPY_PRIME_BLID."
                )
            blid = chosen
            _report_account_robots(login_result, blid, report)
            robot = await build_prime_robot(
                session, username, password, country_code, blid,
                login_result=login_result,
            )
            report.add("Login", "OK", f"BLID={getattr(robot, 'blid', blid)}")
            if connect_mqtt:
                await robot.connect()
                report.add("MQTT connection", "OK")
            yield with_rest(robot), report
        finally:
            report.redact(username, password)
            if print_summary:
                report.print_final_summary()


@asynccontextmanager
async def logged_in_cloud_clients(
    username: str, password: str, country_code: str, blid: str,
    report: Report | None = None, print_summary: bool = True,
) -> AsyncIterator[tuple[ClassicRestClient, PrimeRestClient, str, str | None, Report]]:
    """`connected_robot()` for tools that need no robot connection, and for Classic
    robots: gives the Classic and the Prime REST client of one login, the chosen BLID,
    its SKU (None if unknown) and the report."""
    report = report if report is not None else Report()
    async with aiohttp.ClientSession() as session:
        try:
            account = await CloudAccount.login(session, username, password, country_code)
            login_result = account.login_result
            report.know_robots(login_result)
            chosen = pick_robot_interactively(login_result, blid)
            if chosen is None:
                raise RuntimeError(
                    "No robot chosen -- aborting rather than picking one. Pass --blid or set "
                    "ROOMBAPY_PRIME_BLID."
                )
            _report_account_robots(login_result, chosen, report)
            robots = getattr(login_result, "robots", None) or {}
            sku = field(robots.get(chosen), "sku", None)
            report.add("Login", "OK", f"BLID={chosen} sku={sku or '?'}")
            yield account.classic_rest(), account.prime_rest(), chosen, sku, report
        finally:
            report.redact(username, password)
            if print_summary:
                report.print_final_summary()


def _report_account_robots(login_result, target_blid: str, report: Report) -> None:
    """Prints the robots of the account and marks the one in use. A robot's `robot_id`
    can differ from its BLID, so it is shown when it does."""
    robots = getattr(login_result, "robots", None) or {}
    if len(robots) <= 1:
        return

    # Said before the run: a conflict of two connections looks like a broken robot.
    print(
        "\nBefore you run: close the iRobot phone app completely, and stop "
        "Home Assistant's Roomba+ integration if it talks to this robot.\n"
        "Two connections to one robot evict each other, and the result "
        "looks like a broken robot rather than a conflict."
    )
    print(f"\n== {len(robots)} robots on this account ==")
    for entry_blid, entry in robots.items():
        marker = "->" if entry_blid == target_blid else "  "
        name = field(entry, "name", None) or "(unnamed)"
        sku = field(entry, "sku", None) or "?"
        robot_id = field(entry, "robot_id", None)
        print(f"  {marker} {name!r}  sku={sku}  id={mask_id(entry_blid)}")
        if robot_id and robot_id != entry_blid:
            print(f"       robot_id={mask_id(robot_id)}  (differs from the id)")
    print("  (-> marks the one this run targets)")
    report.add(
        "Account robots", "OK",
        f"{len(robots)} robots on this account; targeting {target_blid}",
    )
