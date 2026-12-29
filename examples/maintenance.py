"""Reading and resetting the robot's consumable part counters.

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    python examples/maintenance.py

Reads by default. The reset is behind a flag, because it writes to
iRobot's cloud and cannot be undone. It takes the id of the part, as the
list shows it; docs/protocol/parts.md says how to get the names:

    python examples/maintenance.py --reset 35
"""

import asyncio
import os
import sys

import aiohttp

from roombapy_prime import CloudAccount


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

    async with aiohttp.ClientSession() as session:
        account = await CloudAccount.login(session, username, password, country)
        # The robot to use: ROOMBAPY_PRIME_BLID, or the account's only one.
        blid = os.environ.get("ROOMBAPY_PRIME_BLID") or account.login_result.primary_blid()
        # Everything here is REST: the account's REST client, no robot
        # connection needed.
        rest = account.prime_rest()
        try:
            info = await rest.get_robot_parts(blid)
            print(f"{info.num_parts} part(s):\n")

            for part in info.parts:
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

            if reset_id not in {part.part_id for part in info.parts}:
                print(f"\nThis robot has no part {reset_id}.")
                return 1

            # WRITES TO IROBOT'S CLOUD. The app will show the new value
            # too, and there is no undo — the previous counter is gone.
            print(f"\nResetting part {reset_id}...")
            result = await rest.reset_robot_parts(blid, part_ids=[reset_id])
            print(f"Response: {result}")

        finally:
            await account.close()

    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
