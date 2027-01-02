"""The cleanings a robot does by itself every week: list, add, turn off, delete.

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    export ROOMBAPY_PRIME_ROBOT=Downstairs  # when the account has several robots
    python examples/schedules.py                                # lists them
    python examples/schedules.py --add Mon,Thu 09:30 Kitchen    # without a room: the whole house
    python examples/schedules.py --disable ID                   # --enable ID turns it on again
    python examples/schedules.py --remove ID

For every robot; a Classic one needs the extra `roombapy-prime[local]`, and has to be at home.
A Prime robot needs at least one room. Read-only without one of the flags.
"""

import asyncio
import os
import sys
from datetime import time

from roombapy_prime import (
    InvalidArgumentError, NotSupportedError, Robot, RoombaError, SmartRobot, open_home,
)
from roombapy_prime.models import Schedule

_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def shown(schedule: Schedule) -> str:
    days = ",".join(_DAYS[day] for day in schedule.weekdays)
    state = "on " if schedule.enabled else "off"
    return f"[{state}] {schedule.schedule_id}  {schedule.name or ''}  {days} {schedule.start or ''}"


async def add(robot: Robot, days: str, start: str, rooms: list[str]) -> Schedule:
    weekdays, at = [_DAYS.index(day) for day in days.split(",")], time.fromisoformat(start)
    if not rooms:
        return await robot.add_schedule(weekdays, at)
    if not isinstance(robot, SmartRobot):
        raise NotSupportedError(f"{robot.name} keeps no maps, so it cannot clean single rooms")
    return await robot.add_schedule(weekdays, at, rooms=rooms)


async def main() -> None:
    username = os.environ.get("ROOMBAPY_PRIME_USERNAME")
    password = os.environ.get("ROOMBAPY_PRIME_PASSWORD")
    country_code = os.environ.get("ROOMBAPY_PRIME_COUNTRY", "US")
    if not username or not password:
        print("Set ROOMBAPY_PRIME_USERNAME and ROOMBAPY_PRIME_PASSWORD first.", file=sys.stderr)
        sys.exit(1)
    flag, *values = sys.argv[1:] or [""]

    async with open_home(username, password, country_code) as home:
        # The robot to use, by name or id: ROOMBAPY_PRIME_ROBOT, or the account's only one.
        robot = home.robot(os.environ.get("ROOMBAPY_PRIME_ROBOT"))
        if not robot.can_control:  # a Classic robot, which has to be found on the local network
            await home.discover_local()

        if flag == "--add" and len(values) >= 2:
            try:
                print("Added:", shown(await add(robot, values[0], values[1], values[2:])))
            except (InvalidArgumentError, NotSupportedError) as err:
                print(f"Nothing added: {err}")
            return

        schedules = await robot.list_schedules()
        for schedule in schedules:
            print(" ", shown(schedule))
        if flag not in ("--disable", "--enable", "--remove") or not values:
            print("No schedules." if not schedules else "\nRead-only. --add, --disable, --enable "
                  "and --remove change something.")
            return
        for schedule in schedules:
            if schedule.schedule_id == values[0]:
                if flag == "--remove":
                    await robot.remove_schedule(schedule)
                else:
                    await robot.change_schedule(schedule, enabled=flag == "--enable")
                print(f"\nDone: {flag} {values[0]}")
                return
        print(f"\nNo schedule with the id {values[0]}.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except RoombaError as err:
        sys.exit(str(err))
