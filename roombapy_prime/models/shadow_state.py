"""What a robot reports: state, dock, software, connection.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md"""
from __future__ import annotations

from ..vendor_errors import _labelled_error
from ..vendor_errors_classic import classic_dock_text, classic_not_ready_text, classic_vendor_error

from dataclasses import dataclass, field
from datetime import datetime
from enum import IntEnum, StrEnum
from typing import Any

from .enums_common import _enum_or_none
from .error_texts import ErrorText, _as_text
from .cleaning_options import OperatingMode
from .mission_control import PadCategory
from .robot_settings import CapabilityFlags, DigiCap

from ._shape import _as_list, _moment, _readable, _square_metres
__all__ = [
    "BinStatus",
    "ClassicShadowState",
    "CleanMissionStatus",
    "ConnectionStatusShadow",
    "RobotState",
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
    "RobotActivity",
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
    """Model and capabilities of a robot, the unnamed shadow. It does not change
    while the robot works.

    `sched_hold` is a second one beside `RobotSettings.sched_hold`, and the two
    can differ; neither stops a schedule.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#ask-what-a-robot-can-do"""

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
            clean_schedule2_raw=_as_list(data.get("cleanSchedule2")),
            sched_hold=data.get("schedHold"),
            sku=data.get("sku"),
            sold_as_sku=data.get("soldAsSku"),
            svc_endpoints=data.get("svcEndpoints"),
        )


@dataclass(frozen=True)
class ScheduleShadow:
    """The schedule as the robot has it, the shadow `rw-schedule`, unread. Use
    `rest.get_schedules()` instead.

    `clean_schedule_raw` is an older form some firmware may send."""

    clean_schedule2_raw: list[Any] = field(default_factory=list)
    nsmip: int | None = None
    clean_schedule_raw: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ScheduleShadow:
        if not isinstance(data, dict):
            return cls()
        return cls(
            clean_schedule2_raw=_as_list(data.get("cleanSchedule2")),
            nsmip=data.get("nsmip"),
            clean_schedule_raw=data.get("cleanSchedule"),
        )


@dataclass(frozen=True)
class ConnectionStatusShadow:
    """Whether the robot is connected to the cloud (shadow `rw-constatus`).
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#hardware-features-and-connection"""

    connected: bool | None = None
    connected_v2: bool | None = None
    echo: bool | None = None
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
    """Versions of the parts of the robot (`subModSwVer`). They say what is
    installed; the name of the deployment package can show an older version."""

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


def _ml(value: Any) -> Any:
    """The value inside `{"ml": ...}`, or the value itself."""
    if isinstance(value, dict):
        return value.get("ml")
    return value


@dataclass(frozen=True)
class SoftwareStatusShadow:
    """Firmware and updates (shadow `rw-software`).
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#software"""

    deployment_id: str | None = None
    deployment_mpkg: Any | None = None
    deployment_state: int | None = None
    imu_recal: Any | None = None
    last_command: Any | None = None
    last_sw_update: str | None = None
    software_version: str | None = None
    #: As sent; `sub_module_versions` has it as an object.
    submodule_sw_version: Any | None = None
    sub_module_versions: SubModuleSwVersions | None = None
    #: Update of one part, not of the whole robot.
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
    """The app's own list of states for its screen. No key of a robot with these
    numbers is known; what the robot does is in `CleanMissionStatus`."""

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
    """The dust bin (`bin`)."""

    present: bool | None = None
    full: bool | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> BinStatus:
        if not isinstance(data, dict):
            return cls()
        return cls(present=data.get("present"), full=data.get("full"))


class RobotActivity(StrEnum):
    """What a robot is doing, in this library's words.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md#status-now"""

    CLEANING = "cleaning"
    PAUSED = "paused"
    #: Drives to the dock, also in the middle of a mission to charge.
    RETURNING = "returning"
    #: On the dock without a mission, charging or full.
    DOCKED = "docked"
    #: On the dock in the middle of a mission, which goes on afterwards.
    RECHARGING = "recharging"
    EMPTYING_BIN = "emptying_bin"
    WASHING_PAD = "washing_pad"
    DRYING_PAD = "drying_pad"
    REFILLING_TANK = "refilling_tank"
    STUCK = "stuck"
    #: Stands still without a mission, away from the dock.
    STOPPED = "stopped"


#: By `phase`. Seen on robots, `room`, `zone` and `refill` by Roomba+; `padDry` is
#: from the app. Others exist in the firmware only and stay unknown.
_ACTIVITIES: dict[str, RobotActivity] = {
    "run": RobotActivity.CLEANING,
    "room": RobotActivity.CLEANING,
    "zone": RobotActivity.CLEANING,
    "pause": RobotActivity.PAUSED,
    "hmUsrDock": RobotActivity.RETURNING,
    "hmPostMsn": RobotActivity.RETURNING,
    "hmMidMsn": RobotActivity.RETURNING,
    "charge": RobotActivity.DOCKED,
    "evac": RobotActivity.EMPTYING_BIN,
    "padWash": RobotActivity.WASHING_PAD,
    "padDry": RobotActivity.DRYING_PAD,
    "refill": RobotActivity.REFILLING_TANK,
    "stuck": RobotActivity.STUCK,
    "stop": RobotActivity.STOPPED,
}


#: What the robot is doing, by `operatingMode`. A command has other numbers.
_MODES = {
    2: OperatingMode.VACUUM, 4: OperatingMode.MOP, 6: OperatingMode.VACUUM_AND_MOP}

#: What `cycle` is while a mission is open. "clean" and "quick" are seen, "spot" is not.
OPEN_CYCLES = frozenset({"clean", "quick", "spot"})


_MISSION_NAMES = {
    "error": ("error_code",),
    "expire_time": ("pause_ends_at",),
    "mission_start_time": ("started_at",),
    "n_missions": ("mission_number",),
    "operating_mode": ("mode",),
    "phase": ("activity",),
    "recharge_time": ("continues_at",),
    "sqft": ("square_feet_covered",),
}


@dataclass(frozen=True)
class CleanMissionStatus:
    """What the robot is doing now (`cleanMissionStatus`).

    `phase` says what it does, `cycle` whether a mission is open: `stop` with
    one of `OPEN_CYCLES` is a pause.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md#status-now"""

    #: Reasons why the robot refuses to start; empty when there is none.
    #: Numbers of `RobotReadinessState`, or ones it does not know.
    cond_not_ready: list[int] = field(default_factory=list)
    cycle: str | None = None
    error: int | None = None
    initiator: str | None = None
    mission_id: str | None = None
    mission_start_time: int | None = None
    #: When a pause ends and when the robot continues after charging, in
    #: seconds since 1970; 0 for none.
    expire_time: int | None = None
    recharge_time: int | None = None
    #: The same as minutes. No robot has filled them so far.
    mission_minutes: int | None = None
    expire_minutes: int | None = None
    recharge_minutes: int | None = None
    #: The robot's own mission counter.
    n_missions: int | None = None
    #: Why the robot refuses to start; a Classic robot sends other numbers
    #: than `RobotReadinessState` (see there).
    not_ready: int | None = None
    operating_mode: int | None = None
    phase: str | None = None
    #: Cleaned so far, in square feet.
    sqft: int | None = None
    #: The library's own, as the next: whose numbers these are, for `error_text`.
    from_classic: bool = field(default=False, kw_only=True, repr=False, compare=False)
    sku: str | None = field(default=None, kw_only=True, repr=False, compare=False)

    def __repr__(self) -> str:
        return _readable(self, _MISSION_NAMES)

    @property
    def activity(self) -> RobotActivity | None:
        """What the robot is doing, from `phase` and `cycle`. None for a phase that
        this library does not know; `phase` has it."""
        known = _ACTIVITIES.get(self.phase) if isinstance(self.phase, str) else None
        if isinstance(self.cycle, str) and self.cycle in OPEN_CYCLES:
            # The mission is still open.
            if known is RobotActivity.STOPPED:
                return RobotActivity.PAUSED
            if known is RobotActivity.DOCKED:
                return RobotActivity.RECHARGING
        elif self.cycle == "none" and known is RobotActivity.RETURNING:
            # The phase can stay at the way home when the robot is there.
            return RobotActivity.DOCKED
        return known

    @property
    def started_at(self) -> datetime | None:
        """`mission_start_time` as a time in UTC, None when there is none."""
        return _moment(self.mission_start_time)

    @property
    def mode(self) -> OperatingMode | None:
        """Whether it vacuums, mops or does both, from `operating_mode`. None for what this
        library does not know. On the dock it means nothing, so look at `activity` first."""
        return _MODES.get(self.operating_mode) if type(self.operating_mode) is int else None

    @property
    def pause_ends_at(self) -> datetime | None:
        """`expire_time`: when the robot gives up a pause. Seen on Classic only."""
        return _moment(self.expire_time)

    @property
    def continues_at(self) -> datetime | None:
        """`recharge_time`: when it goes on after charging. Seen on Classic only."""
        return _moment(self.recharge_time)

    @property
    def square_metres_covered(self) -> float | None:
        """`square_feet_covered` in square metres, to one decimal."""
        return _square_metres(self.sqft)

    @property
    def square_feet_covered(self) -> int | None:
        """`sqft`: cleaned so far, in square feet."""
        return self.sqft

    @property
    def error_code(self) -> int | None:
        """`error`: the number of the error now, 0 for none."""
        return self.error

    @property
    def mission_number(self) -> int | None:
        """`n_missions`: the robot's own counter."""
        return self.n_missions

    @property
    def error_text(self) -> ErrorText | None:
        """iRobot's text for `error`, or None for a number it does not document: its `label`
        says what it is, its `content` what to do."""
        if not self.from_classic:
            return _as_text(_labelled_error(self.error))
        return _as_text(classic_vendor_error(self.error, sku=self.sku) if self.error else None)

    @property
    def not_ready_text(self) -> ErrorText | None:
        """Why a Classic robot does not start, from `not_ready`, as `error_text`. None
        for a Prime robot: what its numbers mean is not known."""
        if not self.from_classic or not self.not_ready:
            return None
        return _as_text(classic_not_ready_text(self.not_ready, sku=self.sku))

    @classmethod
    def from_json(
        cls, data: dict[str, Any], *, from_classic: bool = False, sku: str | None = None
    ) -> CleanMissionStatus:
        if not isinstance(data, dict):
            return cls()
        return cls(
            # Only the entries that are numbers.
            cond_not_ready=[
                v for v in _as_list(data.get("condNotReady"))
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
            from_classic=from_classic,
            sku=sku,
        )


def _is_dock_fault(state: Any) -> bool:
    """Whether a state is a fault and not something the dock does. From 500 to 520 all
    are, except the running update."""
    if not isinstance(state, int):
        return False
    return (500 <= state <= 520 and state != 510) or state % 100 >= 49


class DockState(IntEnum):
    """States of the dock and of washing, drying and filling up.

    Robots send numbers that are not in this list, 671 for a missing water
    tank among them; a field typed `DockState` then holds the plain number.
    2 and 3 have two names each, and Python shows the one for drying.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#dock"""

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
    """Scrubbing (`cap.scrub`). At `PER_ROOM` the value of a room wins over the
    setting.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#what-a-dock-can-do"""

    NONE = 0
    SOFTWARE_ONLY = 1
    SHADOW_AND_WHOLE_JOB = 2
    PER_ROOM = 3


class PointCleanSupport(IntEnum):
    """Cleaning a spot (`cap.dSpot`), with warm water only at level 2."""

    UNSUPPORTED = 0
    POINT_CLEAN = 1
    POINT_CLEAN_WITH_HEATED_WATER = 2


class MidMissionAdjustments(IntEnum):
    """Whether a room can be skipped during a mission (`cap.mc`). Not a ladder:
    1 and 2 say in which missions, 3 that only the current room can be skipped."""

    UNSUPPORTED = 0
    DRC_MISSIONS_ONLY = 1
    DRC_AND_CLEAN_ALL_MISSIONS = 2
    SKIP_CURRENT_ROOM_ONLY = 3


class DockEvacuation(IntEnum):
    """Emptying of the bin (`dock.cap.evac`)."""

    NOT_AVAILABLE = 0
    AVAILABLE = 1


class DockPadDrying(IntEnum):
    """Drying of the pad (`dock.cap.pd`)."""

    NOT_SUPPORTED = 0
    BASIC = 1
    UNHEATED_AIR = 2
    HEATED_AIR = 3


class DockPadWashing(IntEnum):
    """Washing of the pad (`dock.cap.pw`). It limits the setting `pwHeat`: below
    `HEATED` no heat, the highest only from `HIGH_HEAT` on."""

    NOT_SUPPORTED = 0
    SUPPORTED = 1
    HEATED = 2
    HIGH_HEAT = 3
    DEEP_HOT_WATER_WASH = 4


class DockPadWetOut(IntEnum):
    """Wetting of the pad (`dock.cap.pwo`)."""

    NOT_SUPPORTED = 0
    SUPPORTED = 1


class DockFluidRefill(IntEnum):
    """Filling up with water (`dock.cap.fr`). Only at `CONTROLLABLE` can a user
    start it."""

    NOT_AVAILABLE = 0
    CONTROLLABLE = 1
    AUTOMATIC = 2


class DockDetergent(IntEnum):
    """Detergent of the dock (`detergent`)."""

    NOT_AVAILABLE = 0
    CONTROLLABLE = 1


class SprayMode(IntEnum):
    """What to do with a stain (`sprayMode`, app 3.2.0). For `change_settings()` take
    StainMode."""

    IGNORE = 0
    AVOID = 1
    CLEAN = 2


class DryDebrisMode(IntEnum):
    """More suction where the robot sees dirt (`dryDMode`, app 3.2.0)."""

    DISABLED = 0
    BOOST = 1


class SanitizationMode(IntEnum):
    """The sanitizing tablet (`sanitizationMode`, app 3.2.0). It counts for one
    mission, then the robot switches it off."""

    DISABLED = 0
    ENABLED = 1


@dataclass(frozen=True)
class DockCapabilities:
    """What the dock can do (`dock.cap`). Levels, not yes or no: 0 means that it
    cannot. `pad_wash_or` is wetting the pad (`pwo`).
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#what-a-dock-can-do"""

    evac: int | None = None
    pad_dry: int | None = None
    pad_wash: int | None = None
    pad_wash_or: int | None = None
    fluid_refill: int | None = None
    #: Numbers of `DockDetergent`.
    detergent: int | None = None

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
            detergent=data.get("detergent"),
        )


@dataclass(frozen=True)
class DockStatus:
    """The dock (`dock`). A fault shows in the state it belongs to, not always in
    `error` or `state`.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#dock"""

    cap: DockCapabilities | None = None
    error: int | None = None
    fw_version: str | None = None
    detergent: int | None = None
    #: Filling up with water; a plain number of `DockState`.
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

    #: Level of the clean water. Not every dock sends it, and no capability says
    #: so: show it only when it is there.
    tank_lvl: int | None = None
    #: The library's own: whose numbers these are, for `error_text`.
    from_classic: bool = field(default=False, kw_only=True, repr=False, compare=False)

    def __repr__(self) -> str:
        return _readable(self, {
            "error": ("error_code",), "fr_state": ("refill_state",), "pd_state": ("drying_state",),
            "pw_state": ("washing_state",), "tank_lvl": ("tank_level",)})

    @property
    def error_code(self) -> int | None:
        """`error`: the number of a fault, 0 for none."""
        return self.error

    @property
    def washing_state(self) -> DockState | int | None:
        """`pw_state`: washing the pad. A plain number when the library does not know it."""
        return self.pw_state

    @property
    def drying_state(self) -> DockState | int | None:
        """`pd_state`: drying the pad. As `washing_state`."""
        return self.pd_state

    @property
    def refill_state(self) -> DockState | int | None:
        """`fr_state`: filling up with water. As `washing_state`."""
        state: DockState | int | None = _enum_or_none(DockState, self.fr_state)
        return state

    @property
    def tank_level(self) -> int | None:
        """`tank_lvl`: the clean water. Not every dock sends it."""
        return self.tank_lvl

    @property
    def error_text(self) -> ErrorText | None:
        """iRobot's text for `error`, or None for a number it does not document: its `label`
        says what it is, its `content` what to do. The dock of a Classic robot has its faults
        in `state`."""
        if not self.from_classic:
            return _as_text(_labelled_error(self.error))
        number = self.error or (self.state if _is_dock_fault(self.state) else None)
        return _as_text(classic_dock_text(number))

    @classmethod
    def from_json(cls, data: dict[str, Any], *, from_classic: bool = False) -> DockStatus:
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
            from_classic=from_classic,
        )


@dataclass(frozen=True)
class RuntimeStatsSummary:
    """Time spent cleaning. Some Combo robots send impossible hours: compare with
    `BbSysStats.hours` before you show it.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#when-it-goes-wrong"""

    hours: int | None = None
    minutes: int | None = None
    #: In units of 100 square feet.
    sqft: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RuntimeStatsSummary:
        if not isinstance(data, dict):
            return cls()
        return cls(hours=data.get("hr"), minutes=data.get("min"), sqft=data.get("sqft"))


@dataclass(frozen=True)
class P2MapRef:
    """The ids of a map and its version (`p2maps`)."""

    p2map_id: str | None = None
    p2mapv_id: str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> P2MapRef:
        if not isinstance(data, dict):
            return cls()
        return cls(p2map_id=data.get("p2map_id"), p2mapv_id=data.get("p2mapv_id"))


@dataclass(frozen=True)
class RaasStatus:
    """The object `raas`. Known from the app; not seen."""

    enabled: bool | None = None
    exp: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RaasStatus:
        if not isinstance(data, dict):
            return cls()
        return cls(enabled=data.get("enabled"), exp=data.get("exp"))


@dataclass(frozen=True)
class OdoaLiteStatus:
    """The object `odoaLite`. Known from the app; not seen."""

    enabled: bool | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> OdoaLiteStatus:
        if not isinstance(data, dict):
            return cls()
        return cls(enabled=data.get("enabled"))


@dataclass(frozen=True)
class TeamingStatus:
    """Two robots that clean together (`teaming`). Known from the app; not seen."""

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
    """Sharing maps between robots (`pmapShare`). Known from the app; not seen."""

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
    """The object `hwdbgr`. Known from the app; meaning not known."""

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
    """State of the camera stream (`streamingVideoStatus`); it holds no pictures.
    Known from the app; not seen."""

    channel: Any | None = None
    code: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> StreamingVideoStatus:
        if not isinstance(data, dict):
            return cls()
        return cls(channel=data.get("channel"), code=data.get("code"))


@dataclass(frozen=True)
class RobotState:
    """Battery, dock, bin and mission (shadow `ro-currentstate`).

    `activity` says what the robot is doing. There is no field for charging: on the
    dock it is `DOCKED`, also with a full battery. An offline robot leaves its last state behind.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#current-state"""

    bat_pct: int | None = None
    bin: BinStatus | None = None
    clean_mission_status: CleanMissionStatus | None = None
    detected_pad: PadCategory | str | None = None
    #: Whether `raas` and `odoaLite` come in this shadow is not known.
    raas: RaasStatus | None = None
    odoa_lite: OdoaLiteStatus | None = None
    dock: DockStatus | None = None
    last_disconnect: int | None = None
    p2maps: list[P2MapRef] = field(default_factory=list)
    reg_date: str | None = None
    runtime_stats: RuntimeStatsSummary | None = None
    tank_present: bool | None = None

    #: As sent; nobody has looked at it yet.
    google_control: dict[str, Any] | None = None
    tz: dict[str, Any] | None = None
    svc_endpoints: dict[str, Any] | None = None

    detergent: int | None = None
    teaming: TeamingStatus | None = None
    pmap_share: PmapShareStatus | None = None
    hw_debugger: HwDebugStatus | None = None
    streaming_video: StreamingVideoStatus | None = None

    def __repr__(self) -> str:
        return _readable(self, {
            "bat_pct": ("battery_percent",), "clean_mission_status": ("mission",)})

    @property
    def battery_percent(self) -> int | None:
        """`bat_pct`: how full the battery is."""
        return self.bat_pct

    @property
    def mission(self) -> CleanMissionStatus | None:
        """`clean_mission_status`: the mission now, its error and what keeps it from starting."""
        return self.clean_mission_status

    @property
    def activity(self) -> RobotActivity | None:
        """What the robot is doing, None when that is not known."""
        status = self.clean_mission_status
        return status.activity if status is not None else None

    @classmethod
    def from_json(
        cls, data: dict[str, Any], *, from_classic: bool = False
    ) -> RobotState:
        """`from_classic` says that a Classic robot reported it: its error numbers mean
        something else."""
        if not isinstance(data, dict):
            return cls()
        sku = data.get("sku")
        bin_data = data.get("bin")
        mission_data = data.get("cleanMissionStatus")
        dock_data = data.get("dock")
        runtime_data = data.get("runtimeStats")
        return cls(
            bat_pct=data.get("batPct"),
            bin=BinStatus.from_json(bin_data) if isinstance(bin_data, dict) else None,
            clean_mission_status=(
                CleanMissionStatus.from_json(
                    mission_data, from_classic=from_classic,
                    sku=sku if isinstance(sku, str) else None,
                )
                if isinstance(mission_data, dict) else None
            ),
            detected_pad=_enum_or_none(PadCategory, data.get("detectedPad")),
            raas=RaasStatus.from_json(data["raas"]) if isinstance(data.get("raas"), dict) else None,
            odoa_lite=(
                OdoaLiteStatus.from_json(data["odoaLite"])
                if isinstance(data.get("odoaLite"), dict) else None
            ),
            dock=(
                DockStatus.from_json(dock_data, from_classic=from_classic)
                if isinstance(dock_data, dict) else None
            ),
            last_disconnect=data.get("lastDisconnect"),
            p2maps=[P2MapRef.from_json(m) for m in _as_list(data.get("p2maps"))],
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


#: Its name in 1.2, and valid throughout 1.x.
CurrentStateShadow = RobotState
