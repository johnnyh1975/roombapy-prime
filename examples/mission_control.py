"""Mission control: sends a REAL command to your robot.

WARNING: unlike the other examples, this one actually controls your
robot. Basic commands (start/stop/pause/resume/dock) via
send_simple_command() are LIVE-CONFIRMED working — watched and
confirmed by a real user on a real device (see the README's confidence
table) — but this still moves your actual robot. This script asks for
interactive confirmation before sending anything, on purpose.

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    python examples/mission_control.py start
    python examples/mission_control.py stop

Available commands: start, stop, pause, resume, dock. To clean single
rooms see clean_regions.py. When a robot does not react, see "When it goes
wrong" in docs/protocol/commands.md.
"""

import asyncio
import os
import sys

import aiohttp

from roombapy_prime import CloudAccount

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
    if confirm.strip().lower() != "y":
        print("Aborted.")
        return

    async with aiohttp.ClientSession() as session:
        account = await CloudAccount.login(session, username, password, country_code)
        # The robot to use: ROOMBAPY_PRIME_BLID, or the account's only one.
        blid = os.environ.get("ROOMBAPY_PRIME_BLID") or account.login_result.primary_blid()
        robot = await account.prime_robot(blid)
        await robot.connect()

        sent = await robot.send_simple_command(command)
        if sent:
            print(f"'{command}' delivered. That is not an answer of the robot: watch it to see "
                  "whether it reacts.")
        else:
            print(f"'{command}' was not confirmed. The robot may not have got it.")

        await robot.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
