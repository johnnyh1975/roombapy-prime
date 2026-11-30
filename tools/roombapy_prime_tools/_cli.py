"""Shared CLI scaffolding for the diagnostic scripts.

WHY THIS EXISTS: the same three blocks -- account arguments, BLID
validation, credential prompting -- were copied into all ten scripts,
roughly 400 lines of pure duplication. That is not merely untidy; it
has already caused real bugs. Each copy drifted slightly, so a helper
that exists under one name in one script is absent or differently named
in the next, and a change made "everywhere" reliably misses one. During
one session alone this produced an undefined-name crash (a login helper
copied from a script that had it into one that did not) and three
separate cases of a fix landing in the standalone script but not its
session-runner twin.

DELIBERATELY NOT A FRAMEWORK. These are three small, independently
usable functions, not a base class or a run() harness that owns the
control flow. The scripts differ genuinely from one another -- staged
risk gates, several actions each, different confirmation flows -- and a
framework that tried to unify all of that would either grow endless
parameters or force scripts to fight it. Each function here removes one
specific piece of copied code and nothing more; a script can use all
three, one, or none.
"""

from __future__ import annotations

import asyncio

import argparse
import functools
import getpass
import inspect
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import aiohttp

from roombapy_prime_tools.diagnostics import Report
from roombapy_prime.auth import is_prime_sku, login
from roombapy_prime.prime_factory import build_prime_robot
from roombapy_prime.account import CloudAccount
from roombapy_prime.prime_robot import PrimeRobot
from roombapy_prime.rest_client import ClassicRestClient, PrimeRestClient


def add_account_arguments(parser: argparse.ArgumentParser) -> None:
    """Adds the three arguments every diagnostic script needs, with
    their environment-variable fallbacks.

    The env vars matter more than they look: a field tester runs
    several of these commands in a row, and retyping a 32-character
    BLID each time is exactly where transcription errors come from.
    ROOMBAPY_PRIME_BLID was added after a tester asked for precisely
    this."""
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
        help="The exact target device -- never 'first device found'. Falls back to "
        "ROOMBAPY_PRIME_BLID.",
    )


def field(obj, name: str, default=None):
    """Reads a field whether the object is a dict or a typed model.

    THIRD OCCURRENCE OF THE SAME BUG (this session). Several REST
    wrappers return plain `list[dict]` -- get_active_map_versions()
    among them -- while others return parsed models, and the call sites
    could not tell which. getattr() on a dict silently returns the
    default, so the failure is never an error: it is a report full of
    `None` that looks like the robot had nothing to say.

    Field cases it produced, all reported as puzzling results rather
    than crashes:
      - the pad check reporting "no operatingMode in regions" for a
        payload that visibly carried one on every region
      - --list-maps printing "name='(unnamed)'  --p2map-id None" for a
        map that certainly has both
      - the map-version pre-flight reporting "no active_p2mapv_id"

    Use this instead of getattr() for anything that crossed a REST or
    MQTT boundary."""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def run_script(coro):
    """Runs a script's async entry point and fails legibly.

    WHY THIS EXISTS. A field tester ran the settings test, got all five
    values printed correctly, got the final report printed correctly --
    and then a raw Python traceback, because an optional cross-check
    afterwards timed out. He read it correctly ("stage 0 shows properly
    the current state"), but that is asking a lot: the output looked
    like a total failure and was in fact a complete success followed by
    an unrelated hiccup.

    A traceback is the right thing to keep -- it is what makes a report
    actionable for us. What is wrong is presenting it *unframed*, with
    nothing saying whether the part the tester came for actually
    worked. So: an explicit banner, then the traceback, then a plain
    request to paste everything.

    Returns the process exit code, so call sites can `sys.exit(...)`
    it. A script that needs what the coroutine returned uses
    run_and_keep()."""
    return run_and_keep(coro)[0]


def run_and_keep(coro):
    """run_script(), and also what the coroutine returned: `(exit code,
    result)`, the result None when the run failed or was interrupted.

    WHY. Four scripts wrote `report, raw_capture = sys.exit(run_script(...))`
    from 0.1.11a25 to 0.6.0. sys.exit() never returns, so nothing after it
    ran: no --output report, no --dump-config capture, no issue link --
    silently, on every successful run, for three months. A script that
    still has work to do after the run needs the result back AND the
    exit code, and this hands back both."""
    import traceback

    try:
        result = asyncio.run(coro)
    except KeyboardInterrupt:
        print("\nInterrupted. Anything already reported above still stands.")
        return 130, None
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
    """Lets the user choose which robot to target when the account has
    more than one and none was named.

    Uses is_prime_sku() to mark which robots this library can actually
    talk to, and offers the single Prime one as the default -- but does
    NOT choose silently. The SKU table is explicitly incomplete for
    platforms nobody has field-tested, so an unrecognised SKU means
    "unknown", not "classic". Marking what we know while leaving the
    choice with the person is honest about that gap; auto-selecting
    would put a partly-guessed table in the path of a command that
    moves someone's robot.

    Returns None if the user declines or input is unavailable, in which
    case the caller should abort rather than pick something.

    Why this matters concretely: a field run sent an entire
    region-command session to a Roomba 980 because the library picked
    whichever robot came first in a dictionary. The 980 cannot speak
    this protocol at all -- the same log showed its ro-currentstate
    shadow returning 404, which a V4 device always has."""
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
        print(f"  [{i}] {name!r}  sku={sku}  blid={blid}")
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
        f"\nUsing {chosen}. To skip this prompt next time:\n"
        f"  export ROOMBAPY_PRIME_BLID={chosen}\n"
    )
    return chosen


def require_blid(args: argparse.Namespace) -> None:
    """Exits with a clear message if no BLID was given.

    Deliberately NOT argparse's own required=True: several scripts have
    a reconnaissance action that legitimately runs without a target
    device, and making it globally required would block exactly the
    safe, read-only stage a tester should start with. Checking here
    lets each script decide when it actually needs one."""
    if not args.blid:
        print("Aborted: --blid is required (or set the ROOMBAPY_PRIME_BLID env var).")
        sys.exit(1)


def resolve_credentials(args: argparse.Namespace) -> tuple[str, str]:
    """Returns (username, password), prompting only for what's missing.

    The password is deliberately never a command-line argument -- it
    would land in shell history and in any pasted terminal output, and
    these scripts are routinely pasted into issue reports.
    ROOMBAPY_PRIME_PASSWORD exists for unattended runs; getpass keeps
    it off the screen otherwise.

    Call this AFTER validating actions and safety flags. Asking for
    credentials before knowing whether the command is even valid means
    a tester types their password and only then learns they forgot a
    flag -- a real complaint from a field tester, and the reason every
    script now validates first."""
    username = args.username or input("iRobot account email: ")
    password = (
        os.environ.get("ROOMBAPY_PRIME_PASSWORD")
        or getpass.getpass("iRobot account password: ")
    )
    return username, password


def confirm(prompt: str) -> bool:
    """Interactive yes/no gate, defaulting to NO.

    Accepts y/yes/j/ja in any case; anything else -- including simply
    pressing Enter -- aborts. Deliberately restrictive: an accidental
    keystroke must not move somebody's robot.

    Was implemented seven times, identically, across the scripts.
    Different docstrings, same two lines of logic."""
    answer = input(f"{prompt} [y/N] ").strip().lower()
    return answer in ("j", "ja", "y", "yes")


class RobotWithRest:
    """A PrimeRobot whose REST calls go to its REST client (1.0).

    Until 1.0 PrimeRobot passed every REST call through to its client;
    1.0 keeps only the ones ha_roomba_plus uses, warning, and the calls
    live on PrimeRestClient. The tools' call sites read `robot.<call>()`
    throughout, so this view keeps them: a name PrimeRestClient has goes
    to the robot's client, with the robot's BLID filled in where the
    call takes one first; every other name goes to the robot.

    A test double is passed through unchanged: only a real PrimeRobot
    has a client to route to."""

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
    """RobotWithRest for a real PrimeRobot; anything else unchanged."""
    return RobotWithRest(robot) if isinstance(robot, PrimeRobot) else robot


@asynccontextmanager
async def connected_robot(
    username: str, password: str, country_code: str, blid: str,
    report: Report | None = None, print_summary: bool = True,
    connect_mqtt: bool = False,
) -> AsyncIterator[tuple[object, Report]]:
    """Opens a session, logs in, and guarantees the report is redacted
    and printed however the block exits.

    THE SHAPE THIS REPLACES appeared in ten scripts: create a Report,
    open an aiohttp session, build a robot, record the login, do the
    work, redact credentials out of the report, print the summary. Six
    lines of envelope around each piece of actual logic.

    That duplication is also why those scripts sit at 20-45% test
    coverage. Testing the orchestration meant rebuilding the same mock
    scaffolding ten times over, so mostly nobody did. Here it is one
    path, covered once, for every caller.

    Redaction is in a `finally` and is NOT optional: a report printed
    after an exception is exactly when someone pastes it into an issue,
    and that is the worst possible moment to leak a password.

    Printing IS optional, because the scripts genuinely differ here --
    some finish inside the async function, others hand the report back
    to main() to write it to a file first. Splitting the two along
    safety-versus-presentation lines keeps the guarantee that matters
    unconditional while accommodating the real variation."""
    report = report if report is not None else Report()
    async with aiohttp.ClientSession() as session:
        try:
            # Log in explicitly so the account's robot list can be shown
            # before anything else happens, then hand the result to the
            # factory so this is still exactly one login.
            login_result = await login(session, username, password, country_code)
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
            # A genuine second variant, not a deviation: the scripts that
            # send MQTT commands need the connection established before
            # they can do anything, and want it recorded as its own check
            # so a failure is attributable. The read-only REST scripts
            # would just be opening a connection they never use.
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
    """connected_robot() without the robot: login and both REST clients,
    for scripts that never touch MQTT.

    WHY NOT connected_robot(). That builds a PrimeRobot, and a
    PrimeRobot needs an MQTT connection token for its target. A Classic
    robot's REST calls need none of that, and a script measuring
    Classic accounts should not depend on a Prime-side assumption about
    what their login response carries.

    Same guarantees otherwise: one login, the account's robots shown
    before anything happens, the password redacted from the report
    however the block exits. Yields a ClassicRestClient and a
    PrimeRestClient from one CloudAccount -- one session, one login, one
    relogin; a script comparing the two generations' forms of a call
    needs both -- then
    the chosen BLID, that robot's SKU as the login response reports it
    (None if absent), and the report."""
    report = report if report is not None else Report()
    async with aiohttp.ClientSession() as session:
        try:
            account = await CloudAccount.login(session, username, password, country_code)
            login_result = account.login_result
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
    """Prints every robot on the account and marks which one is being
    targeted.

    FOUND THE HARD WAY (DaRealGuGu): the login response has always
    contained the full robot list, and no script has ever shown it. His
    account has two robots, which was invisible in every run he did --
    and it only came up because a payload in his log happened to carry a
    robot_id that did not match the BLID he had logged in with.

    Also prints each robot's own robot_id next to its BLID, because
    those are NOT always the same value, and code elsewhere in this
    project quietly assumes they are (see PrimeRobot's household
    lookup). On an account where they differ, that assumption breaks
    silently."""
    robots = getattr(login_result, "robots", None) or {}
    if len(robots) <= 1:
        return

    # SAID BEFORE THE RUN, not after it fails.
    #
    # Three testers on three accounts hit the same transport wall with
    # three different symptoms, and the pattern fits one connection
    # evicting another: AWS IoT drops the older client when a second
    # arrives with the same client_id.
    #
    # That costs nothing to rule out and everything to overlook -- a run
    # that fails this way looks like a robot problem, and two of the
    # three testers reasonably concluded their hardware was at fault.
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
        print(f"  {marker} {name!r}  sku={sku}  blid={entry_blid}")
        if robot_id and robot_id != entry_blid:
            print(f"       robot_id={robot_id}  (differs from blid)")
    print("  (-> marks the one this run targets)")
    report.add(
        "Account robots", "OK",
        f"{len(robots)} robots on this account; targeting {target_blid}",
    )
