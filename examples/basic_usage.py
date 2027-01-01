"""Basic usage: log in, connect, read current state, watch for updates.

Credentials come from environment variables so this is safe to commit
and share — nothing sensitive is hardcoded:

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    export ROOMBAPY_PRIME_COUNTRY=US   # optional, defaults to US
    export ROOMBAPY_PRIME_BLID=...     # needed when the account has several robots
    python examples/basic_usage.py
"""

import asyncio
import os
import sys

import aiohttp

from roombapy_prime import CloudAccount


async def main() -> None:
    username = os.environ.get("ROOMBAPY_PRIME_USERNAME")
    password = os.environ.get("ROOMBAPY_PRIME_PASSWORD")
    country_code = os.environ.get("ROOMBAPY_PRIME_COUNTRY", "US")

    if not username or not password:
        print("Set ROOMBAPY_PRIME_USERNAME and ROOMBAPY_PRIME_PASSWORD first.", file=sys.stderr)
        sys.exit(1)

    async with aiohttp.ClientSession() as session:
        account = await CloudAccount.login(session, username, password, country_code)
        for robot_id, entry in account.robots.items():
            print(f"On this account: {entry.name}, id {robot_id}")
        # The robot to use: ROOMBAPY_PRIME_BLID, or the account's only one.
        blid = os.environ.get("ROOMBAPY_PRIME_BLID") or account.login_result.primary_blid()
        async with await account.prime_robot(blid) as robot:
            print(f"Connected to robot {robot.blid}")

            print("\nThe state now and after each change (Ctrl+C to stop)...")
            async for state in robot.watch_current_state():
                print(f"Battery: {state.bat_pct} %, {state.activity or 'unknown'}")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
