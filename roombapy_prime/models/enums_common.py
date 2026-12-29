"""Small, cross-cutting enums/helpers shared across multiple feature areas.

Part of roombapy_prime.models. See roombapy_prime/models/__init__.py for the full
picture and docs/internal/PRIME_APP_GAP_ANALYSIS_2026-07-11.md for the
evidence trail behind any individual field."""
from __future__ import annotations

from enum import IntEnum, StrEnum
from typing import Any

__all__ = [
    "FurnitureType",
    "NamedShadow",
    "RoomCategory",
    "RoomType",
    "RoomTypeValue",
]


class NamedShadow(StrEnum):
    """The robot's named device shadows (1.0).

    Every method that takes a shadow name accepts one of these or the
    plain string; a StrEnum compares equal to its value. The unnamed
    (classic) shadow is None, not a member.

    ro- shadows are read only, rw- shadows take writes. No robot is known
    to answer na-irbtfeatures. What each one holds:
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#shadows
    """

    CURRENT_STATE = "ro-currentstate"
    STATS = "ro-stats"
    SERVICES = "ro-services"
    CONFIG_INFO = "ro-configinfo"
    SETTINGS = "rw-settings"
    CONNECTION_STATUS = "rw-constatus"
    SCHEDULE = "rw-schedule"
    SOFTWARE = "rw-software"
    FEATURES = "na-irbtfeatures"


class RoomType(IntEnum):
    NOT_RECOGNIZED = 2100
    BEDROOM = 2101
    DINING_ROOM = 2102
    BATHROOM = 2103
    HALLWAY = 2104
    KITCHEN = 2105
    LIVING_ROOM = 2106
    BALCONY = 2107
    OTHER = 2120


class RoomCategory(StrEnum):
    """CONFIRMED (live APK decompilation, via
    P2MapRoomMetadata$Serializer.serialize()): the room-category value
    written into SetRoomMetadataV1's room_metadata.type -- a
    COMPLETELY SEPARATE enum from RoomType above, despite both being
    "what kind of room is this". RoomType (2100-2120 int codes) belongs
    to the app-deprecated SetRoomTypeV1/RenameRoomV1 command family.
    This one belongs to SetRoomMetadataV1, the app's current path, and
    has its own distinct wire representation.

    THE ACTUAL TRAP THIS CLASS EXISTS TO DOCUMENT: the underlying
    Kotlin enum (P2MapRoomInfo.RoomType.Value) has its own `raw` field
    with camelCase values ("diningRoom", "livingRoom") -- the
    NATURAL-LOOKING thing to assume the serializer uses. It does NOT.
    The serializer calls `type.name().toLowerCase()` -- the Kotlin enum
    CONSTANT NAME itself, lowercased -- which gives snake_case
    ("dining_room", "living_room"), not the raw field's camelCase. Two
    of nine values would have been wrong (missing their underscore) had
    the more-plausible-looking `raw` field been assumed instead of
    checking the actual serializer call."""

    UNKNOWN = "unknown"
    BEDROOM = "bedroom"
    DINING_ROOM = "dining_room"
    BATHROOM = "bathroom"
    HALLWAY = "hallway"
    KITCHEN = "kitchen"
    LIVING_ROOM = "living_room"
    BALCONY = "balcony"
    OTHER = "other"


class FurnitureType(IntEnum):
    UNKNOWN = 0
    BED = 1
    SOFA = 2
    DINING_TABLE = 3
    COFFEE_TABLE = 4
    TOILET = 5
    LIVING_CHAIR = 6
    LEFT_L_SOFA = 7
    RIGHT_L_SOFA = 8
    CABINET = 9
    REFRIGERATOR = 10
    SIDETABLE = 11
    TVCABINET = 12
    WASHINGMACHINEORDRYER = 13
    LITTER_BOX = 14
    PET_BOWL = 15
    PET_BED = 16
    PET_FEEDER = 17
    CAT_TOWER = 18


def _enum_or_none(enum_cls: type, value: Any) -> Any:
    """Helper function: returns enum_cls(value) if possible, otherwise
    the raw value (instead of raising a ValueError) -- the server may
    introduce new values that this library version doesn't know yet."""
    if value is None:
        return None
    try:
        return enum_cls(value)
    except ValueError:
        return value

class RoomTypeValue(IntEnum):
    """Room type as the SDK's map data model numbers it (app 3.0.0,
    `IrobotP2MapRoomTypeValue`).

    A THIRD NUMBERING FOR THE SAME NINE CATEGORIES. `RoomType` carries
    2100-2120, which is what `SetRoomType` writes; the GeoJSON bundle
    carries strings, which is what `RoomCategory` models; this is what
    `p2_map_room_info.value` uses.

    They correspond exactly -- 2101, 1 and "bedroom" are one room --
    and confusing them is silent in both directions. A `1` looked up in
    `RoomType` finds nothing, and an edit built from this space would
    write 1 where 2101 was meant.

    Not wired into a parser: no payload this project holds carries
    `p2_map_room_info`. Named so that a small integer in a room-type
    field is recognisable rather than mistaken for a truncated edit
    code."""

    UNKNOWN = 0
    BEDROOM = 1
    DINING_ROOM = 2
    BATHROOM = 3
    HALLWAY = 4
    KITCHEN = 5
    LIVING_ROOM = 6
    BALCONY = 7
    OTHER = 8
