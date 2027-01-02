"""Reading and setting Do Not Disturb hours.

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    python examples/do_not_disturb.py

Reads by default. Writing is behind a flag:

    python examples/do_not_disturb.py --set-quiet-hours
"""

import asyncio
import os
import sys
from datetime import time

from roombapy_prime import RestError, RoombaError, open_home


async def main() -> int:
    username = os.environ.get("ROOMBAPY_PRIME_USERNAME")
    password = os.environ.get("ROOMBAPY_PRIME_PASSWORD")
    if not username or not password:
        print("Set ROOMBAPY_PRIME_USERNAME and ROOMBAPY_PRIME_PASSWORD.")
        return 1
    country = os.environ.get("ROOMBAPY_PRIME_COUNTRY", "US")
    do_write = "--set-quiet-hours" in sys.argv

    async with open_home(username, password, country) as home:
        rest = home.account.prime_rest()  # no robot connection needed

        # Quiet times belong to a household, and count for all its robots.
        households = [one.household_id for one in await rest.get_households() if one.household_id]
        if len(households) != 1:
            print(f"This example is for an account with one household; yours has {len(households)}.")
            return 1
        quiet = await rest.get_dnd_settings(households[0])
        print(f"Quiet every day from {quiet.start} to {quiet.end}")

        if not do_write:
            print("\nPass --set-quiet-hours to set 22:00 to 07:00.")
            return 0

        # Not known to work: the only attempt so far was refused. Tell us, please.
        try:
            await rest.set_quiet_times(time(22), time(7), households[0])
        except RestError as err:
            print(f"The cloud refused it: {err}")
            return 1
        quiet = await rest.get_dnd_settings(households[0])
        print(f"Now from {quiet.start} to {quiet.end}")

    return 0


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except RoombaError as err:
        sys.exit(str(err))
