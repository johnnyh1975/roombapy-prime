"""The rooms of a map, and those that a stored cleaning names.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#read-the-schedule"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, NamedTuple

from ._shape import _as_dict, _as_list
from .cleaning_options import CleaningOptions, read_options
from .mission_control import RegionType

__all__ = ["Room"]


@dataclass(frozen=True)
class Room:
    """A room or a zone. An id counts only on its map: room 5 of two maps are two
    rooms, and a map can have a room 5 and a zone 5."""

    room_id: str
    #: None when it was never named in the app. In a schedule or a favorite also when the
    #: account was not there to ask, or has no such room any more.
    name: str | None
    is_zone: bool
    map_id: str
    map_name: str | None


class StoredCleaning(NamedTuple):
    """What a schedule or a favorite cleans."""

    rooms: list[Room] | None = None
    options: list[CleaningOptions] = []
    cleans_all: bool | None = None


#: Ways to name a place other than rooms.
_OTHER_PLACES = ("favorite_id", "id_multipolys", "geom")


def read_cleaning(commands: Iterable[Mapping[str, Any] | None], *, prime: bool) -> StoredCleaning:
    """From the commands as they were sent, None for one that cannot be read. Whatever is in
    doubt makes all of it unknown: half a list of rooms would be a wrong one."""
    rooms: list[Room] = []
    options: list[CleaningOptions] = []
    whole_house = None
    for command in commands:
        regions = command.get("regions") if command is not None else None
        if command is None or not (regions is None or isinstance(regions, list)):
            return StoredCleaning()
        if not regions:
            whole_house = command.get("select_all") is True if prime else (
                command.get("command") == "start" and regions is None
                and not any(command.get(key) for key in _OTHER_PLACES))
            if not whole_house:
                return StoredCleaning()
        for region in _as_list(regions):
            room = _room_in(region, command.get("p2map_id" if prime else "pmap_id"))
            if room is None:
                return StoredCleaning()
            rooms.append(room)
            # What holds for the whole cleaning holds for a room that says nothing else.
            options.append(read_options(
                {**_as_dict(command.get("params")), **_as_dict(region.get("params"))}, prime=prime))
    if whole_house and not rooms:
        return StoredCleaning(cleans_all=True)
    return StoredCleaning(rooms, options, False) if rooms and not whole_house else StoredCleaning()


def _room_in(region: object, map_id: object) -> Room | None:
    if not isinstance(region, dict) or not isinstance(map_id, str) or not map_id:
        return None
    room_id, kind = region.get("region_id"), region.get("type") or RegionType.RID
    if type(room_id) not in (str, int) or room_id == "" or kind not in tuple(RegionType):
        return None
    return Room(str(room_id), None, kind != RegionType.RID, map_id, None)
