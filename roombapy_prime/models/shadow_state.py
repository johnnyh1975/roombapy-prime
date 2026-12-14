"""The state shadows: mission status, dock state and capabilities, current state.

Part of roombapy_prime.models; split out of robot_info.py (1.0)."""
from __future__ import annotations

from ..vendor_errors import vendor_error

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any

from .enums_common import _enum_or_none
from .robot_settings import CapabilityFlags, DigiCap

__all__ = [
    "BinStatus",
    "ClassicShadowState",
    "CleanMissionStatus",
    "ConnectionStatusShadow",
    "CurrentStateShadow",
    "DockCapabilities",
    "DockDetergent",
    "DockEvacuation",
    "DockFluidRefill",
    "DockPadDrying",
    "DockPadWashing",
    "DockPadWetOut",
    "DockState",
    "DockStatus",
    "DryDebrisMode",
    "HwDebugStatus",
    "MidMissionAdjustments",
    "OdoaLiteStatus",
    "P2MapRef",
    "PmapShareStatus",
    "PointCleanSupport",
    "RaasStatus",
    "ResolvedMissionStatus",
    "RuntimeStatsSummary",
    "SanitizationMode",
    "ScheduleShadow",
    "ScrubSupport",
    "SoftwareStatusShadow",
    "SprayMode",
    "StreamingVideoStatus",
    "SubModuleSwVersions",
    "TeamingStatus",
]

@dataclass(frozen=True)
class ClassicShadowState:
    """CONFIRMED LIVE, STRUCTURE AND REAL VALUES (
    chairstacker's raw_shadows.json capture) -- the actual, complete
    content of get_state()'s classic/unnamed shadow, previously
    returned only as an untyped ShadowResponse with no dedicated model
    at all (unlike get_settings()'s RobotSettings). Confirmed real
    fields: cap (see CapabilityFlags), digiCap (see DigiCap),
    cleanSchedule2 (kept raw -- see ScheduleShadow's own docstring for
    why; same shape, reused rather than duplicated), schedHold, sku,
    soldAsSku, svcEndpoints.

    IMPORTANT, SEPARATE FROM rw-settings.sched_hold: this shadow has
    its OWN "schedHold" field, confirmed via metadata timestamps to be
    updated independently (~January 2026) from rw-settings' own
    sched_hold (~unchanged since device registration in the one real
    capture seen) -- NOT necessarily the same value at any given
    moment. Before building a schedule-hold switch against
    rw-settings.sched_hold alone, confirm which of the two the actual
    schedule executor reads -- see the project's own notes on this
    open question."""

    digi_cap: DigiCap | None = None
    nsmip: int | None = None
    cap: CapabilityFlags | None = None
    clean_schedule2_raw: list[Any] = field(default_factory=list)
    sched_hold: bool | None = None
    sku: str | None = None
    sold_as_sku: str | None = None
    svc_endpoints: dict[str, Any] | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ClassicShadowState:
        if not isinstance(data, dict):
            return cls()
        digi_cap = data.get("digiCap")
        cap = data.get("cap")
        return cls(
            digi_cap=DigiCap.from_json(digi_cap) if isinstance(digi_cap, dict) else None,
            nsmip=data.get("nsmip"),
            cap=CapabilityFlags.from_json(cap) if isinstance(cap, dict) else None,
            clean_schedule2_raw=data.get("cleanSchedule2") or [],
            sched_hold=data.get("schedHold"),
            sku=data.get("sku"),
            sold_as_sku=data.get("soldAsSku"),
            svc_endpoints=data.get("svcEndpoints"),
        )


@dataclass(frozen=True)
class ScheduleShadow:
    """CONFIRMED LIVE (chairstacker) -- complete content
    of the named "rw-schedule" shadow, the third of the three
    never-before-queried candidates checked in the same pass as
    ConnectionStatusShadow/SoftwareStatusShadow. Also not battery-
    related -- this is the cleaning schedule.

    Deliberately does NOT deep-parse clean_schedule2_raw's own array
    elements here: each entry's "cmdStr" is a string-serialized,
    Python-repr-like object (not direct JSON) embedding
    CommandParams-like fields (adaptive_cleaning/carpet_boost/
    operating_mode/etc. -- see models/mission_control.py's own notes
    next to no_auto_passes/operating_mode for what's already confirmed
    about that inner structure from a different investigation). That
    parsing is a separate, already-ongoing effort tracked there;
    duplicating it here would diverge rather than reuse it. Stored raw
    so the data is still fully available to a caller who wants it."""

    clean_schedule2_raw: list[Any] = field(default_factory=list)
    #: THE `nsmip*` AND `svcEndpoints*` FAMILIES ARE THIS ONE KEY,
    #: NAMED ONCE PER SHADOW.
    #:
    #: Twelve names in app 3.0.0's property registry were carried in
    #: this project as unresolvable -- `nsmipThing`, `nsmipSettings`,
    #: `nsmipConfiginfo`, `nsmipSchedule`, `nsmipServices`,
    #: `nsmipSoftware` and the matching `svcEndpoints*` set. What
    #: `nsmip` stands for was called an open question and the family
    #: was filed as a protocol gap.
    #:
    #: The suffixes are the shadow list: Thing, Settings, Configinfo,
    #: Schedule, Services, Software, CurrentState. A flat registry needs
    #: distinct names for one key on different shadows, so it appends
    #: where the key lives. None of the twelve is a wire key.
    #:
    #: CONFIRMED AGAINST A REAL ROBOT: chairstacker's dump carries bare
    #: `nsmip` on seven of nine shadows and bare `svcEndpoints` on all
    #: nine -- and `nsmip` is absent from exactly constatus, currentstate
    #: and stats, the three with no `nsmip*` registry entry.
    #:
    #: SO NOTHING WAS EVER MISSING. Both keys have been read all along.
    #: What was unresolved was a naming convention, mistaken for a
    #: protocol gap because the names were looked at and the shadows
    #: were not.
    #:
    #: `scvEndpointsSettings` and `scvEndpointsThing` are the vendor's
    #: own transposition, in two of the fourteen.
    nsmip: int | None = None
    #: ADDED (app 3.0.0, `model/schedule/clean_schedule`, which names
    #: this shadow). The OLDER schedule format, one field: `cycle`.
    #:
    #: Not a typo for `cleanSchedule2` -- both are declared, separately.
    #: A robot on older firmware may report this instead, and until now
    #: it was dropped, leaving a genuinely scheduled robot looking
    #: unscheduled.
    #:
    #: Kept raw for the same reason `cleanSchedule2` is: the inner
    #: structure is parsed elsewhere, and duplicating it here would
    #: diverge from that rather than reuse it.
    clean_schedule_raw: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ScheduleShadow:
        if not isinstance(data, dict):
            return cls()
        return cls(
            clean_schedule2_raw=data.get("cleanSchedule2") or [],
            nsmip=data.get("nsmip"),
            clean_schedule_raw=data.get("cleanSchedule"),
        )


@dataclass(frozen=True)
class ConnectionStatusShadow:
    """CONFIRMED LIVE (chairstacker) -- complete content
    of the named "rw-constatus" shadow, the leading candidate for
    battery/charging status from a native-app symbol trace (this
    library had never queried it before). That hypothesis is now
    DISPROVEN: this is MQTT/AWS-IoT connection status (is the device
    currently connected to the broker), not battery or charging state.
    The name's surface resemblance to "connection status" was
    accurate, but pointed at the wrong KIND of connection -- see
    RobotStatusV2's own docstring for the full correction. "echo"
    plausibly corresponds to the write-side SetEchoCommand this shadow
    was originally (and, per this finding, correctly) associated with
    in the app's command config.

    Full evidence trail, correction history and open questions:
    docs/internal/EVIDENCE_TRAIL.md#robot_infoconnectionstatusshadow
    """

    connected: bool | None = None
    connected_v2: bool | None = None
    echo: bool | None = None
    #: ADDED (app 3.0.0, `model/connection_status` declares four fields,
    #: not three). Kept raw: the vendor's own `model/current_state/
    #: svc_endpoints` has a single `svcDeplId`, but the five
    #: `svcEndpoints*` scalars in the property registry suggest a wider
    #: shape, and nothing here settles which arrives on this shadow.
    svc_endpoints: dict[str, Any] | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ConnectionStatusShadow:
        if not isinstance(data, dict):
            return cls()
        return cls(
            connected=data.get("connected"),
            connected_v2=data.get("connectedv2"),
            echo=data.get("echo"),
            svc_endpoints=(
                data["svcEndpoints"] if isinstance(data.get("svcEndpoints"), dict) else None
            ),
        )


@dataclass(frozen=True)
class SubModuleSwVersions:
    """CONFIRMED FROM REAL DATA (chairstacker's raw_shadows.json, a
    Combo 405): per-subsystem firmware versions, previously kept whole
    as an untyped blob.

        con    "sdk-v9.3.7"    connectivity SDK
        linux  "4.9.84"        kernel
        nav    "4.6.150"       navigation
        mcu    "32"            microcontroller

    THE VENDOR DECLARES TWELVE (`model/software/sub_mod_sw_ver`: aoa,
    cam, con, eco, linux, mcu, mob, mobBtl, nav, parcels, pwr, sft); a
    real robot sent four. Both are modelled -- the eight unseen ones
    cost nothing and a different SKU may well report them.

    THAT ASYMMETRY IS THE POINT OF THIS CLASS. Everything else added in
    this round was declared-but-never-observed. These four are the
    reverse: observed on real hardware and previously unread, because
    the field arrived as a nested object and was stored as `Any`
    without anyone opening it.

    `deploymentMpkg` on the same shadow carries "sdk-v8.6.2" while
    `con` here says "sdk-v9.3.7" -- the deployment package name records
    the version it shipped as, not what is installed now. A caller
    reporting firmware should prefer these."""

    aoa: Any | None = None
    cam: Any | None = None
    con: Any | None = None
    eco: Any | None = None
    linux: Any | None = None
    mcu: Any | None = None
    mob: Any | None = None
    mob_btl: Any | None = None
    nav: Any | None = None
    parcels: Any | None = None
    pwr: Any | None = None
    sft: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> SubModuleSwVersions:
        if not isinstance(data, dict):
            return cls()
        return cls(
            aoa=data.get("aoa"),
            cam=data.get("cam"),
            con=data.get("con"),
            eco=data.get("eco"),
            linux=data.get("linux"),
            mcu=data.get("mcu"),
            mob=data.get("mob"),
            mob_btl=data.get("mobBtl"),
            nav=data.get("nav"),
            parcels=data.get("parcels"),
            pwr=data.get("pwr"),
            sft=data.get("sft"),
        )


def _list(value: Any) -> list[Any]:
    """A list the shadow should carry, or none: a robot sending
    something else for it leaves the list empty instead of the parse
    failing."""
    return value if isinstance(value, list) else []


def _ml(value: Any) -> Any:
    """Both parcel-deployment objects wrap their content in a single
    `ml` key (`model/software/parcel_deployment_id` and `…_state`).

    Unwrapped rather than modelled as two one-field classes: a dataclass
    per single scalar buys nothing, and a robot sending the bare value
    instead of the wrapper still parses."""
    if isinstance(value, dict):
        return value.get("ml")
    return value


@dataclass(frozen=True)
class SoftwareStatusShadow:
    """CONFIRMED LIVE (chairstacker) -- complete content of the named
    "rw-software" shadow, one of the two remaining never-before-queried
    candidates alongside rw-constatus (see ConnectionStatusShadow).
    Also NOT battery/charging-related -- this is OTA/firmware
    deployment and update status.

    TYPES CONFIRMED where a real deserializer for the specific field
    was found (parallel native-analysis track, Ghidra decompilation --
    not guessed): deployment_id/software_version are plain strings
    (type-tag 3). last_sw_update is a string too, parsed by the app as
    a date. deployment_state is a small int enum, 5 values (0-4) plus
    a fallback, found via a lookup table in the decompiled code -- the
    MEANING of each of the 5 values is not yet confirmed, only that
    there are exactly 5 named ones.

    deployment_mpkg/last_command have a schema constant referencing
    them but no deserializer was found for either -- their real type
    remains unconfirmed, kept as Any rather than guessed at.

    imu_recal/submodule_sw_version are CONFIRMED ABSENT from the app's
    own code entirely -- no schema constant, no deserializer at all.
    The robot's real shadow payload includes them anyway (this
    project's own confirmed key list) -- consistent with the same
    "server sends more than the app declares" pattern already seen on
    ro-currentstate. Kept as Any: there is no source at all (live or
    static) suggesting a more specific type for these two."""

    deployment_id: str | None = None
    deployment_mpkg: Any | None = None
    deployment_state: int | None = None
    imu_recal: Any | None = None
    last_command: Any | None = None
    last_sw_update: str | None = None
    software_version: str | None = None
    submodule_sw_version: Any | None = None
    #: THE SAME OBJECT, PARSED. `submodule_sw_version` above stays as
    #: the raw blob it has always been so existing callers keep working;
    #: this reads the four subsystem versions a real robot actually
    #: sends. See SubModuleSwVersions.
    sub_module_versions: SubModuleSwVersions | None = None
    #: TWO OBJECTS THE VENDOR PLACES IN THIS SHADOW
    #: (`model/software/parcel_deployment_id` and `…_state`), each
    #: carrying a single `ml` field.
    #:
    #: A parcel deployment is a partial firmware update -- `sub_mod_sw_ver`
    #: lists twelve subsystem versions, and these two track a deployment
    #: to one of them rather than to the robot as a whole. That is a
    #: different thing from `deployment_id`/`deployment_state` above,
    #: which cover the full package.
    #:
    #: What `ml` abbreviates is not established. Kept as the vendor's
    #: single key rather than expanded into a guess.
    parcel_deployment_id: Any | None = None
    parcel_deployment_state: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> SoftwareStatusShadow:
        if not isinstance(data, dict):
            return cls()
        return cls(
            deployment_id=data.get("deploymentId"),
            deployment_mpkg=data.get("deploymentMpkg"),
            deployment_state=data.get("deploymentState"),
            imu_recal=data.get("imuRecal"),
            last_command=data.get("lastCommand"),
            last_sw_update=data.get("lastSwUpdate"),
            software_version=data.get("softwareVer"),
            submodule_sw_version=data.get("subModSwVer"),
            sub_module_versions=(
                SubModuleSwVersions.from_json(data["subModSwVer"])
                if isinstance(data.get("subModSwVer"), dict)
                else None
            ),
            parcel_deployment_id=_ml(data.get("parcelDeploymentId")),
            parcel_deployment_state=_ml(data.get("parcelDeploymentState")),
        )


class ResolvedMissionStatus(IntEnum):
    """FULLY CONFIRMED (parallel native-analysis track, all 49 values
    0-48 extracted directly from the real enum, not partially
    transcribed anymore). Supersedes the earlier, deliberately-partial
    version of this class.

    NOT YET CONFIRMED which shadow field (if any) actually carries
    this value -- see CurrentStateShadow's own docstring for why
    "cleanMissionStatus" is a plausible but unconfirmed guess, not a
    settled mapping. The 28-47 "SENDING_COMMAND_*" range is notable on
    its own: the real app models "command sent, acknowledgment
    pending" as its own distinct transitional states per command type,
    not just a single boolean in-flight flag.

    ALSO CONFIRMED TO EXIST, NOT YET TRANSCRIBED HERE: the real app's
    own Companion object has isTraining()/isReady()-style helpers that
    group specific members of this enum together (e.g. which values
    count as "the robot is ready to start" as a category) -- the exact
    member lists for these groupings weren't extracted, only that they
    exist. Treat any grouping you might infer from these names alone
    (e.g. assuming READY/READY_WITH_ERROR are the only two "ready"
    members) as a guess, not a confirmed fact, until that companion
    logic itself is transcribed."""

    INVALID = 0
    CONNECTING = 1
    CONNECTION_REMOTE_MISSING = 2
    CONNECTION_ERROR = 3
    CONNECTION_DISCONNECTED = 4
    READY = 5
    READY_WITH_ERROR = 6
    READY_WITH_CONDITIONAL_START_REFUSE = 7
    NOT_READY_START_REFUSE = 8
    CLEANING = 9
    PAUSED = 10
    PAUSED_WITH_ERROR = 11
    PAUSED_WITH_START_REFUSE = 12
    WET_MOPPING_PAUSED_WITH_START_REFUSE = 13
    END_JOB_NO_DOCK = 14
    END_JOB_WITH_DOCK = 15
    RETURN_TO_DOCK = 16
    RETURN_TO_DOCK_SEARCHING = 17
    DOCK_EVACUATING = 18
    DOCK_REFILLING = 19
    TRAINING = 20
    SPOT_CLEANING = 21
    TIDYING_UP = 22
    VIDEO_STREAMING = 23
    PAD_WASHING = 24
    PAD_DRYING = 25
    FLUSHING_SLUICE = 26
    STOP_DOCK_EVACUATING = 27
    SENDING_COMMAND_CLEAN = 28
    SENDING_COMMAND_DOCK = 29
    SENDING_COMMAND_EVAC = 30
    SENDING_COMMAND_REFILL = 31
    SENDING_COMMAND_STOP_REFILL = 32
    SENDING_COMMAND_PAUSE = 33
    SENDING_COMMAND_RESUME = 34
    SENDING_COMMAND_START = 35
    SENDING_COMMAND_STOP = 36
    SENDING_COMMAND_TRAIN = 37
    SENDING_COMMAND_TIDYING_UP = 38
    SENDING_COMMAND_SPOT = 39
    SENDING_COMMAND_SKIP = 40
    SENDING_COMMAND_POINT_CLEAN = 41
    SENDING_COMMAND_PAD_WASH = 42
    SENDING_COMMAND_STOP_PAD_WASH = 43
    SENDING_COMMAND_PAD_DRY = 44
    SENDING_COMMAND_STOP_PAD_DRY = 45
    SENDING_COMMAND_FLUSH_SLUICE = 46
    SENDING_COMMAND_STOP_EVAC = 47
    UNKNOWN = 48


@dataclass(frozen=True)
class BinStatus:
    """CONFIRMED LIVE (chairstacker, real ro-currentstate payload):
    just one field, "present" (bool)."""

    present: bool | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> BinStatus:
        if not isinstance(data, dict):
            return cls()
        return cls(present=data.get("present"))


@dataclass(frozen=True)
class CleanMissionStatus:
    """CONFIRMED LIVE (chairstacker, real ro-currentstate payload).
    "phase" is where charging state actually lives (observed value:
    "charge") -- confirming the earlier hypothesis that a separate
    isCharging-style boolean isn't part of this shadow; the real app's
    own getIsCharging()/getIsFullyCharged() getters (see this class's
    own module docstring) are plausibly derived FROM this field rather
    than being a shadow key of their own. "operatingMode" (observed:
    2) matches OperatingModeBitmask.VACUUMING exactly, independently
    validating that enum against yet another real data point."""

    #: WHAT THIS FIELD IS: the robot's refuse-to-start reasons. A start
    #: command can be declined, and `condNotReady` carries why -- gated
    #: by `cap.oMode` (`get_conditional_start_refuse_errors` in the
    #: firmware's connectivity broker).
    #:
    #: ELEMENT TYPE IS `int`, from the app-side deserializers
    #: (`CleanMissionStatus.java` / `CleanMissionStatusData.java`): an
    #: array of integer refuse-reason codes. An empty array means no
    #: refuse condition is active, which is why every capture so far
    #: has been `[]` -- nobody has caught a robot mid-refusal.
    #:
    #: TYPED BUT NOT NARROWED, and "not narrowed" needs qualifying:
    #: `RobotReadinessState` in mission_control already names these
    #: codes -- 75 is NO_VAC_WITH_PAD, 22 is MAP_VERSION_MISMATCH, and
    #: a real robot reported 234. An earlier version of this comment
    #: claimed the meanings were unknown, which was wrong in the file
    #: next door.
    #:
    #: Still plain ints here rather than the enum, so an unrecognised
    #: code survives instead of raising. A robot reporting a value the
    #: table lacks should reach the caller as that value, not as an
    #: exception -- callers wrap it with RobotReadinessState.name_for()
    #: when they want a name.
    #:
    #: A withdrawn piece of evidence, recorded so it is not re-derived:
    #: a `vector::_M_range_check` string sitting next to `condNotReady`
    #: in the firmware image was briefly read as corroboration. It is
    #: libstdc++'s generic out-of-bounds message for any `vector::at()`
    #: anywhere in the binary -- string-blob proximity is compiler
    #: layout, not a semantic link. The type claim rests on the app
    #: deserializer alone, which is sufficient on its own.
    cond_not_ready: list[int] = field(default_factory=list)
    cycle: str | None = None
    error: int | None = None
    initiator: str | None = None
    mission_id: str | None = None
    mission_start_time: int | None = None
    #: `expireTm` and `rechrgTm`, both Long in `CleanMissionStatusData`
    #: and neither read here.
    #:
    #: They answer a question nothing else can: a paused robot shows
    #: `phase: "pause"` and no more, while `expire_time` says when that
    #: pause lapses and `recharge_time` when it intends to resume after
    #: charging. Classic surfaces both; Prime had the same numbers in
    #: the same object and dropped them.
    expire_time: int | None = None
    recharge_time: int | None = None
    #: THE SAME THREE QUANTITIES AS MINUTES, which the vendor declares
    #: alongside the timestamps (`model/current_state/clean_mission_status`:
    #: `mssnM`/`expireM`/`rechrgM` beside `mssnStrtTm`/`expireTm`/`rechrgTm`).
    #:
    #: Worth having both: the `*Tm` fields are absolute timestamps, so a
    #: remaining-time display has to compute the difference and depends
    #: on the robot's clock agreeing with the reader's. These are
    #: already durations.
    #:
    #: WHETHER A ROBOT ACTUALLY FILLS THEM IS UNCONFIRMED -- no capture
    #: this project holds contains any of the three, and the vendor
    #: declaring a field is not the robot sending it. A caller wanting
    #: remaining time should prefer these when present and fall back to
    #: the timestamps, not the other way round.
    mission_minutes: int | None = None
    expire_minutes: int | None = None
    recharge_minutes: int | None = None
    n_missions: int | None = None
    not_ready: int | None = None
    operating_mode: int | None = None
    phase: str | None = None
    sqft: int | None = None

    @property
    def error_text(self) -> dict[str, str] | None:
        """iRobot's own title and explanation for `error`, or None.

        **A LIBRARY THAT SURFACES ERRORS SHOULD NAME THEM.** This model
        carried `error: 46` and every caller had to look it up
        somewhere -- which meant asking the maintainers, because until
        now nothing here could say what 46 means.

        None for a code iRobot does not document, and that distinction
        is worth keeping: @connormxy's 236 is in neither the app's
        catalogue nor anywhere else, and a caller should be able to say
        "error 236, undocumented" rather than "no error".

        `@val` is left in place -- it is the robot's name in iRobot's
        strings, and a caller that knows it can substitute.
        """
        return vendor_error(self.error)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CleanMissionStatus:
        if not isinstance(data, dict):
            return cls()
        return cls(
            # Filtered, not cast: the annotation says `list[int]`, and a
            # robot sending something else should not silently become a
            # lie about the type. A non-int entry is dropped and the
            # rest survives.
            cond_not_ready=[
                v for v in _list(data.get("condNotReady"))
                if isinstance(v, int) and not isinstance(v, bool)
            ],
            cycle=data.get("cycle"),
            error=data.get("error"),
            initiator=data.get("initiator"),
            mission_id=data.get("missionId"),
            mission_start_time=data.get("mssnStrtTm"),
            expire_time=data.get("expireTm"),
            recharge_time=data.get("rechrgTm"),
            mission_minutes=data.get("mssnM"),
            expire_minutes=data.get("expireM"),
            recharge_minutes=data.get("rechrgM"),
            n_missions=data.get("nMssn"),
            not_ready=data.get("notReady"),
            operating_mode=data.get("operatingMode"),
            phase=data.get("phase"),
            sqft=data.get("sqft"),
        )


class DockState(IntEnum):
    """FULLY CONFIRMED (parallel native-analysis track, all 86 values
    extracted directly from the real enum) -- previously only
    discussed in prose elsewhere in this codebase (e.g.
    DockStatus's own docstring), never actually implemented as a real
    enum until now.

    Full evidence trail, correction history and open questions:
    docs/internal/EVIDENCE_TRAIL.md#robot_infodockstate

    THE SERVER SENDS CODES THIS ENUM DOES NOT HAVE. Confirmed for 671:
    a controlled before/after (@chairstacker, dock fwVer 20) read
    dock.pwState = 671 with the clean water tank removed and 601
    (PAD_WASH_OKAY) the moment it went back in, while dock.state,
    dock.error and pdState did not move at all.

    671 does not exist anywhere in the iRobot APK -- the pad-wash family
    ends at 669 (PAD_WASH_PAD_ACTUATOR_STALL_ERROR), and there is no
    second, newer dock-state table. The app's own DockStateImpl carries
    the fallback string "Unknown dock state %d", so the official app
    shows nothing better than a number here either.

    So the server is ahead of app version 2.2.4, the same way it sends
    `is_smart_clean_fav` on schedules that the app does not model. A
    consumer must handle unknown values rather than assume this enum is
    exhaustive; ha_roomba_plus keeps a separate field-observed table for
    them, deliberately NOT merged into this one so that decompiled
    values stay distinguishable from inferred ones.

    UNPROVEN, RECORDED SO IT IS NOT LOST: the low values 1-3 here have
    the same numbers as the `dock.cap` flags in the shadow. Two field
    captures read `pw: 1` with `pd: 2` and `pd: 3` respectively, which
    would map onto PAD_WASH_UNHEATED_WATER plus PAD_DRY_UNHEATED_AIR
    and PAD_DRY_HEATED_AIR -- i.e. dock.cap would describe WHICH KIND
    of wash and dry a dock supports rather than a bare capability level.

    That is a numeric coincidence across two namespaces and nothing
    more. This project has twice been caught by exactly that shape: 671
    filed into the mission-error table because the number looked
    plausible there, and `operatingMode` carrying different meanings in
    a command and in mission status. Do not build on it. It is written
    down as a question for the next APK round, not as a finding.
    """

    DOCK_NO_COMMON_ERROR = 0
    PAD_WASH_UNHEATED_WATER = 1
    PAD_DRY_UNHEATED_AIR = 2
    PAD_WASH_NORMAL_HEATED_WATER = 2
    PAD_DRY_HEATED_AIR = 3
    PAD_WASH_MAX_HEATED_WATER = 3
    DOCK_UNKNOWN = 300
    DOCK_READY = 301
    DOCK_EVACUATION_IN_PROGRESS = 302
    DOCK_EVACUATION_COMPLETE = 303
    DOCK_EVACUATION_STOPPING = 304
    DOCK_EVACUATION_UPGRADING = 305
    DOCK_BAG_MISSING = 350
    DOCK_CLOGGED = 351
    DOCK_VACUUM_INOPERABLE = 352
    DOCK_BAG_FULL = 353
    DOCK_MOTOR_FAILURE = 354
    DOCK_PARTIAL_CLOG = 355
    DOCK_COMMUNICATION_FAILURE = 360
    DOCK_EVACUATION_REPORT_ERROR = 361
    DOCK_LIFETIME_DATA_REPORT_ERROR = 362
    DOCK_ALL_REPORTS_ERROR = 363
    DOCK_HARDWARE_ISSUE_ERROR = 365
    FLUID_REPLENISHMENT_UNKNOWN = 400
    FLUID_REPLENISHMENT_OKAY = 401
    FLUID_REPLENISHMENT_STARTED = 402
    FLUID_REPLENISHMENT_IN_PROGRESS = 403
    FLUID_REPLENISHMENT_COMPLETE = 404
    FLUID_REPLENISHMENT_COMPLETE_NOT_ENOUGH_WATER = 405
    FLUID_REPLENISHMENT_INVALID_DOCK_STATE_ERROR = 449
    FLUID_REPLENISHMENT_TANK_MISSING_ERROR = 450
    FLUID_REPLENISHMENT_TANK_LEVEL_TOO_LOW_ERROR = 451
    FLUID_REPLENISHMENT_TANK_LEVEL_SENSOR_ISSUE_ERROR = 452
    FLUID_REPLENISHMENT_COULDNT_INSERT_SNORKEL_ERROR = 453
    FLUID_REPLENISHMENT_CLOG_ERROR = 454
    FLUID_REPLENISHMENT_PUMP_FAILURE_ERROR = 455
    FLUID_REPLENISHMENT_INCORRECT_ROBOT_TANK_ERROR = 456
    FLUID_REPLENISHMENT_COMMUNICATION_FAILURE_ERROR = 457
    FLUID_REPLENISHMENT_COULDNT_EXTEND_SNORKEL_ERROR = 458
    FLUID_REPLENISHMENT_COULDNT_RETRACT_SNORKEL_ERROR = 459
    FLUID_REPLENISHMENT_DOCK_TANK_LEVEL_NOT_DECREASING_ERROR = 460
    FLUID_REPLENISHMENT_ROBOT_TANK_LEVEL_NOT_INCREASING_ERROR = 461
    FLUID_REPLENISHMENT_HARDWARE_ISSUE_ERROR = 462
    FLUID_REPLENISHMENT_DOCK_TANK_LEVEL_DECREASING_ERROR = 463
    FLUID_REPLENISHMENT_ROBOT_TANK_FILLING_TIMEOUT_ERROR = 464
    PAD_WASH_UNKNOWN = 600
    PAD_WASH_OKAY = 601
    PAD_WASH_IN_PROGRESS = 602
    PAD_WASH_COMPLETE_WITH_SUCCESS = 603
    PAD_WET_IN_PROGRESS = 604
    PAD_WET_COMPLETE = 605
    PAD_WASH_NOT_AVAILABLE_DOCK_UPDATING = 606
    PAD_WASH_FLUSHING_SLUICE = 607
    PAD_WASH_SLUICE_FLUSH_COMPLETE = 608
    PAD_WASH_INVALID_DOCK_STATE_ERROR = 649
    PAD_WASH_CLEAR_FLUID_TANK_MISSING_ERROR = 650
    PAD_WASH_CLEAR_FLUID_TANK_LEVEL_TOO_LOW_ERROR = 651
    PAD_WASH_CLEAR_FLUID_TANK_LEVEL_SENSOR_ISSUE_ERROR = 652
    PAD_WASH_GREY_WATER_TANK_MISSING_ERROR = 653
    PAD_WASH_GREY_WATER_TANK_LEVEL_TOO_FULL_ERROR = 654
    PAD_WASH_HARDWARE_ERROR = 655
    PAD_WASH_COMMUNICATION_FAILURE_ERROR = 660
    PAD_WASH_GREY_WATER_TANK_LEVEL_NOT_DECREASING_ERROR = 661
    PAD_WASH_GREY_WATER_TANK_LEVEL_NOT_INCREASING_ERROR = 662
    PAD_WASH_CLEAR_FLUID_TANK_LEVEL_DECREASING_ERROR = 663
    PAD_WASH_GREY_WATER_TANK_LEVEL_DECREASING_ERROR = 664
    PAD_WASH_HARDWARE_ISSUE_ERROR = 665
    PAD_WASH_NO_PAD_ATTACHED_ERROR = 668
    PAD_WASH_PAD_ACTUATOR_STALL_ERROR = 669
    PAD_DRY_UNKNOWN = 700
    PAD_DRY_OKAY = 701
    PAD_DRY_IN_PROGRESS = 702
    PAD_DRY_COMPLETE_WITH_SUCCESS = 703
    PAD_DRY_INTERRUPT_BY_ROBOT = 704
    PAD_DRY_INTERRUPT_BY_MISSION = 705
    PAD_DRY_INTERRUPT_BY_USER = 706
    PAD_DRY_NOT_AVAILABLE_DOCK_UPDATING = 707
    PAD_DRY_INVALID_STATE_ERROR = 749
    PAD_DRY_MOTOR_STALL_ERROR = 750
    PAD_DRY_MOTOR_FAIL_TO_START_ERROR = 751
    PAD_DRY_ACTUATOR_STALL_ERROR = 752
    PAD_DRY_PAD_NOT_WASHED_ERROR = 753
    PAD_DRY_MOTOR_F_E_T_FAULT_ERROR = 754
    PAD_DRY_HARDWARE_ISSUE_ERROR = 755
    PAD_DRY_NO_PAD_ATTACHED_ERROR = 756
    PAD_DRY_COMMUNICATION_FAILURE_ERROR = 757


class ScrubSupport(IntEnum):
    """`cap.scrub` (app 3.0.0, `ScrubSupport`).

    FOUR LEVELS WHERE THIS PROJECT SAW A NUMBER. Both testers report 3,
    the finest granularity the vendor defines, and nothing reads it.

    `perRoom` IS WHY THERE IS NO HOUSEHOLD SCRUB SWITCH, and that turns
    out to be right rather than an oversight. `swScrub` is writable in
    rw-settings and ha_roomba_plus exposes no control for it; at level 3
    scrubbing is a per-room property, so a single switch would write a
    value the robot overrides per region. It IS carried as a per-region
    parameter, which matches the capability.

    At level 1 -- software-only -- a household switch would be exactly
    right. Nobody has reported a level-1 robot, so the question has not
    arisen; this enum is what would answer it."""

    NONE = 0
    SOFTWARE_ONLY = 1
    SHADOW_AND_WHOLE_JOB = 2
    PER_ROOM = 3


class PointCleanSupport(IntEnum):
    """`cap.dSpot` (app 3.0.0, `CapDSpot`).

    Read by nothing today. chairstacker's robot reports 1.

    `pointCleanWithHeatedWater` at level 2 is a different command, not
    a better one -- a spot clean that also heats. A caller offering
    heated point cleaning on a level-1 robot would send something it
    cannot do."""

    UNSUPPORTED = 0
    POINT_CLEAN = 1
    POINT_CLEAN_WITH_HEATED_WATER = 2


class MidMissionAdjustments(IntEnum):
    """`cap.mc` (app 3.0.0, `MidMissionCleanAdjustmentsType`).

    Whether a room can be skipped while cleaning, and for which mission
    kinds. Both testers report 3.

    THE LEVELS ARE NOT A LADDER. `skipForDRCMissionsOnly` and
    `skipForDRCAndCleanAllMissions` say WHICH missions allow it;
    `skipCurrentRoomOnly` says WHAT can be skipped. Reading 3 as "the
    most capable" is the obvious mistake and the numbering invites
    it."""

    UNSUPPORTED = 0
    DRC_MISSIONS_ONLY = 1
    DRC_AND_CLEAN_ALL_MISSIONS = 2
    SKIP_CURRENT_ROOM_ONLY = 3


class DockEvacuation(IntEnum):
    """`dock.cap.evac` (app 3.0.0, `DockEvacuationType`)."""

    NOT_AVAILABLE = 0
    AVAILABLE = 1


class DockPadDrying(IntEnum):
    """`dock.cap.pd` (app 3.0.0, `DockPadDryingType`).

    NOT A FLAG WITH EXTRA STEPS. `unheatedAir` and `heatedAir` are
    different hardware, and a caller offering a heated-drying option to
    a level-2 dock would be offering something it cannot do.
    chairstacker's dock reads 2."""

    NOT_SUPPORTED = 0
    BASIC = 1
    UNHEATED_AIR = 2
    HEATED_AIR = 3


class DockPadWashing(IntEnum):
    """`dock.cap.pw` (app 3.0.0, `DockPadWashingType`).

    THIS ONE GATES A SETTING. `pwHeat` accepts `HeatType` 0/1/2, but
    only a level-3 dock can produce high heat and only level 2 and above
    can heat at all. chairstacker's dock reads 1, which is why his robot
    has no `pwHeat` key at all.

    LEVEL 4 SINCE APP 3.2.0, `deepHotWaterWashSupported`. For `pwHeat`
    it is a level-3 dock: 3.2.0's heat screen offers noHeat, defaultHeat
    and highHeat from level 3 up, and nothing more at 4. 3.2.0 also adds
    `HeatType.deepHeat` = 3, but only as a label -- the same screen
    names highHeat "deep heat" on R10 and X10 models -- and offers 3 on
    no dock."""

    NOT_SUPPORTED = 0
    SUPPORTED = 1
    HEATED = 2
    HIGH_HEAT = 3
    DEEP_HOT_WATER_WASH = 4


class DockPadWetOut(IntEnum):
    """`dock.cap.pwo` (app 3.0.0, `DockPadWetOutType`).

    Resolves a field this library carried as "meaning genuinely
    unclear" for months: pad wet-out, supported or not."""

    NOT_SUPPORTED = 0
    SUPPORTED = 1


class DockFluidRefill(IntEnum):
    """`dock.cap.fr` (app 3.0.0, `DockFluidRefillType`).

    THREE STATES, NOT TWO, and the distinction matters for controls:
    `controllable` means the user can trigger a refill, `automatic`
    means the dock decides. A refill button belongs only on the
    first."""

    NOT_AVAILABLE = 0
    CONTROLLABLE = 1
    AUTOMATIC = 2


class DockDetergent(IntEnum):
    """`detergent` (app 3.0.0, `DockDetergentType`)."""

    NOT_AVAILABLE = 0
    CONTROLLABLE = 1


class SprayMode(IntEnum):
    """`sprayMode` (app 3.2.0, `SprayModeOption`): AI stain detection.

    Names are the Dart enum's; the Kotlin side calls the same values
    IgnoreStain, AvoidStain and TackleStain and reads anything else as
    Unknown. The app's labels: ignore, avoid, clean the stain."""

    IGNORE = 0
    AVOID = 1
    CLEAN = 2


class DryDebrisMode(IntEnum):
    """`dryDMode` (app 3.2.0, `DryDModeOption`): AI dirt detection.

    1 is "vacuum with boost" in the app's words -- `BoostMode` in
    Kotlin, `enabled` in Dart."""

    DISABLED = 0
    BOOST = 1


class SanitizationMode(IntEnum):
    """`sanitizationMode` (app 3.2.0, `SanitizationModeSetting`).

    The app applies it to one cleaning run, after which it switches
    itself off; a caller showing it as a lasting switch shows it
    wrongly once that run has ended."""

    DISABLED = 0
    ENABLED = 1


@dataclass(frozen=True)
class DockCapabilities:
    """CONFIRMED LIVE (chairstacker, real ro-currentstate payload,
    nested under dock.cap), and each key now resolved by name against
    the vendor's own capability table rather than guessed from the
    abbreviation:

        evac  dock.cap.evac   auto-evacuation
        pd    dock.cap.pd     pad drying
        pw    dock.cap.pw     pad washing
        pwo   dock.cap.pwo    pad wet-out
        fr    dock.cap.fr     fluid refill      <- ADDED

    `pwo` was carried here as "meaning genuinely unclear". The
    capability mapping names it `dockPadWetOut`, which is what the
    abbreviation says once the expansion is known.

    `fr` WAS MISSING. It appears in the capability gate table AND in
    `_initDockCap`, the app's own dock-capability builder, alongside the
    four already modelled -- and `DockStatus` has carried `frState`, the
    fluid-refill STATE, all along. A dock could report that it was
    refilling while this model denied it could refill at all.

    NOT HERE: `detergent`. `_initDockCap` builds it alongside these
    five, which makes it easy to file under dock capabilities, but its
    key path is top-level `detergent` -- a sibling of `dock`, not a
    child of `dock.cap`. It is modelled on CurrentStateShadow, where it
    actually arrives.

    ALL OF THESE ARE INTEGERS, NOT BOOLEANS -- levels, not flags. A
    caller gating a feature on presence alone will enable it at level 0.
    """

    evac: int | None = None
    pad_dry: int | None = None
    pad_wash: int | None = None
    pad_wash_or: int | None = None
    fluid_refill: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> DockCapabilities:
        if not isinstance(data, dict):
            return cls()
        return cls(
            evac=data.get("evac"),
            pad_dry=data.get("pd"),
            pad_wash=data.get("pw"),
            pad_wash_or=data.get("pwo"),
            fluid_refill=data.get("fr"),
        )


@dataclass(frozen=True)
class DockStatus:
    """CONFIRMED LIVE (chairstacker, real ro-currentstate payload) --
    "dock" is a nested object, NOT a simple DockState enum string as
    might have been assumed from getDockState()'s own return type
    (see this class's own module docstring).

    CONFIRMED (parallel native-analysis track, all 86 DockState
    values extracted -- see that enum's own docstring): the real
    values seen here -- state=301, pw_state=601, pd_state=701 --
    directly resolve to DockState.DOCK_READY, DockState.PAD_WASH_OKAY,
    DockState.PAD_DRY_OKAY. What was previously only an "OBSERVATION,
    NOT A CONFIRMED MAPPING" (a numeric-band pattern noticed before
    the full enum was available) is now a directly confirmed, named
    value for all three fields -- chairstacker's device was
    dock-ready with both pad subsystems idle/okay at capture time.
    state/pw_state/pd_state are typed DockState here, not the plain
    int this class used before that enum existed."""

    cap: DockCapabilities | None = None
    error: int | None = None
    fw_version: str | None = None
    #: SIX FIELDS `DockStatusData` DECLARES AND NOTHING WAS READING.
    #:
    #: `frState` is the fluid-refill state, the dock counterpart to
    #: `pwState` and `pdState` which this model has had all along -- so
    #: a dock could report that it was refilling and nothing here could
    #: say so.
    #:
    #: `fwVerSec`, `hwRev`, `varId` and `pn` are new in app 3.0.0;
    #: `dock_id` was in 2.2.4 and simply not taken.
    #: TWO SOURCES DISAGREE ABOUT WHERE `detergent` LIVES, so it is read
    #: in both places.
    #:
    #: The capability gate table gives its key path as top-level
    #: `detergent`; `model/current_state/dock_status` lists `detergent`
    #: among the dock's own fields. Both are the vendor's, and nothing
    #: available here settles which the robot actually sends -- possibly
    #: both, since the gate table also abbreviates paths elsewhere.
    #:
    #: Picking one and being wrong costs a permanent None, which is the
    #: failure mode this library keeps finding after the fact. Reading
    #: both costs a dict lookup. See CurrentStateShadow.detergent for
    #: the other half.
    detergent: int | None = None
    fr_state: int | None = None
    fw_version_secondary: str | None = None
    hardware_revision: int | None = None
    variant_id: int | None = None
    part_number: str | None = None
    dock_id: str | None = None
    known: bool | None = None
    pd_state: DockState | None = None
    pw_state: DockState | None = None
    state: DockState | None = None

    #: Clean water tank level, and NOT reported by every dock.
    #:
    #: Two captures, one dock each: fwVer 24 with dock.cap.pd 3 sends
    #: tankLvl 100; fwVer 20 with dock.cap.pd 2 never sends the key at
    #: all, not even while pad washing fails for lack of water. Two
    #: variables differ at once, so which one governs is not decidable
    #: from the field, and the APK cannot settle it either: pd/pw/pwo
    #: are not literals, the mapping lives in a runtime-filled
    #: map<string, DockCapability>, and DockCapability itself is purely
    #: categorical (Unknown, Evacuation, FluidReplenishment, PadWash,
    #: PadDry, Detergent) with no notion of a level 2 or 3.
    #:
    #: So consumers must gate on this being present, never on a
    #: capability flag or a particular pd value.
    #:
    #: `gwTankLvl` (grey water) is deliberately NOT modelled. The
    #: literal exists in libcorebase.so but its role could not be
    #: established, and it appears in no capture from either dock.
    tank_lvl: int | None = None

    @property
    def error_text(self) -> dict[str, str] | None:
        """iRobot's own title and explanation for `error`, or None.

        **A LIBRARY THAT SURFACES ERRORS SHOULD NAME THEM.** The dock's own error
        code, same treatment and every caller had to look it up
        somewhere -- which meant asking the maintainers, because until
        now nothing here could say what 46 means.

        None for a code iRobot does not document, and that distinction
        is worth keeping: @connormxy's 236 is in neither the app's
        catalogue nor anywhere else, and a caller should be able to say
        "error 236, undocumented" rather than "no error".

        `@val` is left in place -- it is the robot's name in iRobot's
        strings, and a caller that knows it can substitute.
        """
        return vendor_error(self.error)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> DockStatus:
        if not isinstance(data, dict):
            return cls()
        cap_data = data.get("cap")
        return cls(
            cap=DockCapabilities.from_json(cap_data) if isinstance(cap_data, dict) else None,
            error=data.get("error"),
            fw_version=data.get("fwVer"),
            detergent=data.get("detergent"),
            fr_state=data.get("frState"),
            fw_version_secondary=data.get("fwVerSec"),
            hardware_revision=data.get("hwRev"),
            variant_id=data.get("varId"),
            part_number=data.get("pn"),
            dock_id=data.get("id"),
            tank_lvl=data.get("tankLvl"),
            known=data.get("known"),
            pd_state=_enum_or_none(DockState, data.get("pdState")),
            pw_state=_enum_or_none(DockState, data.get("pwState")),
            state=_enum_or_none(DockState, data.get("state")),
        )


@dataclass(frozen=True)
class RuntimeStatsSummary:
    """CONFIRMED LIVE (chairstacker, real ro-currentstate payload) --
    lifetime runtime, hours+minutes. Plausibly analogous to
    ha_roomba_plus's own Classic-tier bbrun.hr ("wear data"/runtime
    hours, see MISSIONSTORE_FIELD_REGISTRY.md) -- same underlying
    concept, not confirmed to be computed identically.

    WHAT THE APPS DO WITH IT (APK research, 21 Oct 2026):
      * The Classic app (iRobot Home 7.18.0) reads `runtimeStats` in the
        same branch as `bbrun`: `hr` runtime hours, `min` the minutes
        left over (0-59), `sqft` in units of 100 ft² (it multiplies by
        100). It shows hr·60+min as the total job time and computes the
        wear of time-based maintenance parts from it.
      * The Prime app (Roomba Home 3.2.0) parses it and throws it away:
        it never shows it, never converts it, and has no branch by model
        family.
    So the meaning is the Classic one; that Prime firmware fills it the
    same way is not shown by either app.

    A VALUE THAT CANNOT BE HOURS (0.8.2 note, @jdmasuta): a Roomba Plus
    410 Combo (G284020, firmware family p25-415) sent `{"hr": 497874,
    "min": 56}` three weeks after it was set up, beside `bbsys.hr` 476
    in ro-stats. Read the Classic way that is 56 years. This model
    passes it on as sent; a consumer that shows it as hours should check
    it against `BbSysStats.hours` (Roomba+ does, from 4.5.0b4)."""

    hours: int | None = None
    minutes: int | None = None
    #: ADDED (app 3.0.0, `model/current_state/runtime_stats` declares
    #: hr/min/sqft). Lifetime area cleaned. Absent from every capture
    #: this project holds, which is why it was never modelled -- the
    #: model was built from real payloads, and a key the robot does not
    #: send cannot be discovered that way.
    #:
    #: IN UNITS OF 100 FT²: the Classic app multiplies it by 100 before
    #: showing it (APK research 21 Oct 2026, [C]); so does Roomba+ for
    #: `bbrun.sqft`. Passed on unscaled here, as sent.
    sqft: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RuntimeStatsSummary:
        if not isinstance(data, dict):
            return cls()
        return cls(hours=data.get("hr"), minutes=data.get("min"), sqft=data.get("sqft"))


@dataclass(frozen=True)
class P2MapRef:
    """CONFIRMED LIVE (chairstacker, real ro-currentstate payload,
    under p2maps) -- a simple map-id/version-id pair, one per known
    map. Deliberately a separate, minimal class from P2MapData (this
    module, above) -- that's the full get_map_metadata() response
    shape (8+ fields); this is just the two-field reference seen
    here, not confirmed to be interchangeable with it."""

    p2map_id: str | None = None
    p2mapv_id: str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> P2MapRef:
        if not isinstance(data, dict):
            return cls()
        return cls(p2map_id=data.get("p2map_id"), p2mapv_id=data.get("p2mapv_id"))


@dataclass(frozen=True)
class RaasStatus:
    """Two fields confirmed by their own deserializer (parallel
    native-analysis track): enabled + exp. "raas" most plausibly
    stands for Robot-as-a-Service; exp is likely an expiry, but that
    is a reading of the name, not something confirmed."""

    enabled: bool | None = None
    exp: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RaasStatus:
        if not isinstance(data, dict):
            return cls()
        return cls(enabled=data.get("enabled"), exp=data.get("exp"))


@dataclass(frozen=True)
class OdoaLiteStatus:
    """Single confirmed field (enabled), same source. "odoa" is most
    plausibly Obstacle Detection and Avoidance."""

    enabled: bool | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> OdoaLiteStatus:
        if not isinstance(data, dict):
            return cls()
        return cls(enabled=data.get("enabled"))


@dataclass(frozen=True)
class TeamingStatus:
    """(app 3.0.0, `model/current_state/teaming_status`) -- two
    robots cleaning one home together.

    `teamId` groups them, `teamingType` says how they divide the work,
    `state` is where the arrangement currently stands, and `nMssn` is a
    team mission counter separate from the robot's own.

    Relevant to any household with two Prime robots, which several of
    this project's testers have."""

    n_missions: int | None = None
    state: Any | None = None
    team_id: Any | None = None
    teaming_type: Any | None = None
    ts: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> TeamingStatus:
        if not isinstance(data, dict):
            return cls()
        return cls(
            n_missions=data.get("nMssn"),
            state=data.get("state"),
            team_id=data.get("teamId"),
            teaming_type=data.get("teamingType"),
            ts=data.get("ts"),
        )


@dataclass(frozen=True)
class PmapShareStatus:
    """(app 3.0.0, `model/current_state/pmap_share`) -- whether this
    robot's maps may be copied, shared, or used natively.

    Household map sharing between robots. Note the neighbouring
    properties `pmapCL` and `pmapLearningAllowed` are NOT part of this
    object -- they are separate scalars with no model and no confirmed
    shadow, so they stay unread rather than guessed into this class."""

    copy: Any | None = None
    native: Any | None = None
    share: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PmapShareStatus:
        if not isinstance(data, dict):
            return cls()
        return cls(copy=data.get("copy"), native=data.get("native"), share=data.get("share"))


@dataclass(frozen=True)
class HwDebugStatus:
    """(app 3.0.0, `model/current_state/hw_dbgr`) -- a hardware
    debugger's identity, status and software version.

    Meaning beyond the field names is not established. Modelled because
    the placement is confirmed and an unmodelled key is dropped
    silently; nothing here claims to know what it is for."""

    hw: Any | None = None
    id: Any | None = None
    status: Any | None = None
    sw_version: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> HwDebugStatus:
        if not isinstance(data, dict):
            return cls()
        return cls(
            hw=data.get("hw"),
            id=data.get("id"),
            status=data.get("status"),
            sw_version=data.get("swVer"),
        )


@dataclass(frozen=True)
class StreamingVideoStatus:
    """(app 3.0.0, `model/current_state/streaming_video_status`) --
    channel and code for a robot with a camera stream.

    PRIVACY NOTE: this is a status object, not a stream. It says whether
    a channel is open; it carries no image data, and this library has no
    path to any. Neighbouring properties `imgUpload`, `peopleFilter` and
    `privacy` are separate scalars, deliberately left unread -- they
    have no confirmed shadow, and guessing at privacy-relevant fields is
    the wrong place to be approximately right."""

    channel: Any | None = None
    code: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> StreamingVideoStatus:
        if not isinstance(data, dict):
            return cls()
        return cls(channel=data.get("channel"), code=data.get("code"))


@dataclass(frozen=True)
class CurrentStateShadow:
    """CONFIRMED LIVE, STRUCTURE AND REAL VALUES (chairstacker) -- the
    actual resolution of this whole project's battery-status search.
    One of four previously-unknown read-only ("ro-") named shadows
    found via MQTTTopics.java (see verify_named_shadows.py's own
    module docstring for that discovery).

    A real captured payload (battery at 72%, robot idle/charging on
    dock) confirmed every field below, correcting an earlier
    assumption that most of these were simple flat values -- several
    are actually nested objects, now modeled as their own classes
    above (BinStatus/CleanMissionStatus/DockStatus/
    RuntimeStatsSummary/P2MapRef). bat_pct/detected_pad/tank_present/
    reg_date/last_disconnect remain simple scalars, matching what was
    guessed before -- reg_date is a plain date STRING ("2025-09-19"),
    not a timestamp int as originally guessed.

    "charging" specifically lives in clean_mission_status.phase
    (observed: "charge"), not a dedicated boolean on this class --
    see CleanMissionStatus's own docstring. tank_present (plain bool)
    is confirmed genuinely distinct from any numeric tank-level field
    -- none appears anywhere in this real payload, consistent with
    the earlier Classic cross-reference's prediction that these are
    two different concepts.

    tz (timezone, with DST transition events) intentionally still
    left as a raw dict -- lower priority, not yet modeled in detail.
    svc_endpoints likewise (just one observed key so far,
    "svcDeplId") -- kept minimal rather than over-modeled from a
    single example."""

    bat_pct: int | None = None
    bin: BinStatus | None = None
    clean_mission_status: CleanMissionStatus | None = None
    detected_pad: str | None = None
    # PLACEMENT UNCONFIRMED: both fields are confirmed to
    # EXIST with their own deserializers, but no capture this project
    # has contains either, so which shadow actually carries them is a
    # best guess -- ro-currentstate is the most plausible home for
    # runtime feature flags, but rw-settings and ro-services are
    # equally defensible candidates. Parsing here is harmless if wrong
    # (the field simply stays None) and moving it later is trivial once
    # a real capture settles it.
    raas: RaasStatus | None = None
    odoa_lite: OdoaLiteStatus | None = None
    dock: DockStatus | None = None
    last_disconnect: int | None = None
    p2maps: list[P2MapRef] = field(default_factory=list)
    reg_date: str | None = None
    runtime_stats: RuntimeStatsSummary | None = None
    tank_present: bool | None = None

    # ADDED FROM A REAL CAPTURE (arielgr, sku Y414040). Present in his
    # ro-currentstate and previously dropped -- from_json() reads only
    # declared fields, so an unmodelled key vanishes without any error.
    #
    # Contents not investigated: presumably Google Home / Assistant
    # integration state, from the name alone. Kept as a raw dict rather
    # than guessing at a structure for something nobody has looked at.
    google_control: dict[str, Any] | None = None
    tz: dict[str, Any] | None = None
    svc_endpoints: dict[str, Any] | None = None

    #: ADDED from the vendor's capability gate table, which lists
    #: `dockDetergent` with the key path `detergent` -- top level, NOT
    #: under `dock.cap` where the app's own `_initDockCap` builds it
    #: alongside evac/pd/pw/pwo/fr. Grouped by meaning there, addressed
    #: by path here; the path is what arrives on the wire.
    #:
    #: An INTEGER, like the rest of the capability values: a level, not
    #: a flag. `detergent` is also one of the 24 individually writable
    #: settings, so a robot can report a level here and take a new one
    #: through set_setting("detergent", ...).
    #:
    #: ALSO READ ON DockStatus. `model/current_state/dock_status` lists
    #: `detergent` among the dock's own fields while the gate table puts
    #: it at top level -- two vendor sources, no way here to settle which
    #: the robot sends. Both are read; see DockStatus.detergent.
    detergent: int | None = None
    #: FOUR MORE OBJECTS THE VENDOR PLACES IN THIS SHADOW
    #: (`model/current_state/…`), each previously dropped whole.
    teaming: TeamingStatus | None = None
    pmap_share: PmapShareStatus | None = None
    hw_debugger: HwDebugStatus | None = None
    streaming_video: StreamingVideoStatus | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CurrentStateShadow:
        if not isinstance(data, dict):
            return cls()
        bin_data = data.get("bin")
        mission_data = data.get("cleanMissionStatus")
        dock_data = data.get("dock")
        runtime_data = data.get("runtimeStats")
        return cls(
            bat_pct=data.get("batPct"),
            bin=BinStatus.from_json(bin_data) if isinstance(bin_data, dict) else None,
            clean_mission_status=CleanMissionStatus.from_json(mission_data) if isinstance(mission_data, dict) else None,
            detected_pad=data.get("detectedPad"),
            raas=RaasStatus.from_json(data["raas"]) if isinstance(data.get("raas"), dict) else None,
            odoa_lite=(
                OdoaLiteStatus.from_json(data["odoaLite"])
                if isinstance(data.get("odoaLite"), dict) else None
            ),
            dock=DockStatus.from_json(dock_data) if isinstance(dock_data, dict) else None,
            last_disconnect=data.get("lastDisconnect"),
            p2maps=[P2MapRef.from_json(m) for m in _list(data.get("p2maps"))],
            reg_date=data.get("regDate"),
            runtime_stats=RuntimeStatsSummary.from_json(runtime_data) if isinstance(runtime_data, dict) else None,
            tank_present=data.get("tankPresent"),
            google_control=data.get("googleControl"),
            tz=data.get("tz"),
            svc_endpoints=data.get("svcEndpoints"),
            detergent=data.get("detergent"),
            teaming=(
                TeamingStatus.from_json(data["teaming"])
                if isinstance(data.get("teaming"), dict)
                else None
            ),
            pmap_share=(
                PmapShareStatus.from_json(data["pmapShare"])
                if isinstance(data.get("pmapShare"), dict)
                else None
            ),
            hw_debugger=(
                HwDebugStatus.from_json(data["hwdbgr"])
                if isinstance(data.get("hwdbgr"), dict)
                else None
            ),
            streaming_video=(
                StreamingVideoStatus.from_json(data["streamingVideoStatus"])
                if isinstance(data.get("streamingVideoStatus"), dict)
                else None
            ),
        )
