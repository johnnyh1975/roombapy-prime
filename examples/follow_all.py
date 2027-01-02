"""Following all robots of a home at once, and what is wrong with one that stops.

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    python examples/follow_all.py

Runs until interrupted, and only reads. Classic robots need the extra `roombapy-prime[local]`.
"""

import asyncio
import os
import sys

from roombapy_prime import RobotReport, RoombaError, open_home


def shown(report: RobotReport) -> str:
    name = report.robot.name
    if report.state is None:  # it cannot be reached; the library goes on trying
        return f"{name}: {report.error}"
    text = f"{name}: {report.state.battery_percent} %, {report.state.activity or 'unknown'}"
    if report.is_online is False:
        text += " (offline, its last state)"
    status = report.state.mission
    if status is not None and status.error_code:
        text += f", error {status.error_code}"
        if status.error_text is not None:
            text += f": {status.error_text.for_robot(name)}"
    return text


async def main() -> None:
    username = os.environ.get("ROOMBAPY_PRIME_USERNAME")
    password = os.environ.get("ROOMBAPY_PRIME_PASSWORD")
    country_code = os.environ.get("ROOMBAPY_PRIME_COUNTRY", "US")
    if not username or not password:
        print("Set ROOMBAPY_PRIME_USERNAME and ROOMBAPY_PRIME_PASSWORD first.", file=sys.stderr)
        sys.exit(1)

    async with open_home(username, password, country_code) as home:
        await home.discover_local()  # the Classic ones, on the local network
        async for report in home.watch_current_states():
            print(shown(report))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except RoombaError as err:
        sys.exit(str(err))
