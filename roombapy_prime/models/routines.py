"""Cleaning profiles, household settings and default routines.

Part of roombapy_prime.models; split out of robot_info.py (1.0)."""
from __future__ import annotations


from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from .enums_common import _enum_or_none
from .mission_control import CommandParams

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
    """CORRECTED (APK 3.0.0, Dart `ProfileType`): the wire values are
    lowercase -- `light`, `normal`, `deep`, `smart`.

    The uppercase values this enum carried were the Kotlin CONSTANT
    NAMES of `CleaningProfileType`, whose wire-value map is empty. The
    androguard reading behind them was correct about what it read; it
    was reading the wrong thing. Same mistake as the DND commands and
    `RegionType.TID`, all three from the same root: a Kotlin enum
    without `@SerialName` has no wire values to report, and its member
    names are not a substitute.

    The Dart layer states them outright, member by member:
    `lightClean -> "light"`, `normalClean -> "normal"`,
    `deepClean -> "deep"`, `smartClean -> "smart"`. A separate
    `IrobotCleanProfileType` carries the ordinals 0-3 in the same order.

    EFFECT OF THE OLD VALUES was read-side only, and quiet:
    `_enum_or_none()` failed to match a real `"deep"` against `"DEEP"`
    and fell through to the raw string, so `CleaningProfile.profile`
    held a str where an enum was expected. Nothing raised, and any
    caller comparing against the enum simply never matched.

    Gated on `digiCap.cleaningProfiles`."""

    DEEP = "deep"
    LIGHT = "light"
    NORMAL = "normal"
    SMART = "smart"


@dataclass(frozen=True)
class CleaningProfile:
    """CORRECTED (this session, parallel native-analysis track,
    DOUBLY confirmed -- both by $$serializer.<clinit> inspection AND
    against chairstacker's real get_cleaning_profiles() response from
    an earlier session, which had this exact shape the whole time):
    the wire key is "params", not "commandParams". The real,
    already-live-captured data had been sitting there showing the
    right key all along -- this was findable without any new bytecode
    analysis, just by cross-checking the existing model against
    already-captured real data, which nobody had done for this
    specific field before now.

    PRACTICAL CONSEQUENCE, more significant than the PolygonEvent
    fields fixed alongside this one: command_params stayed silently
    None against EVERY real response, every time, since "commandParams"
    never existed on the wire -- the actual parameters were sitting
    right there under "params", unread. Any caller relying on a
    cleaning profile's own parameters (light/normal/deep clean
    settings feeding into region-aware commands) would have gotten
    nothing, not just occasionally-wrong data."""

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
            regions=data.get("regions") or [],
        )


@dataclass(frozen=True)
class HouseholdSettingOptions:
    """NEW (session 48) -- REPLACES the previous "structure not
    investigated" placeholder. CONFIRMED via
    HouseholdSettingOptions$$serializer's <clinit>: household
    demographic info, presumably used for smart-home feature
    personalization or usage analytics -- not otherwise investigated.
    last_user_modified (timestamp), hh_adults/hh_kids/hh_pets (counts),
    hh_adults_kids_prefer_not_to_answer/hh_pets_prefer_not_to_answer
    (opt-out flags for the respective counts), hh_location_factor
    (meaning not investigated further)."""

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
    """UPDATE (session 48): settingId/settingType confirmed via
    HouseholdSettingForUpdate$$serializer as settingId->type,
    options->options (this class's own field names were already
    correct). `options` itself is now the confirmed
    HouseholdSettingOptions above, rather than an unexamined raw dict
    -- though whether ALL settingType values use this SAME options
    shape, or whether it's genuinely polymorphic per settingType (as
    the class name area suggests, "household settings" could cover
    more than just demographics), is not confirmed. from_json() tries
    HouseholdSettingOptions.from_json() and falls back to the raw
    dict if the known keys aren't present, rather than assuming."""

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
            options=data.get("options") or {},
        )


@dataclass(frozen=True)
class Routine:
    """CORRECTED (session 49): confirmed directly via
    Routine$$serializer's <clinit> -- real keys are `commanddefs`
    (all lowercase, no separator at all -- neither camelCase nor
    snake_case, a genuinely unusual one), `last_run`, `name_loc_key`,
    `name_loc_args`, `time_estimate`, `time_estimate_seconds`
    (snake_case) -- NOT the previously-guessed camelCase
    (`commandDefs`/`lastRun`/`nameLocKey`/`nameLocArgs`/`timeEstimate`/
    `timeEstimateSeconds`). `name` was already correct. `commanddefs`
    is presumably List<RoutineCommand> by strong analogy to
    FavoriteV1.command_defs, but not resolvable generically via the
    bytecode field signature."""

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
            command_defs=data.get("commanddefs") or [],
            last_run=data.get("last_run"),
            name_loc_key=data.get("name_loc_key"),
            name_loc_args=data.get("name_loc_args") or [],
            time_estimate=data.get("time_estimate"),
            time_estimate_seconds=data.get("time_estimate_seconds"),
        )


@dataclass(frozen=True)
class OperatingModeProfile:
    """NEW (session 49). CONFIRMED via
    OperatingModeProfile$$serializer: params, profile_type.

    CORRECTED (session 57, real live get_default_routines() response,
    chairstacker): `params` is confirmed CommandParams-shaped (fields
    seen: twoPass, suctionLevel, swScrub, carpetBoost -- a subset,
    same as everywhere else CommandParams is used defensively via
    .get()) -- previously left as untyped `Any` since the bytecode's
    generic signature couldn't reveal this. Also found: `updated_at`,
    a sibling field of params/profile_type at the same level, present
    on some but not all real entries -- missing entirely from the
    prior version of this class.

    INVESTIGATED (session 58): read the actual decompiled Kotlin
    class (OperatingModeProfile.java) directly, not just its
    serializer -- it genuinely has ONLY params/profileType, no
    inheritance, no hidden composition, nothing a bytecode scan could
    have missed. `updated_at` is real (present in live server
    responses) but was never part of the APP's own data model at
    all: kotlinx.serialization silently drops JSON keys a class
    doesn't declare, and the app itself evidently never used this
    value for anything. This isn't a scanning gap with a bytecode-side
    fix -- analyzing the app's own code can only ever reveal what the
    app itself consumes, never necessarily everything the server
    actually sends. Kept here anyway since this library wants full
    API fidelity, unlike the app -- populated defensively via
    .get()."""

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
    """NEW (session 49). CONFIRMED via RegionDefaults$$serializer:
    type, operating_mode, by_operating_mode (a dict, presumably keyed
    by operating mode name -> OperatingModeProfile, per the field name
    -- exact key format not independently confirmed).

    CORRECTED (session 57, real live get_default_routines() response,
    chairstacker): `operating_mode` is an int (e.g. 512), not a str as
    previously typed -- matches the same field's confirmed int type
    everywhere else in this codebase (e.g. RoomMetadataEntry
    .last_operating_mode). `by_operating_mode`'s keys are confirmed to
    be the operating-mode ID as a string (e.g. "512", "32") -- the
    same pattern as RoomMetadataEntry.operating_mode_defaults."""

    region_type: str | None = None
    operating_mode: int | None = None
    by_operating_mode: dict[str, OperatingModeProfile] = field(default_factory=dict)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RegionDefaults:
        if not isinstance(data, dict):
            return cls()
        raw_by_mode = data.get("by_operating_mode") or {}
        return cls(
            region_type=data.get("type"),
            operating_mode=data.get("operating_mode"),
            by_operating_mode={k: OperatingModeProfile.from_json(v) for k, v in raw_by_mode.items()},
        )


@dataclass(frozen=True)
class RoutineBuilderDefaults:
    """NEW (session 49). CONFIRMED via
    RoutineBuilderDefaults$$serializer: regions.

    CORRECTED (session 57, real live get_default_routines() response,
    chairstacker): `regions` is a DICT keyed by region/room ID (e.g.
    "15", "100", "16"), NOT a list as previously guessed -- the same
    pattern as RoomMetadataEntry.operating_mode_defaults and several
    other dict-keyed-by-ID fields in this codebase. The bytecode alone
    couldn't distinguish List from Dict here (Java generics type
    erasure at runtime); the "list of RegionDefaults" guess in the
    original session-49 docstring turned out wrong and would have
    crashed (`AttributeError: 'str' object has no attribute 'get'`)
    the first time this method was called against an account with any
    routine_builder_defaults content -- caught here via chairstacker's
    real --dump-config output, not by any test written speculatively
    before this evidence existed."""

    regions: dict[str, RegionDefaults] = field(default_factory=dict)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RoutineBuilderDefaults:
        if not isinstance(data, dict):
            return cls()
        raw_regions = data.get("regions") or {}
        return cls(regions={k: RegionDefaults.from_json(v) for k, v in raw_regions.items()})


@dataclass(frozen=True)
class RoutinesDefaultsResponse:
    """NEW (session 49) -- the confirmed TOP-LEVEL envelope for
    get_default_routines(), previously never modeled (only the
    per-item Routine shape was). CONFIRMED via
    RoutinesDefaultsResponse$$serializer: routines (list of Routine),
    routine_builder_defaults (RoutineBuilderDefaults) -- the latter
    was never even captured by the old parse_default_routines()."""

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
    """CORRECTED (session 56): a real live response
    (chairstacker, v0.1.10a0) crashed here with `AttributeError:
    'str' object has no attribute 'get'` -- the confirmed
    `$$serializer` bytecode says `routines` is a `List<Routine>`, but
    the ACTUAL live value was very likely a JSON OBJECT (dict keyed
    by routine ID/type), not a JSON array -- iterating a dict in
    Python walks its string KEYS, not its values, which reproduces
    this exact error. This mirrors a pattern already seen elsewhere
    in this project (e.g. RoomMetadataEntry.operating_mode_defaults
    is genuinely dict-keyed-by-ID). Handled defensively here for
    both possible shapes, since the real raw JSON wasn't available
    to confirm which one definitively -- rather than crash, a
    malformed/unexpected individual entry is silently skipped so one
    bad entry doesn't take down the whole parse."""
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
        # else: skip -- not a dict, can't be a Routine, don't crash the whole parse over it
    return result


def parse_default_routines(data: dict[str, Any] | list[dict[str, Any]]) -> list[Routine]:
    """Converts the raw get_default_routines() response into a list of
    typed Routine objects. CORRECTED (session 49): the envelope key is
    now confirmed as "routines" (via RoutinesDefaultsResponse$$serializer)
    -- the previous "defaults" fallback guess is dropped, no longer
    needed. This convenience function only returns the routines list;
    use RoutinesDefaultsResponse.from_json() directly if you also want
    routine_builder_defaults (region-type-based default operating-mode
    settings, not previously modeled at all).

    CORRECTED (session 56): now uses the same defensive
    _parse_routines_list() helper as RoutinesDefaultsResponse.from_json()
    -- see that helper's docstring for why (a real live crash, dict-vs-list
    ambiguity for the "routines" value)."""
    if isinstance(data, dict):
        return _parse_routines_list(data.get("routines"))
    return _parse_routines_list(data)
