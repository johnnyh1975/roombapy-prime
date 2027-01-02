"""The maps of a Prime robot in the form that both kinds share.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#list-maps-and-rooms
"""
from __future__ import annotations

import asyncio

from .models import P2MapData, P2MapVersion, RegionType, RoomMetadataEntry
from .rest import PrimeRestClient
from .robots import RobotMap, Room


async def maps_of(rest: PrimeRestClient, blid: str) -> list[RobotMap]:
    """Two requests for each map, beside the one for their list."""
    maps = [one for one in await rest.list_maps(blid) if one.p2map_id]
    read = await asyncio.gather(*(rest._map_and_rooms(one.p2map_id) for one in maps))
    return [_robot_map(one, *found) for one, found in zip(maps, read, strict=True)]


def _robot_map(
    one: P2MapVersion, details: P2MapData, listed: list[RoomMetadataEntry]
) -> RobotMap:
    rooms = [
        Room(
            room_id=str(room.room_id), name=room.name or None, is_zone=room.region_type == RegionType.ZID,
            map_id=one.p2map_id, map_name=one.name or None)
        for room in listed
    ]
    return RobotMap(
        map_id=one.p2map_id, name=one.name or None, version=details.current_map_version, stored=details,
        rooms=[room for room in rooms if not room.is_zone],
        zones=[room for room in rooms if room.is_zone])
