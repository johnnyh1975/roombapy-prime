"""Basic usage: log in, read the state of one robot, watch for updates.

For every robot; a Classic one needs the extra `roombapy-prime[local]`.

Credentials come from environment variables so this is safe to commit
and share — nothing sensitive is hardcoded:

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    export ROOMBAPY_PRIME_COUNTRY=US   # optional, defaults to US
    export ROOMBAPY_PRIME_ROBOT=Downstairs  # its name in the app; needed when the account has several robots
    python examples/basic_usage.py
"""

import asyncio
import os
import sys

from roombapy_prime import RoombaError, open_home


async def main() -> None:
    username = os.environ.get("ROOMBAPY_PRIME_USERNAME")
    password = os.environ.get("ROOMBAPY_PRIME_PASSWORD")
    country_code = os.environ.get("ROOMBAPY_PRIME_COUNTRY", "US")

    if not username or not password:
        print("Set ROOMBAPY_PRIME_USERNAME and ROOMBAPY_PRIME_PASSWORD first.", file=sys.stderr)
        sys.exit(1)

    async with open_home(username, password, country_code) as home:
        for one in home.robots:
            print(f"On this account: {one.name}, id {one.blid}")
        # The robot to use, by name or id: ROOMBAPY_PRIME_ROBOT, or the account's only one.
        robot = home.robot(os.environ.get("ROOMBAPY_PRIME_ROBOT"))
        if not robot.can_control:  # a Classic robot, which has to be found on the local network
            await home.discover_local()
        print(f"Following {robot.name}")

        print("\nThe state now and after each change (Ctrl+C to stop)...")
        async for state in robot.watch_current_state():
            print(f"Battery: {state.battery_percent} %, {state.activity or 'unknown'}")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except RoombaError as err:
        sys.exit(str(err))
