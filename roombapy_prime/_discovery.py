"""Robots that answer on the local network, through roombapy's search.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md#find-robots-on-your-network
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ._classic_local import check_address, need_roombapy
from ._commands import check_wait
from ._mqtt_connection import _DebugOnlyLogger
from .auth import RobotLoginEntry
from .errors import InvalidArgumentError
from .mqtt_client import ShadowConnectionError
from .robots import RobotKind, kind_of

if TYPE_CHECKING:
    from roombapy import RoombaInfo

#: roombapy writes each answer to its log, with the whole id and the hardware address.
_ROOMBAPY_LOG = _DebugOnlyLogger(logging.getLogger("roombapy.discovery"))

#: How long one round listens. Each asks again: a question or an answer can get lost.
_ROUND = 1.0


@dataclass(frozen=True)
class DiscoveredRobot:
    """A robot that answered on the local network."""

    #: Its id, for `home.add_local()`.
    blid: str = field(repr=False)
    address: str
    name: str | None
    sku: str | None
    software_version: str | None
    kind: RobotKind


def _found(info: RoombaInfo) -> DiscoveredRobot:
    entry = RobotLoginEntry.from_json({"id": info.blid, "sku": info.sku, "cap": info.capabilities})
    return DiscoveredRobot(
        blid=info.blid, address=info.ip, name=info.robot_name or None, sku=info.sku or None,
        software_version=info.firmware or None, kind=kind_of(entry))


async def discover_robots(address: str | None = None, *, wait: float = 5.0) -> list[DiscoveredRobot]:
    """The robots that answer on the local network within `wait` seconds, by name. It needs no
    account and no password, and ends no connection. With an `address` only the robot there is
    asked, also one in another network that lets the question through.

    Raises ShadowConnectionError when the search cannot start, and ImportError without the
    extra `roombapy-prime[local]`.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md#find-robots-on-your-network"""
    found = await search(wait, lambda _found: False, address)
    return sorted(found.values(), key=lambda one: (one.name or "", one.address))


async def search(
    wait: float, enough: Callable[[Mapping[str, DiscoveredRobot]], bool], address: str | None = None,
) -> dict[str, DiscoveredRobot]:
    """The robots that answer, by their id in small letters, until `enough` or the time is over."""
    if wait is None:
        raise InvalidArgumentError("wait takes seconds, such as wait=5")
    check_wait(wait)
    if address is not None:
        check_address(address)
    need_roombapy()
    from roombapy import RoombaConnectionError, RoombaDiscovery

    found: dict[str, DiscoveredRobot] = {}
    end = time.monotonic() + wait
    try:
        async with RoombaDiscovery() as discovery:
            discovery.log = _ROOMBAPY_LOG
            while (left := end - time.monotonic()) > 0 and not enough(found):
                if address is None:
                    answers = await discovery.get_all(min(left, _ROUND))
                else:
                    one = await discovery.get(address, min(left, _ROUND))
                    answers = set() if one is None else {one}
                found |= {info.blid.casefold(): _found(info) for info in answers if info.ip}
                if address is not None and found:
                    break
        # The port is free only after the event loop went round once.
        await asyncio.sleep(0)
    except RoombaConnectionError as err:
        raise ShadowConnectionError(f"{err}. Check the address.") from err
    except OSError as err:
        raise ShadowConnectionError(
            "The search for robots could not start: there is no network, or another program is "
            f"searching at the moment and holds UDP port 5678 ({err.strerror or err}). Try again, "
            "or give the robot's address yourself.") from err
    return found
