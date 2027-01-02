"""Parts of a robot, their counters and names, and the serial number.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/parts.md"""
from __future__ import annotations


from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from ._shape import _as_list, _moment, _readable


__all__ = [
    "CatalogPart",
    "PartsCatalog",
    "RobotPart",
    "RobotPartsInfo",
    "RobotSerialInfo",
]

@dataclass(frozen=True)
class RobotSerialInfo:
    """Serial number and model, from `PrimeRestClient.get_serial_number_data()`. Do
    not log `serial_number`, `robot_id` and `serial_history`.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/parts.md#fields-of-the-serial-number"""

    robot_id: str | None = field(default=None, repr=False)
    serial_number: str | None = field(default=None, repr=False)
    built_as_sku: str | None = None
    family_variant: str | None = None
    is_raas: bool | None = None
    is_refurbished: bool | None = None
    is_smartcare: bool | None = None
    min_utc_reg_date: int | None = None
    name: str | None = None
    sku: str | None = None
    series: str | None = None
    family: str | None = None
    serial_history: list[dict[str, Any]] = field(default_factory=list, repr=False)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RobotSerialInfo:
        if not isinstance(data, dict):
            return cls()
        return cls(
            robot_id=data.get("RobotID"),
            serial_number=data.get("SerialNumber"),
            built_as_sku=data.get("built_as_sku"),
            family_variant=data.get("family_variant"),
            is_raas=data.get("is_raas"),
            is_refurbished=data.get("is_refurbished"),
            is_smartcare=data.get("is_smartcare"),
            min_utc_reg_date=data.get("min_utc_reg_date"),
            name=data.get("name"),
            sku=data.get("sku"),
            series=data.get("series"),
            family=data.get("family"),
            serial_history=_as_list(data.get("serial_history")),
        )


def _counted(number: object) -> int | None:
    return number if type(number) is int and number >= 0 else None


@dataclass(frozen=True)
class RobotPart:
    """How worn a part is: `percent_used` and `minutes_left`. `count_type` says what
    `count_used` and `count_remaining` count. In those and in `counter` -1 means that the
    cloud does not count it.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/parts.md#fields-of-a-counter"""

    part_id: str = ""
    counter: int | None = None
    minutes_remaining: int | None = None
    last_updated_ts: int | None = None
    count_type: str | None = None
    count_remaining: int | None = None
    count_used: int | None = None
    counter_category: str | None = None
    reset_by: str | None = None

    def __repr__(self) -> str:
        return _readable(self, {
            "counter": ("percent_used",), "minutes_remaining": ("minutes_left",),
            "last_updated_ts": ("last_updated_at",)})

    @property
    def percent_used(self) -> int | None:
        """From `counter`: 0 is new, and more than 100 is overdue. None when it is not counted."""
        return _counted(self.counter)

    @property
    def minutes_left(self) -> int | None:
        """From `minutes_remaining`. None when it is not counted by time."""
        return _counted(self.minutes_remaining)

    @property
    def last_updated_at(self) -> datetime | None:
        """`last_updated_ts` as a time in UTC."""
        return _moment(self.last_updated_ts)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RobotPart:
        if not isinstance(data, dict):
            return cls()
        return cls(
            part_id=data.get("part_id", ""),
            counter=data.get("counter"),
            minutes_remaining=data.get("minutes_remaining"),
            last_updated_ts=data.get("last_updated_ts"),
            count_type=data.get("count_type"),
            count_remaining=data.get("count_remaining"),
            count_used=data.get("count_used"),
            counter_category=data.get("counter_category"),
            reset_by=data.get("reset_by"),
        )


@dataclass(frozen=True)
class RobotPartsInfo:
    """The counters of a robot, from `get_robot_parts()`."""

    robot_id: str | None = field(default=None, repr=False)
    num_parts: int | None = None
    parts: list[RobotPart] = field(default_factory=list)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RobotPartsInfo:
        if not isinstance(data, dict):
            return cls()
        return cls(
            robot_id=data.get("robot_id"),
            num_parts=data.get("num_parts"),
            parts=[RobotPart.from_json(p) for p in _as_list(data.get("parts"))],
        )


@dataclass(frozen=True)
class CatalogPart:
    """A part in the catalogue of a model. The `*_id` fields name texts inside the
    app, they are not texts.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/parts.md#fields-of-the-catalogue"""

    part_id: str = ""
    part_name: str | None = None
    part_name_id: str | None = None
    sku: str | None = None
    clean_interval: str | None = None
    clean_interval_text_id: str | None = None
    replace_interval: str | None = None
    replace_interval_text_id: str | None = None
    image: str | None = None
    guide_url: str | None = None
    buy_url: str | None = None
    robot_health_image: str | None = None
    robot_health_description_id: str | None = None
    scripted_id: str | None = None
    part_category: str | None = None
    counter_enabled: bool | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CatalogPart:
        if not isinstance(data, dict):
            return cls()
        return cls(
            # A null id is no id, not the text "None".
            part_id="" if data.get("part_id") is None else str(data["part_id"]),
            part_name=data.get("part_name"),
            part_name_id=data.get("part_name_id"),
            sku=data.get("sku"),
            clean_interval=data.get("clean_interval"),
            clean_interval_text_id=data.get("clean_interval_text_id"),
            replace_interval=data.get("replace_interval"),
            replace_interval_text_id=data.get("replace_interval_text_id"),
            image=data.get("image"),
            guide_url=data.get("guide_url"),
            buy_url=data.get("buy_url"),
            robot_health_image=data.get("robot_health_image"),
            robot_health_description_id=data.get("robot_health_description_id"),
            scripted_id=data.get("scripted_ID"),
            part_category=data.get("part_category"),
            counter_enabled=data.get("counter_enabled"),
        )


@dataclass(frozen=True)
class PartsCatalog:
    """The parts of a model and its shop page, from `get_parts_catalog()`."""

    buy_parts_url: str | None = None
    parts: list[CatalogPart] = field(default_factory=list)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PartsCatalog:
        if not isinstance(data, dict):
            return cls()
        return cls(
            buy_parts_url=data.get("buyPartsUrl"),
            parts=[
                CatalogPart.from_json(p)
                for p in _as_list(data.get("parts"))
                if isinstance(p, dict)
            ],
        )

    def part(self, part_id: str | int) -> CatalogPart | None:
        """The entry for the `part_id` of a counter, or None. Ids belong to a model,
        so use the catalogue of the robot's own model."""
        return next((p for p in self.parts if p.part_id == str(part_id)), None)
