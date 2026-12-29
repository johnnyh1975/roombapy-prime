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
    """The kind of a room as `SetRoomTypeV1` sends it.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#kinds-of-rooms"""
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
    """The kind of a room as `SetRoomMetadataV1` sends it: with an underscore, not
    as `diningRoom`.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#kinds-of-rooms"""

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
    """The kind of a room as the app numbers it inside. No robot has sent it; it is
    not a `RoomType`.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#kinds-of-rooms"""

    UNKNOWN = 0
    BEDROOM = 1
    DINING_ROOM = 2
    BATHROOM = 3
    HALLWAY = 4
    KITCHEN = 5
    LIVING_ROOM = 6
    BALCONY = 7
    OTHER = 8
