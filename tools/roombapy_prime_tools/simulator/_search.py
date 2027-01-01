"""The search for robots on the local network, which a simulated home answers itself.

In place of roombapy's RoombaDiscovery, for this process only. No message leaves the
computer: the real one would ask the real network."""
from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any, Self
from unittest.mock import patch

if TYPE_CHECKING:
    from roombapy import RoombaInfo

    from .home import SimulatedHome

#: How long a robot takes to answer. Made up.
_ANSWER = 0.05


def _answers(home: SimulatedHome) -> list[RoombaInfo]:
    """Those of the robots that are there. The keys are those roombapy reads."""
    from roombapy import RoombaInfo

    return [
        RoombaInfo.from_dict({
            "hostname": f"iRobot-{robot.blid}", "robotname": robot.name, "sku": robot.profile.sku,
            "sw": str(robot.profile.firmware), "ip": home.addresses[robot.blid],
            "mac": "aa:bb:cc:" + ":".join(robot.blid[-6:][at:at + 2] for at in (0, 2, 4)),
            "cap": robot.state.get("cap") or {},
        })
        for robot in home.robots if robot.blid in home.addresses and not robot.offline
    ]


@contextlib.contextmanager
def answered_by(home: SimulatedHome) -> Iterator[None]:
    """Within it, RoombaDiscovery finds the Classic robots of this home and no others."""
    try:
        import roombapy
    except ImportError:  # Then nobody can search either.
        yield
        return

    class Discovery:
        def __init__(self, **_options: Any) -> None: ...

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_error: object) -> None: ...

        aclose = __aexit__

        async def get_all(self, timeout: float = 5.0) -> set[RoombaInfo]:
            await asyncio.sleep(timeout)
            return set(_answers(home)) if timeout >= _ANSWER else set()

        async def get(self, ip: str, timeout: float = 5.0) -> RoombaInfo | None:
            for one in _answers(home):
                if one.ip == ip and timeout >= _ANSWER:
                    await asyncio.sleep(_ANSWER)
                    return one
            await asyncio.sleep(timeout)
            return None

    with patch.object(roombapy, "RoombaDiscovery", Discovery):
        yield
