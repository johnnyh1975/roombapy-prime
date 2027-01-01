"""Classic robots in the cloud: maps, mission history, parts.

Classic robots (900 series, i/s/j series) are controlled on the local network; see
"Control a Classic robot" in docs/protocol/home.md. This is their cloud side.

Reads only -- nothing here changes anything on the account or a robot.

Credentials come from environment variables:

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    export ROOMBAPY_PRIME_COUNTRY=DE   # optional, defaults to US
    python examples/classic_cloud.py
"""

import asyncio
import os
import sys

from roombapy_prime import ClassicHomeRobot, CloudError, RoomRobot, open_home


async def show(robot: ClassicHomeRobot) -> None:
    # A 600 or 900 keeps no map, so there are no rooms to ask for.
    rooms = await robot.get_rooms() if isinstance(robot, RoomRobot) else []
    print(f"  {len({room.map_id for room in rooms})} saved map(s) with rooms")
    for room in rooms:
        kind = "zone" if room.is_zone else "room"
        print(f"    {kind} {room.name or room.room_id} on {room.map_name or room.map_id}")

    missions = await robot.get_missions(limit=5)
    print(f"  last {len(missions)} mission(s)")
    for mission in missions:
        when = mission.started_at.isoformat(timespec="minutes") if mission.started_at else "?"
        print(f"    {when}  {mission.result or mission.done_code}  "
              f"area={mission.square_feet_covered} sq ft")

    print("  part counters (percent used)")
    for part in (await robot.get_parts()).parts:
        # A Roomba 980 lists three parts with counter -1 and no minutes: the cloud
        # does not track them.
        if part.counter is None or part.counter < 0:
            print(f"    part {part.part_id}: not tracked by the cloud")
            continue
        print(f"    part {part.part_id}: {part.counter} %  ({part.minutes_remaining} min left)")


async def main() -> None:
    username = os.environ.get("ROOMBAPY_PRIME_USERNAME")
    password = os.environ.get("ROOMBAPY_PRIME_PASSWORD")
    country_code = os.environ.get("ROOMBAPY_PRIME_COUNTRY", "US")

    if not username or not password:
        print("Set ROOMBAPY_PRIME_USERNAME and ROOMBAPY_PRIME_PASSWORD first.", file=sys.stderr)
        sys.exit(1)

    # Every failure from iRobot's cloud -- wrong password, rate limit, network,
    # timeout -- is a CloudError. error_handling.py tells them apart.
    try:
        async with open_home(username, password, country_code) as home:
            for robot in home.robots:
                # The tools of roombapy-prime-tools ask for the id.
                print(f"\n{robot.name}  blid={robot.blid}  sku={robot.sku}  "
                      f"generation={robot.generation or 'unknown'}")
                if isinstance(robot, ClassicHomeRobot):
                    await show(robot)
    except CloudError as exc:
        print(f"iRobot's cloud refused or did not answer: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
