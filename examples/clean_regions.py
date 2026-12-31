"""Cleaning specific rooms or zones.

This is the reason to use this library rather than `roombapy`: a Prime
robot can be told to clean region 15 and nothing else.

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    python examples/clean_regions.py                 # lists regions
    python examples/clean_regions.py --clean 15 16   # actually cleans

READ-ONLY BY DEFAULT. Without `--clean` it prints the regions on your
active map and stops.

A room belongs to a map: `15` on one floor plan and `15` on another are
different rooms. `clean_rooms()` therefore takes the map as well, and sends
nothing when a room is not on it.
"""

import asyncio
import os
import sys

import aiohttp

from roombapy_prime import CloudAccount, InvalidArgumentError
from roombapy_prime.models import RegionType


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

    async with aiohttp.ClientSession() as session:
        account = await CloudAccount.login(session, username, password, country_code)
        # The robot to use: ROOMBAPY_PRIME_BLID, or the account's only one.
        blid = os.environ.get("ROOMBAPY_PRIME_BLID") or account.login_result.primary_blid()
        robot = await account.prime_robot(blid)
        rest = account.prime_rest()
        await robot.connect()

        try:
            versions = await rest.list_maps(blid)
            if not versions:
                print("No active map versions -- has the robot mapped your home?")
                return

            # The first active map. A multi-map household has more, and
            # picking one for the user is exactly the guess that cleans
            # the wrong floor -- so this prints which one it chose.
            home = versions[0]
            print(f"Map: {home.name or home.p2map_id}")

            if not home.rooms_metadata:
                print("No rooms on this map.")
                return

            for room in home.rooms_metadata:
                kind = "zone" if room.region_type == RegionType.ZID else "room"
                print(f"  {room.room_id:>5}  {kind:5s}  {room.name or '(unnamed)'}")

            if not wanted:
                print("\nRead-only. Pass --clean ID [ID ...] to send a command.")
                return

            by_id = {room.room_id: room for room in home.rooms_metadata}
            missing = [room_id for room_id in wanted if room_id not in by_id]
            if missing:
                print(f"\nNot on this map: {missing}. Nothing sent.")
                return
            try:
                sent = await robot.clean_rooms(home, [by_id[room_id] for room_id in wanted])
            except InvalidArgumentError as err:
                print(f"\nNothing sent: {err}")
                return
            print(f"\nSent: {sent}")

            print(
                "\nSent means the broker accepted it. Watch the robot, "
                "or watch_mission_timeline(), to see what it actually does."
            )

        finally:
            await robot.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
