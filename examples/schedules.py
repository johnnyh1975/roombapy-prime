"""Reading and changing cleaning schedules.

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    python examples/schedules.py              # lists them
    python examples/schedules.py --disable ID # turns one off

READ-ONLY BY DEFAULT.

THE WEEKDAY BASIS IS THE TRAP
-----------------------------

**The robot counts from Sunday. Python counts from Monday.**

    Python  datetime.weekday()   Mon=0 Tue=1 ... Sun=6
    Wire    days                 sun=0 mon=1 ... sat=6

Handing `datetime.weekday()` straight to the wire format shifts every
day by one, and the result looks plausible: a Monday schedule lands on
Sunday and still runs, so nothing errors. This project got it wrong
three separate times before a guard test pinned both ends.

Convert with `(weekday + 1) % 7`, or read the day off an existing
schedule rather than computing it.

**A schedule is a whole object.** `update_schedules` takes the full
list for a container and replaces it — a partial list deletes what it
omits. Read first, change one field, send everything back. The same
full-replace shape as virtual walls and clean zones.
"""

import asyncio
import dataclasses
import os
import sys

import aiohttp

from roombapy_prime import CloudAccount
from roombapy_prime.models import HouseholdSchedule

_WIRE_DAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")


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
        # Everything here is REST: the account's REST client, no robot
        # connection needed.
        rest = account.prime_rest()

        try:
            # `get_user_households` returns the raw response.
            households = await rest.get_user_households()
            entries = households.get("household") or households.get("households") or []
            if not entries:
                print("No households in the response.")
                return

            household_id = entries[0].get("household_id")
            if not household_id:
                print("The first household has no id.")
                return
            response = await rest.get_schedules(household_id)
            containers = response.household_schedules

            if not containers:
                print("No schedules.")
                return

            for container in containers:
                print(f"\nContainer {container.household_schedule_id}:")

                # The container keeps its schedules as the server sent
                # them; HouseholdSchedule reads one.
                for schedule in map(HouseholdSchedule.from_json, container.schedules):
                    options = schedule.options
                    # The days live on `start`, a ScheduleTime of
                    # (day, hour, min) -- not on the options directly.
                    days = ", ".join(
                        _WIRE_DAYS[d] if isinstance(d, int) and 0 <= d < 7 else str(d)
                        for d in (options.start.day if options.start else None) or []
                    )
                    state = "on " if options.enabled else "off"
                    print(
                        f"  [{state}] {schedule.schedule_id}  "
                        f"{options.name or '(unnamed)'}  days={days or '-'}"
                    )

            if not disable_id:
                print("\nRead-only. Pass --disable ID to turn one off.")
                return

            # FULL REPLACE. Every schedule in the container goes back,
            # with one field changed on one of them. Sending only the
            # changed schedule deletes the rest.
            for container in containers:
                schedules = [HouseholdSchedule.from_json(s) for s in container.schedules]
                if not container.household_schedule_id or not any(
                    s.schedule_id == disable_id for s in schedules
                ):
                    continue

                # The models are frozen: a changed schedule is a new one.
                schedules = [
                    dataclasses.replace(
                        s, options=dataclasses.replace(s.options, enabled=False)
                    )
                    if s.schedule_id == disable_id
                    else s
                    for s in schedules
                ]
                print(f"\nDisabling {disable_id}")

                await rest.update_schedules(
                    household_id,
                    container.household_schedule_id,
                    schedules,
                )
                print(f"Sent {len(schedules)} schedule(s) back -- all of them.")
                return

            print(f"\nNo schedule with id {disable_id}.")

        finally:
            await account.close()


if __name__ == "__main__":
    asyncio.run(main())
