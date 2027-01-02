"""Mission control: sends a REAL command to your robot.

WARNING: this moves your robot. It asks before it sends anything.

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    export ROOMBAPY_PRIME_ROBOT=Downstairs  # when the account has several robots
    python examples/mission_control.py start
    python examples/mission_control.py stop

For every robot; a Classic one needs the extra `roombapy-prime[local]`.

Available commands: start, stop, pause, resume, dock. To clean single
rooms see clean_regions.py. When a robot does not react, see "When it goes
wrong" in docs/protocol/commands.md.
"""

import asyncio
import os
import sys

from roombapy_prime import CommandError, RoombaError, open_home

AVAILABLE_COMMANDS = ("start", "stop", "pause", "resume", "dock")


async def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in AVAILABLE_COMMANDS:
        print(f"Usage: {sys.argv[0]} <command>", file=sys.stderr)
        print(f"Available commands: {', '.join(AVAILABLE_COMMANDS)}", file=sys.stderr)
        sys.exit(1)

    command = sys.argv[1]

    username = os.environ.get("ROOMBAPY_PRIME_USERNAME")
    password = os.environ.get("ROOMBAPY_PRIME_PASSWORD")
    country_code = os.environ.get("ROOMBAPY_PRIME_COUNTRY", "US")

    if not username or not password:
        print("Set ROOMBAPY_PRIME_USERNAME and ROOMBAPY_PRIME_PASSWORD first.", file=sys.stderr)
        sys.exit(1)

    confirm = input(f"This will send a real '{command}' command to your robot. Continue? [y/N] ")
    if confirm.strip().lower() not in ("y", "yes"):
        print("Aborted.")
        return

    async with open_home(username, password, country_code) as home:
        # The robot to use, by name or id: ROOMBAPY_PRIME_ROBOT, or the account's only one.
        robot = home.robot(os.environ.get("ROOMBAPY_PRIME_ROBOT"))
        if not robot.can_control:  # a Classic robot, which has to be found on the local network
            await home.discover_local()
        calls = {
            "start": robot.start, "stop": robot.stop, "pause": robot.pause,
            "resume": robot.resume, "dock": robot.dock,
        }
        print("Sending, and waiting up to a minute for the robot ...")
        try:
            state = await calls[command](wait=60)
        except CommandError as err:
            print(err)
            return
        print(f"The robot reports: {state.activity or 'unknown'}")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except RoombaError as err:
        sys.exit(str(err))
