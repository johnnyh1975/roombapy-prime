"""The floor plan of a robot as a picture: one SVG file for each of its maps.

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    export ROOMBAPY_PRIME_ROBOT=Downstairs  # when the account has several robots
    python examples/floor_plan.py           # lists the maps
    python examples/floor_plan.py plans     # writes plans/<name of the map>.svg

For every robot that keeps maps. It only reads, and needs no connection to the robot.
"""

import asyncio
import os
import re
import sys
from html import escape
from pathlib import Path

from roombapy_prime import RestError, RoombaError, SmartRobot, open_home
from roombapy_prime.models import FloorPlan

_COLOURS = ("#cfe8ef", "#f6dcc4", "#d9ead3", "#eadcf0", "#fbe7a1", "#d5dbe8")
_MARGIN = 0.2  # metres


def svg(plan: FloorPlan) -> str:
    """The rooms with their names, in metres. Images count downwards and plans upwards."""
    corners = [corner for room in plan.rooms for corner in room.corners]
    left, right = min(x for x, _ in corners), max(x for x, _ in corners)
    low, top = min(y for _, y in corners), max(y for _, y in corners)
    box = (left - _MARGIN, -top - _MARGIN, right - left + 2 * _MARGIN, top - low + 2 * _MARGIN)
    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{" ".join(f"{n:.2f}" for n in box)}">']
    for number, room in enumerate(plan.rooms):
        points = " ".join(f"{x:.2f},{-y:.2f}" for x, y in room.corners)
        lines.append(f'<polygon points="{points}" fill="{_COLOURS[number % len(_COLOURS)]}" '
                     'stroke="#555" stroke-width="0.03"/>')
        x = sum(x for x, _ in room.corners) / len(room.corners)
        y = sum(y for _, y in room.corners) / len(room.corners)
        lines.append(f'<text x="{x:.2f}" y="{-y:.2f}" font-size="0.3" text-anchor="middle">'
                     f"{escape(room.name or room.room_id)}</text>")
    return "\n".join([*lines, "</svg>\n"])


async def main() -> None:
    username = os.environ.get("ROOMBAPY_PRIME_USERNAME")
    password = os.environ.get("ROOMBAPY_PRIME_PASSWORD")
    country_code = os.environ.get("ROOMBAPY_PRIME_COUNTRY", "US")
    if not username or not password:
        print("Set ROOMBAPY_PRIME_USERNAME and ROOMBAPY_PRIME_PASSWORD first.", file=sys.stderr)
        sys.exit(1)
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else None

    async with open_home(username, password, country_code) as home:
        # The robot to use, by name or id: ROOMBAPY_PRIME_ROBOT, or the account's only one.
        robot = home.robot(os.environ.get("ROOMBAPY_PRIME_ROBOT"), SmartRobot)
        for one in await robot.list_maps():
            name = one.name or one.map_id
            print(f"{name}: {', '.join(room.name or room.room_id for room in one.rooms)}")
            if folder is None or one.version is None:
                continue
            try:
                plan = await robot.get_floor_plan(one)
            except RestError as err:
                print(f"  no floor plan: {err}")
                continue
            if plan.rooms:
                file = folder / (re.sub(r"[^\w-]+", "_", name) + ".svg")
                folder.mkdir(parents=True, exist_ok=True)
                file.write_text(svg(plan), encoding="utf-8")
                print(f"  wrote {file}")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except RoombaError as err:
        sys.exit(str(err))
