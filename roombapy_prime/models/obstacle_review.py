"""Photos a robot took of obstacles, and `odoaFeats` of a mission.

Classic robots with a camera only. Known from the Classic app 7.18.0.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/obstacle-images.md"""
from __future__ import annotations

import datetime
import enum
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "BoundingBox",
    "MissionImageReview",
    "ObstacleImage",
    "ObstaclePose",
    "OdoaFeatures",
    "REVIEW_DAYS",
    "ReviewStatus",
]

#: How long the app shows a review. The cloud may keep the data longer.
REVIEW_DAYS = 7


@dataclass(frozen=True)
class OdoaFeatures:
    """A number for each kind of obstacle, meaning not known. Not a count of what
    the robot saw, so do not add them up.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/obstacle-images.md#odoafeats-of-a-mission"""

    levels: dict[str, int] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_json(cls, data: Any) -> OdoaFeatures | None:
        """None when the mission has no `odoaFeats` object. A value that is not a
        whole number is only in `raw`."""
        if not isinstance(data, dict):
            return None
        levels = {
            str(key): value
            for key, value in data.items()
            if isinstance(value, int) and not isinstance(value, bool)
        }
        return cls(levels=levels, raw=data)


class ReviewStatus(enum.StrEnum):
    """The state of a review, in the order in which the app decides: approved,
    failed, too old, photos waiting, no photos."""

    COMPLETED = "completed"
    ERROR = "error"
    TIME_EXPIRED = "time_expired"
    READY_FOR_REVIEW = "ready_for_review"
    NO_IMAGES = "no_images"


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) else None


@dataclass(frozen=True)
class BoundingBox:
    """Where in the photo the object is, in pixels."""

    x: float
    y: float
    w: float
    h: float

    @classmethod
    def from_json(cls, data: Any) -> BoundingBox | None:
        if not isinstance(data, dict):
            return None
        values = [_number(data.get(key)) for key in ("x", "y", "w", "h")]
        if any(v is None for v in values):
            return None
        x, y, w, h = (v for v in values if v is not None)
        return cls(x, y, w, h)


@dataclass(frozen=True)
class ObstaclePose:
    """Where the robot was on the map `pmap_id`, in metres and radians."""

    x: float
    y: float
    theta: float | None = None

    @classmethod
    def from_json(cls, data: Any) -> ObstaclePose | None:
        if not isinstance(data, dict):
            return None
        x, y = _number(data.get("x")), _number(data.get("y"))
        if x is None or y is None:
            return None
        return cls(x, y, _number(data.get("theta")))


@dataclass(frozen=True)
class ObstacleImage:
    """What a photo shows, without the photo. `name` is its file in the
    encrypted bundle.

    `repr()` leaves out ids, position and time: they do not belong in a log.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/obstacle-images.md#fields-of-the-review"""

    name: str | None = field(default=None, repr=False)
    image_id: str | None = field(default=None, repr=False)
    event_id: str | None = field(default=None, repr=False)
    event_type: str | None = None
    class_label: str | None = None
    taxonomy_name: str | None = None
    confidence: float | None = None
    bounding_box: BoundingBox | None = field(default=None, repr=False)
    width: int | None = None
    height: int | None = None
    timestamp_us: str | None = field(default=None, repr=False)
    pmap_id: str | None = field(default=None, repr=False)
    pmapv_id: str | None = field(default=None, repr=False)
    region_id: str | None = field(default=None, repr=False)
    zone_id: str | None = field(default=None, repr=False)
    pose: ObstaclePose | None = field(default=None, repr=False)
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_json(cls, data: Any, name: str | None = None) -> ObstacleImage:
        data = data if isinstance(data, dict) else {}

        def _int(key: str) -> int | None:
            value = data.get(key)
            return value if isinstance(value, int) and not isinstance(value, bool) else None

        def _id(key: str) -> str | None:
            value = data.get(key)
            if isinstance(value, bool) or value is None:
                return None
            return str(value) if isinstance(value, (str, int)) else None

        return cls(
            name=name,
            image_id=_id("image_id"),
            event_id=_id("event_id"),
            event_type=_text(data.get("event_type")),
            class_label=_text(data.get("class_label")),
            taxonomy_name=_text(data.get("taxonomy_name")),
            confidence=_number(data.get("confidence")),
            bounding_box=BoundingBox.from_json(data.get("bounding_box")),
            width=_int("width"),
            height=_int("height"),
            timestamp_us=_id("timestamp_us"),
            pmap_id=_id("pmap_id"),
            pmapv_id=_id("pmapv_id"),
            region_id=_id("region_id"),
            zone_id=_id("zone_id"),
            pose=ObstaclePose.from_json(data.get("pose")),
            raw=data,
        )


@dataclass(frozen=True)
class MissionImageReview:
    """The photos of a mission, from
    `ClassicRestClient.get_mission_image_review()`.

    `key_holders` are the app ids the photos are encrypted for. They are ids of
    phones and left out of `repr()`.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/obstacle-images.md#fields-of-the-review"""

    mission_number: int | None = None
    images: tuple[ObstacleImage, ...] = ()
    creation_time: int | None = None
    approval_status: str | None = None
    upload_error: str | None = None
    schema_version: int | None = None
    file_types: dict[str, int] = field(default_factory=dict)
    key_holders: tuple[str, ...] = field(default=(), repr=False)
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_json(cls, data: Any, mission_number: int | None = None) -> MissionImageReview:
        data = data if isinstance(data, dict) else {}
        manifest_raw = data.get("manifest")
        manifest: dict[str, Any] = manifest_raw if isinstance(manifest_raw, dict) else {}
        files_raw = manifest.get("files")
        files: list[Any] = files_raw if isinstance(files_raw, list) else []
        images: list[ObstacleImage] = []
        holders: list[str] = []
        types: dict[str, int] = {}
        for item in files:
            if not isinstance(item, dict):
                continue
            kind = _text(item.get("type"))
            if kind is not None:
                types[kind] = types.get(kind, 0) + 1
            if kind == "image":
                images.append(ObstacleImage.from_json(item.get("image"), _text(item.get("name"))))
            elif kind == "edek_list_kek":
                inner = item.get("edek_list_kek")
                holder = _text(inner.get("association_id")) if isinstance(inner, dict) else None
                holder = holder or _text(item.get("name"))
                if holder:
                    holders.append(holder)

        def _pick(key: str) -> Any:
            return data[key] if key in data else manifest.get(key)

        created = _pick("creation_time")
        version = manifest.get("schema_version")
        return cls(
            mission_number=mission_number,
            images=tuple(images),
            creation_time=(
                int(created) if _number(created) is not None else None
            ),
            approval_status=_text(_pick("approval_status")),
            upload_error=_text(manifest.get("error")),
            schema_version=version if isinstance(version, int) and not isinstance(version, bool) else None,
            file_types=types,
            key_holders=tuple(holders),
            raw=data,
        )

    @classmethod
    def no_images(cls, mission_number: int | None = None) -> MissionImageReview:
        """A mission without a review (HTTP 404)."""
        return cls(mission_number=mission_number)

    def holds_key(self, association_id: str) -> bool:
        """Whether the photos are encrypted for this app id."""
        return association_id in self.key_holders

    def expires_at(self) -> datetime.datetime | None:
        """When the app stops showing the review, `REVIEW_DAYS` after its creation."""
        if self.creation_time is None:
            return None
        return datetime.datetime.fromtimestamp(
            self.creation_time, tz=datetime.UTC
        ) + datetime.timedelta(days=REVIEW_DAYS)

    def status(self, now: datetime.datetime | None = None) -> ReviewStatus:
        """The state at `now`, by default the present."""
        if self.approval_status == "approved":
            return ReviewStatus.COMPLETED
        if self.approval_status == "error" or (
            self.upload_error is not None and self.upload_error != "SUCCESS"
        ):
            return ReviewStatus.ERROR
        expires = self.expires_at()
        now = now or datetime.datetime.now(datetime.UTC)
        if expires is not None and now > expires:
            return ReviewStatus.TIME_EXPIRED
        if self.images:
            return ReviewStatus.READY_FOR_REVIEW
        return ReviewStatus.NO_IMAGES
