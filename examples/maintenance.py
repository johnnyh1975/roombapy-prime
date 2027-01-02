"""Reading the part counters of any robot, and resetting one of a Prime robot.

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    export ROOMBAPY_PRIME_ROBOT=Downstairs  # when the account has several robots
    python examples/maintenance.py

Reads by default. The reset is behind a flag, because it writes to
iRobot's cloud and cannot be undone. It takes the id of the part, as the
list shows it; docs/protocol/parts.md says how to get the names:

    python examples/maintenance.py --reset 35
"""

import asyncio
import os
import sys

from roombapy_prime import PrimeRobot, RoombaError, open_home


async def main() -> int:
    username = os.environ.get("ROOMBAPY_PRIME_USERNAME")
    password = os.environ.get("ROOMBAPY_PRIME_PASSWORD")
    if not username or not password:
        print("Set ROOMBAPY_PRIME_USERNAME and ROOMBAPY_PRIME_PASSWORD.")
        return 1
    country = os.environ.get("ROOMBAPY_PRIME_COUNTRY", "US")
    reset_id = None
    if "--reset" in sys.argv:
        reset_id = next(iter(sys.argv[sys.argv.index("--reset") + 1:]), None)
        if reset_id is None:
            print("--reset needs the id of a part.")
            return 1

    async with open_home(username, password, country) as home:
        # The robot to use, by name or id: ROOMBAPY_PRIME_ROBOT, or the account's only one.
        robot = home.robot(os.environ.get("ROOMBAPY_PRIME_ROBOT"))
        parts = await robot.list_parts()
        print(f"{len(parts)} part(s):\n")

        for part in parts:
            # `count_type` is NOT always minutes. Field captures show
            # `evacs`, `combo_missions` and `pad_washes_used` on one
            # robot alongside `minutes` — so a value cannot be
            # converted to hours without checking this first.
            print(
                f"  {part.part_id:>6}  {part.count_used:>6} used, "
                f"{part.count_remaining:>6} left  ({part.count_type})"
            )

        # A counter that never moves is not necessarily a bug here.
        # One field robot reports 0 evacuations across 379 missions
        # on a dock that can evacuate: iRobot is not feeding that
        # counter. Nothing this library can fix, and worth knowing
        # before replacing a part on the strength of the number.

        if reset_id is None:
            print("\nPass --reset ID to reset one of them.")
            return 0

        if reset_id not in {part.part_id for part in parts}:
            print(f"\nThis robot has no part {reset_id}.")
            return 1

        if not isinstance(robot, PrimeRobot):
            print("\nOnly the counters of a Prime robot can be reset here.")
            return 1

        # WRITES TO IROBOT'S CLOUD. The app will show the new value
        # too, and there is no undo — the previous counter is gone.
        print(f"\nResetting part {reset_id}...")
        result = await home.account.prime_rest().reset_robot_parts(robot.blid, part_ids=[reset_id])
        print(f"Response: {result}")

    return 0


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except RoombaError as err:
        sys.exit(str(err))
