"""Settings of a robot, and what it can do (`cap`, `digiCap`).

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md"""
from __future__ import annotations


from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal, TypedDict, cast

from .mission_control import PadWetnessParam

from ._shape import _as_dict, _readable
__all__ = [
    "BinEmptying",
    "CapabilityFlags",
    "ChargeLight",
    "ClassicSettingsChanges",
    "CommonSettingsChanges",
    "CutHeightStatus",
    "DigiCap",
    "FilterPackStatus",
    "Langs2Status",
    "ObstacleAvoidance",
    "PadWashing",
    "PadWashingHeat",
    "MopWetness",
    "Passes",
    "PrecheckStatus",
    "RobotSettings",
    "PrimeSettingsChanges",
    "StainMode",
    "SuctionMode",
    "SuctionPower",
]

@dataclass(frozen=True)
class PrecheckStatus:
    """Whether the robot could start now. Known from the app; no answer seen."""

    readiness: Any | None = None
    readiness_time: Any | None = None
    weather: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PrecheckStatus:
        if not isinstance(data, dict):
            return cls()
        return cls(
            readiness=data.get("readiness"),
            readiness_time=data.get("readinessTm"),
            weather=data.get("weather"),
        )


@dataclass(frozen=True)
class FilterPackStatus:
    """What is left of the filter, in percent, and when it was last reset. Known
    from the app; no answer seen."""

    pct_left: int | None = None
    last_reset_time: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> FilterPackStatus:
        if not isinstance(data, dict):
            return cls()
        return cls(pct_left=data.get("pctLeft"), last_reset_time=data.get("lastRstTm"))


@dataclass(frozen=True)
class CutHeightStatus:
    """Cutting height in millimetres. Probably for a mower; known from the app."""

    current_mm: int | None = None
    desired_mm: int | None = None
    min_mm: int | None = None
    max_mm: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CutHeightStatus:
        if not isinstance(data, dict):
            return cls()
        return cls(
            current_mm=data.get("currentMM"),
            desired_mm=data.get("desiredMM"),
            min_mm=data.get("minMM"),
            max_mm=data.get("maxMM"),
        )


@dataclass(frozen=True)
class Langs2Status:
    """The languages of a robot.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#languages"""

    a_slots: Any | None = None
    #: The languages the robot offers, under `langs`.
    d_langs: Any | None = None
    langs: Any | None = None
    pack_id: Any | None = None
    #: The language in use, a text such as "en-US".
    s_lang: Any | None = None
    s_ver: Any | None = None
    u_langs: Any | None = None
    ver: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Langs2Status:
        if not isinstance(data, dict):
            return cls()
        return cls(
            a_slots=data.get("aSlots"),
            d_langs=data.get("dLangs"),
            langs=data.get("langs"),
            pack_id=data.get("packId"),
            s_lang=data.get("sLang"),
            s_ver=data.get("sVer"),
            u_langs=data.get("uLangs"),
            ver=data.get("ver"),
        )


class Passes(StrEnum):
    """How often the robot goes over the floor."""

    #: The robot decides, more often where it is dirty.
    AUTO = "auto"
    ONE = "one"
    TWO = "two"


class SuctionMode(StrEnum):
    """When the robot sucks more than usual. `suction_level` of a Prime robot is another
    setting."""

    NORMAL = "normal"
    #: More on carpet.
    CARPET = "carpet"
    #: Always more.
    HIGH = "high"


class ObstacleAvoidance(StrEnum):
    """What a Classic robot with a camera avoids."""

    AUTO = "auto"
    DOCKS_ONLY = "docks_only"
    OFF = "off"


class ChargeLight(StrEnum):
    """When the light ring of a Classic robot shows something on the dock."""

    DOCKING_AND_CHARGING = "docking_and_charging"
    DOCKING = "docking"
    OFF = "off"


class SuctionPower(StrEnum):
    """How strongly a Prime robot sucks."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    TURBO = "turbo"


class MopWetness(StrEnum):
    """How wet the robot mops."""

    DAMP = "damp"
    MODERATE = "moderate"
    WET = "wet"


class BinEmptying(StrEnum):
    """When the dock of a Prime robot empties the bin."""

    EVERY_MISSION = "every_mission"
    EVERY_SECOND_MISSION = "every_second_mission"
    EVERY_THIRD_MISSION = "every_third_mission"
    #: At each return to the dock, also in the middle of a mission.
    EVERY_RETURN = "every_return"
    #: After `bin_emptying_square_feet`.
    BY_AREA = "by_area"


class PadWashing(StrEnum):
    """When the dock of a Prime robot washes the pad."""

    EVERY_ROOM = "every_room"
    #: After `pad_washing_minutes`.
    BY_TIME = "by_time"
    #: After `pad_washing_square_feet`.
    BY_AREA = "by_area"
    #: Before and after a mission.
    EVERY_MISSION = "every_mission"
    #: Before and after a mission, and when it fills up with water.
    EVERY_REFILL = "every_refill"
    #: As EVERY_REFILL, and between the rooms.
    EVERY_REFILL_AND_ROOM = "every_refill_and_room"


class PadWashingHeat(StrEnum):
    """How warm the water is for it."""

    OFF = "off"
    NORMAL = "normal"
    HIGH = "high"


class StainMode(StrEnum):
    """What a Prime robot does when it sees a stain."""

    IGNORE = "ignore"
    AVOID = "avoid"
    CLEAN = "clean"


#: The level on a pad plate, and on every pad of a Classic robot.
MOP_WETNESS_LEVELS: dict[str, int] = {
    MopWetness.DAMP: 1, MopWetness.MODERATE: 2, MopWetness.WET: 3}

#: What each choice is on the wire. Keys that stand together go out together: a Classic
#: robot drops one that comes alone, without an answer.
SETTING_CHOICES: dict[str, dict[StrEnum, dict[str, bool | int]]] = {
    "passes": {
        Passes.AUTO: {"noAutoPasses": False, "twoPass": False},
        Passes.ONE: {"noAutoPasses": True, "twoPass": False},
        Passes.TWO: {"noAutoPasses": True, "twoPass": True},
    },
    "suction_mode": {
        SuctionMode.NORMAL: {"carpetBoost": False, "vacHigh": False},
        SuctionMode.CARPET: {"carpetBoost": True, "vacHigh": False},
        SuctionMode.HIGH: {"carpetBoost": False, "vacHigh": True},
    },
    "obstacle_avoidance": {
        ObstacleAvoidance.AUTO: {"odoaMode": 0},
        ObstacleAvoidance.DOCKS_ONLY: {"odoaMode": 1},
        ObstacleAvoidance.OFF: {"odoaMode": 2},
    },
    "charge_light": {
        ChargeLight.DOCKING_AND_CHARGING: {"chrgLrPtrn": 0},
        ChargeLight.DOCKING: {"chrgLrPtrn": 1},
        ChargeLight.OFF: {"chrgLrPtrn": 2},
    },
    "suction_power": {
        SuctionPower.LOW: {"suctionLevel": 1},
        SuctionPower.MEDIUM: {"suctionLevel": 2},
        SuctionPower.HIGH: {"suctionLevel": 3},
        SuctionPower.TURBO: {"suctionLevel": 4},
    },
    "bin_emptying": {
        BinEmptying.EVERY_MISSION: {"autoevacFreq": 0},
        BinEmptying.EVERY_SECOND_MISSION: {"autoevacFreq": 1},
        BinEmptying.EVERY_THIRD_MISSION: {"autoevacFreq": 2},
        BinEmptying.EVERY_RETURN: {"autoevacFreq": 4},
    },
    "pad_washing": {
        PadWashing.EVERY_ROOM: {"pwReturn": 0},
        PadWashing.BY_TIME: {"pwReturn": 1},
        PadWashing.BY_AREA: {"pwReturn": 2},
        PadWashing.EVERY_MISSION: {"pwReturn": 100},
        PadWashing.EVERY_REFILL: {"pwReturn": 101},
        PadWashing.EVERY_REFILL_AND_ROOM: {"pwReturn": 102},
    },
    "stain_mode": {
        StainMode.IGNORE: {"sprayMode": 0},
        StainMode.AVOID: {"sprayMode": 1},
        StainMode.CLEAN: {"sprayMode": 2},
    },
    "pad_washing_heat": {
        PadWashingHeat.OFF: {"pwHeat": 0},
        PadWashingHeat.NORMAL: {"pwHeat": 1},
        PadWashingHeat.HIGH: {"pwHeat": 2},
    },
}


def _choice(name: str, number: object) -> Any:
    """The choice with this number. One that this library does not know stays as it was sent."""
    for choice, sent in SETTING_CHOICES[name].items():
        if type(number) is int and [*sent.values()] == [number]:
            return choice
    return number


#: The fields of RobotSettings that have other names to read and to change them by.
SETTING_NAMES: dict[str, tuple[str, ...]] = {
    "autoevac_freq": ("bin_emptying", "bin_emptying_square_feet"),
    "carpet_boost": ("suction_mode",),
    "dry_debris_mode": ("boost_on_dirt",),
    "no_auto_passes": ("passes",),
    "pad_dry_allowed": ("pad_drying_allowed",),
    "pad_dry_duration": ("pad_drying_hours",),
    "pad_wash_allowed": ("pad_washing_allowed",),
    "pad_wash_area_interval": ("pad_washing_square_feet",),
    "pad_wash_heat": ("pad_washing_heat",),
    "pad_wash_return": ("pad_washing",),
    "pad_wash_time_interval": ("pad_washing_minutes",),
    "pad_wetness": ("mop_wetness",),
    "sanitization_mode": ("sanitize_next_mission",),
    "sched_hold": ("schedules_on_hold",),
    "spray_mode": ("stain_mode",),
    "suction_level": ("suction_power",),
    "two_pass": ("passes",),
    "vac_high": ("suction_mode",),
}


@dataclass(frozen=True)
class RobotSettings:
    """The settings of a robot. None means that it did not send that one, and a Prime and a
    Classic robot have different ones. `robot.change_settings()` changes them.

    Every key, its values and what writing it does:
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#settings"""

    audio_volume: int | None = None
    #: Which values a robot takes depends on `CapabilityFlags.autoevac`.
    autoevac_freq: int | None = None
    carpet_boost: bool | None = None
    child_lock: bool | None = None
    #: Text and not an enum, so that a new environment can be read.
    cloud_env: str | None = None
    country: str | None = None
    eco_charge: bool | None = None
    evac_allowed: bool | None = None
    map_upload_allowed: bool | None = None
    name: str | None = None
    no_auto_passes: bool | None = None
    nsmip: int | None = None
    pad_dry_allowed: int | None = None
    pad_dry_duration: int | None = None
    pad_wash_allowed: int | None = None
    pad_wash_area_interval: int | None = None
    #: 0 to 2 say when, 100 to 102 how thoroughly; one replaces the other.
    pad_wash_return: int | None = None
    pad_wash_time_interval: int | None = None
    pad_wetness: PadWetnessParam | None = None
    sched_hold: bool | None = None
    scrub: bool | None = None
    suction_level: int | None = None
    svc_deployment_id: str | None = None
    timezone: str | None = None
    two_pass: bool | None = None
    vac_high: bool | None = None
    #: `langs2` as it was sent; `languages` has it as an object.
    languages_raw: dict[str, Any] | None = None
    pad_wash_heat: int | None = None
    spray_mode: int | None = None
    dry_debris_mode: int | None = None
    #: Counts for one mission, then the robot switches it off.
    sanitization_mode: int | None = None
    precheck: PrecheckStatus | None = None
    filter_pack: FilterPackStatus | None = None
    cut_height: CutHeightStatus | None = None
    languages: Langs2Status | None = None
    #: Classic, as the next five: whether a full bin ends the cleaning.
    stop_when_bin_full: bool | None = None
    #: Whether it cleans the edges of the rooms, too.
    clean_edges: bool | None = None
    #: Less suction and brush.
    gentle_mode: bool | None = None
    #: How far the lanes overlap: 15 on a vacuum, 67 or 85 on a Braava.
    lane_overlap: int | None = None
    #: As sent, when it is a number this library does not know; so is the next one.
    obstacle_avoidance: ObstacleAvoidance | int | None = None
    charge_light: ChargeLight | int | None = None

    def __repr__(self) -> str:
        return _readable(self, SETTING_NAMES)

    @property
    def passes(self) -> Passes | None:
        """How often it goes over the floor, from `no_auto_passes` and `two_pass`."""
        if self.no_auto_passes is False:
            return Passes.AUTO
        if self.no_auto_passes is None or self.two_pass is None:
            return None
        return Passes.TWO if self.two_pass else Passes.ONE

    @property
    def suction_mode(self) -> SuctionMode | None:
        """When it sucks more, from `carpet_boost` and `vac_high`."""
        if self.carpet_boost:
            return SuctionMode.CARPET
        if self.carpet_boost is None or self.vac_high is None:
            return None
        return SuctionMode.HIGH if self.vac_high else SuctionMode.NORMAL

    @property
    def mop_wetness(self) -> MopWetness | int | None:
        """How wet it mops, from `pad_wetness`; as sent when it is none of the three. None
        also when its two pads differ."""
        pads = self.pad_wetness
        if pads is None:
            return None
        # A Braava reports a pad plate beside its two pads, and has none. A Prime robot
        # reports the plate alone.
        level = pads.disposable if pads.reusable is None else pads.reusable
        if level is None:
            level = pads.pad_plate
        elif pads.disposable not in (None, level):
            return None
        return next((one for one in MopWetness if MOP_WETNESS_LEVELS[one] == level), level)

    @property
    def schedules_on_hold(self) -> bool | None:
        """`sched_hold`: no schedule starts a cleaning. A Prime robot ignores it."""
        return self.sched_hold

    @property
    def suction_power(self) -> SuctionPower | int | None:
        """From `suction_level`, as sent when it is none of the four."""
        return cast("SuctionPower | int | None", _choice("suction_power", self.suction_level))

    @property
    def bin_emptying(self) -> BinEmptying | int | None:
        """When the dock empties the bin, from `autoevac_freq`."""
        if self.bin_emptying_square_feet is not None:
            return BinEmptying.BY_AREA
        return cast("BinEmptying | int | None", _choice("bin_emptying", self.autoevac_freq))

    @property
    def bin_emptying_square_feet(self) -> int | None:
        """After how much cleaned area, None when the area does not count."""
        number = self.autoevac_freq
        return number * 10 if type(number) is int and number >= 10 else None

    @property
    def pad_washing(self) -> PadWashing | int | None:
        """When the dock washes the pad, from `pad_wash_return`."""
        return cast("PadWashing | int | None", _choice("pad_washing", self.pad_wash_return))

    @property
    def pad_washing_square_feet(self) -> int | None:
        """The area for PadWashing.BY_AREA, from `pad_wash_area_interval`."""
        number = self.pad_wash_area_interval
        return number * 10 if type(number) is int else None

    @property
    def pad_washing_minutes(self) -> int | None:
        """The time for PadWashing.BY_TIME."""
        return self.pad_wash_time_interval

    @property
    def pad_washing_heat(self) -> PadWashingHeat | int | None:
        """How warm the water is, from `pad_wash_heat`."""
        return cast("PadWashingHeat | int | None", _choice("pad_washing_heat", self.pad_wash_heat))

    @property
    def stain_mode(self) -> StainMode | int | None:
        """What it does when it sees a stain, from `spray_mode`."""
        return cast("StainMode | int | None", _choice("stain_mode", self.spray_mode))

    @property
    def boost_on_dirt(self) -> bool | None:
        """`dry_debris_mode`: more suction where it sees dirt."""
        return None if self.dry_debris_mode is None else bool(self.dry_debris_mode)

    @property
    def sanitize_next_mission(self) -> bool | None:
        """`sanitization_mode`: it counts for one mission, then the robot switches it off."""
        return None if self.sanitization_mode is None else bool(self.sanitization_mode)

    @property
    def pad_washing_allowed(self) -> bool | None:
        """`pad_wash_allowed`: whether the dock washes the pad at all."""
        return None if self.pad_wash_allowed is None else bool(self.pad_wash_allowed)

    @property
    def pad_drying_allowed(self) -> bool | None:
        """`pad_dry_allowed`: whether the dock dries the pad."""
        return None if self.pad_dry_allowed is None else bool(self.pad_dry_allowed)

    @property
    def pad_drying_hours(self) -> int | None:
        """`pad_dry_duration`: for how long."""
        return self.pad_dry_duration

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RobotSettings:
        if not isinstance(data, dict):
            return cls()
        audio = _as_dict(data.get("audio"))
        # Read like the parameter of a command. No answer with content has been
        # seen, so whether the keys are the same is not known.
        pad_wetness_data = data.get("padWetness")
        svc_endpoints = _as_dict(data.get("svcEndpoints"))
        # An i7 calls it `gentle`, an S9+ `gentleMode`; some send 1 for True. Where both are
        # there, a change goes to `gentleMode`.
        open_only = data.get("openOnly")
        scrub = data.get("swScrub")
        gentle = data.get("gentle") if data.get("gentleMode") is None else data.get("gentleMode")
        return cls(
            audio_volume=audio.get("volume"),
            autoevac_freq=data.get("autoevacFreq"),
            carpet_boost=data.get("carpetBoost"),
            child_lock=data.get("childLock"),
            cloud_env=data.get("cloudEnv"),
            country=data.get("country"),
            eco_charge=data.get("ecoCharge"),
            evac_allowed=data.get("evacAllowed"),
            map_upload_allowed=data.get("mapUploadAllowed"),
            name=data.get("name"),
            no_auto_passes=data.get("noAutoPasses"),
            nsmip=data.get("nsmip"),
            pad_dry_allowed=data.get("padDryAllowed"),
            pad_dry_duration=data.get("padDryDur"),
            pad_wash_allowed=data.get("padWashAllowed"),
            pad_wash_area_interval=data.get("pwAreaInterval"),
            pad_wash_return=data.get("pwReturn"),
            pad_wash_time_interval=data.get("pwTimeInterval"),
            pad_wetness=PadWetnessParam.from_json(pad_wetness_data) if pad_wetness_data else None,
            sched_hold=data.get("schedHold"),
            scrub=bool(scrub) if type(scrub) is int and scrub in (0, 1) else scrub,
            suction_level=data.get("suctionLevel"),
            svc_deployment_id=svc_endpoints.get("svcDeplId"),
            timezone=data.get("timezone"),
            two_pass=data.get("twoPass"),
            vac_high=data.get("vacHigh"),
            languages_raw=data.get("langs2"),
            pad_wash_heat=data.get("pwHeat"),
            spray_mode=data.get("sprayMode"),
            dry_debris_mode=data.get("dryDMode"),
            sanitization_mode=data.get("sanitizationMode"),
            precheck=(
                PrecheckStatus.from_json(data["precheck"])
                if isinstance(data.get("precheck"), dict)
                else None
            ),
            filter_pack=(
                FilterPackStatus.from_json(data["filterStatus"])
                if isinstance(data.get("filterStatus"), dict)
                else None
            ),
            cut_height=(
                CutHeightStatus.from_json(data["cutHeight"])
                if isinstance(data.get("cutHeight"), dict)
                else None
            ),
            languages=(
                Langs2Status.from_json(data["langs2"])
                if isinstance(data.get("langs2"), dict)
                else None
            ),
            stop_when_bin_full=data.get("binPause"),
            clean_edges=not open_only if isinstance(open_only, bool) else None,
            gentle_mode=bool(gentle) if isinstance(gentle, int) else None,
            lane_overlap=data.get("rankOverlap"),
            obstacle_avoidance=_choice("obstacle_avoidance", data.get("odoaMode")),
            charge_light=_choice("charge_light", data.get("chrgLrPtrn")),
        )


class CommonSettingsChanges(TypedDict, total=False):
    """What `change_settings()` takes for both kinds of robots, by the names of RobotSettings. A
    robot without it refuses it: a vacuum has no `mop_wetness`."""

    child_lock: bool
    eco_charge: bool
    passes: Passes | Literal["auto", "one", "two"]
    #: With whatever pad is on the robot.
    mop_wetness: MopWetness | Literal["damp", "moderate", "wet"]
    #: The same for each pad by itself; one that you leave out stays as it is.
    pad_wetness: PadWetnessParam
    suction_mode: SuctionMode | Literal["normal", "carpet", "high"]


class ClassicSettingsChanges(CommonSettingsChanges, total=False):
    """What `ClassicRobot.change_settings()` takes. A robot takes only those that it reports.

    Values, and what was seen to work:
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#settings-of-a-classic-robot"""

    charge_light: ChargeLight | Literal["docking_and_charging", "docking", "off"]
    clean_edges: bool
    gentle_mode: bool
    #: 15 on a vacuum, 67 or 85 on a Braava.
    lane_overlap: int
    obstacle_avoidance: ObstacleAvoidance | Literal["auto", "docks_only", "off"]
    #: True: no schedule starts a cleaning. The app does not show it.
    schedules_on_hold: bool
    stop_when_bin_full: bool


class PrimeSettingsChanges(CommonSettingsChanges, total=False):
    """What `PrimeRobot.change_settings()` takes, by the names of RobotSettings. Left
    out is what the app does not write or robots ignore.

    Values, and what was seen to work:
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#settings"""

    #: In percent, 0 to 100.
    audio_volume: int
    bin_emptying: BinEmptying | Literal[
        "every_mission", "every_second_mission", "every_third_mission", "every_return", "by_area"]
    #: Such as 150, in steps of 10. It stands for "by_area", which needs it.
    bin_emptying_square_feet: int
    boost_on_dirt: bool
    map_upload_allowed: bool
    name: str
    pad_drying_allowed: bool
    pad_drying_hours: int
    pad_washing: PadWashing | Literal[
        "every_room", "by_time", "by_area", "every_mission", "every_refill",
        "every_refill_and_room"]
    pad_washing_allowed: bool
    pad_washing_heat: PadWashingHeat | Literal["off", "normal", "high"]
    #: Counts with "by_time".
    pad_washing_minutes: int
    #: Counts with "by_area"; in steps of 10.
    pad_washing_square_feet: int
    #: For one mission, then the robot switches it off.
    sanitize_next_mission: bool
    scrub: bool
    stain_mode: StainMode | Literal["ignore", "avoid", "clean"]
    suction_power: SuctionPower | Literal["low", "medium", "high", "turbo"]
    #: Such as "Europe/Berlin".
    timezone: str


@dataclass(frozen=True)
class DigiCap:
    """Features of the app this robot supports, the object `digiCap`. A robot
    sends only those it has; None is not a no.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#capabilities"""

    app_ver: int | None = None
    timeline: int | None = None
    clean_while_away: Any | None = None
    #: The app ignores this value; ask `rest.get_cleaning_profiles()`.
    cleaning_profiles: Any | None = None
    cleaning_time_estimates: Any | None = None
    matter: Any | None = None

    #: Not what decides about cleaning a spot; that is `CapabilityFlags.d_spot`.
    digital_spot_clean: Any | None = None
    dirt_detective_automation: Any | None = None
    furniture: Any | None = None
    keep_out_zone_recommendations: Any | None = None
    rendering_3d_maps: Any | None = None
    smart_clean: Any | None = None
    sanitize_tabs: bool | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> DigiCap:
        if not isinstance(data, dict):
            return cls()
        return cls(
            app_ver=data.get("appVer"),
            timeline=data.get("timeline"),
            clean_while_away=data.get("cwia"),
            cleaning_profiles=data.get("cleaningProfiles"),
            matter=data.get("matter"),
            cleaning_time_estimates=data.get("cte"),
            digital_spot_clean=data.get("digiSpot"),
            dirt_detective_automation=data.get("ddAutomation"),
            furniture=data.get("petFurniture"),
            keep_out_zone_recommendations=data.get("kozRecommendations"),
            rendering_3d_maps=data.get("perspective3DMap"),
            smart_clean=data.get("smartClean"),
            sanitize_tabs=data.get("sanitizeTabs"),
        )


@dataclass(frozen=True)
class CapabilityFlags:
    """What this one robot can do, the object `cap`. 0 means that it cannot. Many
    values are levels or sums of bits, so do not read them as yes or no.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#capabilities"""

    wifi_5ghz: int | None = None

    cmds: int | None = None
    e_cmd: int | None = None
    mop_lift: int | None = None
    odoa: int | None = None
    #: A sum of bits, not a level.
    p2maps_editv2_feats: int | None = None

    area: int | None = None
    autoevac: int | None = None
    bin_full_detect: int | None = None
    add_on_hw: int | None = None
    pose: int | None = None
    carpet_boost: int | None = None
    d_pause: int | None = None
    dnd: int | None = None
    dock_comm: int | None = None
    expecting_user_conf: int | None = None
    floor_type_detect: int | None = None
    idl: int | None = None
    lang: int | None = None
    lang_ota: int | None = None
    lmap: int | None = None
    log: int | None = None
    maps: int | None = None
    matter: int | None = None
    mc: int | None = None
    multi_pass: int | None = None
    ns: int | None = None
    o_mode: int | None = None
    ota: int | None = None
    pp_wet_lvl: int | None = None
    prov: int | None = None
    pw: int | None = None
    sched: int | None = None
    scrub: int | None = None
    suction_lvl: int | None = None
    svc_conf: int | None = None
    t_line: int | None = None
    vm_strat: int | None = None
    ble_log: int | None = None
    d_spot: int | None = None
    map_max: int | None = None
    p2maps: int | None = None
    sa_sku: int | None = None
    #: This and the next three: 1 means supported.
    seal_force: int | None = None
    water_spray: int | None = None
    dry_debris_mode: int | None = None
    sanitize: int | None = None
    default_capabilities: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CapabilityFlags:
        if not isinstance(data, dict):
            return cls()
        return cls(
            wifi_5ghz=data.get("5ghz"),
            cmds=data.get("cmds"),
            e_cmd=data.get("eCmd"),
            mop_lift=data.get("mopLift"),
            odoa=data.get("odoa"),
            p2maps_editv2_feats=data.get("p2maps_editv2_feats"),
            area=data.get("area"),
            autoevac=data.get("autoevac"),
            bin_full_detect=data.get("binFullDetect"),
            add_on_hw=data.get("addOnHw"),
            pose=data.get("pose"),
            carpet_boost=data.get("carpetBoost"),
            d_pause=data.get("dPause"),
            dnd=data.get("dnd"),
            dock_comm=data.get("dockComm"),
            expecting_user_conf=data.get("expectingUserConf"),
            floor_type_detect=data.get("floorTypeDetect"),
            idl=data.get("idl"),
            lang=data.get("lang"),
            lang_ota=data.get("langOta"),
            lmap=data.get("lmap"),
            log=data.get("log"),
            maps=data.get("maps"),
            matter=data.get("matter"),
            mc=data.get("mc"),
            multi_pass=data.get("multiPass"),
            ns=data.get("ns"),
            o_mode=data.get("oMode"),
            ota=data.get("ota"),
            pp_wet_lvl=data.get("ppWetLvl"),
            prov=data.get("prov"),
            pw=data.get("pw"),
            sched=data.get("sched"),
            scrub=data.get("scrub"),
            suction_lvl=data.get("suctionLvl"),
            svc_conf=data.get("svcConf"),
            t_line=data.get("tLine"),
            vm_strat=data.get("vmStrat"),
            ble_log=data.get("bleLog"),
            d_spot=data.get("dSpot"),
            map_max=data.get("mapMax"),
            p2maps=data.get("p2maps"),
            sa_sku=data.get("saSku"),
            seal_force=data.get("sealForce"),
            water_spray=data.get("waterSpray"),
            dry_debris_mode=data.get("dryDMode"),
            sanitize=data.get("sanitize"),
            default_capabilities=data.get("defCaps"),
        )
