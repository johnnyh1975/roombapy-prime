"""Cleaning single rooms or zones.

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    export ROOMBAPY_PRIME_ROBOT=Downstairs  # when the account has several robots
    python examples/clean_regions.py                          # lists rooms and zones
    python examples/clean_regions.py --clean Kitchen Hall     # actually cleans
    python examples/clean_regions.py --mop --clean Kitchen    # only mops there

For every robot that keeps maps; a Classic one needs the extra `roombapy-prime[local]`.

READ-ONLY BY DEFAULT. Without `--clean` it prints what the maps of your robot have and
stops.

Rooms go by their names in the app. An id alone is not enough: two maps can both have a
room 5, and one map a room 5 and a zone 5. For a room without a name pass its entry from
`list_rooms()`, which carries all of that.
"""

import asyncio
import os
import sys

from roombapy_prime import (
    CommandError, InvalidArgumentError, NotSupportedError, RoombaError, SmartRobot, open_home,
)
from roombapy_prime.models import CleaningOptions


async def main() -> None:
    username = os.environ.get("ROOMBAPY_PRIME_USERNAME")
    password = os.environ.get("ROOMBAPY_PRIME_PASSWORD")
    country_code = os.environ.get("ROOMBAPY_PRIME_COUNTRY", "US")

    wanted: list[str] = []
    if "--clean" in sys.argv:
        wanted = sys.argv[sys.argv.index("--clean") + 1:]

    if not username or not password:
        print(
            "Set ROOMBAPY_PRIME_USERNAME and ROOMBAPY_PRIME_PASSWORD first.",
            file=sys.stderr,
        )
        sys.exit(1)

    async with open_home(username, password, country_code) as home:
        # The robot to use, by name or id: ROOMBAPY_PRIME_ROBOT, or the account's only one.
        robot = home.robot(os.environ.get("ROOMBAPY_PRIME_ROBOT"), SmartRobot)

        rooms = await robot.list_rooms()
        if not rooms:
            print("No rooms. Has the robot mapped your home?")
            return
        for room in rooms:
            kind = "zone" if room.is_zone else "room"
            print(f"  {room.map_name or room.map_id}: {kind} {room.name or '(unnamed)'}")

        if not wanted:
            print("\nRead-only. Pass --clean NAME [NAME ...] to send a command.")
            return
        if not robot.can_control:  # a Classic robot, which has to be found on the local network
            await home.discover_local()
        # Without options the robot decides how it cleans.
        mop = CleaningOptions(mode="mop") if "--mop" in sys.argv else None
        try:
            print("\nSending, and waiting up to a minute for the robot ...")
            state = await robot.clean_rooms(wanted, options=mop, wait=60)
            print(f"The robot has started: {state.activity}.")
        except (InvalidArgumentError, NotSupportedError) as err:
            print(f"Nothing sent: {err}")
        except CommandError as err:
            print(err)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except RoombaError as err:
        sys.exit(str(err))
