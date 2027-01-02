"""Favorites, the saved cleanings of the app.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from ._shape import _as_list
from .mission_control import RoutineCommand
from .mission_history import MissionCommandRecord

__all__ = [
    "ClassicFavorite",
    "FavoriteTimeEstimate",
    "FavoriteV1",
    "TimeEstimateConfidence",
    "TimeEstimateTimeUnit",
]


class TimeEstimateConfidence(StrEnum):
    """How sure an estimate is. The names in capitals are from the app 2.2.4, the
    small ones from 3.0.0. No answer has held any."""

    GOOD_CONFIDENCE = "GOOD_CONFIDENCE"
    POOR_CONFIDENCE = "POOR_CONFIDENCE"
    PARTIAL_CONFIDENCE = "PARTIAL_CONFIDENCE"
    GOOD = "good"
    POOR = "poor"
    PARTIAL = "partial"


class TimeEstimateTimeUnit(StrEnum):
    """The unit of an estimate, in singular and plural."""

    HOUR = "hour"
    HOURS = "hours"
    MINUTE = "minute"
    MINUTES = "minutes"
    SECOND = "second"
    SECONDS = "seconds"


@dataclass(frozen=True)
class FavoriteTimeEstimate:
    """The estimate inside a favorite. It is written, not read."""

    estimate: float
    unit: TimeEstimateTimeUnit
    confidence: TimeEstimateConfidence

    def to_json(self) -> dict[str, Any]:
        return {
            "estimate": self.estimate,
            "unit": self.unit.value,
            "confidence": self.confidence.value,
        }


def stored_command(stored: Any) -> dict[str, Any] | None:
    """A stored command, which comes as an object or as JSON in a text."""
    if isinstance(stored, str):
        try:
            stored = json.loads(stored)
        except ValueError:
            return None
    return stored if isinstance(stored, dict) else None


@dataclass(frozen=True)
class ClassicFavorite:
    """A favorite of a Classic account, from `ClassicRestClient.list_favorites()`.

    `commands` says what it cleans. To run it, send the entry of
    `raw["commanddefs"]` over the local network with roombapy.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md#favorites-of-a-classic-account"""

    favorite_id: str | None = None
    name: str | None = None
    #: Hidden in the app. None when the answer does not say.
    is_hidden: bool | None = None
    commands: list[MissionCommandRecord] = field(default_factory=list)
    #: The unchanged answer for this favorite.
    raw: dict[str, Any] = field(default_factory=dict, repr=False)
    #: How many of its commands could not be read and are missing in `commands`.
    unreadable_commands: int = 0
    #: None when the answer does not say. Seen in the favorites of Prime accounts only.
    is_deleted: bool | None = None

    @classmethod
    def from_json(cls, data: Any) -> ClassicFavorite:
        if not isinstance(data, dict):
            return cls()
        stored = _as_list(data.get("commanddefs"))
        readable = [one for one in map(stored_command, stored) if one is not None]
        return cls(
            favorite_id=data.get("favorite_id"),
            name=data.get("name"),
            is_hidden=data.get("hidden"),
            is_deleted=data.get("deleted"),
            commands=[MissionCommandRecord.from_json(command) for command in readable],
            raw=data,
            unreadable_commands=len(stored) - len(readable),
        )


@dataclass(frozen=True)
class FavoriteV1:
    """A favorite. To change one, take it from `PrimeRestClient.get_favorites()`
    and use `dataclasses.replace()`: the request replaces all of it.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md#fields-of-a-favorite"""

    name: str | None = None
    color: str | None = None
    icon: str | None = None
    order: str | None = None
    display_order: int | None = None
    #: The three flags are None when the cloud did not send them; written back, they
    #: count as False.
    is_default: bool | None = False
    is_deleted: bool | None = False
    is_hidden: bool | None = False
    modification_secs: str | None = None
    version: str | None = None
    command_defs: list[RoutineCommand] = field(default_factory=list)
    creation_timestamp: int | None = None
    last_user_modified: int | None = None
    last_modified: int | None = None
    time_estimates: list[FavoriteTimeEstimate] | None = None
    favorite_id: str | None = None
    #: How many of its commands could not be read and are missing in `command_defs`.
    #: Written back, the favorite loses them.
    unreadable_commands: int = 0

    def to_json(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "default": bool(self.is_default),
            "deleted": bool(self.is_deleted),
            "hidden": bool(self.is_hidden),
            "commanddefs": [c.to_json() for c in self.command_defs],
        }
        if self.name is not None:
            body["name"] = self.name
        if self.color is not None:
            body["color"] = self.color
        if self.icon is not None:
            body["icon"] = self.icon
        if self.order is not None:
            body["order"] = self.order
        if self.display_order is not None:
            body["display_order"] = self.display_order
        if self.modification_secs is not None:
            body["modification_secs"] = self.modification_secs
        if self.version is not None:
            body["version"] = self.version
        if self.creation_timestamp is not None:
            body["creation_timestamp"] = self.creation_timestamp
        if self.last_user_modified is not None:
            body["last_user_modified"] = self.last_user_modified
        if self.last_modified is not None:
            body["last_modified"] = self.last_modified
        if self.time_estimates is not None:
            body["time_estimates"] = [t.to_json() for t in self.time_estimates]
        return body
