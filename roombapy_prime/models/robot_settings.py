"""Settings of a robot, and what it can do (`cap`, `digiCap`).

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md"""
from __future__ import annotations


from dataclasses import dataclass
from typing import Any, TypedDict

from .mission_control import PadWetnessParam

from ._shape import _as_dict
__all__ = [
    "CapabilityFlags",
    "ClassicSettingsChanges",
    "CommonSettingsChanges",
    "CutHeightStatus",
    "DigiCap",
    "FilterPackStatus",
    "Langs2Status",
    "PrecheckStatus",
    "RobotSettings",
    "PrimeSettingsChanges",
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
    scrub: int | None = None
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
    bin_pause: bool | None = None
    #: True leaves out the edges of the rooms.
    open_only: bool | None = None
    #: Less suction and brush.
    gentle_mode: bool | None = None
    #: How far the lanes overlap: 15 on a vacuum, 67 or 85 on a Braava.
    rank_overlap: int | None = None
    #: How a robot with a camera avoids things: 0 automatic, 1 only docks, 2 not at all.
    odoa_mode: int | None = None
    #: What the light ring shows: 0 docking and charging, 1 docking, 2 nothing.
    charge_light: int | None = None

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
            scrub=data.get("swScrub"),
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
            bin_pause=data.get("binPause"),
            open_only=data.get("openOnly"),
            gentle_mode=bool(gentle) if isinstance(gentle, int) else None,
            rank_overlap=data.get("rankOverlap"),
            odoa_mode=data.get("odoaMode"),
            charge_light=data.get("chrgLrPtrn"),
        )


class CommonSettingsChanges(TypedDict, total=False):
    """What `change_settings()` takes on every robot, by the names of RobotSettings."""

    carpet_boost: bool
    child_lock: bool
    eco_charge: bool
    #: False lets the robot decide how often it goes over the floor.
    no_auto_passes: bool
    #: Counts only with `no_auto_passes=True`.
    two_pass: bool
    vac_high: bool


class ClassicSettingsChanges(CommonSettingsChanges, total=False):
    """What `ClassicRobot.change_settings()` takes. A robot takes only those that it reports.

    Values, and what was seen to work:
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#settings-of-a-classic-robot"""

    bin_pause: bool
    #: 0 docking and charging, 1 docking, 2 nothing.
    charge_light: int
    gentle_mode: bool
    #: 0 automatic, 1 only docks, 2 not at all.
    odoa_mode: int
    open_only: bool
    #: `disposable` and `reusable`; one that you leave out stays as it is.
    pad_wetness: PadWetnessParam
    rank_overlap: int
    #: True: no schedule starts a cleaning. The app does not show it.
    sched_hold: bool


class PrimeSettingsChanges(CommonSettingsChanges, total=False):
    """What `PrimeRobot.change_settings()` takes, by the names of RobotSettings. Left
    out is what the app does not write or robots ignore.

    Values, and what was seen to work:
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#settings"""

    #: In percent.
    audio_volume: int
    #: How often the dock empties the bin: 0 after each mission, 4 at each return.
    autoevac_freq: int
    #: `DryDebrisMode`.
    dry_debris_mode: int
    map_upload_allowed: bool
    name: str
    pad_dry_allowed: int
    #: In hours.
    pad_dry_duration: int
    pad_wash_allowed: int
    #: Times 10 is square feet.
    pad_wash_area_interval: int
    pad_wash_heat: int
    #: 0 after each room, 1 by time, 2 by area.
    pad_wash_return: int
    #: In minutes.
    pad_wash_time_interval: int
    #: Only `pad_plate`; for the other pads no key is known.
    pad_wetness: PadWetnessParam
    #: `SanitizationMode`.
    sanitization_mode: int
    scrub: int
    #: `SprayMode`.
    spray_mode: int
    suction_level: int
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
