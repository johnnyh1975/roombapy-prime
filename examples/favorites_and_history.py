"""Favorites and mission history of any robot: two read-only, low-risk look-arounds.

Same credential setup as basic_usage.py:

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    export ROOMBAPY_PRIME_ROBOT=Downstairs  # when the account has several robots
    python examples/favorites_and_history.py
"""

import asyncio
import os
import sys

from roombapy_prime import RoombaError, open_home


async def main() -> None:
    username = os.environ.get("ROOMBAPY_PRIME_USERNAME")
    password = os.environ.get("ROOMBAPY_PRIME_PASSWORD")
    country_code = os.environ.get("ROOMBAPY_PRIME_COUNTRY", "US")

    if not username or not password:
        print("Set ROOMBAPY_PRIME_USERNAME and ROOMBAPY_PRIME_PASSWORD first.", file=sys.stderr)
        sys.exit(1)

    async with open_home(username, password, country_code) as home:
        # The robot to use, by name or id: ROOMBAPY_PRIME_ROBOT, or the account's only one.
        robot = home.robot(os.environ.get("ROOMBAPY_PRIME_ROBOT"))

        print("== Favorites ==")
        favorites = await robot.list_favorites()
        if not favorites:
            print("  (none saved)")
        for fav in favorites:
            print(f"  - {fav.name or '(unnamed)'} (id={fav.favorite_id})")

        print("\n== Recent mission history ==")
        for entry in await robot.list_missions(limit=5):
            duration = f"{entry.duration_minutes} min" if entry.duration_minutes is not None else "?"
            coverage = f"{entry.square_feet_covered} sq ft" if entry.square_feet_covered is not None else "?"
            print(f"  - {entry.started_at}: {entry.result or entry.done_code}, {duration}, {coverage}")
            if entry.error_text is not None:
                print(f"    {entry.error_text}")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except RoombaError as err:
        sys.exit(str(err))
