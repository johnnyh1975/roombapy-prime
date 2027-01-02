"""A Classic robot on the local network, without an iRobot account.

    pip install "roombapy-prime[local]>=1.3.0b2"
    export ROOMBA_ADDRESS=192.0.2.20
    export ROOMBA_BLID=0123456789ABCDEF
    export ROOMBA_PASSWORD=:1:1234567890:abcdefgh
    python examples/classic_local.py

"A robot without an account" in docs/protocol/home.md says where the id and the
password come from. It only reads.
"""

import asyncio
import os
import sys

from roombapy_prime import RoombaError, open_home


async def main() -> None:
    address = os.environ.get("ROOMBA_ADDRESS")
    blid = os.environ.get("ROOMBA_BLID")
    password = os.environ.get("ROOMBA_PASSWORD")
    if not address or not blid or not password:
        print("Set ROOMBA_ADDRESS, ROOMBA_BLID and ROOMBA_PASSWORD first.", file=sys.stderr)
        sys.exit(1)

    async with open_home() as home:
        try:
            robot = await home.add_local(address, blid=blid, password=password)
            state = await robot.get_current_state()
        except RoombaError as err:
            # Another program may hold the robot's only local connection.
            print(f"The robot did not answer ({err.reason}): {err}", file=sys.stderr)
            sys.exit(1)
        print(f"{robot.name} ({robot.sku}): {state.battery_percent} %, {state.activity or 'unknown'}")


if __name__ == "__main__":
    asyncio.run(main())
