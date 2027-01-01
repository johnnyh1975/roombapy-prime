"""Favorites and mission history of a Prime robot: two read-only, low-risk look-arounds.

Same credential setup as basic_usage.py:

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    python examples/favorites_and_history.py
"""

import asyncio
import os
import sys

from roombapy_prime import PrimeRobot, open_home


async def main() -> None:
    username = os.environ.get("ROOMBAPY_PRIME_USERNAME")
    password = os.environ.get("ROOMBAPY_PRIME_PASSWORD")
    country_code = os.environ.get("ROOMBAPY_PRIME_COUNTRY", "US")

    if not username or not password:
        print("Set ROOMBAPY_PRIME_USERNAME and ROOMBAPY_PRIME_PASSWORD first.", file=sys.stderr)
        sys.exit(1)

    async with open_home(username, password, country_code) as home:
        # The robot to use, by name or id: ROOMBAPY_PRIME_ROBOT, or the account's only one.
        blid = home.robot(os.environ.get("ROOMBAPY_PRIME_ROBOT"), PrimeRobot).blid
        rest = home.account.prime_rest()

        print("== Favorites ==")
        favorites = await rest.list_favorites()
        if not favorites:
            print("  (none saved)")
        for fav in favorites:
            steps = len(fav.command_defs)
            print(f"  - {fav.name!r} ({steps} step{'s' if steps != 1 else ''}, id={fav.favorite_id})")

        print("\n== Recent mission history ==")
        for entry in await rest.get_missions(blid, limit=5):
            duration = f"{entry.duration_m} min" if entry.duration_m is not None else "?"
            coverage = f"{entry.square_feet_covered} sq ft" if entry.square_feet_covered is not None else "?"
            print(f"  - {entry.mission_id}: {entry.done_code}, {duration}, {coverage} covered")


if __name__ == "__main__":
    asyncio.run(main())
