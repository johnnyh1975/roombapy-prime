"""Map metadata and versions (p2maps), map edit answers, room names.

Part of roombapy_prime.models; split out of robot_info.py (1.0)."""
from __future__ import annotations


from dataclasses import dataclass, field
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
    """Confirmed (real live response): room_id + room_metadata with
    last_operating_mode, operating_mode_defaults (dict, keys =
    operating-mode ID as a string like "512"/"32"/"2", values
    CommandParams-shaped), region_type, optional name (only set for
    some rooms, e.g. "Bathroom").

    category (NEW -- see verify_map_edit.py's own room-category test):
    the READ-side counterpart of SetRoomMetadataV1's own write-side
    room_metadata.type field (RoomCategory, enums_common.py) -- same
    key name ("type"), same enum, confirmed by construction since
    SetRoomMetadataV1's own docstring establishes this is the current
    app's room-edit path (read and write sides agreeing, same pattern
    already seen elsewhere in this project, e.g. set_map_name()/
    P2MapData.name). Added specifically so a category-change test can
    capture the ORIGINAL value before changing it, the same
    capture-then-revert safety pattern already used for room renaming."""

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
    """The rooms of a map answer: only the entries that are objects, and
    none for a value that is no list."""
    if not isinstance(value, list):
        return []
    return [RoomMetadataEntry.from_json(r) for r in value if isinstance(r, dict)]


@dataclass(frozen=True)
class P2MapData:
    """The confirmed response shape for
    get_map_metadata() (GET /v1/p2maps/{p2mapId}), previously entirely
    unmodeled ("P2MapMetadata's real fields weren't captured in the
    analysis session"). CONFIRMED via P2MapData$$serializer's
    <clinit>: p2map_id, active_p2mapv_id, create_time,
    last_p2mapv_ts, state, visible, name, user_orientation_rad -- the
    last two match set_map_name()/set_map_orientation()'s own
    confirmed write-side field names exactly, confirming this is
    genuinely the same map-settings concept, read and write sides
    agreeing.

    A real live response (chairstacker,
    --dump-config) showed this endpoint's actual response includes
    MORE fields than the bytecode-confirmed 8 above -- entity_type,
    robot_id, sku, and (most notably) a full rooms_metadata list,
    identical in shape to get_active_map_versions()'s own
    P2MapVersion.rooms_metadata (same RoomMetadataEntry reused here).
    In fact this real response is now confirmed to be structurally
    identical to a single P2MapVersion entry, plus user_orientation_rad
    (which did NOT appear in this particular capture either --
    consistent with it simply being omitted when unset, not evidence
    against the bytecode-confirmed field existing). Kept as a
    separate class from P2MapVersion rather than merged, since the
    bytecode evidence for user_orientation_rad specifically belongs to
    P2MapData's own serializer, not P2MapVersion's."""

    p2map_id: str | None = None
    entity_type: str | None = None
    active_p2mapv_id: str | None = None
    #: THE SAME QUESTION, TWO OTHER SPELLINGS.
    #:
    #: `active_p2mapv_id` comes from the class's own <clinit>, and some
    #: robots simply do not send it: @chairstacker's G185020 reports
    #: `p2mapv_id` and `user_p2mapv_id` and no `active_` field at all.
    #: A caller asking for "the current version" then got None and
    #: fetched whatever the server serves by default -- which is how a
    #: zone created that morning was missing from a bundle read that
    #: afternoon, while the version carrying it sat in the same
    #: response.
    user_p2mapv_id: str | None = None
    p2mapv_id: str | None = None

    @property
    def current_map_version(self) -> str | None:
        """Whichever field this robot uses to name its current version.

        `user_p2mapv_id` first: it is the version the USER's edits
        produced, which is what a caller asking for "the map as it is
        now" means. `active_p2mapv_id` next, then the bare
        `p2mapv_id` -- taking the last only because a robot that sends
        just that one has nothing else to offer.
        """
        return (
            self.user_p2mapv_id
            or self.active_p2mapv_id
            or self.p2mapv_id
        )
    create_time: Any | None = None
    robot_id: str | None = None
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
    """CONFIRMED via
    P2MapEditPartialSuccess$$serializer: status, p2mapv_id,
    p2map_metadata -- one of (at least) three response shapes edit_map()
    might get back, alongside P2MapEditSuccessFallback and P2MapError.
    Which one actually comes back for a given request, and what
    "status" values select each, is still NOT confirmed -- no capture
    contains a real edit response of any shape.

    THEY ARE NO LONGER LEFT TO THE CALLER TO GUESS BETWEEN.
    `MapEditResult` (models/map_editing.py) discriminates on the fields
    present and delegates the parsing here, and
    `PrimeRobot.edit_map_checked()` returns it.

    WHAT WAS WRONG WAS NOT THAT NOBODY CALLED THIS. A protocol library
    models more of the wire than any one consumer reads, and a shape
    class waiting for its caller is doing its job. The defect was that
    `MapEditResult` first parsed these same four fields AGAIN -- two
    parsing sites for one payload, which is the shape that let
    `pad_category` stay a string for months.

    edit_map() still returns raw JSON on purpose, so a first real
    response can be inspected whole."""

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
    """CONFIRMED via
    P2MapEditSuccessFallback$$serializer: status, map_url, p2mapv_id,
    p2map_metadata -- see P2MapEditPartialSuccess's docstring for the
    same "which shape actually comes back" caveat. The extra `map_url`
    field here (vs. P2MapEditPartialSuccess lacking it) suggests this
    variant may be used when a fresh map bundle needs to be
    (re-)downloaded after the edit, but that's an inference, not
    confirmed."""

    status: Any | None = None
    map_url: str | None = None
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
    """CONFIRMED via ResponseError$$serializer (data/
    restservices/utils) AND the essentially identical P2MapError
    (irobotdata/maps/.../responses) -- both share the same two fields
    (code, message) plus the same two wrapper shapes:
    ErrorContainer ({"error": {...this shape...}}) and
    MessageContainer ({"Message": "..."} -- capital M, confirmed
    exactly as-is, not a typo). This generic error shape appears to be
    used across multiple REST areas (both a `data.restservices.utils`
    version and a map-editing-specific `P2MapError` version exist,
    field-for-field identical) -- modeled once here rather than
    duplicated. Not currently wired into RestError's own parsing
    (RestError just keeps the raw response text) -- available for
    callers who want to attempt parsing a REST error body themselves."""

    code: Any | None = None
    message: str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ResponseError:
        if not isinstance(data, dict):
            return cls()
        return cls(code=data.get("code"), message=data.get("message"))

    @classmethod
    def from_error_container(cls, data: dict[str, Any]) -> ResponseError | None:
        """For the {"error": {...}} wrapper shape."""
        inner = data.get("error")
        return cls.from_json(inner) if isinstance(inner, dict) else None

    @classmethod
    def message_from_message_container(cls, data: dict[str, Any]) -> str | None:
        """For the {"Message": "..."} wrapper shape -- capital M,
        confirmed exactly as-is via MessageContainer$$serializer."""
        return data.get("Message")


@dataclass(frozen=True)
class P2MapVersion:
    """Confirmed (real live response, chairstacker): replaces the
    previously wrong docstring assumption ("at least mapId/mapVersionId")
    -- the real primary key is `p2map_id`, the map version is called
    `active_p2mapv_id`. An account can have multiple P2MapVersion
    entries (in the observed case two: "Whole House" and
    "Master_Bathroom")."""

    p2map_id: str = ""
    entity_type: str | None = None
    create_time: int | None = None
    robot_id: str | None = None
    sku: str | None = None
    active_p2mapv_id: str | None = None
    last_p2mapv_ts: int | None = None
    state: str | None = None
    visible: bool | None = None
    name: str | None = None
    rooms_metadata: list[RoomMetadataEntry] = field(default_factory=list)
    #: `user_orientation_rad` -- how the user rotated this map version.
    #: `P2MapData` declares it; the renderer had no way to match the
    #: app's orientation without it.
    user_orientation_rad: float | None = None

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
    """{region_id: name} from a map version's `geojson_details.regions`.

    The third and apparently authoritative source of region names --
    the other two are `rooms_metadata` (rooms only) and the bundle's
    `cleanZones` layer (empty on at least one robot).

    Tolerant on purpose: the shape comes from an independent
    reconstruction (samm-git/irobot-explore) rather than a capture
    here, so a missing key returns {} instead of raising.

    Only entries carrying both an id and a non-empty name. A region
    without a stored name has none, and inventing one would send
    somebody looking for a rename that cannot help.
    """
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
    """Every region id in a map version, named or not.

    THE COMPANION TO parse_map_version_regions, WHICH DROPS UNNAMED
    ONES. That filter is right for a name lookup and wrong for a
    listing: @chairstacker had twelve zones and saw eight, because the
    LIST came from the p2map's own `rooms_metadata` -- a snapshot that
    had not caught up with his edits -- while only the NAMES were read
    from the current version. Zones he had added were absent from the
    snapshot and unnamed in the version, so neither source showed them.

    Returns ids in the order the version reports them, de-duplicated.
    An id with no name is exactly the case this exists for, so nothing
    is filtered on name here.
    """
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


def parse_active_map_versions(data: list[dict[str, Any]] | None) -> list[P2MapVersion]:
    """Converts the raw get_active_map_versions() response into a list
    of typed P2MapVersion objects."""
    if not data:
        return []
    if not isinstance(data, list):
        return []
    return [P2MapVersion.from_json(entry) for entry in data if isinstance(entry, dict)]


def build_room_name_map(map_versions: list[P2MapVersion], blid: str | None = None) -> dict[str, str]:
    """Turns a list of map versions into a simple {room_id: name}
    lookup -- a generic, protocol-level convenience so any consumer of
    this library (not just Home Assistant) can resolve a schedule's or
    mission's own region_id into a real room name without re-deriving
    this from scratch.

    blid, if given, filters to only map versions belonging to THIS
    robot (P2MapVersion.robot_id == blid) -- an account can have
    multiple robots, each with their own maps, and a bare room_id
    (e.g. "23") is only meaningful within one specific robot's own
    map, not globally unique across an entire account.

    Entries with no name set at all (RoomMetadataEntry.name is only
    populated for some rooms, per that class's own docstring) are
    skipped entirely -- an empty result for a given room_id means "no
    name assigned", not "unknown room".

    If the same room_id appears in more than one map version (e.g. a
    map that's been rebuilt since a room was last named), the entry
    from the version with the higher last_p2mapv_ts (more recent) wins
    -- map_versions is not assumed to already be in any particular
    order."""
    relevant = (
        [v for v in map_versions if v.robot_id == blid] if blid is not None else map_versions
    )
    # Process oldest-first so a later (more recent) map version's own
    # name naturally overwrites an earlier one for the same room_id.
    ordered = sorted(relevant, key=lambda v: v.last_p2mapv_ts or 0)
    result: dict[str, str] = {}
    for version in ordered:
        for room in version.rooms_metadata:
            if room.name:
                result[room.room_id] = room.name
    return result
