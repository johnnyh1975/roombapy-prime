"""Commands that change a map, for `rest.edit_map_checked()`.

Use the classes that end in `V1`: only they are sent, by the app and by this
library. The others are a second form that nothing sends; they stay because
the public API does not lose names within 1.x.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#edit-commands"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from enum import IntEnum, StrEnum

from .enums_common import FurnitureType, RoomCategory, RoomType
from .geometry import LineString, Polygon, Position


class MapEditingError(IntEnum):
    """Why a map edit was refused. The names are from the app.

    `..._NOT_FOUND`: read the map again. `INVALID_...`: correct the request.
    `EDIT_APPLIED_MAP_NOT_READY`: wait and read the map, do not repeat the edit.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#answer-to-an-edit"""

    UNEXPECTED_RESPONSE = 0
    INVALID_ROOM_SPLIT = 1
    UNEXPECTED_ROOM_TYPE = 2
    INVALID_VIRTUAL_WALL = 3
    INVALID_PERMANENT_AREA = 4
    KEEP_OUT_ZONE_NOT_FOUND = 5
    NO_MOP_ZONE_NOT_FOUND = 6
    VIRTUAL_WALL_NOT_FOUND = 7
    NO_AVAILABLE_IDENTIFIER = 8
    CLEAN_ZONE_NOT_FOUND = 9
    FURNITURE_NOT_FOUND = 10
    EMPTY_MODIFY_REQUEST = 11
    EDIT_APPLIED_MAP_NOT_READY = 12


@dataclass(frozen=True)
class MapEditResult:
    """The answer to a map edit.

    `is_partial` means that the edit was made, but there is no address for the new
    map: do not send it again. `raw` is the whole answer.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#answer-to-an-edit"""

    map_url: str | None = field(default=None, repr=False)
    status: Any | None = None
    map_version_id: str | None = None
    map_metadata: Any | None = None
    error_code: int | None = None
    error_message: str | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def is_error(self) -> bool:
        return self.error_code is not None or self.error_message is not None

    @property
    def is_partial(self) -> bool:
        """A new version without an address of the new map. The edit was made."""
        return (
            not self.is_error
            and self.map_version_id is not None
            and self.map_url is None
        )

    @property
    def error(self) -> MapEditingError | None:
        """The name of `error_code`; None when it is not known."""
        if self.error_code is None:
            return None
        try:
            return MapEditingError(self.error_code)
        except ValueError:
            return None

    @classmethod
    def from_json(cls, data: Any) -> MapEditResult:
        from .robot_info import P2MapEditSuccessFallback  # noqa: PLC0415

        if not isinstance(data, dict):
            return cls()

        # Has every field of the partial answer, so it reads both.
        success = P2MapEditSuccessFallback.from_json(data)
        message = data.get("message")
        if message is None:
            container = data.get("Message")
            message = container if isinstance(container, str) else None
        return cls(
            map_url=success.map_url,
            status=success.status,
            map_version_id=success.p2mapv_id,
            map_metadata=success.p2map_metadata,
            error_code=data.get("code"),
            error_message=message,
            raw=dict(data),
        )


class MapEditStatus(StrEnum):
    """The outcomes the app knows for an edit. `MapEditResult.status` stays as it
    was sent."""

    SUCCESS = "success"
    FAIL = "fail"
    CANCEL = "cancel"


class MapVerifyResult(IntEnum):
    """What the app finds when it checks an edit before sending. This library does
    not check."""

    SUCCESS = 0
    AREA_WITHIN_MAP_SMALL = 1
    OUT_MAP = 2
    OVERLAP = 3
    EMPTY = 4
    OVERLAP_WITH_VIRTUAL = 5


class MapEditRejectionReason(StrEnum):
    """Why the app does not send an edit. This library does not check it, so the
    robot may refuse such an edit."""

    OUTSIDE_MAP = "outside_map"
    OVERLAP = "overlap"
    OVERLAP_INVALID_AREA = "overlap_invalid_area"
    OVERLAP_WITH_DOCK = "overlap_with_dock"
    ZONE_TOO_SMALL = "zone_too_small"
    ROOM_TOO_SMALL = "room_too_small"
    THRESHOLD_TOO_SHORT = "threshold_too_short"
    INVALID_ROOM_SHAPE = "invalid_room_shape"
    ROOMS_NOT_ADJACENT = "rooms_not_adjacent"
    LESS_THAN_TWO_ROOMS = "less_than_two_rooms"
    MAP_NOT_READY = "map_not_ready"
from .map_bundle import PolicyZoneFeature

__all__ = [
    "AddCleanZones",
    "AdjustFurnitureV1",
    "CleanZone",
    "DeleteCleanZones",
    "DeletePermanentAreasV1",
    "FloorTypeEntry",
    "Furniture",
    "FurnitureItemV1",
    "KeepOutZone",
    "MapEditCommand",
    "MapEditCommandV1",
    "MapEditRejectionReason",
    "MapEditResult",
    "MapEditStatus",
    "MapEditingError",
    "MapVerifyResult",
    "MergeRooms",
    "MergeRoomsV1",
    "PermanentAreaV1",
    "RenameRoomV1",
    "RevertUserEdits",
    "SetFloorTypes",
    "SetFurniture",
    "SetKeepOutZones",
    "SetPermanentAreasV1",
    "SetRoomMetadata",
    "SetRoomMetadataV1",
    "SetRoomType",
    "SetRoomTypeV1",
    "SetThresholds",
    "SetVirtualWallsV1",
    "SplitRoom",
    "SplitRoomV1",
    "ThresholdEntry",
    "VirtualWallLinearV1",
    "VirtualWallNoMopZoneV1",
    "VirtualWallRectangleV1",
    "VirtualWallV1",
    "policy_zone_to_virtual_wall",
    "policy_zones_to_virtual_walls",
]


@dataclass(frozen=True)
class SetRoomMetadata:
    room_id: str
    name: str | None = None
    room_type: RoomType | None = None

    def to_command_body(self) -> dict[str, Any]:
        metadata: dict[str, Any] = {}
        if self.name is not None:
            metadata["name"] = self.name
        if self.room_type is not None:
            metadata["type_id"] = int(self.room_type)
        return {
            "command": "set_room_metadata",
            "params": {"id": self.room_id, "metadata": metadata},
        }


@dataclass(frozen=True)
class MergeRooms:
    room_ids: list[str]

    def to_command_body(self) -> dict[str, Any]:
        return {"command": "merge_rooms", "params": {"ids": self.room_ids}}


@dataclass(frozen=True)
class SplitRoom:
    room_id: str
    split_line: LineString

    def to_command_body(self) -> dict[str, Any]:
        return {
            "command": "split_room",
            "params": {"id": self.room_id, "split_line": self.split_line.to_geojson()},
        }

    @classmethod
    def from_two_points(cls, room_id: str, from_pos: Position, to_pos: Position) -> SplitRoom:
        return cls(room_id=room_id, split_line=LineString([from_pos, to_pos]))


@dataclass(frozen=True)
class SetRoomType:
    """Replaced by `SetRoomMetadata` in the app."""

    room_id: str
    room_type: RoomType

    def to_command_body(self) -> dict[str, Any]:
        return {
            "command": "set_room_type",
            "params": {"room_id": self.room_id, "type_id": int(self.room_type)},
        }


@dataclass(frozen=True)
class KeepOutZone:
    """A line or a polygon."""

    geometry: LineString | Polygon
    zone_id: str | None = None

    def to_geojson(self) -> dict[str, Any]:
        payload = self.geometry.to_geojson()
        if self.zone_id is not None:
            return {"id": self.zone_id, "geometry": payload}
        return {"geometry": payload}


@dataclass(frozen=True)
class SetKeepOutZones:
    keep_out_zones: list[KeepOutZone] = field(default_factory=list)
    no_mop_zones: list[KeepOutZone] = field(default_factory=list)
    virtual_walls: list[KeepOutZone] = field(default_factory=list)

    def to_command_body(self) -> dict[str, Any]:
        return {
            "command": "set_keep_out_zones",
            "params": {
                "keep_out_zones": [z.to_geojson() for z in self.keep_out_zones],
                "no_mop_zones": [z.to_geojson() for z in self.no_mop_zones],
                "virtual_walls": [z.to_geojson() for z in self.virtual_walls],
            },
        }


@dataclass(frozen=True)
class CleanZone:
    name: str
    geometry: Polygon
    zone_id: str | None = None

    def to_geojson(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"name": self.name, "geometry": self.geometry.to_geojson()}
        if self.zone_id is not None:
            payload["id"] = self.zone_id
        return payload


@dataclass(frozen=True)
class AddCleanZones:
    """Adds zones; one with the id of an existing zone replaces it."""

    zones: list[CleanZone]

    def to_command_body(self) -> dict[str, Any]:
        return {"command": "add_clean_zones", "params": {"zones": [z.to_geojson() for z in self.zones]}}


@dataclass(frozen=True)
class DeleteCleanZones:
    zone_ids: list[str]

    def to_command_body(self) -> dict[str, Any]:
        return {"command": "delete_clean_zones", "params": {"ids": self.zone_ids}}


@dataclass(frozen=True)
class Furniture:
    furniture_type: FurnitureType
    geometry: Polygon
    furniture_id: str | None = None
    user_modified: bool = True

    def to_geojson(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "user_modified": self.user_modified,
            "geometry": self.geometry.to_geojson(),
            "type": self.furniture_type.name.lower(),
        }
        if self.furniture_id is not None:
            payload["id"] = self.furniture_id
        return payload


@dataclass(frozen=True)
class SetFurniture:
    furniture: list[Furniture]

    def to_command_body(self) -> dict[str, Any]:
        return {"command": "set_furniture", "params": {"furniture": [f.to_geojson() for f in self.furniture]}}


@dataclass(frozen=True)
class RevertUserEdits:
    def to_command_body(self) -> dict[str, Any]:
        return {"command": "revert_user_edits", "params": {}}


@dataclass(frozen=True)
class FloorTypeEntry:
    """Either `geometry` or `room_id` must be set, not both; `to_geojson()`
    raises ValueError otherwise."""

    floor_type_id: str
    type_name: str
    name: str
    enabled: bool
    user_modified: bool = True
    geometry: Polygon | None = None
    room_id: str | None = None

    def to_geojson(self) -> dict[str, Any]:
        if (self.geometry is None) == (self.room_id is None):
            msg = "FloorTypeEntry needs exactly one of geometry or room_id"
            raise ValueError(msg)
        payload: dict[str, Any] = {
            "id": self.floor_type_id,
            "type": self.type_name,
            "user_modified": self.user_modified,
            "name": self.name,
            "enabled": self.enabled,
        }
        if self.geometry is not None:
            payload["geometry"] = self.geometry.to_geojson()
        else:
            payload["room_id"] = self.room_id
        return payload


@dataclass(frozen=True)
class SetFloorTypes:
    floor_types: list[FloorTypeEntry]

    def to_command_body(self) -> dict[str, Any]:
        return {
            "command": "set_floor_types",
            "params": {"floor_types": [f.to_geojson() for f in self.floor_types]},
        }


@dataclass(frozen=True)
class ThresholdEntry:
    threshold_id: str
    status: str
    geometry: Polygon

    def to_geojson(self) -> dict[str, Any]:
        return {"id": self.threshold_id, "status": self.status, "geometry": self.geometry.to_geojson()}


@dataclass(frozen=True)
class SetThresholds:
    thresholds: list[ThresholdEntry]

    def to_command_body(self) -> dict[str, Any]:
        return {
            "command": "set_thresholds",
            "params": {"thresholds": [t.to_geojson() for t in self.thresholds]},
        }


MapEditCommand = (
    SetRoomMetadata
    | MergeRooms
    | SplitRoom
    | SetRoomType
    | SetKeepOutZones
    | AddCleanZones
    | DeleteCleanZones
    | SetFurniture
    | RevertUserEdits
    | SetFloorTypes
    | SetThresholds
)


def _flatten_ring(polygon: Polygon) -> list[float]:
    """[x1, y1, x2, y2, ...] of the first four points of the outline. The app
    sends four too; holes are left out."""
    ring = list(polygon.coordinates[0]) if polygon.coordinates else []

    # The command has room for exactly four points.
    ring = ring[:4]

    flat: list[float] = []
    for x, y in ring:
        flat.extend((x, y))
    return flat


@dataclass(frozen=True)
class RenameRoomV1:
    """Renames a room. An older form the app no longer uses; prefer
    `SetRoomMetadataV1`."""

    room_id: str
    name: str

    def to_v1_command_body(self) -> dict[str, Any]:
        return {
            "command": "rename_room",
            "params": {"room_id": self.room_id, "room_name": self.name},
        }


@dataclass(frozen=True)
class SplitRoomV1:
    """Divides a room along a line of points, in metres.

    A robot has done this. Look at the result in the app: whether the border is
    exactly where it was drawn was not measured."""

    room_id: str
    split_points: list[Position]

    def to_v1_command_body(self) -> dict[str, Any]:
        flat: list[float] = []
        for x, y in self.split_points:
            flat.extend((x, y))
        return {
            "command": "split_room",
            "params": {"room_id": self.room_id, "split_points": flat},
        }


@dataclass(frozen=True)
class MergeRoomsV1:
    """Joins rooms. The command is really called `arrange_room`: robots accepted
    it."""

    ids: list[str]

    def to_v1_command_body(self) -> dict[str, Any]:
        return {"command": "arrange_room", "params": {"room_ids": self.ids}}


@dataclass(frozen=True)
class SetRoomTypeV1:
    """Sets the kind of a room. An older form; prefer `SetRoomMetadataV1`."""

    room_id: str
    room_type: RoomType

    def to_v1_command_body(self) -> dict[str, Any]:
        return {
            "command": "set_room_type",
            "params": {"room_id": self.room_id, "type_id": int(self.room_type)},
        }


@dataclass(frozen=True)
class PermanentAreaV1:
    """A cleaning zone with its name, sent as `[id, name, [x1, y1, ...]]`."""

    area_id: str
    name: str
    geometry: Polygon

    def to_json(self) -> list[Any]:
        return [self.area_id, self.name, _flatten_ring(self.geometry)]


@dataclass(frozen=True)
class SetPermanentAreasV1:
    """Sets the cleaning zones. **Send all of them**: in the app, what is left out
    is deleted. A known id with another name renames a zone."""

    areas: list[PermanentAreaV1]

    def to_v1_command_body(self) -> dict[str, Any]:
        return {
            "command": "set_permanent_area",
            "params": {"area_points": [a.to_json() for a in self.areas]},
        }


@dataclass(frozen=True)
class DeletePermanentAreasV1:
    """Deletes cleaning zones by id."""

    area_ids: list[str]

    def to_v1_command_body(self) -> dict[str, Any]:
        return {
            "command": "del_permanent_area",
            "params": {"area_ids": self.area_ids},
        }


@dataclass(frozen=True)
class VirtualWallLinearV1:
    """A virtual wall from one point to another. It is sent as four points: from,
    to, to, from."""

    wall_id: str
    from_pos: Position
    to_pos: Position

    def to_json(self) -> list[Any]:
        fx, fy = self.from_pos
        tx, ty = self.to_pos
        return [self.wall_id, 2, fx, fy, tx, ty, tx, ty, fx, fy]


@dataclass(frozen=True)
class VirtualWallRectangleV1:
    """A keep-out zone with four corners."""

    wall_id: str
    polygon: Polygon

    def to_json(self) -> list[Any]:
        return [self.wall_id, 1, *_flatten_ring(self.polygon)]


@dataclass(frozen=True)
class VirtualWallNoMopZoneV1:
    """A no-mop zone with four corners."""

    wall_id: str
    polygon: Polygon

    def to_json(self) -> list[Any]:
        return [self.wall_id, 6, *_flatten_ring(self.polygon)]


VirtualWallV1 = VirtualWallLinearV1 | VirtualWallRectangleV1 | VirtualWallNoMopZoneV1


def policy_zone_to_virtual_wall(feature: PolicyZoneFeature) -> VirtualWallV1 | None:
    """A zone of the floor plan as the object to send it back, with its
    coordinates unchanged. None for a threshold and for what is not known.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#keep-out-zones"""
    zone_type = feature.properties.zone_type
    geometry = feature.geometry

    if zone_type == "KeepOutZone" and isinstance(geometry, Polygon):
        return VirtualWallRectangleV1(wall_id=feature.feature_id, polygon=geometry)
    if zone_type == "KeepOutZone" and isinstance(geometry, LineString):
        coords = geometry.coordinates
        if len(coords) < 2:
            return None
        return VirtualWallLinearV1(wall_id=feature.feature_id, from_pos=coords[0], to_pos=coords[-1])
    if zone_type == "NoMopZone" and isinstance(geometry, Polygon):
        return VirtualWallNoMopZoneV1(wall_id=feature.feature_id, polygon=geometry)
    return None


def policy_zones_to_virtual_walls(features: list[PolicyZoneFeature]) -> list[VirtualWallV1]:
    """All zones of a floor plan as the list for `SetVirtualWallsV1`, in the same
    order. Thresholds and unknown ones are left out."""
    return [wall for wall in (policy_zone_to_virtual_wall(f) for f in features) if wall is not None]


@dataclass(frozen=True)
class SetVirtualWallsV1:
    """Sets keep-out zones, no-mop zones and virtual walls. **Replaces all of them
    at once: what is left out is deleted.** Read the list first, change it and
    send all of it. A new zone needs an id that is not used yet.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#change-keep-out-zones"""

    walls: list[VirtualWallV1]

    def to_v1_command_body(self) -> dict[str, Any]:
        return {
            "command": "set_virtual_wall",
            "params": {
                # The first element is the number of walls; without it the server answers
                # HTTP 500.
                "virwall": [len(self.walls), *(w.to_json() for w in self.walls)]
            },
        }


@dataclass(frozen=True)
class FurnitureItemV1:
    """A piece of furniture, sent as
    `[id, type, user_modified (0 or 1), x1, y1, ...]`."""

    furniture_id: str
    furniture_type: FurnitureType
    geometry: Polygon
    user_modified: bool = True

    def to_json(self) -> list[Any]:
        return [
            self.furniture_id,
            int(self.furniture_type),
            1 if self.user_modified else 0,
            *_flatten_ring(self.geometry),
        ]


@dataclass(frozen=True)
class AdjustFurnitureV1:
    """Sets the furniture. `package_info` is always `[1, 1]` in the app; its
    meaning is not known."""

    furniture_list: list[FurnitureItemV1]
    package_info: list[int] = field(default_factory=lambda: [1, 1])
    timestamp: int = 0

    def to_v1_command_body(self) -> dict[str, Any]:
        return {
            "command": "adjust_furniture",
            "params": {
                "furniture_list": [f.to_json() for f in self.furniture_list],
                "package": self.package_info,
                "timestamp": self.timestamp,
            },
        }


@dataclass(frozen=True)
class SetRoomMetadataV1:
    """Changes the name or the kind of a room, or both; ValueError when neither is
    given.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#rename-a-room"""

    room_id: str
    name: str | None = None
    room_type: RoomCategory | None = None

    def __post_init__(self) -> None:
        if self.name is None and self.room_type is None:
            raise ValueError(
                "SetRoomMetadataV1 requires at least one of name/room_type to be "
                "set -- the underlying API has no way to express \"change nothing\"."
            )

    def to_v1_command_body(self) -> dict[str, Any]:
        room_metadata: dict[str, Any] = {}
        if self.name is not None:
            room_metadata["name"] = self.name
        if self.room_type is not None:
            room_metadata["type"] = self.room_type.value
        return {
            "command": "set_room_metadata",
            "params": {"room_id": self.room_id, "room_metadata": room_metadata},
        }


MapEditCommandV1 = (
    RenameRoomV1
    | SplitRoomV1
    | MergeRoomsV1
    | SetRoomTypeV1
    | SetRoomMetadataV1
    | SetPermanentAreasV1
    | DeletePermanentAreasV1
    | SetVirtualWallsV1
    | AdjustFurnitureV1
)
