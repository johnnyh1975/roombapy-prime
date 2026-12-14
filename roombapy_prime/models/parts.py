"""Serial number, wear parts and the parts catalogue.

Part of roombapy_prime.models; split out of robot_info.py (1.0)."""
from __future__ import annotations


from dataclasses import dataclass, field
from typing import Any
from ._shape import _as_list


__all__ = [
    "CatalogPart",
    "PartsCatalog",
    "RobotPart",
    "RobotPartsInfo",
    "RobotSerialInfo",
]

@dataclass(frozen=True)
class RobotSerialInfo:
    """Confirmed (real live response, chairstacker,
    get_serial_number_data()). "family" observed as "Roomba Combo"
    (vacuum+mop combo device), "series" as "G1". is_raas presumably
    "Robot as a Service" (subscription/rental model), is_smartcare
    presumably a maintenance-contract flag -- both names taken from
    the JSON, their exact meaning not further investigated."""

    robot_id: str | None = None
    serial_number: str | None = None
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
    serial_history: list[dict[str, Any]] = field(default_factory=list)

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


@dataclass(frozen=True)
class RobotPart:
    """Confirmed (real live response): part_id, counter,
    minutes_remaining (-1 if not time-based), last_updated_ts
    (optional, not present for every part), count_type,
    count_remaining, count_used, counter_category, reset_by.

    THE VALUE SETS ARE THE PRIME APP'S (3.2.0 enums), kept as strings so
    a value the app does not know yet still arrives:

    - `count_type` (`AssetHealthCountType`): "minutes", "missions",
      "combo_missions", "evacs", "pad_washes_used", "sqft", "battery".
      The app turns minutes into hours and shows no remaining-count text
      at all for "battery".
    - `counter_category` (`AssetHealthCounterCategory`): "replacement"
      or "maintenance" -- whether confirming the part means it was
      replaced or cleaned. Both are the same reset.
    - `reset_by` (`AssetHealthResetBy`): "user" or "auto". This said
      "cloud"; the app has no such value.
    - `counter` is percent used, and the app clamps it to 0-100 before
      drawing it. It is passed on unclamped here."""

    part_id: str = ""
    counter: int | None = None
    minutes_remaining: int | None = None
    last_updated_ts: int | None = None
    count_type: str | None = None
    count_remaining: int | None = None
    count_used: int | None = None
    counter_category: str | None = None
    reset_by: str | None = None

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
    """Confirmed (real live response, get_robot_parts()): robot_id,
    num_parts, parts (list of RobotPart)."""

    robot_id: str | None = None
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
    """One part of a model, from the parts catalogue (NEW in 0.6.0, see
    rest_client.py::get_parts_catalog()).

    WHAT THE CATALOGUE ADDS TO THE COUNTERS. get_robot_parts() says how
    worn a part is and nothing else: no name, no care guide, no link to
    a replacement. This is the other half, per model rather than per
    robot, and joined on `part_id`.

    THE FIELDS, AND HOW SURE EACH IS. The app's `AssetPartDto` declares
    seven: part_id, part_name, robot_health_image,
    robot_health_description_id, buy_url, guide_url and, since app
    3.2.0, counter_enabled. The rest are what the live catalogue
    returned for six models (R980020, i715020, j715020, s955020,
    e515020, R690020): the app reads none of them, and they are kept
    because they are what a caller wants -- `sku` carries the
    replacement part numbers, `*_text_id` the interval keys.

    `counter_enabled` was absent from all six answers. False, where it
    arrives, says the cloud keeps no counter for the part, which is the
    likeliest reading of a counter that never moves.

    Text fields are keys or links, not prose: `part_name_id`,
    `*_text_id` and `robot_health_description_id` name strings in the
    app's own language packs, and `image` is an identifier, not a URL.
    `clean_interval` and `replace_interval` arrived empty in every
    answer."""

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
            # A null id is no id, not the string "None".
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
    """The parts catalogue for one model (NEW in 0.6.0): a shop link for
    the model and its parts. `buyPartsUrl` and `parts`, as the app's
    `AssetPartsDto` declares and the live catalogue returned."""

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
        """The entry for a counter's `part_id`, or None. Part ids are
        numbered per model, so join a robot's counters only against its
        own model's catalogue."""
        return next((p for p in self.parts if p.part_id == str(part_id)), None)
