"""Households, their users and robots.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#read-the-schedule"""
from __future__ import annotations


from dataclasses import dataclass, field
from typing import Any
from ._shape import _as_list


__all__ = [
    "Household",
    "HouseholdRobot",
    "HouseholdUser",
    "parse_user_households",
]

@dataclass(frozen=True)
class HouseholdRobot:
    """A robot of a household. `robot_id` can differ from the id used everywhere else
    (BLID); `PrimeRobot.robot_id` has it. `entity_id` is `robot#{robot_id}`."""

    household_id: str | None = field(default=None, repr=False)
    entity_id: str | None = field(default=None, repr=False)
    robot_id: str | None = field(default=None, repr=False)
    creation_timestamp: int | None = None
    pmap_sharing: bool | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> HouseholdRobot:
        if not isinstance(data, dict):
            return cls()
        return cls(
            pmap_sharing=data.get("robot_pmap_sharing"),
            household_id=data.get("household_id"),
            entity_id=data.get("entity_id"),
            robot_id=data.get("robot_id"),
            creation_timestamp=data.get("creation_timestamp"),
        )


@dataclass(frozen=True)
class HouseholdUser:
    """A user of a household. `entity_id` is `user#{cognito_id}`."""

    household_id: str | None = field(default=None, repr=False)
    entity_id: str | None = field(default=None, repr=False)
    cognito_id: str | None = field(default=None, repr=False)
    creation_timestamp: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> HouseholdUser:
        if not isinstance(data, dict):
            return cls()
        return cls(
            household_id=data.get("household_id"),
            entity_id=data.get("entity_id"),
            cognito_id=data.get("cognito_id"),
            creation_timestamp=data.get("creation_timestamp"),
        )


@dataclass(frozen=True)
class Household:
    """A household. Schedules and quiet times belong to it. Without a name given by
    the user, `household_name` is "#AUTO_GENERATED_HOUSEHOLD#"."""

    household_id: str | None = field(default=None, repr=False)
    owner_cognito_id: str | None = None
    household_name: str | None = None
    has_precise_location: bool | None = None
    household_robots: list[HouseholdRobot] = field(default_factory=list)
    household_users: list[HouseholdUser] = field(default_factory=list)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Household:
        if not isinstance(data, dict):
            return cls()
        return cls(
            household_id=data.get("household_id"),
            owner_cognito_id=data.get("owner_cognito_id"),
            household_name=data.get("household_name"),
            has_precise_location=data.get("has_precise_location"),
            household_robots=[HouseholdRobot.from_json(r) for r in _as_list(data.get("household_robots"))],
            household_users=[HouseholdUser.from_json(u) for u in _as_list(data.get("household_users"))],
        )


def parse_user_households(
    data: list[dict[str, Any]] | dict[str, Any] | None,
) -> list[Household]:
    """The households of a `get_user_households()` answer as objects. The answer is
    one household or a list of them; empty for anything else."""
    if isinstance(data, dict) and "household_robots" in data:
        data = [data]
    return [Household.from_json(entry) for entry in _as_list(data)]
