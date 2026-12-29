"""The floor plan of a map: `parse_map_bundle()` and a class for each layer.

The layers are GeoJSON. The classes for a feature need an object with a
geometry; everything else returns an empty instance for a strange answer.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#layers-of-the-floor-plan"""
from __future__ import annotations

import json
import tarfile
from dataclasses import dataclass, field
from enum import IntEnum, StrEnum
from io import BytesIO
from typing import Any

from ._shape import _as_dict, _as_list
from ._unpack import MAX_UNPACKED_BYTES, unpack
from .enums_common import FurnitureType, _enum_or_none
from .geometry import (
    LineString,
    MultiPolygon,
    Point,
    Polygon,
    _linestring_from_geojson,
    _multipolygon_from_geojson,
    _point_from_geojson,
    _polygon_from_geojson,
)

__all__ = [
    "AdHocCleanZoneFeature",
    "BorderFeature",
    "BundleManifest",
    "BundleMetadataSource",
    "CleanScoreData",
    "CleanScoreRegion",
    "CleanScoreResponse",
    "CleanZoneFeature",
    "CleanZoneFeatureProperties",
    "CoverageFeature",
    "CoverageFeatureProperties",
    "DockFeature",
    "DockFeatureProperties",
    "FloorPlanFeature",
    "FloorPlanFeatureProperties",
    "FloorTypeFeature",
    "FloorTypeFeatureProperties",
    "FurnitureFeature",
    "FurnitureFeatureProperties",
    "HazardFeature",
    "HazardFeatureProperties",
    "HazardType",
    "KNOWN_BUNDLE_INFO_TYPES",
    "ManifestFeature",
    "PolicyZoneCategory",
    "PolicyZoneFeature",
    "PolicyZoneFeatureProperties",
    "RoomFeature",
    "RoomFeatureProperties",
    "RoomTypeSource",
    "RoomTypeSourceValue",
    "ThresholdStatus",
    "TrajectoryFeature",
    "TrajectoryFeatureProperties",
    "parse_map_bundle",
]


class RoomTypeSource(StrEnum):
    """Who said what kind of room it is. The names are the app's; no text has been
    seen from a robot."""

    DETECTED = "DETECTED"
    USER_SET = "USER_SET"


class RoomTypeSourceValue(IntEnum):
    """The same as a number, as the app's own map model has it."""

    USER = 0
    ROBOT = 1


class HazardType(StrEnum):
    """What the robot saw. Names from the app."""

    UNKNOWN = "UNKNOWN"
    BAR_STOOL = "BAR_STOOL"
    BLANKET = "BLANKET"
    CABLES = "CABLES"
    CAT = "CAT"
    DOG = "DOG"
    DRY_DEBRIS = "DRY_DEBRIS"
    LIQUID = "LIQUID"
    OTHER_TOYS = "OTHER_TOYS"
    PERSON = "PERSON"
    PET_WASTE = "PET_WASTE"
    PURSE = "PURSE"
    SHOES = "SHOES"
    SOCKS = "SOCKS"
    TRASH_CAN = "TRASH_CAN"
    WEIGHING_SCALE = "WEIGHING_SCALE"


@dataclass(frozen=True)
class RoomFeatureProperties:
    """Name, kind and neighbours of a room.

    `room_type` stays as it was sent: a text in the floor plan, which is not one of
    the numbers of `RoomType`. Of `visibility` only the key has been seen.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#kinds-of-rooms"""

    name: str | None = None
    room_type: Any | None = None
    simplified_geometry: Polygon | None = None
    adjacent_room_ids: list[str] = field(default_factory=list)
    visibility: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RoomFeatureProperties:
        if not isinstance(data, dict):
            return cls()
        simplified = data.get("simplifiedGeometry")
        return cls(
            name=data.get("name"),
            room_type=data.get("type"),
            simplified_geometry=_polygon_from_geojson(simplified) if simplified else None,
            adjacent_room_ids=_as_list(data.get("adjacentRoomIDs")),
            visibility=data.get("visibility"),
        )


@dataclass(frozen=True)
class RoomFeature:
    """A room with its outline."""

    feature_id: str
    geometry: Polygon
    properties: RoomFeatureProperties = field(default_factory=RoomFeatureProperties)
    feature_type: str = "Feature"

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RoomFeature:
        if not isinstance(data, dict):
            return cls()
        return cls(
            feature_id=data.get("id", ""),
            geometry=_polygon_from_geojson(_as_dict(data.get("geometry"))),
            properties=RoomFeatureProperties.from_json(_as_dict(data.get("properties"))),
            feature_type=data.get("type", "Feature"),
        )


@dataclass(frozen=True)
class BorderFeature:
    """The outer border of the map."""

    feature_id: str
    geometry: MultiPolygon
    feature_type: str = "Feature"

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> BorderFeature:
        if not isinstance(data, dict):
            return cls()
        return cls(
            feature_id=data.get("id", ""),
            geometry=_multipolygon_from_geojson(_as_dict(data.get("geometry"))),
            feature_type=data.get("type", "Feature"),
        )


@dataclass(frozen=True)
class TrajectoryFeatureProperties:

    index: int | None = None
    operating_modes: list[Any] = field(default_factory=list)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> TrajectoryFeatureProperties:
        if not isinstance(data, dict):
            return cls()
        return cls(index=data.get("index"), operating_modes=_as_list(data.get("operatingModes")))


@dataclass(frozen=True)
class TrajectoryFeature:
    """A path the robot drove."""

    feature_id: str
    geometry: LineString
    properties: TrajectoryFeatureProperties = field(default_factory=TrajectoryFeatureProperties)
    feature_type: str = "Feature"

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> TrajectoryFeature:
        if not isinstance(data, dict):
            return cls()
        return cls(
            feature_id=data.get("id", ""),
            geometry=_linestring_from_geojson(_as_dict(data.get("geometry"))),
            properties=TrajectoryFeatureProperties.from_json(_as_dict(data.get("properties"))),
            feature_type=data.get("type", "Feature"),
        )


@dataclass(frozen=True)
class CoverageFeatureProperties:

    operating_modes: list[Any] = field(default_factory=list)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CoverageFeatureProperties:
        if not isinstance(data, dict):
            return cls()
        return cls(operating_modes=_as_list(data.get("operatingModes")))


@dataclass(frozen=True)
class CoverageFeature:
    """The area the robot cleaned."""

    feature_id: str
    geometry: MultiPolygon
    properties: CoverageFeatureProperties = field(default_factory=CoverageFeatureProperties)
    feature_type: str = "Feature"

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CoverageFeature:
        if not isinstance(data, dict):
            return cls()
        return cls(
            feature_id=data.get("id", ""),
            geometry=_multipolygon_from_geojson(_as_dict(data.get("geometry"))),
            properties=CoverageFeatureProperties.from_json(_as_dict(data.get("properties"))),
            feature_type=data.get("type", "Feature"),
        )


@dataclass(frozen=True)
class DockFeatureProperties:

    orientation: float | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> DockFeatureProperties:
        if not isinstance(data, dict):
            return cls()
        return cls(orientation=data.get("orientation"))


@dataclass(frozen=True)
class DockFeature:
    """Where the dock stands; `properties.orientation` is in radians."""

    feature_id: str
    geometry: Point
    properties: DockFeatureProperties = field(default_factory=DockFeatureProperties)
    feature_type: str = "Feature"

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> DockFeature:
        if not isinstance(data, dict):
            return cls()
        return cls(
            feature_id=data.get("id", ""),
            geometry=_point_from_geojson(_as_dict(data.get("geometry"))),
            properties=DockFeatureProperties.from_json(_as_dict(data.get("properties"))),
            feature_type=data.get("type", "Feature"),
        )


@dataclass(frozen=True)
class HazardFeatureProperties:

    hazard_type: HazardType | str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> HazardFeatureProperties:
        if not isinstance(data, dict):
            return cls()
        return cls(hazard_type=_enum_or_none(HazardType, data.get("type")))


@dataclass(frozen=True)
class HazardFeature:
    """An object the robot went around."""

    feature_id: str
    geometry: Point
    properties: HazardFeatureProperties = field(default_factory=HazardFeatureProperties)
    feature_type: str = "Feature"

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> HazardFeature:
        if not isinstance(data, dict):
            return cls()
        return cls(
            feature_id=data.get("id", ""),
            geometry=_point_from_geojson(_as_dict(data.get("geometry"))),
            properties=HazardFeatureProperties.from_json(_as_dict(data.get("properties"))),
            feature_type=data.get("type", "Feature"),
        )


@dataclass(frozen=True)
class FurnitureFeatureProperties:

    furniture_type: FurnitureType | int | None = None
    source: str | None = None
    orientation: float | None = None
    cleaning_area: Polygon | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> FurnitureFeatureProperties:
        if not isinstance(data, dict):
            return cls()
        cleaning_area = data.get("cleaningArea")
        raw_type = data.get("type")
        # A number that is not known stays a number.
        furniture_type = _enum_or_none(FurnitureType, raw_type) if isinstance(raw_type, int) else raw_type
        return cls(
            furniture_type=furniture_type,
            source=data.get("source"),
            orientation=data.get("orientation"),
            cleaning_area=_polygon_from_geojson(cleaning_area) if cleaning_area else None,
        )


@dataclass(frozen=True)
class FurnitureFeature:
    """A piece of furniture with its outline."""

    feature_id: str
    geometry: Polygon
    properties: FurnitureFeatureProperties = field(default_factory=FurnitureFeatureProperties)
    feature_type: str = "Feature"

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> FurnitureFeature:
        if not isinstance(data, dict):
            return cls()
        return cls(
            feature_id=data.get("id", ""),
            geometry=_polygon_from_geojson(_as_dict(data.get("geometry"))),
            properties=FurnitureFeatureProperties.from_json(_as_dict(data.get("properties"))),
            feature_type=data.get("type", "Feature"),
        )


@dataclass(frozen=True)
class FloorPlanFeatureProperties:
    """`floor_type` is the key `type`. The app knows inner walls, outer walls and
    doors there; how a robot writes them has not been seen, so it stays a text."""

    floor_type: str | None = None
    room_id: str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> FloorPlanFeatureProperties:
        if not isinstance(data, dict):
            return cls()
        return cls(floor_type=data.get("type"), room_id=data.get("roomId"))


@dataclass(frozen=True)
class FloorPlanFeature:
    """A wall or a door."""

    feature_id: str
    geometry: Polygon
    properties: FloorPlanFeatureProperties = field(default_factory=FloorPlanFeatureProperties)
    feature_type: str = "Feature"

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> FloorPlanFeature:
        if not isinstance(data, dict):
            return cls()
        return cls(
            feature_id=data.get("id", ""),
            geometry=_polygon_from_geojson(_as_dict(data.get("geometry"))),
            properties=FloorPlanFeatureProperties.from_json(_as_dict(data.get("properties"))),
            feature_type=data.get("type", "Feature"),
        )


@dataclass(frozen=True)
class PolicyZoneFeatureProperties:
    """What a zone forbids. `zone_type` is "KeepOutZone", "NoMopZone" or
    "Threshold"; use `PolicyZoneFeature.category`, which also knows virtual
    walls."""

    zone_type: str | None = None
    #: As it was sent; `threshold_status` reads it.
    threshold_type: str | None = None

    @property
    def threshold_status(self) -> ThresholdStatus | None:
        """Whether the robot found a threshold or the user drew, accepted or deleted
        it. None when the zone is no threshold; DETECTED for an unknown value, as in
        the app."""
        if self.zone_type != "Threshold":
            return None
        return _THRESHOLD_STATUS.get(self.threshold_type or "", ThresholdStatus.DETECTED)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PolicyZoneFeatureProperties:
        if not isinstance(data, dict):
            return cls()
        return cls(zone_type=data.get("type"), threshold_type=data.get("threshold_type"))


class ThresholdStatus(StrEnum):
    """The state of a threshold at a door. Robots write each state in one of two
    ways, such as "detected_viewed" and "system_viewed"; the values here are this
    library's."""

    DETECTED = "detected"
    DETECTED_VIEWED = "detected_viewed"
    DETECTED_ACCEPTED = "detected_accepted"
    DETECTED_DELETED = "detected_deleted"
    USER_CREATED = "user_created"


_THRESHOLD_STATUS: dict[str, ThresholdStatus] = {
    "detected": ThresholdStatus.DETECTED,
    "system_unprocessed": ThresholdStatus.DETECTED,
    "detected_viewed": ThresholdStatus.DETECTED_VIEWED,
    "system_viewed": ThresholdStatus.DETECTED_VIEWED,
    "detected_accepted": ThresholdStatus.DETECTED_ACCEPTED,
    "system_confirmed": ThresholdStatus.DETECTED_ACCEPTED,
    "detected_deleted": ThresholdStatus.DETECTED_DELETED,
    "system_cancelled": ThresholdStatus.DETECTED_DELETED,
    "user_created": ThresholdStatus.USER_CREATED,
}


def _policy_zone_geometry_from_geojson(data: dict[str, Any]) -> Polygon | LineString:
    """A line for virtual walls, a polygon for everything else."""
    if data.get("type") == "LineString":
        return _linestring_from_geojson(data)
    return _polygon_from_geojson(data)


class PolicyZoneCategory(StrEnum):
    """The kind of a zone. A virtual wall has the type of a keep-out zone and is
    only told apart by its shape, a line.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#keep-out-zones"""

    KEEP_OUT_ZONE = "keep_out_zone"
    VIRTUAL_WALL = "virtual_wall"
    NO_MOP_ZONE = "no_mop_zone"
    THRESHOLD = "threshold"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class PolicyZoneFeature:
    """A keep-out zone, no-mop zone, virtual wall or threshold; `category` says
    which. It has no name.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#keep-out-zones"""

    feature_id: str
    geometry: Polygon | LineString
    properties: PolicyZoneFeatureProperties = field(default_factory=PolicyZoneFeatureProperties)
    feature_type: str = "Feature"

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PolicyZoneFeature:
        if not isinstance(data, dict):
            return cls()
        return cls(
            feature_id=data.get("id", ""),
            geometry=_policy_zone_geometry_from_geojson(_as_dict(data.get("geometry"))),
            properties=PolicyZoneFeatureProperties.from_json(_as_dict(data.get("properties"))),
            feature_type=data.get("type", "Feature"),
        )

    @property
    def category(self) -> PolicyZoneCategory:
        """The kind of this zone; UNKNOWN for a type that is not known."""
        zone_type = self.properties.zone_type
        if zone_type == "Threshold":
            return PolicyZoneCategory.THRESHOLD
        if zone_type == "NoMopZone":
            return PolicyZoneCategory.NO_MOP_ZONE
        if zone_type == "KeepOutZone":
            # The shape decides, there is no type of its own.
            if isinstance(self.geometry, LineString):
                return PolicyZoneCategory.VIRTUAL_WALL
            return PolicyZoneCategory.KEEP_OUT_ZONE
        return PolicyZoneCategory.UNKNOWN


@dataclass(frozen=True)
class CleanZoneFeatureProperties:

    name: str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CleanZoneFeatureProperties:
        if not isinstance(data, dict):
            return cls()
        return cls(name=data.get("name"))


@dataclass(frozen=True)
class CleanZoneFeature:
    """A zone to clean, with the name the user gave it."""

    feature_id: str
    geometry: Polygon
    properties: CleanZoneFeatureProperties = field(default_factory=CleanZoneFeatureProperties)
    feature_type: str = "Feature"

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CleanZoneFeature:
        if not isinstance(data, dict):
            return cls()
        return cls(
            feature_id=data.get("id", ""),
            geometry=_polygon_from_geojson(_as_dict(data.get("geometry"))),
            properties=CleanZoneFeatureProperties.from_json(_as_dict(data.get("properties"))),
            feature_type=data.get("type", "Feature"),
        )


@dataclass(frozen=True)
class AdHocCleanZoneFeature:
    """A zone drawn for one cleaning. It has no name."""

    feature_id: str
    geometry: Polygon
    feature_type: str = "Feature"

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> AdHocCleanZoneFeature:
        if not isinstance(data, dict):
            return cls()
        return cls(
            feature_id=data.get("id", ""),
            geometry=_polygon_from_geojson(_as_dict(data.get("geometry"))),
            feature_type=data.get("type", "Feature"),
        )


@dataclass(frozen=True)
class FloorTypeFeatureProperties:
    """`floor_type` is the key `type`. Only "carpet" has been seen; what is not
    listed is probably hard floor."""

    floor_type: str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> FloorTypeFeatureProperties:
        if not isinstance(data, dict):
            return cls()
        return cls(floor_type=data.get("type"))


@dataclass(frozen=True)
class FloorTypeFeature:
    """An area with its kind of floor."""

    feature_id: str
    geometry: Polygon
    properties: FloorTypeFeatureProperties = field(default_factory=FloorTypeFeatureProperties)
    feature_type: str = "Feature"

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> FloorTypeFeature:
        if not isinstance(data, dict):
            return cls()
        return cls(
            feature_id=data.get("id", ""),
            geometry=_polygon_from_geojson(_as_dict(data.get("geometry"))),
            properties=FloorTypeFeatureProperties.from_json(_as_dict(data.get("properties"))),
            feature_type=data.get("type", "Feature"),
        )


@dataclass(frozen=True)
class ManifestFeature:
    """A layer in the list of layers: its name and its file."""

    content_type: str | None = None
    filepath: str | None = None
    schema_version: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ManifestFeature:
        if not isinstance(data, dict):
            return cls()
        return cls(
            content_type=data.get("type"),
            filepath=data.get("filepath"),
            schema_version=data.get("schemaVersion"),
        )


@dataclass(frozen=True)
class BundleMetadataSource:
    """When the map was made and uploaded."""

    mission_start_time: int | None = None
    map_upload_time: int | None = None
    source_type: str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> BundleMetadataSource:
        if not isinstance(data, dict):
            return cls()
        return cls(
            mission_start_time=data.get("missionStartTime"),
            map_upload_time=data.get("mapUploadTime"),
            source_type=data.get("type"),
        )


@dataclass(frozen=True)
class BundleManifest:
    """The list of the layers, the file `manifest`. `metadata` was a text in a
    recorded one and stays as it was sent."""

    metadata: Any = None
    features: list[ManifestFeature] = field(default_factory=list)
    experimental_features: list[ManifestFeature] = field(default_factory=list)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> BundleManifest:
        if not isinstance(data, dict):
            return cls()
        return cls(
            metadata=data.get("metadata"),
            features=[ManifestFeature.from_json(f) for f in _as_list(data.get("features"))],
            experimental_features=[ManifestFeature.from_json(f) for f in _as_list(data.get("experimentalFeatures"))],
        )


#: The layers a floor plan can have. Which it has differs from map to map.
KNOWN_BUNDLE_INFO_TYPES = frozenset({
    "rooms", "borders", "floorPlan", "dockPose", "floorTypes",
    "coverage", "cleanZones", "hazard", "trajectories",
    "adHocCleanZones", "furniture", "policyZones",
})


def parse_map_bundle(data: bytes) -> dict[str, Any]:
    """The layers of a downloaded floor plan: {name: content}.

    The name is the file name without its ending. The content is the parsed JSON,
    or text or bytes when it is no JSON. Raises ValueError when the data is no
    archive or unpacks to more than 64 MiB. Turn the features into objects with the classes of this module.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#read-the-floor-plan"""
    try:
        return _read_bundle(data)
    except (tarfile.TarError, EOFError, OSError, ValueError) as exc:
        msg = f"map bundle is no readable tar archive: {exc}"
        raise ValueError(msg) from exc


def _read_bundle(data: bytes) -> dict[str, Any]:
    result: dict[str, Any] = {}
    total = 0
    with tarfile.open(fileobj=BytesIO(unpack(data)), mode="r:") as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue
            # A sparse file says it is larger than the archive.
            total += member.size
            if total > MAX_UNPACKED_BYTES:
                msg = "its files are larger than 64 MiB"
                raise ValueError(msg)
            extracted = tar.extractfile(member)
            if extracted is None:
                continue
            raw = extracted.read()
            # File name without folder and ending.
            key = member.name.rsplit("/", 1)[-1]
            if "." in key:
                key = key.rsplit(".", 1)[0]
            try:
                result[key] = json.loads(raw)
            except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
                try:
                    result[key] = raw.decode("utf-8")
                except UnicodeDecodeError:
                    result[key] = raw
    return result


@dataclass(frozen=True)
class CleanScoreRegion:
    """How dirty a room is.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#dirt-per-room"""

    region_id: str | None = None
    #: 0.0 clean to 1.0 DIRTY, against what the name suggests.
    clean_score: float | None = None
    updated_ts: int | None = None
    last_updated_by: str | None = None
    high_traffic_enum: str | None = None
    #: The mission that cleaned the room last, and the one that last left it
    #: unfinished: `{"missionId", "nMssn", "startTime"}`.
    mission_last_cleaned: dict[str, Any] | None = None
    mission_last_unfinished: dict[str, Any] | None = None
    #: The settings the robot would use for this room, as they were sent.
    smart_clean_prefs: dict[str, Any] | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CleanScoreRegion:
        if not isinstance(data, dict):
            return cls()
        return cls(
            region_id=data.get("region_id"),
            clean_score=data.get("clean_score"),
            updated_ts=data.get("updated_ts"),
            last_updated_by=data.get("last_updated_by"),
            smart_clean_prefs=data.get("smart_clean_prefs"),
            high_traffic_enum=data.get("high_traffic_enum"),
            mission_last_cleaned=data.get("mission_last_cleaned"),
            mission_last_unfinished=data.get("mission_last_unfinished"),
        )


@dataclass(frozen=True)
class CleanScoreData:
    """The rooms of one map with their dirt."""

    p2map_id: str | None = None
    active_p2mapv_id: str | None = None
    user_p2mapv_id: str | None = None
    smart_clean_id: str | None = None
    mission_last_processed: dict[str, Any] | None = None
    regions: list[CleanScoreRegion] = field(default_factory=list)
    #: An error the cloud put into a successful answer; there are no rooms then.
    error: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CleanScoreData:
        if not isinstance(data, dict):
            return cls()
        raw = data.get("regions")
        return cls(
            error=data.get("error"),
            p2map_id=data.get("p2map_id"),
            active_p2mapv_id=data.get("active_p2mapv_id"),
            user_p2mapv_id=data.get("user_p2mapv_id"),
            smart_clean_id=data.get("smart_clean_id"),
            mission_last_processed=data.get("mission_last_processed"),
            regions=[
                CleanScoreRegion.from_json(entry)
                for entry in (raw if isinstance(raw, list) else [])
                if isinstance(entry, dict)
            ],
        )


@dataclass(frozen=True)
class CleanScoreResponse:
    """The answer of `get_clean_score_raw()`. A high `clean_score` means dirty;
    `clean_score_ranges` holds the limit.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#find-dirty-rooms"""

    clean_score_ranges: list[float] = field(default_factory=list)
    clean_scores: list[CleanScoreData] = field(default_factory=list)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CleanScoreResponse:
        if not isinstance(data, dict):
            return cls()
        ranges = data.get("clean_score_ranges")
        scores = data.get("clean_scores")
        return cls(
            clean_score_ranges=[
                value for value in (ranges if isinstance(ranges, list) else [])
                if isinstance(value, (int, float))
            ],
            clean_scores=[
                CleanScoreData.from_json(entry)
                for entry in (scores if isinstance(scores, list) else [])
                if isinstance(entry, dict)
            ],
        )
