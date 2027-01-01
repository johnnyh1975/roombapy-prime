"""Try a program without a robot and without an account.

    roombapy-prime-simulate i7 max -- my_program.py --its-option
    roombapy-prime-simulate 980 -- roombapy-prime-check --address 192.0.2.21
    roombapy-prime-simulate --list

What stands after `--` runs unchanged in a home with these robots: a Python file, `-m` and a
module, or a command of this package. The addresses of
iRobot lead to the simulation, and no real robot is reached.
Log in as user@example.com with the password `password`, which the tools of this package
take from the environment. What is simulated and what is not: tools/SIMULATORS.md
"""
from __future__ import annotations

import argparse
import os
import runpy
import signal
import sys
from collections.abc import Sequence
from importlib.metadata import entry_points
from pathlib import Path
from unittest.mock import patch

from .home import SimulatedHome
from .prime import SimulatedPrimeRobot
from .robots import Profile, models


def _arguments(given: list[str]) -> tuple[argparse.Namespace, list[str]]:
    program: list[str] = []
    if "--" in given:
        cut = given.index("--")
        given, program = given[:cut], given[cut + 1:]
    parser = argparse.ArgumentParser(
        prog="roombapy-prime-simulate", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("robots", nargs="*", metavar="MODEL", help="one or more of --list")
    parser.add_argument("--list", action="store_true", help="show the models and stop")
    parser.add_argument("--speed", type=float, default=10.0, metavar="N",
                        help="how much faster the robots live (default: 10)")
    parser.add_argument("--latency", type=float, default=0.05, metavar="SECONDS",
                        help="how long AWS takes for an answer (default: 0.05)")
    parser.add_argument("--login-minutes", type=float, default=60.0, metavar="N",
                        help="how long a login lasts; the library renews it 5 minutes before the "
                        "end (default: 60)")
    parser.add_argument("--silent", action="store_true",
                        help="AWS never confirms a subscription, as some sessions see it")
    args = parser.parse_args(given)
    if not args.list:
        if not args.robots or not program:
            parser.error("name at least one robot, and after -- the program to run")
        if unknown := [one for one in args.robots if one not in models()]:
            parser.error(f"no simulated robot {unknown[0]!r}. There are: {', '.join(models())}")
        if not args.speed > 0:
            parser.error("--speed has to be above 0")
        if not args.login_minutes > 5:
            parser.error("--login-minutes has to be above 5: the library renews a login 5 "
                         "minutes before its end")
    return args, program


def _run(program: Sequence[str]) -> None:
    if program[0] == "-m" and len(program) > 1:
        # As with `python -m`, which the installed command is not.
        here = [os.getcwd(), *sys.path]
        with patch.object(sys, "argv", list(program[1:])), patch.object(sys, "path", here):
            runpy.run_module(program[1], run_name="__main__", alter_sys=True)
        return
    name = program[0]
    with patch.object(sys, "argv", list(program)):
        for one in entry_points(group="console_scripts", name=name):
            sys.exit(one.load()())
        if not Path(name).is_file():
            sys.exit(f"There is no file and no command {name!r}.")
        with patch.object(sys, "path", [str(Path(name).resolve().parent), *sys.path]):
            runpy.run_path(name, run_name="__main__")


def main() -> int:
    args, program = _arguments(sys.argv[1:])
    if args.list:
        for model in models():
            profile = Profile.load(model)
            print(f"{model:<12}{profile.title:<28}{profile.kind:<9}as recorded: {profile.recording}")
        return 0
    home = SimulatedHome(args.robots, speed=args.speed)
    home.cloud.aws.faults.latency = args.latency
    home.cloud.aws.faults.silent_subacks = args.silent
    home.cloud.limits.login_seconds = args.login_minutes * 60
    print("Simulated home:")
    for number, robot in enumerate(home.robots, 1):
        # Written out, here and below: a program should not print the password of an object.
        where = ("over the cloud" if isinstance(robot, SimulatedPrimeRobot)
                 else f"at {home.address(robot)}, password :1:1700000000:simulated{number}")
        print(f"  {robot.name}, {robot.profile.title}, {robot.blid}, {where}")
    print("Account: user@example.com, password 'password'\n")
    account = {"ROOMBAPY_PRIME_USERNAME": home.username, "ROOMBAPY_PRIME_PASSWORD": home.password,
               "ROOMBAPY_PRIME_COUNTRY": "DE"}
    # A cancelled CI job: end as after Ctrl+C, and leave no files behind.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(128 + signal.SIGTERM))
    with home.in_thread(), patch.dict(os.environ, account):
        try:
            _run(program)
        finally:
            for request in dict.fromkeys(home.cloud.unanswered):
                print(f"Not simulated, answered with 404: {request}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
