"""Maps of a Prime robot with their versions and rooms, and answers to edits.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md"""
from __future__ import annotations


from dataclasses import dataclass, field, replace
from typing import Any

from .enums_common import RoomCategory, _enum_or_none
from .mission_control import CommandParams, RegionType

from ._shape import _as_dict, _as_list
__all__ = [
    "P2MapData",
    "P2MapEditPartialSuccess",
    "P2MapEditSuccessFallback",
    "P2MapVersion",
    "ResponseError",
    "RoomMetadataEntry",
    "build_room_name_map",
    "parse_active_map_versions",
    "parse_map_version_region_ids",
    "parse_map_version_regions",
]

@dataclass(frozen=True)
class RoomMetadataEntry:
    """A room or zone as the map lists it. `name` is None when the user gave none.

    `operating_mode_defaults` has the cleaning parameters by mode, with the
    number of the mode as text ("2"). `category` is the kind of room.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#fields-of-a-room"""

    room_id: str = ""
    last_operating_mode: int | None = None
    operating_mode_defaults: dict[str, CommandParams] = field(default_factory=dict)
    region_type: RegionType | str | None = None
    name: str | None = None
    category: RoomCategory | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RoomMetadataEntry:
        if not isinstance(data, dict):
            return cls()
        meta = data.get("room_metadata")
        meta = meta if isinstance(meta, dict) else {}
        defaults_raw = meta.get("operating_mode_defaults")
        defaults_raw = defaults_raw if isinstance(defaults_raw, dict) else {}
        return cls(
            room_id=data.get("room_id", ""),
            last_operating_mode=meta.get("last_operating_mode"),
            operating_mode_defaults={k: CommandParams.from_json(v) for k, v in defaults_raw.items()},
            region_type=_enum_or_none(RegionType, meta.get("region_type")),
            name=meta.get("name"),
            category=_enum_or_none(RoomCategory, meta.get("type")),
        )


def _rooms(value: Any) -> list[RoomMetadataEntry]:
    """The rooms of an answer; entries that are no objects are left out."""
    if not isinstance(value, list):
        return []
    return [RoomMetadataEntry.from_json(r) for r in value if isinstance(r, dict)]


@dataclass(frozen=True)
class P2MapData:
    """One map. Take the version from `current_map_version`: robots differ in
    which of the three fields they fill.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#fields-of-a-map"""

    p2map_id: str | None = None
    entity_type: str | None = None
    active_p2mapv_id: str | None = None
    user_p2mapv_id: str | None = None
    p2mapv_id: str | None = None

    @property
    def map_id(self) -> str | None:
        """`p2map_id`, by the name it has on a `ClassicMap`."""
        return self.p2map_id or None

    @property
    def current_map_version(self) -> str | None:
        """The version to read now: the one the user's edits made, else the active
        one, else `p2mapv_id`."""
        return (
            self.user_p2mapv_id
            or self.active_p2mapv_id
            or self.p2mapv_id
        )
    create_time: Any | None = None
    robot_id: str | None = field(default=None, repr=False)
    sku: str | None = None
    last_p2mapv_ts: Any | None = None
    state: Any | None = None
    visible: bool | None = None
    name: str | None = None
    user_orientation_rad: float | None = None
    rooms_metadata: list[RoomMetadataEntry] = field(default_factory=list)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> P2MapData:
        if not isinstance(data, dict):
            return cls()
        return cls(
            p2map_id=data.get("p2map_id"),
            entity_type=data.get("entity_type"),
            active_p2mapv_id=data.get("active_p2mapv_id"),
            user_p2mapv_id=data.get("user_p2mapv_id"),
            p2mapv_id=data.get("p2mapv_id"),
            create_time=data.get("create_time"),
            robot_id=data.get("robot_id"),
            sku=data.get("sku"),
            last_p2mapv_ts=data.get("last_p2mapv_ts"),
            state=data.get("state"),
            visible=data.get("visible"),
            name=data.get("name"),
            user_orientation_rad=data.get("user_orientation_rad"),
            rooms_metadata=_rooms(data.get("rooms_metadata")),
        )


@dataclass(frozen=True)
class P2MapEditPartialSuccess:
    """The answer to an edit without an address of the new map. Read by
    `MapEditResult`, which tells the kinds of answers apart."""

    status: Any | None = None
    p2mapv_id: str | None = None
    p2map_metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> P2MapEditPartialSuccess:
        if not isinstance(data, dict):
            return cls()
        return cls(
            status=data.get("status"),
            p2mapv_id=data.get("p2mapv_id"),
            p2map_metadata=_as_dict(data.get("p2map_metadata")),
        )


@dataclass(frozen=True)
class P2MapEditSuccessFallback:
    """The answer to an edit with the address of the new map. Read by
    `MapEditResult`."""

    status: Any | None = None
    map_url: str | None = field(default=None, repr=False)
    p2mapv_id: str | None = None
    p2map_metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> P2MapEditSuccessFallback:
        if not isinstance(data, dict):
            return cls()
        return cls(
            status=data.get("status"),
            map_url=data.get("map_url"),
            p2mapv_id=data.get("p2mapv_id"),
            p2map_metadata=_as_dict(data.get("p2map_metadata")),
        )


@dataclass(frozen=True)
class ResponseError:
    """An error as the cloud writes it: `code` and `message`. RestError does not
    use it; it keeps the text of the answer."""

    code: Any | None = None
    message: str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ResponseError:
        if not isinstance(data, dict):
            return cls()
        return cls(code=data.get("code"), message=data.get("message"))

    @classmethod
    def from_error_container(cls, data: dict[str, Any]) -> ResponseError | None:
        """Reads `{"error": {...}}`."""
        inner = data.get("error")
        return cls.from_json(inner) if isinstance(inner, dict) else None

    @classmethod
    def message_from_message_container(cls, data: dict[str, Any]) -> str | None:
        """Reads `{"Message": "..."}`, with a capital M."""
        return data.get("Message")


@dataclass(frozen=True)
class P2MapVersion:
    """A map in the list of a robot's maps. The fields are those of `P2MapData`.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#fields-of-a-map"""

    p2map_id: str = ""
    entity_type: str | None = None
    create_time: int | None = None
    robot_id: str | None = field(default=None, repr=False)
    sku: str | None = None
    active_p2mapv_id: str | None = None
    last_p2mapv_ts: int | None = None
    state: str | None = None
    visible: bool | None = None
    name: str | None = None
    rooms_metadata: list[RoomMetadataEntry] = field(default_factory=list)
    user_orientation_rad: float | None = None

    @property
    def map_id(self) -> str | None:
        """`p2map_id`, by the name it has on a `ClassicMap`."""
        return self.p2map_id or None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> P2MapVersion:
        if not isinstance(data, dict):
            return cls()
        return cls(
            user_orientation_rad=data.get("user_orientation_rad"),
            p2map_id=data.get("p2map_id", ""),
            entity_type=data.get("entity_type"),
            create_time=data.get("create_time"),
            robot_id=data.get("robot_id"),
            sku=data.get("sku"),
            active_p2mapv_id=data.get("active_p2mapv_id"),
            last_p2mapv_ts=data.get("last_p2mapv_ts"),
            state=data.get("state"),
            visible=data.get("visible"),
            name=data.get("name"),
            rooms_metadata=_rooms(data.get("rooms_metadata")),
        )


def parse_map_version_regions(data: dict[str, Any] | None) -> dict[str, str]:
    """{id: name} of the rooms and zones in a map version. Those without a name
    are left out; `parse_map_version_region_ids()` has all."""
    details = _as_dict(data).get("geojson_details")
    if not isinstance(details, dict):
        return {}

    names: dict[str, str] = {}
    for region in _as_list(details.get("regions")):
        if not isinstance(region, dict):
            continue
        region_id = region.get("id")
        name = region.get("name")
        if region_id and name:
            names[str(region_id)] = str(name)
    return names


def parse_map_version_region_ids(data: dict[str, Any] | None) -> list[str]:
    """The id of every room and zone in a map version, named or not, in the order
    of the answer and each once."""
    details = _as_dict(data).get("geojson_details")
    if not isinstance(details, dict):
        return []
    ids: list[str] = []
    seen: set[str] = set()
    for region in _as_list(details.get("regions")):
        if not isinstance(region, dict):
            continue
        region_id = region.get("id")
        if region_id is None:
            continue
        key = str(region_id)
        if key not in seen:
            seen.add(key)
            ids.append(key)
    return ids


def rooms_of_map(details: P2MapData, document: dict[str, Any] | None) -> list[RoomMetadataEntry]:
    """The rooms and zones a map has now, from its two sources. `rest.get_map_rooms()` asks
    for both.

    The document of the version lists the rooms there are and no zones. So a room that
    only `rooms_metadata` has is gone, merged with another one for example, and one that
    only the document has is a room. Where both have a name, the document's counts."""
    current = set(parse_map_version_region_ids(document))
    if not current:
        return list(details.rooms_metadata)
    names = parse_map_version_regions(document)
    result: list[RoomMetadataEntry] = []
    for entry in details.rooms_metadata:
        room_id = str(entry.room_id)
        # Zones have their own numbers: zone 5 is not room 5.
        if entry.region_type is not RegionType.RID:
            result.append(entry)
        elif room_id in current:
            result.append(replace(entry, name=names.get(room_id) or entry.name))
            current.discard(room_id)
    result.extend(
        RoomMetadataEntry(room_id=room_id, name=names.get(room_id), region_type=RegionType.RID)
        for room_id in parse_map_version_region_ids(document) if room_id in current
    )
    return result


def parse_active_map_versions(data: list[dict[str, Any]] | None) -> list[P2MapVersion]:
    """The answer of `get_active_map_versions()` as objects. `rest.list_maps()`
    does both."""
    if not data:
        return []
    if not isinstance(data, list):
        return []
    return [P2MapVersion.from_json(entry) for entry in data if isinstance(entry, dict)]


def build_room_name_map(map_versions: list[P2MapVersion], blid: str | None = None) -> dict[str, str]:
    """{room id: name} over several maps; rooms without a name are left out.

    Room ids only count within one map: with several, a later map version wins
    where ids are the same. `blid` keeps only the maps of that robot."""
    relevant = (
        [v for v in map_versions if v.robot_id == blid] if blid is not None else map_versions
    )
    ordered = sorted(relevant, key=lambda v: v.last_p2mapv_ts or 0)
    result: dict[str, str] = {}
    for version in ordered:
        for room in version.rooms_metadata:
            if room.name:
                result[room.room_id] = room.name
    return result
