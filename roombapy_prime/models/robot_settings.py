"""Robot settings and capabilities (digiCap, capability flags).

Part of roombapy_prime.models; split out of robot_info.py (1.0)."""
from __future__ import annotations


from dataclasses import dataclass
from typing import Any

from .mission_control import PadWetnessParam

__all__ = [
    "CapabilityFlags",
    "CutHeightStatus",
    "DigiCap",
    "FilterPackStatus",
    "Langs2Status",
    "PrecheckStatus",
    "RobotSettings",
]

@dataclass(frozen=True)
class PrecheckStatus:
    """NEW (app 3.0.0, `model/settings/precheck`) -- the robot's own
    pre-mission readiness check.

    `readiness` is the interesting field: it is the robot's verdict on
    whether it can start, computed before a command is sent rather than
    reported as a refusal afterwards. `readinessTm` timestamps it.

    `weather` in a vacuum robot's settings is unexplained. Recorded as
    the vendor spells it rather than dismissed -- a Braava deciding
    whether to mop on a humid day is a guess, and so is anything else.

    PLACEMENT CONFIRMED by the model path (`model/settings/…`), not
    inferred. Types stay permissive: no capture here contains it."""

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
    """NEW (app 3.0.0, `model/settings/filter_pack_status`) -- filter
    life remaining as a percentage, plus when it was last reset.

    THE ONLY PERCENTAGE-BASED CONSUMABLE FIGURE in this library. Every
    other maintenance counter here counts upward (missions, evacs, pad
    washes) and needs a threshold to mean anything; `pctLeft` is already
    the answer.

    `lastRstTm` is the reset timestamp, which pairs with
    `resetAssetHealth(partId)` -- the app resets consumable counters
    individually."""

    pct_left: int | None = None
    last_reset_time: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> FilterPackStatus:
        if not isinstance(data, dict):
            return cls()
        return cls(pct_left=data.get("pctLeft"), last_reset_time=data.get("lastRstTm"))


@dataclass(frozen=True)
class CutHeightStatus:
    """NEW (app 3.0.0, `model/settings/cut_height_status`) -- current,
    desired, minimum and maximum cutting height in millimetres.

    NOT A VACUUM FIELD. A cutting height in millimetres with a desired
    value alongside the current one belongs to a mower, and `cutHeight`
    sits in the same property registry as every Roomba field. Modelled
    because it is declared and costs nothing; nothing here suggests a
    Roomba will ever send it."""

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
    """NEW (app 3.0.0, `model/settings/langs2`) -- the language pack
    state, previously kept whole as `RobotSettings.languages_raw`.

    Five of these eight keys are individually WRITABLE (`langs2.sLang`,
    `langs2.uLangs`, `langs2.dLangs`, `langs2.aSlots`, `langs2.sVer`),
    addressed with their dots intact -- so a caller changing the
    selected language needs to know which sub-key holds it. Reading
    them typed is what makes that possible.

    `languages_raw` stays as it is: this parses the same object, and a
    caller already relying on the raw dict keeps working."""

    #: WHAT A LANGUAGE SELECTOR WOULD BE BUILT FROM, and it is not the
    #: vendor's language enum.
    #:
    #: `DeviceLanguageType` numbers 27 languages -- english=2,
    #: german=4 and so on. The shadow carries none of that:
    #: chairstacker's robot reports `sLang: "en-US"` and
    #: `dLangs.langs: ["de-DE", "es-ES", "fr-CA", "en-US", "it-IT"]`.
    #: BCP-47 locale strings, not ids.
    #:
    #: So a selector built from `DeviceLanguageType` would write `2`
    #: where `"en-US"` is expected -- accepted by nothing, and the sort
    #: of mistake only real data catches. The option set is `dLangs`,
    #: which the robot supplies per device.
    #:
    #: `aSlots` is 1 on that robot, which reads as the number of
    #: language slots installed -- five available, one active. Not
    #: confirmed.
    a_slots: Any | None = None
    d_langs: Any | None = None
    langs: Any | None = None
    pack_id: Any | None = None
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
    """Confirmed (real live response, get_settings()): complete
    content of the named "rw-settings" shadow for a SMART-tier device.
    Covers things like child lock, volume, timezone, pad wash
    settings, language list, auto-evac frequency, and various
    "*Allowed" permission flags."""

    audio_volume: int | None = None
    #: NINE VALID VALUES, AND `cap.autoevac` DECIDES WHICH APPLY.
    #:
    #: `ClearFreqType` (app 3.0.0) declares 0, 1, 2, 4, 10, 15, 25, 30,
    #: 50 -- the first three are "every / every 2nd / every 3rd routine",
    #: 4 is "on dock return", the rest are area-based.
    #:
    #: `CapAutoEvac` is the gate, and it is a LEVEL, not a flag:
    #:
    #:     0  taskEndOnly           no frequency choice at all
    #:     1  freqModes             0, 1, 2
    #:     2  freqWithArea          plus 10, 15, 25, 30, 50
    #:     3  taskEndOrDockReturn   plus 4
    #:
    #: LEVEL 2 FIELD-CONFIRMED, AND IT IS NARROWER THAN THE ENUM.
    #: @ricrog1135's W155020 reports `cap.autoevac = 2` and its app
    #: offers exactly three choices: **every 150 sq ft, every 250 sq ft,
    #: after every routine**.
    #:
    #: So `freqWithArea` on this SKU means `{0, 15, 25}` -- not the full
    #: `10, 15, 25, 30, 50`, and NOT with 1 and 2 alongside. A prediction
    #: made from the enum alone ("area intervals on top of the
    #: every/2nd/3rd choices") was wrong on both halves.
    #:
    #: It does confirm the encoding: 150 sq ft -> 15, 250 sq ft -> 25.
    #: Value x 10 = square feet, the same scale `pwAreaInterval` uses.
    #:
    #: Which means the per-SKU list is authoritative for WHICH values
    #: and the cap is authoritative for WHETHER area intervals apply at
    #: all. A selector built from the cap alone would offer this robot
    #: five area values where its app shows two.
    #:
    #: FIELD-CONFIRMED, AND THE TWO NUMBERS AGREE: chairstacker's robot
    #: reports `cap.autoevac = 1` and `autoevacFreq = 1` -- level
    #: `freqModes`, set to "every 2nd routine". Internally consistent.
    #:
    #: AN EARLIER NOTE HERE GOT THIS HALF RIGHT. It said the per-SKU
    #: value list `[0, 10, 15, 25, 30]` was "a subset the app happens to
    #: show" and the enum was the real option set. The list is not
    #: arbitrary -- it is what `freqWithArea` offers. What was wrong was
    #: treating the enum as one flat option set: a selector built from
    #: all nine would offer area intervals to a robot that cannot do
    #: them, and one built from the SKU list alone could not represent
    #: this robot's actual setting. Read the cap, then pick the subset.
    autoevac_freq: int | None = None
    carpet_boost: bool | None = None
    child_lock: bool | None = None
    #: `CloudEnvironment` (app 3.0.0) names the four: `prod`,
    #: `int-test`, `prod-cn`, `stage-cn`. chairstacker's robot reports
    #: `prod`, which confirms both the field and the vocabulary.
    #:
    #: Kept a str rather than typed: the value selects which AWS
    #: deployment a robot talks to, and a CN robot appearing with a
    #: fifth environment must not fail to parse.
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
    #: TWO RANGES IN ONE FIELD, AND THE SKU LIST COVERS ONE.
    #:
    #: `ReturnByMode` (app 3.0.0) declares six values across two ranges:
    #:
    #:     0   after each room        100  Standard
    #:     1   after time interval    101  Medium
    #:     2   after area interval    102  High
    #:
    #: Below 100 selects WHEN to return; 100 and above selects HOW
    #: THOROUGHLY. The per-SKU value list gives only [100, 101, 102].
    #:
    #: FIELD-SETTLED: chairstacker's robot reports `pwReturn = 2` with
    #: `pwAreaInterval = 10` -- wash by area, every 10 units, internally
    #: consistent and outside the SKU list entirely.
    #:
    #: A selector must therefore span both ranges. Splitting them into
    #: two entities would also be wrong: one write sets this one field,
    #: and `_updateWashFreqByType` branches on the value's type rather
    #: than writing a pair.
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
    languages_raw: dict[str, Any] | None = None
    #: FIVE ADDITIONS, ALL WITH PLACEMENT CONFIRMED BY THE VENDOR'S OWN
    #: MODEL PATHS (`model/settings/…`) rather than inferred.
    #:
    #: `pad_wash_heat` is the strongest of the five: it is the ONLY one
    #: of the seventy-nine unread properties with a ShadowField entry of
    #: its own -- `pwHeat`, shadow SETTINGS, kind Writing, type Integer
    #: -- and it also appears in the twenty-four-key writable switch.
    #: Two independent sources agreeing on both shadow and direction.
    #:
    #: It is also one of the six controls Issue #46 is waiting on, with
    #: values 0/1/2.
    #:
    #: `precheck` and `filter_pack` are the two with real day-to-day
    #: value: readiness before a mission, and the only percentage-based
    #: consumable figure anywhere in this library.
    pad_wash_heat: int | None = None
    #: THREE SETTINGS NEW IN APP 3.2.0, each a writable rw-settings key
    #: with a ShadowField of its own (`SprayModeShadowField`,
    #: `DryDModeShadowField`, `SanitizationModeShadowField`, shadow
    #: SETTINGS, kind Writing, type Integer). Values: SprayMode,
    #: DryDebrisMode and SanitizationMode below; write them with
    #: set_setting(key, int).
    #:
    #:   sprayMode         AI stain detection: ignore, avoid, clean
    #:   dryDMode          AI dirt detection: vacuum normally or boost
    #:   sanitizationMode  sanitising tablet; the app says it applies
    #:                     to ONE cleaning run and switches itself off
    #:
    #: Gating is not linked in the app's Kotlin; the Dart settings sit
    #: next to `cap.waterSpray`, `cap.dryDMode` and `cap.sanitize` +
    #: `digiCap.sanitizeTabs` (CapabilityFlags, DigiCap) -- an inference
    #: from placement, not a confirmed gate.
    spray_mode: int | None = None
    dry_debris_mode: int | None = None
    sanitization_mode: int | None = None
    precheck: PrecheckStatus | None = None
    filter_pack: FilterPackStatus | None = None
    cut_height: CutHeightStatus | None = None
    languages: Langs2Status | None = None
    """Raw "langs2" object (aSlots, dLangs.langs/ver, sLang, sVer) --
    deliberately not further broken down, little added value for a
    dedicated model."""

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RobotSettings:
        if not isinstance(data, dict):
            return cls()
        audio = data.get("audio") or {}
        # BORROWED FROM THE COMMAND DOMAIN, AND UNVERIFIED HERE.
        #
        # PadWetnessParam lives in mission_control.py, decompiled from
        # com.irobot.data.missioncommand.datamodels (Command.kt). It is a
        # COMMAND parameter. This is the rw-settings SHADOW, a different
        # place with similar-looking contents, and no capture of the
        # shadow's padWetness has ever been seen.
        #
        # The two agreeing is plausible and not established. If the
        # shadow uses snake_case where the command uses camelCase --
        # `pad_plate` against `padPlate` -- this parses to None silently
        # and nothing anywhere reports a problem.
        #
        # WHAT WOULD SETTLE IT: one diagnostics download from a mopping
        # robot, showing rw-settings.padWetness verbatim. Until then
        # nothing writes this field: ha_roomba_plus deliberately ships no
        # pad-wetness control.
        pad_wetness_data = data.get("padWetness")
        svc_endpoints = data.get("svcEndpoints") or {}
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
        )


@dataclass(frozen=True)
class DigiCap:
    """CONFIRMED LIVE, REAL VALUES (this session, chairstacker's
    raw_shadows.json) -- a small, separate capability namespace from
    "cap" (see CapabilityFlags below), nested under the classic/
    unnamed shadow's own "digiCap" key. Real values seen: app_ver=1,
    FIELD-OBSERVED AT LAST (@ricrog1135, W155020, 18 August 2026).
    Nine gates were modelled from iRobot's own tables and not one had
    ever been seen on hardware. His robot reports five:

        {"appVer": 1, "cleaningProfiles": 2, "ddAutomation": 1,
         "timeline": 1, "perspective3DMap": 1}

    Every key maps to a field this class already declares, and every
    one is read by from_json() below -- the modelling was right. What
    the observation adds is that the block is **partial**: five of
    eleven documented gates, so a robot's digiCap describes what it
    has rather than enumerating everything with a 0.

    `cleaningProfiles: 2` is the only value above 1 seen so far, which
    suggests these are levels rather than flags, the same shape
    `cap.autoevac` turned out to have.

    STILL UNOBSERVED: cte, digiSpot, petFurniture, kozRecommendations,
    smartClean, cleanWhileAway. Absent here rather than zero.

    AND `digiSpot` IS NOT WHAT GATES SPOT CLEANING. @ricrog1135's app
    offers "Spot Clean" as a routine, and he ran one -- a drawn box on
    the map with the robot inside it -- on a robot whose `digiCap`
    carries **no `digiSpot` at all**.

    What his robot does carry is `cap.dSpot = 1` (POINT_CLEAN). So the
    two are separate gates: `cap.dSpot` decides whether the robot can
    point-clean, and `digiCap.digiSpot` gates something else that this
    robot does not have while still spot cleaning perfectly well.

    A caller reading `digiSpot` to decide whether to offer spot
    cleaning would withhold it from a robot that does it. Read
    `cap.dSpot` for that.

    NOTE ALSO: a capability block describes what the robot IS, not what
    it has done. Running a spot clean will not make `digiSpot` appear
    on the next read -- @ricrog1135 wondered, reasonably, and it is
    worth stating because the same question will occur to others.

    timeline=1. "timeline" plausibly correlates with the already-
    confirmed mission/timeline/report topic (a per-device flag for
    whether this robot even sends timeline events at all) -- a
    hypothesis, not confirmed by name alone.

    

    ELEVEN KEYS ARE DECLARED, TWO WERE MODELLED. `v3_capability_gates.json`
    lists eleven `digiCap.*` gates and this class had the two that
    happened to appear in one capture -- so nine capability gates the
    vendor declares were unreadable through this library.

    Modelled from the gate table rather than from a capture, which is
    the opposite of this file's usual rule and deliberate here: a gate
    that no robot in hand reports is exactly the one a reader cannot
    discover by looking. `None` for all nine is the honest answer on
    @chairstacker's robot, and distinguishes "not reported" from
    "reported off" the same way every other capability does.

    THE NAMES ARE THE VENDOR'S KEY PATHS, not guesses: `cwia`,
    `cleaningProfiles`, `cte`, `digiSpot`, `ddAutomation`,
    `petFurniture`, `kozRecommendations`, `perspective3DMap`,
    `smartClean`.
    """

    app_ver: int | None = None
    timeline: int | None = None
    #: `digiCap.cwia` -- clean while away.
    clean_while_away: Any | None = None
    #: `digiCap.cleaningProfiles` -- the per-room profile system.
    #: `digiCap.cleaningProfiles` -- THE APP DISCARDS THIS VALUE.
    #:
    #: @ricrog1135's W155020 reports **2**, the only digiCap value above
    #: 1 anyone has seen. Four readings were tried and all four are
    #: wrong, because the premise was:
    #:
    #: The Dart layer types this capability as
    #: `Set<CleaningProfileType>?` and decodes it by iterating the
    #: value, calling `toString()` on each entry and matching it against
    #: the names `light`, `normal`, `deep`, `smart` -- with an `orElse`
    #: fallback. It expects something like `["deep", "smart"]`.
    #:
    #: A bare `2` is not iterable in that sense. The decoder takes its
    #: else-branch and stores **null**. The number is thrown away
    #: without ever being interpreted.
    #:
    #: So there is no meaning to recover. The app does not read one,
    #: and neither should we.
    #:
    #: WHAT THE APP SHOWS INSTEAD comes from the server:
    #:
    #:     GET /v1/profiles?robotId={assetId}
    #:       p2map_id given  -> includeSmart per map
    #:       p2map_id empty  -> includeSmart=false
    #:     -> CleaningProfileResponseDto { profile, params, regions }
    #:
    #: @ricrog1135 is offered all four profiles on the robot reporting
    #: 2, and there is no "cleaning profiles" screen anywhere in his
    #: app -- they surface as a "Routine preferences" dropdown. Both
    #: facts follow from the list coming from the endpoint rather than
    #: from this field.
    #:
    #: STILL UNEXPLAINED: why the firmware sends an integer where the
    #: app expects a list. Not answerable from the APK, and it does not
    #: change what a consumer should do.
    #:
    #: DO NOT model this as a profile set, a count or a tier. Fetch
    #: `/v1/profiles`.
    cleaning_profiles: Any | None = None
    #: `digiCap.cte` -- cleaning time estimates.
    cleaning_time_estimates: Any | None = None
    #: `digiCap.digiSpot` -- digital spot clean.
    #: `digiCap.matter` -- SEPARATE FROM `cap.matter`, and a different
    #: type.
    #:
    #: APK analysis of app 3.0.0:
    #:
    #:     matter         AnyCapability<int>   <- cap.matter
    #:     matterDigital  AnyCapability<bool>  <- digiCap.matter
    #:
    #: This field was missing entirely although `matter` is in the
    #: documented `digiCap` key list -- so a robot reporting it would
    #: have had the value silently dropped. @ricrog1135's reports
    #: `cap.matter: 1` and no `digiCap.matter`, which is why nothing
    #: surfaced.
    matter: Any | None = None

    #: `digiCap.digiSpot` -- A BOOLEAN, and not the spot-clean gate.
    #:
    #: APK analysis of app 3.0.0, resolving @ricrog1135's case:
    #:
    #:     digitalSpotClean         AnyCapability<bool>  <- digiCap.digiSpot
    #:     digitalSpotCleanMission  AnyCapability<int>   <- cap.dSpot
    #:
    #: Two separate capabilities. `DigitalSpotSupportType`
    #: (NOT_SUPPORTED / SUPPORTED / SUPPORTED_WITH_HEATED_WATER) is a
    #: Kotlin enum that **does not appear in the Dart layer at all** --
    #: it belongs to `cap.dSpot`, not here.
    #:
    #: His robot: `cap.dSpot = 1`, `digiSpot` absent entirely, Spot
    #: Clean working in the app. Anything reading this field to decide
    #: whether to offer spot cleaning would withhold it from a robot
    #: that does it.
    digital_spot_clean: Any | None = None
    #: `digiCap.ddAutomation` -- Dirt Detective automation.
    dirt_detective_automation: Any | None = None
    #: `digiCap.petFurniture` -- furniture and pet-object detection.
    furniture: Any | None = None
    #: `digiCap.kozRecommendations` -- suggested keep-out zones.
    keep_out_zone_recommendations: Any | None = None
    #: `digiCap.perspective3DMap` -- 3D map rendering.
    rendering_3d_maps: Any | None = None
    #: `digiCap.smartClean` -- Smart Clean.
    smart_clean: Any | None = None
    #: `digiCap.sanitizeTabs` -- NEW IN APP 3.2.0, a Boolean
    #: (`SanitizeTabsShadowField`): sanitising tablets are available.
    #: Read with `cap.sanitize` before offering `sanitizationMode`.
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
    """CONFIRMED LIVE, REAL VALUES (this session, chairstacker's
    raw_shadows.json) -- the classic/unnamed shadow's "cap" object, 36
    fields. THE ONLY PLACE, across every shadow this project has ever
    queried (named or unnamed), that describes what a SPECIFIC device
    can actually do -- not "what Prime supports in general", but this
    one robot's own real, per-device/per-firmware capability flags.

    Values are ints, NOT bools -- several are graduated/tiered rather
    than on/off (real examples: carpet_boost=3, floor_type_detect=4,
    suction_lvl=4, operating_mode=550) -- resist the temptation to
    truthy-check these as booleans; a 0 is a confirmed negative
    ("this device cannot do X"), but a nonzero value's actual meaning
    beyond "some level of support" is otherwise unconfirmed per field.

    Classic's own ha_roomba_plus integration already gates real
    features off an equivalent "cap" dict this same way (see
    ha_roomba_plus's const.py, e.g. cap.get("carpetBoost")/
    cap.get("pose")/cap.get("maps")) -- this is the same underlying
    concept for Prime devices, previously entirely unavailable because
    no Prime capture had ever reached this specific (unnamed) shadow
    before. Prime-side entities currently have NO capability gating at
    all -- built without knowing this data existed."""

    wifi_5ghz: int | None = None

    # ADDED FROM A REAL CAPTURE (arielgr, sku Y414040). These five were
    # present in that robot's cap object and were being silently
    # DROPPED -- from_json() only reads the fields declared here, so an
    # unmodelled capability vanishes without any error.
    #
    # That matters more than it looks: this cap object is the only
    # place that describes what a SPECIFIC device can do, and it is
    # what feature gating reads. A capability we never see is a feature
    # we can never offer, and nothing would ever have told us.
    #
    # Meanings are inferred from their names and NOT confirmed:
    #   cmds                 -- observed 1
    #   e_cmd                -- observed 0
    #   mop_lift             -- observed 0; presumably a liftable mop pad
    #   odoa                 -- observed 0; obstacle detection/avoidance
    #   p2maps_editv2_feats  -- observed 3423, clearly a bitfield rather
    #                           than a level, so do NOT compare it as one
    cmds: int | None = None
    e_cmd: int | None = None
    mop_lift: int | None = None
    odoa: int | None = None
    p2maps_editv2_feats: int | None = None

    area: int | None = None
    autoevac: int | None = None
    bin_full_detect: int | None = None
    #: `addOnHw` and `pose` -- both in `Robot$Capabilities`, both in
    #: real captures (@connormxy's `addOnHw: 0`, `pose: 2`), neither
    #: read.
    #:
    #: `pose` is the interesting one: it is the flag that separates a
    #: robot reporting its position from one that does not, which is
    #: exactly the EPHEMERAL/SMART distinction this project derives by
    #: other means.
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
    #: FIVE CAPABILITIES NEW IN APP 3.2.0, all Integer, all in the
    #: THING shadow's `cap` (`SealForceShadowField`, `WaterSprayShadowField`,
    #: `DryDebrisModeShadowField`, `SanitizeShadowField`,
    #: `DefaultCapabilitiesShadowField`). The app treats 1 as
    #: supported and anything else as not.
    #:
    #:   sealForce  the SealForce carpet mode -- a MISSION parameter
    #:              (CommandParams.seal_force), not a setting
    #:   waterSpray water spraying, and with it `sprayMode` and the
    #:              `spray` mission parameter
    #:   dryDMode   AI dirt detection (`dryDMode` setting)
    #:   sanitize   sanitising tablets (`sanitizationMode` setting)
    #:   defCaps    1 = IN_USE; "default capabilities active" is the
    #:              class name's reading, not a confirmed meaning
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
