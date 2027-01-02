"""All robots of an account, Prime and Classic: history, rooms, and the state.

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    export ROOMBAPY_PRIME_COUNTRY=US   # optional, defaults to US
    python examples/home.py

It only reads.
"""

import asyncio
import os
import sys

from roombapy_prime import AuthError, RoombaError, SmartRobot, open_home


async def main() -> None:
    username = os.environ.get("ROOMBAPY_PRIME_USERNAME")
    password = os.environ.get("ROOMBAPY_PRIME_PASSWORD")
    country_code = os.environ.get("ROOMBAPY_PRIME_COUNTRY", "US")
    if not username or not password:
        print("Set ROOMBAPY_PRIME_USERNAME and ROOMBAPY_PRIME_PASSWORD first.", file=sys.stderr)
        sys.exit(1)

    try:
        async with open_home(username, password, country_code) as home:
            for robot in home.robots:
                print(f"\n{robot.name} ({robot.sku}, {robot.kind})")
                if not robot.has_cloud_data:  # a model this library does not know
                    continue
                if isinstance(robot, SmartRobot):  # one that keeps maps
                    for room in await robot.list_rooms():
                        kind = "zone" if room.is_zone else "room"
                        print(f"  {kind} {room.name or '(unnamed)'} "
                              f"on {room.map_name or 'its map'}")
                for mission in await robot.list_missions(limit=3):
                    print(f"  {mission.started_at}: {mission.result or mission.done_code}")

            # A Classic robot tells its state on the local network only. That needs the extra
            # roombapy-prime[local]; without it, or when the search fails, it is left out below.
            try:
                await home.discover_local()
            except (ImportError, RoombaError) as err:
                print(f"\nClassic robots are not looked for: {err}")

            print("\nNow:")
            for report in await home.get_current_states():
                if report.state is not None:
                    print(f"  {report.robot.name}: {report.state.battery_percent} %, "
                          f"{report.state.activity or 'unknown'}"
                          f"{' (offline, its last state)' if report.is_online is False else ''}")
                else:
                    print(f"  {report.robot.name}: {report.error}")
    except AuthError as err:
        # Do not try again at once: each attempt counts towards locking the account.
        print(f"The login failed ({err.reason}): {err}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except RoombaError as err:
        sys.exit(str(err))
