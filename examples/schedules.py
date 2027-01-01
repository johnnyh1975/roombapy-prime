"""Reading and changing cleaning schedules.

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    python examples/schedules.py              # lists them
    python examples/schedules.py --disable ID # turns one off

READ-ONLY BY DEFAULT.

Another time or other days: docs/protocol/settings.md, "Change a schedule".
"""

import asyncio
import os
import sys

import aiohttp

from roombapy_prime import CloudAccount

_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


async def main() -> None:
    username = os.environ.get("ROOMBAPY_PRIME_USERNAME")
    password = os.environ.get("ROOMBAPY_PRIME_PASSWORD")
    country_code = os.environ.get("ROOMBAPY_PRIME_COUNTRY", "US")

    disable_id = None
    if "--disable" in sys.argv:
        disable_id = sys.argv[sys.argv.index("--disable") + 1]

    if not username or not password:
        print(
            "Set ROOMBAPY_PRIME_USERNAME and ROOMBAPY_PRIME_PASSWORD first.",
            file=sys.stderr,
        )
        sys.exit(1)

    async with aiohttp.ClientSession() as session:
        account = await CloudAccount.login(session, username, password, country_code)
        rest = account.prime_rest()  # no robot connection needed

        # With several households on the account: rest.list_schedules(household_id)
        schedules = await rest.list_schedules()
        if not schedules:
            print("No schedules.")
            return
        for schedule in schedules:
            days = ", ".join(_DAYS[day] for day in schedule.weekdays)
            state = "on " if schedule.enabled else "off"
            print(
                f"  [{state}] {schedule.schedule_id}  {schedule.name or '(unnamed)'}  "
                f"{days or '-'} {schedule.start or ''}"
            )

        if not disable_id:
            print("\nRead-only. Pass --disable ID to turn one off.")
            return
        for schedule in schedules:
            if schedule.schedule_id == disable_id:
                await rest.set_schedule_enabled(schedule, False)
                print(f"\n{schedule.name or disable_id} is off.")
                return
        print(f"\nNo schedule with id {disable_id}.")


if __name__ == "__main__":
    asyncio.run(main())
