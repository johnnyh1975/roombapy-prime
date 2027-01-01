"""Writing robot settings, and checking that the write took.

The most-used method in the only real consumer of this library, and the
one with the most ways to go quietly wrong.

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    export ROOMBAPY_PRIME_COUNTRY=US   # optional, defaults to US
    python examples/settings.py

READ-ONLY BY DEFAULT. It prints your current settings and stops. Pass
`--write` to change one, and it changes it back afterwards.

`change_settings()` takes the names you read. With `wait` it ends when the robot
reports the new value, not when the cloud took it.
"""

import asyncio
import dataclasses
import os
import sys

import aiohttp

from roombapy_prime import CloudAccount, CommandError


async def main() -> None:
    username = os.environ.get("ROOMBAPY_PRIME_USERNAME")
    password = os.environ.get("ROOMBAPY_PRIME_PASSWORD")
    country_code = os.environ.get("ROOMBAPY_PRIME_COUNTRY", "US")
    write = "--write" in sys.argv

    if not username or not password:
        print(
            "Set ROOMBAPY_PRIME_USERNAME and ROOMBAPY_PRIME_PASSWORD first.",
            file=sys.stderr,
        )
        sys.exit(1)

    async with aiohttp.ClientSession() as session:
        account = await CloudAccount.login(session, username, password, country_code)
        # The robot to use: ROOMBAPY_PRIME_BLID, or the account's only one.
        blid = os.environ.get("ROOMBAPY_PRIME_BLID") or account.login_result.primary_blid()
        async with await account.prime_robot(blid) as robot:
            settings = await robot.get_current_settings()
            for field in dataclasses.fields(settings):
                value = getattr(settings, field.name)
                if value is not None:
                    print(f"  {field.name:28s} {value!r}")

            if not write:
                print("\nRead-only. Pass --write to change one and change it back.")
                return

            # The child lock: harmless, and on every robot seen so far.
            before = settings.child_lock
            if before is None:
                print("\nThis robot has no child lock, so there is nothing to show.")
                return

            print(f"\nChild lock: {before} -> {not before}")
            try:
                await robot.change_settings(child_lock=not before, wait=15)
                print("  the robot reports the new value")
            except CommandError as err:
                print(f"  {err}")
            finally:
                print(f"Back to {before}")
                await robot.change_settings(child_lock=before)


if __name__ == "__main__":
    asyncio.run(main())
