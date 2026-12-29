"""Favorites, the saved cleanings of the app.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from .mission_control import RoutineCommand

__all__ = [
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
    is_default: bool = False
    is_deleted: bool = False
    is_hidden: bool = False
    modification_secs: str | None = None
    version: str | None = None
    command_defs: list[RoutineCommand] = field(default_factory=list)
    creation_timestamp: int | None = None
    last_user_modified: int | None = None
    last_modified: int | None = None
    time_estimates: list[FavoriteTimeEstimate] | None = None
    favorite_id: str | None = None

    def to_json(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "default": self.is_default,
            "deleted": self.is_deleted,
            "hidden": self.is_hidden,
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
