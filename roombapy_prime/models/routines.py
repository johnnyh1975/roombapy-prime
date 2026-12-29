"""Cleaning profiles, suggestions of iRobot and household settings.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md"""
from __future__ import annotations


from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from .enums_common import _enum_or_none
from .mission_control import CommandParams

from ._shape import _as_list, _as_dict
__all__ = [
    "CleaningProfile",
    "CleaningProfileType",
    "HouseholdSetting",
    "HouseholdSettingOptions",
    "OperatingModeProfile",
    "RegionDefaults",
    "Routine",
    "RoutineBuilderDefaults",
    "RoutinesDefaultsResponse",
    "parse_default_routines",
]

class CleaningProfileType(StrEnum):
    """The levels of cleaning the app offers."""

    DEEP = "deep"
    LIGHT = "light"
    NORMAL = "normal"
    SMART = "smart"


@dataclass(frozen=True)
class CleaningProfile:
    """What a level of cleaning means on a robot, one entry of
    `PrimeRestClient.get_cleaning_profiles()`.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md#cleaning-profiles"""

    profile: CleaningProfileType | str | None = None
    command_params: CommandParams | None = None
    regions: list[Any] = field(default_factory=list)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CleaningProfile:
        if not isinstance(data, dict):
            return cls()
        params_data = data.get("params")
        return cls(
            profile=_enum_or_none(CleaningProfileType, data.get("profile")),
            command_params=CommandParams.from_json(params_data) if params_data else None,
            regions=_as_list(data.get("regions")),
        )


@dataclass(frozen=True)
class HouseholdSettingOptions:
    """What the app asks about the household: how many adults, children and pets."""

    last_user_modified: int | None = None
    hh_adults: int | None = None
    hh_kids: int | None = None
    hh_pets: int | None = None
    hh_adults_kids_prefer_not_to_answer: bool | None = None
    hh_pets_prefer_not_to_answer: bool | None = None
    hh_location_factor: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> HouseholdSettingOptions:
        if not isinstance(data, dict):
            return cls()
        return cls(
            last_user_modified=data.get("last_user_modified"),
            hh_adults=data.get("hh_adults"),
            hh_kids=data.get("hh_kids"),
            hh_pets=data.get("hh_pets"),
            hh_adults_kids_prefer_not_to_answer=data.get("hh_adults_kids_prefer_not_to_answer"),
            hh_pets_prefer_not_to_answer=data.get("hh_pets_prefer_not_to_answer"),
            hh_location_factor=data.get("hh_location_factor"),
        )


@dataclass(frozen=True)
class HouseholdSetting:
    """A setting of a household. `options` is as sent;
    `HouseholdSettingOptions.from_json()` reads the kind known so far."""

    setting_id: str | None = None
    setting_type: str | None = None
    options: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> HouseholdSetting:
        if not isinstance(data, dict):
            return cls()
        return cls(
            setting_id=data.get("settingId"),
            setting_type=data.get("settingType"),
            options=_as_dict(data.get("options")),
        )


@dataclass(frozen=True)
class Routine:
    """A cleaning iRobot suggests for a map. `command_defs` is as sent.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md#fields-of-a-suggestion"""

    name: str | None = None
    command_defs: list[dict[str, Any]] = field(default_factory=list)
    last_run: int | None = None
    name_loc_key: str | None = None
    name_loc_args: list[str] = field(default_factory=list)
    time_estimate: int | None = None
    time_estimate_seconds: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Routine:
        if not isinstance(data, dict):
            return cls()
        return cls(
            name=data.get("name"),
            command_defs=_as_list(data.get("commanddefs")),
            last_run=data.get("last_run"),
            name_loc_key=data.get("name_loc_key"),
            name_loc_args=_as_list(data.get("name_loc_args")),
            time_estimate=data.get("time_estimate"),
            time_estimate_seconds=data.get("time_estimate_seconds"),
        )


@dataclass(frozen=True)
class OperatingModeProfile:
    """The settings of a room for one operating mode."""

    params: CommandParams | None = None
    profile_type: str | None = None
    updated_at: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> OperatingModeProfile:
        if not isinstance(data, dict):
            return cls()
        params_raw = data.get("params")
        return cls(
            params=CommandParams.from_json(params_raw) if isinstance(params_raw, dict) else None,
            profile_type=data.get("profile_type"),
            updated_at=data.get("updated_at"),
        )


@dataclass(frozen=True)
class RegionDefaults:
    """The usual settings of a room. `by_operating_mode` has the mode as a text
    for its key, such as "512"."""

    region_type: str | None = None
    operating_mode: int | None = None
    by_operating_mode: dict[str, OperatingModeProfile] = field(default_factory=dict)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RegionDefaults:
        if not isinstance(data, dict):
            return cls()
        raw_by_mode = _as_dict(data.get("by_operating_mode"))
        return cls(
            region_type=data.get("type"),
            operating_mode=data.get("operating_mode"),
            by_operating_mode={k: OperatingModeProfile.from_json(v) for k, v in raw_by_mode.items()},
        )


@dataclass(frozen=True)
class RoutineBuilderDefaults:
    """The usual settings of each room, by room id."""

    regions: dict[str, RegionDefaults] = field(default_factory=dict)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RoutineBuilderDefaults:
        if not isinstance(data, dict):
            return cls()
        raw_regions = _as_dict(data.get("regions"))
        return cls(regions={k: RegionDefaults.from_json(v) for k, v in raw_regions.items()})


@dataclass(frozen=True)
class RoutinesDefaultsResponse:
    """Suggestions for a map, from `PrimeRestClient.get_default_routines()`.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md#read-the-suggestions"""

    routines: list[Routine] = field(default_factory=list)
    routine_builder_defaults: RoutineBuilderDefaults | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RoutinesDefaultsResponse:
        if not isinstance(data, dict):
            return cls()
        raw_defaults = data.get("routine_builder_defaults")
        return cls(
            routines=_parse_routines_list(data.get("routines")),
            routine_builder_defaults=RoutineBuilderDefaults.from_json(raw_defaults) if raw_defaults else None,
        )


def _parse_routines_list(raw: Any) -> list[Routine]:
    """The routines, sent as a list or as an object by id. Other entries are left out."""
    if raw is None:
        return []
    if isinstance(raw, dict):
        raw = list(raw.values())
    if not isinstance(raw, list):
        return []
    result = []
    for entry in raw:
        if isinstance(entry, dict):
            result.append(Routine.from_json(entry))
    return result


def parse_default_routines(data: dict[str, Any] | list[dict[str, Any]]) -> list[Routine]:
    """Only the suggestions of an answer. `RoutinesDefaultsResponse.from_json()`
    has the usual settings of the rooms too."""
    if isinstance(data, dict):
        return _parse_routines_list(data.get("routines"))
    return _parse_routines_list(data)
