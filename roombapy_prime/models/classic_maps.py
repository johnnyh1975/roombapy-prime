"""Maps of a Classic robot: `ClassicRestClient.list_maps()`.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#read-the-maps-of-a-classic-robot"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ._shape import _as_dict, _as_list

__all__ = ["ClassicMap", "ClassicRoom"]


@dataclass(frozen=True)
class ClassicRoom:
    """A room or a zone of a `ClassicMap`. `region_type` is the kind of room,
    such as "living_room"; for the ids to clean see roombapy."""

    region_id: str = ""
    name: str | None = None
    region_type: str | None = None

    @classmethod
    def from_json(cls, data: Any) -> ClassicRoom:
        if not isinstance(data, dict):
            return cls()
        region_id = data.get("id")
        return cls(
            region_id="" if region_id is None else str(region_id),
            name=data.get("name"),
            region_type=data.get("region_type"),
        )


@dataclass(frozen=True)
class ClassicMap:
    """A map of a Classic robot (`pmap`), with its rooms and zones.

    `map_version` is the version in use, for `get_pmap_umf()`. `raw` is the
    whole answer about this map.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#fields-of-a-classic-map"""

    map_id: str | None = None
    map_version: str | None = None
    name: str | None = None
    rooms: list[ClassicRoom] = field(default_factory=list)
    zones: list[ClassicRoom] = field(default_factory=list)
    visible: bool | None = None
    state: str | None = None
    create_time: int | None = None
    learning_percentage: int | None = None
    user_orientation_rad: float | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_json(cls, data: Any) -> ClassicMap:
        if not isinstance(data, dict):
            return cls()
        details = _as_dict(data.get("active_pmapv_details"))
        header = _as_dict(details.get("map_header"))
        return cls(
            map_id=data.get("pmap_id"),
            map_version=data.get("active_pmapv_id"),
            name=header.get("name"),
            rooms=_rooms(details.get("regions")),
            zones=_rooms(details.get("zones")),
            visible=data.get("visible"),
            state=data.get("state"),
            create_time=data.get("create_time"),
            learning_percentage=header.get("learning_percentage"),
            user_orientation_rad=header.get("user_orientation_rad"),
            raw=data,
        )


def _rooms(value: Any) -> list[ClassicRoom]:
    return [ClassicRoom.from_json(entry) for entry in _as_list(value) if isinstance(entry, dict)]
