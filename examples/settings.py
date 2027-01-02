"""Writing robot settings, and checking that the write took.

For every robot; a Classic one needs the extra `roombapy-prime[local]`.

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    export ROOMBAPY_PRIME_COUNTRY=US   # optional, defaults to US
    export ROOMBAPY_PRIME_ROBOT=Downstairs  # when the account has several robots
    python examples/settings.py

READ-ONLY BY DEFAULT. It prints your current settings and stops. Pass
`--write` to change one, and it changes it back afterwards.

`change_settings()` takes the names you read. With `wait` it ends when the robot
reports the new value, not when the cloud took it.
"""

import asyncio
import os
import sys

from roombapy_prime import CommandError, RoombaError, open_home
from roombapy_prime.models import ClassicSettingsChanges, PrimeSettingsChanges

#: The names that `change_settings()` takes, of both kinds of robots.
NAMES = sorted({*PrimeSettingsChanges.__annotations__, *ClassicSettingsChanges.__annotations__})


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

    async with open_home(username, password, country_code) as home:
        # The robot to use, by name or id: ROOMBAPY_PRIME_ROBOT, or the account's only one.
        robot = home.robot(os.environ.get("ROOMBAPY_PRIME_ROBOT"))
        if not robot.can_control:  # a Classic robot, which has to be found on the local network
            await home.discover_local()
        settings = await robot.get_current_settings()
        for name in NAMES:
            value = getattr(settings, name)
            if value is not None:
                print(f"  {name:28s} {value}")

        if not write:
            print("\nRead-only. Pass --write to change one and change it back.")
            return

        # The child lock: harmless. A 980 has none.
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
    try:
        asyncio.run(main())
    except RoombaError as err:
        sys.exit(str(err))
