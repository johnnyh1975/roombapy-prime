"""Maps of a Classic robot: `ClassicRestClient.list_maps()`.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#read-the-maps-of-a-classic-robot"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ._shape import _as_dict, _as_list, _first

__all__ = ["ClassicMap", "ClassicRoom"]


@dataclass(frozen=True)
class ClassicRoom:
    """A room or a zone of a `ClassicMap`. `region_type` is the kind of room,
    such as "living_room"; for the ids to clean see roombapy."""

    region_id: str | None = None
    name: str | None = None
    region_type: str | None = None

    @classmethod
    def from_json(cls, data: Any) -> ClassicRoom:
        if not isinstance(data, dict):
            return cls()
        # Which of them an account gets differs. A `zone_id` beside another one can be 0, and is
        # not the number that the robot knows (Roomba+).
        region_id = _first(data, "region_id", "id", "zone_id")
        return cls(
            region_id=None if region_id is None else str(region_id),
            name=data.get("name"),
            region_type=_first(data, "region_type", "zone_type"),
        )


@dataclass(frozen=True)
class ClassicMap:
    """A map of a Classic robot (`pmap`), with its rooms and zones.

    `map_version` is the version to use, in a command as well as for
    `get_pmap_umf()`: the last one a user made. The robot saves its own after
    a mission, and the cloud can make that the active one; a command for rooms
    fails with it. `raw` is the whole answer about this map.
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
    #: The version the cloud calls active; it can be one the robot made.
    active_map_version: str | None = None
    #: The last version a user made, by drawing or naming rooms.
    user_map_version: str | None = None
    #: The last version the robot saved itself.
    robot_map_version: str | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_json(cls, data: Any) -> ClassicMap:
        if not isinstance(data, dict):
            return cls()
        details = _as_dict(data.get("active_pmapv_details"))
        header = _as_dict(details.get("map_header"))
        version = _as_dict(details.get("active_pmapv"))
        return cls(
            map_id=data.get("pmap_id"),
            map_version=_version_to_use(data, version),
            name=header.get("name"),
            rooms=_rooms(details.get("regions")),
            zones=_rooms(details.get("zones")),
            visible=data.get("visible"),
            state=data.get("state"),
            create_time=data.get("create_time"),
            learning_percentage=header.get("learning_percentage"),
            user_orientation_rad=header.get("user_orientation_rad"),
            active_map_version=_active_version(data, version),
            user_map_version=_user_version(data, version),
            robot_map_version=data.get("robot_pmapv_id"),
            raw=data,
        )


def _active_version(data: dict[str, Any], version: dict[str, Any]) -> str | None:
    return version.get("pmapv_id") or data.get("active_pmapv_id")


def _user_version(data: dict[str, Any], version: dict[str, Any]) -> str | None:
    return data.get("user_pmapv_id") or version.get("last_user_pmapv_id")


def _version_to_use(data: dict[str, Any], version: dict[str, Any]) -> str | None:
    """The active version unless the robot made it, else the user's."""
    active = _active_version(data, version)
    if active and not _robot_made(data, version):
        return active
    return _user_version(data, version) or active


def version_of_the_user(one: ClassicMap) -> str | None:
    """`map_version`, and None where only one that the robot made is known."""
    version = _as_dict(_as_dict(one.raw.get("active_pmapv_details")).get("active_pmapv"))
    if one.map_version == one.user_map_version or not _robot_made(one.raw, version):
        return one.map_version
    return None


def _robot_made(data: dict[str, Any], version: dict[str, Any]) -> bool:
    """"cloud" as the maker of the robot's own version is the robot's upload, processed by
    the cloud: the rooms a user drew are not on it."""
    maker = version.get("creator")
    return maker == "robot" or (
        maker == "cloud" and _active_version(data, version) == data.get("robot_pmapv_id"))


def _rooms(value: Any) -> list[ClassicRoom]:
    return [ClassicRoom.from_json(entry) for entry in _as_list(value) if isinstance(entry, dict)]
