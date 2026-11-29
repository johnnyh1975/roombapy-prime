"""The mission history's `odoaFeats` and the obstacle image review.

Part of roombapy_prime.models. ODOA is iRobot's object detection and
obstacle avoidance. A robot with a camera reports `odoaFeats` with every
mission: one small whole number per category (`cables`, `socks`,
`pet_waste`, `person`, `curtain`, `liquid`, `unknown` ...).

THESE ARE NOT DETECTION COUNTS. They were read as counts at first, from
a third-party sample with 0, 1 and 2 as values. @jamd-pt's Combo j9+
reported the same object in 20 missions in a row: every category 2,
`curtain`, `liquid` and `unknown` 0. Detections would differ from one
mission to the next; these do not. They look like a per-category level
the robot works with -- a setting or a capability -- whose meaning is
not known yet. So they are kept as they come, under a neutral name, and
nothing is added up.

THE REVIEW. A Classic robot with a camera (Sapphire, Stingray, Ruby SKU
types in the Classic app 7.18.0) uploads what it photographed after a
mission, and the app offers to review it. The review's metadata --
categories, boxes, poses, rooms, times, the state of the review --
comes back in plain JSON from
`GET /v1/robots/{blid}/imageupload/metadata?association_id=&mission_num=`
(ClassicRestClient.get_mission_image_review()). The images themselves
are encrypted for each registered phone; see obstacle_images.py.

The schema below is the Classic app's own reading of the answer
(`SecureImageMetaData`, `SecureDataManifest`, `ImageInfo` in
libcore_jni.so, 7.18.0), checked against the app's sample answers. No
live answer has been seen yet.
"""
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

#: How long the Classic app offers a review: 7 days after `creation_time`
#: (`SecureImageMetaData::obstacleReviewStatus`, 604 800 s). The server
#: may keep the data longer; iRobot says images are deleted after 30 days.
REVIEW_DAYS = 7


@dataclass(frozen=True)
class OdoaFeatures:
    """A mission's `odoaFeats`: a value per category, meaning unknown.

    Seen: 0 and 2, identical across a robot's missions. Not a count of
    what the robot saw -- do not add them up."""

    levels: dict[str, int] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_json(cls, data: Any) -> OdoaFeatures | None:
        """None when the mission carries no `odoaFeats` object. A value
        that is not a whole number is left out of `levels`, kept in
        `raw`."""
        if not isinstance(data, dict):
            return None
        levels = {
            str(key): value
            for key, value in data.items()
            if isinstance(value, int) and not isinstance(value, bool)
        }
        return cls(levels=levels, raw=data)


class ReviewStatus(enum.StrEnum):
    """The review state as the Classic app works it out, in its order."""

    COMPLETED = "completed"
    """`approval_status` is `approved`."""
    ERROR = "error"
    """`approval_status` is `error`, or the upload reported an error."""
    TIME_EXPIRED = "time_expired"
    """Older than REVIEW_DAYS."""
    READY_FOR_REVIEW = "ready_for_review"
    """At least one image waits."""
    NO_IMAGES = "no_images"
    """Nothing to review; also what a 404 means."""


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) else None


@dataclass(frozen=True)
class BoundingBox:
    """Where in the image the object is, in pixels of width x height."""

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
    """Where the robot was, in the frame of the map `pmap_id` (metres and
    radians in the app's samples)."""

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
    """One photographed obstacle of a mission, without the image.

    `class_label` is the category (`shoes`, `cables`, `socks`, `pWaste`
    or `pet_waste`, ...); the app shows anything else as unclassified.
    `name` is the file in the encrypted bundle that holds the picture.

    repr leaves out the ids, the position and the time: what a log line
    of this object should not carry."""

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
    """The obstacle image review of one mission.

    `images` are the photographed obstacles. `key_holders` are the app
    installations (`association_id`, the app id of the login) the
    bundle's image key is encrypted for -- device ids, kept out of repr;
    `holds_key()` answers for one of them.

    `status` is ReviewStatus as of `now`, worked out the way the Classic
    app does."""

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
        """What a 404 means: nothing to review."""
        return cls(mission_number=mission_number)

    def holds_key(self, association_id: str) -> bool:
        """Whether the bundle carries an image key for this app id."""
        return association_id in self.key_holders

    def expires_at(self) -> datetime.datetime | None:
        """When the app stops offering the review (REVIEW_DAYS)."""
        if self.creation_time is None:
            return None
        return datetime.datetime.fromtimestamp(
            self.creation_time, tz=datetime.UTC
        ) + datetime.timedelta(days=REVIEW_DAYS)

    def status(self, now: datetime.datetime | None = None) -> ReviewStatus:
        """The app's order: approved, error, expired, images, none."""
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
