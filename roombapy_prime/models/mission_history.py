"""Mission history and mission timeline, for Prime and Classic robots.

How to use them, and what robots send:
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import IntEnum, StrEnum
from typing import Any

from ..vendor_errors import _labelled_error
from ..vendor_errors_classic import classic_vendor_error
from .enums_common import _enum_or_none
from .error_texts import ErrorText, _as_text
from .obstacle_review import OdoaFeatures


class DoneCode(StrEnum):
    """How a mission ended (`done` in the mission history). A value that is
    not listed here stays the text that was sent.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md#how-a-mission-ended"""

    #: Success and cancelled as the app sorts them. Seen on robots: `ok`,
    #: `cncl`, `stuck`, `full`, `inc`, `bat`, `schErr`; `usrEnd` in `done_raw`.
    OK = "ok"
    BUSY = "busy"
    DND_END = "dndEnd"
    RETURN_HOME_END = "returnHomeEnd"
    TIMEBOX_END = "timeboxEnd"

    CANCEL = "cncl"
    USER_SLEEP = "usrSlp"
    PLACE_DOCK = "plcDoc"
    USER_END = "usrEnd"
    USER_SPOT = "usrSpt"
    BATTERY_CANCEL = "batcncl"

    #: Neither: stopped before it was finished, battery empty, could not start
    #: as scheduled.
    STOPPED_EARLY = "inc"
    BATTERY_EMPTY = "bat"
    SCHEDULE_FAILED = "schErr"

    #: `STUCK` and `FULL` are sent by robots. The other names below come from
    #: an old app and were never seen; they stay because the public API does
    #: not lose names within 1.x.
    BATTERY = "battery"
    EMPTY = "empty"
    FULL = "full"
    INCOMPLETE = "incomplete"
    NONE_ = "none"
    SCHEDULE_ERROR = "schedule_error"
    STUCK = "stuck"
    USER_REBOOT = "user_reboot"


from .mission_control import CommandParams, PadCategory, Region

from ._shape import _as_dict, _as_list, _first, _moment, _readable, _square_metres
__all__ = [
    "CommandEvent",
    "CoverageStrategy",
    "DiscoveryEvent",
    "DoneCode",
    "ErrorEvent",
    "EvacEvent",
    "FaultScene",
    "Initiator",
    "LiveViewEvent",
    "MissionCommandRecord",
    "MissionHistoryEntry",
    "MissionMap",
    "MissionResult",
    "MissionTimelineEvent",
    "MissionTimelineReport",
    "MissionType",
    "PadDryEvent",
    "PadWashEvent",
    "PadWashReason",
    "PanoramaEvent",
    "PlanEvent",
    "PlanType",
    "PlanUpcoming",
    "PolygonEvent",
    "RankOverlap",
    "RefillEvent",
    "RoomEvent",
    "RoomStatus",
    "SubRoomEvent",
    "TentativeLocationEvent",
    "TimelineEventPhase",
    "TravelDestination",
    "TravelEvent",
    "TravelReason",
    "TravelStatus",
    "TraversalEvent",
    "TraversalType",
    "WaypointEvent",
    "WetOutEvent",
    "WetOutStatus",
    "ZoneEvent",
    "parse_mission_history",
    "parse_mission_timeline",
]


class RankOverlap(StrEnum):
    """Names from the app; what they do is not known. Classic robots send a
    number instead."""

    DEEP_CLEAN = "DEEP_CLEAN"
    DETAIL_CLEAN = "DETAIL_CLEAN"
    EXTENDED_CLEAN = "EXTENDED_CLEAN"


class CoverageStrategy(StrEnum):
    """Names from the app's code, not values seen on the wire. Another value
    stays the text that was sent."""

    HYBRID_COVERAGE_PLANNER = "HYBRID_COVERAGE_PLANNER"
    RESERVED = "RESERVED"
    ROOM_SEGMENTATION = "ROOM_SEGMENTATION"


class MissionType(StrEnum):
    """What a mission was asked to do, as the app names it. No answer that this
    library reads carries it."""

    FULL_HOME = "full_home"
    ROOM_CLEANING = "room_cleaning"
    ZONE_CLEANING = "zone_cleaning"


class TimelineEventPhase(IntEnum):
    """Whether a timeline event is over, running or planned, as the app numbers
    it. The parsers here do not use it: `fin_events`, `event` and
    `future_events` of a live report say the same."""

    PAST = 0
    CURRENT = 1
    FUTURE = 2


class FaultScene(IntEnum):
    """The task during which an error came up, as the app names it. The app
    shows some errors differently for each task.

    The robot does not send it; `scene_for()` derives it."""

    @staticmethod
    def scene_for(
        command: str | None = None,
        cycle: str | None = None,
        phase: str | None = None,
    ) -> FaultScene | None:
        """The task, from the running command and `cycle` and `phase` of
        `CleanMissionStatus`.

        Knows the five tasks of the dock, by the app's own rules. Returns
        None for everything else; the app then assumes `CLEAN_TASK`."""
        if "evac" in (command, cycle, phase):
            return FaultScene.EVAC_TASK
        if command == "washpad" or phase == "padWash":
            return FaultScene.WASH_TASK
        if command == "drypad" or phase == "padDry":
            return FaultScene.DRY_TASK
        if command == "flrefill" or phase == "refill":
            return FaultScene.FLUID_REFILL_TASK
        if command == "dock" or cycle == "dock":
            return FaultScene.DOCK_TASK
        return None

    CLEAN_TASK = 0
    START_TASK = 1
    VACUUM_TASK = 2
    MOP_TASK = 3
    RETURN_TASK = 4
    DOCK_TASK = 5
    EVAC_TASK = 6
    WASH_TASK = 7
    DRY_TASK = 8
    FLUID_REFILL_TASK = 9
    UPDATE_TASK = 10
    CHARGE_TASK = 11


class MissionResult(StrEnum):
    """How a mission ended, in one word: `MissionHistoryEntry.result`. The app's
    names for the same are in `DoneCode`."""

    COMPLETED = "completed"
    #: Stopped by the user in the app or on the robot.
    CANCELLED_BY_USER = "cancelled_by_user"
    CANCELLED = "cancelled"
    STUCK = "stuck"
    STOPPED_EARLY = "stopped_early"
    BIN_FULL = "bin_full"
    BATTERY_EMPTY = "battery_empty"
    #: A schedule could not start it.
    NOT_STARTED = "not_started"


_RESULTS: dict[DoneCode | str | None, MissionResult] = {
    # The app counts these five as finished ...
    DoneCode.OK: MissionResult.COMPLETED,
    DoneCode.BUSY: MissionResult.COMPLETED,
    DoneCode.DND_END: MissionResult.COMPLETED,
    DoneCode.RETURN_HOME_END: MissionResult.COMPLETED,
    DoneCode.TIMEBOX_END: MissionResult.COMPLETED,
    # ... and these as cancelled.
    DoneCode.USER_END: MissionResult.CANCELLED_BY_USER,
    DoneCode.CANCEL: MissionResult.CANCELLED,
    DoneCode.USER_SLEEP: MissionResult.CANCELLED,
    DoneCode.PLACE_DOCK: MissionResult.CANCELLED,
    DoneCode.USER_SPOT: MissionResult.CANCELLED,
    DoneCode.BATTERY_CANCEL: MissionResult.CANCELLED,
    DoneCode.STUCK: MissionResult.STUCK,
    DoneCode.STOPPED_EARLY: MissionResult.STOPPED_EARLY,
    DoneCode.FULL: MissionResult.BIN_FULL,
    DoneCode.BATTERY_EMPTY: MissionResult.BATTERY_EMPTY,
    DoneCode.SCHEDULE_FAILED: MissionResult.NOT_STARTED,
}


class Initiator(StrEnum):
    """Who started a mission: an app, a schedule, a button or a voice
    assistant.

    `initiator` stays a text in the answers, because new values can come.
    `Initiator(text)` names a known one and raises ValueError otherwise."""

    ALEXA = "alexa"
    ALISMART = "alismart"
    BOSCH = "bosch"
    CLOUD = "cloud"
    DOCK_BUTTON = "dockBtn"
    GOOGLE = "google"
    HOMEY = "homey"
    IFTTT = "ifttt"
    IFTTTC = "iftttc"
    INTERNAL = "internal"
    LOCAL_APP = "localApp"
    LOCAL_AUTO = "loclAuto"
    MANUAL = "manual"
    MATTER = "matter"
    OPENHAB = "openHAB"
    REMOTE_APP = "rmtApp"
    REMOTE_AUTO = "rmtAuto"
    SCHEDULE = "schedule"
    SHELL = "shell"
    SIM_AUTO = "simAuto"
    SIRI = "siri"
    SWISSCOM = "swisscom"
    TEAM = "team"
    UNKNOWN = "unknown"
    WIFI = "wifi"
    YONOMI = "yonomi"


def _regions(value: Any) -> list[Region]:
    """The regions of a command: only the entries that are objects, and
    none for a value that is no list."""
    if not isinstance(value, list):
        return []
    return [Region.from_json(r) for r in value if isinstance(r, dict)]


def _wifi_bars(value: Any) -> dict[int, int] | None:
    """`wlBars` by the number of bars. Robots send five shares, the strongest
    first; what has another form is not known."""
    shares = [_int(share) for share in _as_list(value)]
    if len(shares) != 5 or None in shares:
        return None
    return {4 - place: share for place, share in enumerate(shares) if share is not None}


def _map_id(data: dict[str, Any]) -> str | None:
    """The map of an event: `p2mapId` on Prime, `pmapId` on Classic robots."""
    return data.get("p2mapId") or data.get("pmapId") or data.get("mapId")


def _map_version(data: dict[str, Any]) -> str | None:
    """The map version of an event, with the same three spellings."""
    return data.get("p2mapvId") or data.get("pmapvId") or data.get("mapVersion")


def _int(value: Any) -> int | None:
    """A number, 0 included; None for anything else."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


@dataclass(frozen=True)
class MissionMap:
    """A map a mission ran on, with the version it had then."""

    map_id: str
    map_version: str | None = None


def _mission_maps(data: dict[str, Any]) -> list[MissionMap]:
    """The maps of a mission, in the order they were sent.

    Prime robots send `p2maps`. Classic robots send `pmaps_info` and, in
    `pmaps`, the same as `{id: version}`; that one is read when the first is
    missing."""
    named = [
        (_as_dict(entry).get(f"{kind}_id"), _as_dict(entry).get(f"{kind}v_id"))
        for key, kind in (("p2maps", "p2map"), ("pmaps_info", "pmap"))
        for entry in _as_list(data.get(key))
    ]
    pairs = [pair for pair in named if pair[0]] or [
        pair for entry in _as_list(data.get("pmaps")) for pair in _as_dict(entry).items()
    ]
    return [
        MissionMap(str(map_id), version if isinstance(version, str) else None)
        for map_id, version in pairs
    ]


@dataclass(frozen=True)
class MissionCommandRecord:
    """The command a mission was started with."""

    clean_all: bool | None = None
    command: str | None = None
    initiator: str | None = None
    map_id: str | None = None
    map_version_id: str | None = None
    ordered: int | None = None
    favorite_id: str | None = None
    user_map_id: str | None = None
    params: CommandParams | None = None
    regions: list[Region] = field(default_factory=list)
    robot_id: str | None = field(default=None, repr=False)
    time: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> MissionCommandRecord:
        if not isinstance(data, dict):
            return cls()
        params_data = data.get("params")
        return cls(
            clean_all=data.get("cleanAll"),
            command=data.get("command"),
            initiator=data.get("initiator"),
            map_id=data.get("p2map_id") or data.get("pmap_id") or data.get("mapId"),
            favorite_id=data.get("favoriteId") or data.get("favorite_id"),
            user_map_id=data.get("userMapId"),
            map_version_id=(
                data.get("user_p2mapv_id") or data.get("user_pmapv_id")
                or data.get("mapVersionId")
            ),
            ordered=data.get("ordered"),
            params=CommandParams.from_json(params_data) if params_data else None,
            regions=_regions(data.get("regions")),
            robot_id=data.get("robot_id") or data.get("robotId"),
            time=data.get("time"),
        )


@dataclass(frozen=True)
class MissionHistoryEntry:
    """One mission of the history, from a Prime or a Classic robot.

    `duration_m` is the time from start to end. `minutes_running`,
    `minutes_paused` and `minutes_charging` are parts of it and do not add
    up to it. Areas are in square feet, times in seconds since 1970.

    What the robot does not report is None. Fields without an attribute, such
    as `softwareVer`, are in `raw`.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md#fields-of-a-mission"""

    mission_id: str | None = None
    robot_id: str | None = field(default=None, repr=False)
    start_time: int | None = None
    timestamp: int | None = None
    duration_m: int | None = None
    minutes_running: int | None = None
    minutes_paused: int | None = None
    minutes_charging: int | None = None
    minutes_done: int | None = None
    done_code: DoneCode | str | None = None
    done_raw: str | None = None
    #: The number of the error that ended the mission. None without one, and for a few
    #: missions that ended `stuck`.
    error_code: int | None = None
    square_feet_covered: int | None = None
    #: `oModeStats`: minutes and area for each mode, such as
    #: `{"vac": {"nMin": 10, "sqft": 90}}`. Kept as sent.
    o_mode_stats: dict[str, Any] | None = None
    number_of_evacuations: int | None = None
    number_of_dirt_detects: int | None = None
    docked_at_start: bool | None = None
    ended_on_dock: bool | None = None
    command: MissionCommandRecord | None = None
    static_map_id: str | None = None
    coverage_strategy: CoverageStrategy | str | None = None
    rank_overlap: RankOverlap | str | None = None
    pad_category: PadCategory | str | None = None
    timeline: list[MissionTimelineEvent] = field(default_factory=list)
    #: The robot's own counter (`nMssn`); the obstacle photos of a mission are
    #: asked for by it.
    mission_number: int | None = None
    #: A value for each kind of obstacle, not a count (see
    #: `models.obstacle_review`). None without a camera.
    odoa_features: OdoaFeatures | None = None
    #: The unchanged answer for this mission.
    raw: dict[str, Any] = field(default_factory=dict, repr=False)
    #: The number of the error that ended the mission (`pauseId`); 0 for none.
    #: It can be 0 although the mission ended `stuck`. `error_code` is the same, and
    #: None instead of 0.
    end_error_code: int | None = None
    #: How often the robot charged during the mission and went on.
    number_of_recharges: int | None = None
    #: Who started the mission; `Initiator` has the names. None when the robot
    #: did not say.
    initiator: str | None = None
    #: How the Wi-Fi was during the mission: for each number of bars, 4 to 0,
    #: the share of time in percent, such as `{4: 0, 3: 0, 2: 75, 1: 25, 0: 0}`.
    wifi_bars_percent: dict[int, int] | None = None
    #: None when not known; Prime robots have not named it so far.
    wifi_channel: int | None = None
    #: The maps the mission ran on. Room ids only count within one map.
    maps: list[MissionMap] = field(default_factory=list)
    #: The library's own: whether a Classic robot sent it, whose error numbers mean something
    #: else. None when it was not said, see `parse_mission_history()`.
    from_classic: bool | None = field(default=None, kw_only=True, repr=False, compare=False)

    def __repr__(self) -> str:
        return _readable(self, {
            "done_code": ("result",), "duration_m": ("duration_minutes",),
            "end_error_code": ("error_code",), "start_time": ("started_at",),
            "timestamp": ("ended_at",)})

    @property
    def started_at(self) -> datetime | None:
        """`start_time` as a time in UTC; `.astimezone()` makes it local."""
        return _moment(self.start_time)

    @property
    def ended_at(self) -> datetime | None:
        """`timestamp` as a time in UTC."""
        return _moment(self.timestamp)

    @property
    def square_metres_covered(self) -> float | None:
        """`square_feet_covered` in square metres, to one decimal."""
        return _square_metres(self.square_feet_covered)

    @property
    def duration_minutes(self) -> int | None:
        """`duration_m`: the minutes from start to end."""
        return self.duration_m

    @property
    def error_text(self) -> ErrorText | None:
        """iRobot's English text for `end_error_code`, or None without an error, for a
        number without a text, and when `from_classic` is None.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/error-texts.md"""
        if not self.end_error_code or self.from_classic is None:
            return None
        look_up = classic_vendor_error if self.from_classic else _labelled_error
        return _as_text(look_up(self.end_error_code))

    @property
    def result(self) -> MissionResult | None:
        """How the mission ended. None for an ending this library does not know;
        `done_code` has what was sent.

        A mission the user ended counts as such, also where the cloud calls it
        cancelled or finished."""
        if self.done_raw == DoneCode.USER_END:
            return MissionResult.CANCELLED_BY_USER
        try:
            return _RESULTS.get(self.done_code)
        except TypeError:  # An answer can hold a list or an object here.
            return None

    @classmethod
    def from_json(
        cls, data: dict[str, Any], *, from_classic: bool | None = None
    ) -> MissionHistoryEntry:
        """Reads one entry of the answer. A field of an unexpected shape reads as
        missing."""
        if not isinstance(data, dict):
            return cls()
        command_data = data.get("cmd") or data.get("command")
        # Classic and Prime send an object with `finEvents`; a list is read as
        # the events themselves.
        timeline_raw = data.get("timeline")
        timeline_data = timeline_raw if isinstance(timeline_raw, (dict, list)) else {}
        # Only an object can carry the strategy.
        timeline_fields = timeline_data if isinstance(timeline_data, dict) else {}
        coverage_strategy = (
            timeline_fields.get("covStrat")
            or timeline_fields.get("coverageStrategy")
        )
        timeline_events = (
            timeline_data.get("finEvents") if isinstance(timeline_data, dict) else timeline_data
        )
        initiator = data.get("initiator")
        on_dock = data.get("eDock")
        return cls(
            mission_id=data.get("missionId"),
            robot_id=data.get("robot_id"),
            start_time=data.get("startTime"),
            timestamp=data.get("timestamp"),
            duration_m=data.get("durationM"),
            minutes_running=data.get("runM"),
            minutes_paused=data.get("pauseM"),
            minutes_charging=data.get("chrgM"),
            minutes_done=data.get("doneM"),
            done_code=_enum_or_none(DoneCode, data.get("done")),
            done_raw=data.get("done_raw"),
            # Robots leave `errorCode` out. 0 is not taken over: it also stands for a mission
            # that got stuck, whose error is in the timeline only.
            error_code=data.get("errorCode", _int(data.get("pauseId")) or None),
            square_feet_covered=data.get("sqft"),
            number_of_evacuations=data.get("evacs"),
            o_mode_stats=data.get("oModeStats"),
            number_of_dirt_detects=(
                data.get("dirt")
                if data.get("dirt") is not None
                else data.get("numberOfDirtDetects")
            ),
            docked_at_start=data.get("dockedAtStart"),
            ended_on_dock=bool(on_dock) if type(on_dock) is int else on_dock,
            command=MissionCommandRecord.from_json(command_data) if command_data else None,
            static_map_id=(
                data.get("map_id")
                if data.get("map_id") is not None
                else data.get("staticMapId")
            ),
            coverage_strategy=_enum_or_none(CoverageStrategy, coverage_strategy),
            rank_overlap=_enum_or_none(RankOverlap, data.get("rankOverlap")),
            pad_category=_enum_or_none(PadCategory, data.get("padCategory")),
            timeline=parse_mission_timeline(timeline_events),
            mission_number=data.get("nMssn") if isinstance(data.get("nMssn"), int) else None,
            odoa_features=OdoaFeatures.from_json(data.get("odoaFeats")),
            raw=data,
            end_error_code=_int(data.get("pauseId")),
            number_of_recharges=_int(data.get("chrgs")),
            # Robots write "none" and channel 0 for "not known".
            initiator=initiator if isinstance(initiator, str) and initiator != "none" else None,
            wifi_bars_percent=_wifi_bars(data.get("wlBars")),
            wifi_channel=_int(data.get("wifiChannel")) or None,
            maps=_mission_maps(data),
            from_classic=from_classic,
        )


def parse_mission_history(
    data: dict[str, Any] | list[dict[str, Any]], *, from_classic: bool | None = None
) -> list[MissionHistoryEntry]:
    """The missions of a `get_mission_history()` answer as objects, in the
    order of the answer. Works for Prime and Classic robots.

    Accepts the plain list iRobot sends, and an object that holds the list
    under `missions` or `history`. `from_classic` says which kind of robot it is from;
    `error_text` needs it.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md"""
    if isinstance(data, dict):
        entries = data.get("missions") or data.get("history")
    else:
        entries = data
    return [
        MissionHistoryEntry.from_json(e, from_classic=from_classic) for e in _as_list(entries)
    ]


class PlanType(StrEnum):
    """What a plan event covers. Names from the app's code. Robots write them
    in small letters ("drc" seen), so `plan_type` stays a text."""

    ALL = "ALL"
    DRC = "DRC"
    TRAIN = "TRAIN"


class PlanUpcoming(StrEnum):
    """What a plan event names next. Names from the app's code; robots send an
    object instead, see `PlanEvent`."""

    POLY = "POLY"
    RID = "RID"
    WID = "WID"
    ZID = "ZID"


class TravelDestination(StrEnum):
    """Where the robot drives. `ROOM`, `ZONE` and `DOCK` were seen; `POLY` is
    known from the app, `WAYPOINT` is only derived from the other names."""

    DOCK = "dock"
    POLY = "poly"
    ROOM = "room"
    WAYPOINT = "waypoint"
    ZONE = "zone"


class TraversalType(StrEnum):
    """What the robot drives through. `REGION` was seen; `ZONE` is derived from
    it."""

    REGION = "region"
    ZONE = "zone"


@dataclass(frozen=True)
class CommandEvent:
    """A command during the mission, such as pause, skip or dock."""

    command: str | None = None
    initiator: str | None = None
    time: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CommandEvent:
        if not isinstance(data, dict):
            return cls()
        return cls(command=data.get("command"), initiator=data.get("initiator"), time=data.get("time"))


@dataclass(frozen=True)
class DiscoveryEvent:
    """The robot moves in a room it is not cleaning.

    `map_version` 99998 and 99999 are markers of the app for the kind of map,
    not versions."""

    map_id: str | None = None
    map_version: str | None = None
    region_id: str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> DiscoveryEvent:
        if not isinstance(data, dict):
            return cls()
        return cls(
            map_id=_map_id(data),
            map_version=_map_version(data),
            region_id=data.get("rid") or data.get("regionId"),
        )


@dataclass(frozen=True)
class ErrorEvent:
    """An error during the mission. `value` is its number; `vendor_error()` has
    iRobot's text."""

    value: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ErrorEvent:
        if not isinstance(data, dict):
            return cls()
        return cls(value=data.get("value"))


@dataclass(frozen=True)
class EvacEvent:
    """The dock empties the bin. `state` is a number of `DockState`."""

    error: int | None = None
    state: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> EvacEvent:
        if not isinstance(data, dict):
            return cls()
        return cls(error=data.get("error"), state=data.get("state"))


@dataclass(frozen=True)
class LiveViewEvent:
    """The camera was used during the mission. Known from the app only."""

    event_id: str | None = None
    status: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> LiveViewEvent:
        if not isinstance(data, dict):
            return cls()
        return cls(event_id=data.get("eventId"), status=data.get("status"))


@dataclass(frozen=True)
class PadDryEvent:
    """The dock dries the pads. Known from the app only."""

    error: int | None = None
    pad_dry_state: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PadDryEvent:
        if not isinstance(data, dict):
            return cls()
        pad_dry_state = data.get("pdState")
        if pad_dry_state is None:
            pad_dry_state = data.get("padDryState")
        return cls(error=data.get("error"), pad_dry_state=pad_dry_state)


@dataclass(frozen=True)
class PadWashEvent:
    """The dock washes the pads. `pad_wash_state` is a number of `DockState`,
    `reason` one of `PadWashReason`."""

    error: int | None = None
    fluid_amount: int | None = None
    pad_wash_state: int | None = None
    reason: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PadWashEvent:
        if not isinstance(data, dict):
            return cls()
        return cls(
            error=data.get("error"),
            fluid_amount=_first(data, "flAmt", "fluidAmount"),
            pad_wash_state=_first(data, "pwState", "padWashState"),
            reason=data.get("reason"),
        )


@dataclass(frozen=True)
class PanoramaEvent:
    """A panorama taken while mapping. Known from the app only."""

    event_id: str | None = None
    map_id: str | None = None
    map_version: str | None = None
    panorama_id: str | None = None
    status: int | None = None
    waypoint_id: str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PanoramaEvent:
        if not isinstance(data, dict):
            return cls()
        return cls(
            event_id=data.get("eventId"),
            map_id=_map_id(data),
            map_version=_map_version(data),
            panorama_id=data.get("panoramaId"),
            status=data.get("status"),
            waypoint_id=data.get("waypointId"),
        )


@dataclass(frozen=True)
class PlanEvent:
    """What the robot plans to clean, in this order if `ordered` is 1.

    `upcoming` holds the rooms as they are sent, such as
    `{"type": "rid", "rid": "10"}`. Seen on Classic robots, with `plan_type`
    "drc"."""

    map_id: str | None = None
    map_version: str | None = None
    ordered: int | None = None
    plan_type: PlanType | str | None = None
    upcoming: list[PlanUpcoming | str | dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PlanEvent:
        if not isinstance(data, dict):
            return cls()
        return cls(
            map_id=_map_id(data),
            map_version=_map_version(data),
            ordered=data.get("ordered"),
            plan_type=_enum_or_none(PlanType, data.get("type")),
            upcoming=[_enum_or_none(PlanUpcoming, v) for v in _as_list(data.get("upcoming"))],
        )


@dataclass(frozen=True)
class PolygonEvent:
    """The robot cleans a drawn area. Known from the app only."""

    area: int | None = None
    area_cleaned: int | None = None
    map_id: str | None = None
    map_version: str | None = None
    poly: list[Any] = field(default_factory=list)
    poly_id: str | None = None
    region_id: str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PolygonEvent:
        if not isinstance(data, dict):
            return cls()
        return cls(
            area=data.get("area"),
            area_cleaned=data.get("areaCleaned"),
            map_id=_map_id(data),
            map_version=_map_version(data),
            poly=_as_list(data.get("poly")),
            poly_id=data.get("polyid"),
            region_id=data.get("rid"),
        )


@dataclass(frozen=True)
class RefillEvent:
    """The robot takes water from the dock."""

    error: int | None = None
    fluid_amount: int | None = None
    fluid_replenishment_state: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RefillEvent:
        if not isinstance(data, dict):
            return cls()
        fluid_amount = data.get("flAmt")
        if fluid_amount is None:
            fluid_amount = data.get("fluidAmount")
        state = data.get("frState")
        if state is None:
            state = data.get("fluidReplenishmentState")
        return cls(error=data.get("error"), fluid_amount=fluid_amount,
                   fluid_replenishment_state=state)


class RoomStatus(IntEnum):
    """How a visit to a room or zone ended.

    `RoomEvent.status` and `ZoneEvent.status` stay numbers and compare equal
    to these. `FINISHED_WITH_MORE_PASSES` means that another pass follows,
    `KIDNAPPED` that the robot was picked up.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md#status-of-a-room-or-zone"""

    FINISHED = 0
    FINISHED_WITH_MORE_PASSES = 1
    PARTIAL_INCOMPLETE = 2
    PARTIAL_SKIPPED = 3
    KIDNAPPED = 4
    USER_ENDED = 5
    ROBOT_ABORTED = 6
    SKIPPED = 7
    SKIPPED_WILL_RETURN = 8


class TravelReason(IntEnum):
    """Why the robot drives to the dock. Several reasons are in the middle of a
    mission: charging, emptying the bin, washing pads. A drive to the dock
    is not the end of the mission."""

    MID_MISSION_RECHARGE = 0
    ROBOT_ENDED_THE_MISSION = 1
    EVACUATE_BIN = 2
    RELOCALIZE = 3
    MISSION_ENDED_IN_ERROR = 4
    EMPTY_TANK = 5
    USER_ENDED_THE_MISSION = 6
    ROBOT_TRAPPED = 7
    TRY_TO_PLAN_AROUND_BLOCKED_REGION = 8
    UNKNOWN_REASON_ERROR = 9
    REFILL_FLUID_RESERVOIR = 10
    PAD_WASH = 11


class TravelStatus(IntEnum):
    """How a drive ended. `REPLANNED` means that the robot chose another way,
    not that it failed."""

    SUCCESS = 0
    FAILED = 1
    USER_ENDED = 2
    USER_SKIPPED = 3
    REPLANNED = 4


class PadWashReason(IntEnum):
    """Why the pads are washed, as the app names it. Robots have only sent 0."""

    RESERVED = 0
    AFTER_REGION_COMPLETED = 1
    MAX_AREA_REACHED = 2
    END_OF_MISSION = 3


class WetOutStatus(IntEnum):
    """How wetting the pads ended. Known from the app only."""

    RESERVED = 0
    SUCCESS = 1
    ENDED_DUE_TO_OBSTACLES = 2
    SOFTWARE_ERROR = 3
    EXTERNAL_CAUSE = 4
    PAD_DEPLOYMENT_FAILURE = 5


@dataclass(frozen=True)
class RoomEvent:
    """A visit to a room. A room has one event for each pass or visit.

    `total_area` is what was cleaned, in square feet; it and `status` are None
    while the visit is open. Classic robots send `pass_area` instead. `area` is
    not reliable as the size of the room."""

    area: int | None = None
    con_passes: int | None = None
    coverage: float | None = None
    map_id: str | None = None
    map_version: str | None = None
    pass_area: int | None = None
    pass_count: int | None = None
    region_id: str | None = None
    status: int | None = None
    total_area: int | None = None

    @property
    def room_id(self) -> str | None:
        """`region_id`: with `map_id` the room of `robot.list_rooms()`."""
        return self.region_id

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RoomEvent:
        if not isinstance(data, dict):
            return cls()
        return cls(
            area=data.get("area"),
            con_passes=data.get("conPasses"),
            coverage=data.get("coverage"),
            map_id=_map_id(data),
            map_version=_map_version(data),
            pass_area=data.get("passArea"),
            pass_count=data.get("passCount"),
            region_id=data.get("rid") or data.get("regionId"),
            status=data.get("status"),
            total_area=data.get("totalArea"),
        )


@dataclass(frozen=True)
class SubRoomEvent:
    """A part of a room. Known from the app only."""

    area: int | None = None
    map_id: str | None = None
    map_version: str | None = None
    operating_mode: int | None = None
    pass_area: int | None = None
    pass_count: int | None = None
    poly_id: str | None = None
    region_id: str | None = None
    status: int | None = None
    sub_region_id: str | None = None
    total_area: int | None = None
    zone_id: str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> SubRoomEvent:
        if not isinstance(data, dict):
            return cls()
        return cls(
            area=data.get("area"),
            map_id=_map_id(data),
            map_version=_map_version(data),
            operating_mode=data.get("operatingMode"),
            pass_area=data.get("passArea"),
            pass_count=data.get("passCount"),
            poly_id=data.get("polyId"),
            region_id=data.get("regionId"),
            status=data.get("status"),
            sub_region_id=data.get("subRegionId"),
            total_area=data.get("totalArea"),
            zone_id=data.get("zoneId"),
        )


@dataclass(frozen=True)
class TentativeLocationEvent:
    """The robot finds its position. The `confirmed_` fields hold the map and
    room it settled on."""

    confirmed_map_id: str | None = None
    confirmed_map_version: str | None = None
    confirmed_region_id: str | None = None
    map_id: str | None = None
    map_version: str | None = None
    region_id: str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> TentativeLocationEvent:
        if not isinstance(data, dict):
            return cls()
        return cls(
            confirmed_map_id=(
                data.get("confp2mapId") or data.get("confPmapId")
                or data.get("confirmedMapId")
            ),
            confirmed_map_version=(
                data.get("confp2mapvId") or data.get("confPmapvId")
                or data.get("confirmedMapVersion")
            ),
            confirmed_region_id=data.get("confRid") or data.get("confirmedRegionId"),
            map_id=_map_id(data),
            map_version=_map_version(data),
            region_id=data.get("rid") or data.get("regionId"),
        )


@dataclass(frozen=True)
class TravelEvent:
    """The robot drives to a room, a zone or the dock. `reason` is only sent for
    the dock; see `TravelReason`."""

    destination: TravelDestination | str | None = None
    map_id: str | None = None
    map_version: str | None = None
    poly_id: str | None = None
    reason: int | None = None
    region_id: str | None = None
    status: int | None = None
    waypoint_id: str | None = None
    zone_id: str | None = None
    in_progress: bool | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> TravelEvent:
        if not isinstance(data, dict):
            return cls()
        return cls(
            destination=_enum_or_none(TravelDestination, data.get("dest") or data.get("destination")),
            map_id=_map_id(data),
            map_version=_map_version(data),
            poly_id=data.get("polyid") or data.get("polyId"),
            reason=data.get("reason"),
            region_id=data.get("rid") or data.get("regionId"),
            status=data.get("status"),
            waypoint_id=data.get("wid") or data.get("waypointId"),
            in_progress=data.get("wip"),
            zone_id=data.get("zid") or data.get("zoneId"),
        )


@dataclass(frozen=True)
class TraversalEvent:
    """The robot drives through a room without cleaning it."""

    map_id: str | None = None
    map_version: str | None = None
    region_id: str | None = None
    traversal_type: TraversalType | str | None = None
    zone_id: str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> TraversalEvent:
        if not isinstance(data, dict):
            return cls()
        return cls(
            map_id=_map_id(data),
            map_version=_map_version(data),
            region_id=data.get("rid") or data.get("regionId"),
            traversal_type=_enum_or_none(TraversalType, data.get("type")),
            zone_id=data.get("zid") or data.get("zoneId"),
        )


@dataclass(frozen=True)
class WaypointEvent:
    """The robot passes a waypoint. Known from the app only."""

    map_id: str | None = None
    map_version: str | None = None
    waypoint_id: str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> WaypointEvent:
        if not isinstance(data, dict):
            return cls()
        return cls(map_id=data.get("mapId"), map_version=data.get("mapVersion"), waypoint_id=data.get("waypointId"))


@dataclass(frozen=True)
class WetOutEvent:
    """The robot wets its pads. Known from the app only."""

    status: int | None = None
    wet_out_type: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> WetOutEvent:
        if not isinstance(data, dict):
            return cls()
        return cls(status=data.get("status"), wet_out_type=data.get("type"))


@dataclass(frozen=True)
class ZoneEvent:
    """A visit to a zone; the fields as in `RoomEvent`."""

    area: int | None = None
    map_id: str | None = None
    map_version: str | None = None
    pass_area: int | None = None
    pass_count: int | None = None
    status: int | None = None
    total_area: int | None = None
    coverage: float | None = None
    zone_id: str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ZoneEvent:
        if not isinstance(data, dict):
            return cls()
        return cls(
            area=data.get("area"),
            map_id=_map_id(data),
            map_version=_map_version(data),
            pass_area=data.get("passArea"),
            pass_count=data.get("passCount"),
            coverage=data.get("coverage"),
            status=data.get("status"),
            total_area=data.get("totalArea"),
            zone_id=data.get("zid") or data.get("zoneId"),
        )


@dataclass(frozen=True)
class MissionTimelineEvent:
    """One event of a mission. `event_type` says which attribute is set; an
    event such as `pause` only has its time.

    `start_time` and `end_time` are seconds since 1970; an open event has no
    `end_time`. The events are not in strict order, so sort them.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md#timeline-events"""

    start_time: int | None = None
    end_time: int | None = None
    event_type: str | None = None
    command: CommandEvent | None = None
    discovery: DiscoveryEvent | None = None
    error: ErrorEvent | None = None
    evac: EvacEvent | None = None
    live_view: LiveViewEvent | None = None
    pad_dry: PadDryEvent | None = None
    pad_wash: PadWashEvent | None = None
    panorama: PanoramaEvent | None = None
    plan: PlanEvent | None = None
    polygon: PolygonEvent | None = None
    refill: RefillEvent | None = None
    relocalizing: TentativeLocationEvent | None = None
    room: RoomEvent | None = None
    sub_room: SubRoomEvent | None = None
    tentative_location: TentativeLocationEvent | None = None
    travel: TravelEvent | None = None
    traversal: TraversalEvent | None = None
    waypoint: WaypointEvent | None = None
    wet_out: WetOutEvent | None = None
    zone: ZoneEvent | None = None

    def __repr__(self) -> str:
        return _readable(self, {"start_time": ("started_at",), "end_time": ("ended_at",)})

    @property
    def started_at(self) -> datetime | None:
        """`start_time` as a time in UTC."""
        return _moment(self.start_time)

    @property
    def ended_at(self) -> datetime | None:
        """`end_time` as a time in UTC, None while the event goes on."""
        return _moment(self.end_time)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> MissionTimelineEvent:
        """Reads one event, with the short keys the robots send and the long ones
        of older answers."""
        if not isinstance(data, dict):
            return cls()

        def _sub(key: str, parser: Any) -> Any:
            raw = data.get(key)
            return parser(raw) if raw is not None else None

        return cls(
            start_time=_first(data, "ts", "startTime"),
            end_time=_first(data, "ets", "endTime"),
            event_type=data.get("type"),
            command=_sub("cmd", CommandEvent.from_json) or _sub("command", CommandEvent.from_json),
            discovery=_sub("disc", DiscoveryEvent.from_json) or _sub("discovery", DiscoveryEvent.from_json),
            error=_sub("error", ErrorEvent.from_json),
            evac=_sub("evac", EvacEvent.from_json),
            live_view=_sub("liveView", LiveViewEvent.from_json),
            pad_dry=_sub("padDry", PadDryEvent.from_json),
            pad_wash=_sub("padWash", PadWashEvent.from_json),
            panorama=_sub("panorama", PanoramaEvent.from_json),
            plan=_sub("plan", PlanEvent.from_json),
            polygon=_sub("poly", PolygonEvent.from_json) or _sub("polygon", PolygonEvent.from_json),
            refill=_sub("refill", RefillEvent.from_json),
            relocalizing=_sub("reloc", TentativeLocationEvent.from_json) or _sub("relocalizing", TentativeLocationEvent.from_json),
            room=_sub("room", RoomEvent.from_json),
            sub_room=_sub("subRoom", SubRoomEvent.from_json),
            tentative_location=_sub("tentativeLoc", TentativeLocationEvent.from_json) or _sub("tentativeLocation", TentativeLocationEvent.from_json),
            travel=_sub("travel", TravelEvent.from_json),
            traversal=_sub("traversal", TraversalEvent.from_json),
            waypoint=_sub("waypoint", WaypointEvent.from_json),
            wet_out=_sub("wetOut", WetOutEvent.from_json),
            zone=_sub("zone", ZoneEvent.from_json),
        )


def parse_mission_timeline(data: dict[str, Any] | list[dict[str, Any]] | None) -> list[MissionTimelineEvent]:
    """The events of a timeline as objects: from a list, or from an object that
    holds it under `events` or `timeline`. Anything else is an empty list.

    `parse_mission_history()` already does this for `finEvents`."""
    if data is None:
        return []
    if isinstance(data, dict):
        entries = data.get("events") or data.get("timeline") or []
    else:
        entries = data
    if not isinstance(entries, list):
        return []
    return [MissionTimelineEvent.from_json(e) for e in entries]


@dataclass(frozen=True)
class MissionTimelineReport:
    """One message of `PrimeRobot.watch_mission_timeline()`.

    `event` holds the current event. `fin_events` holds all earlier ones and
    is sent in full every time. `future_events` is what the robot still
    plans; no robot has sent it. `timeline_request_id` answers
    `request_mission_timeline()`.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md#follow-it-live"""

    command: str | None = None
    initiator: str | None = None
    command_time: int | None = None
    event: list[MissionTimelineEvent] = field(default_factory=list)
    fin_events: list[MissionTimelineEvent] = field(default_factory=list)
    future_events: list[MissionTimelineEvent] = field(default_factory=list)
    mission_id: str | None = None
    n_missions: int | None = None
    version: str | None = None
    timeline_request_id: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> MissionTimelineReport:
        if not isinstance(data, dict):
            return cls()
        cmd = data.get("cmd")
        if not isinstance(cmd, dict):
            cmd = {}

        def _events(key: str) -> list[MissionTimelineEvent]:
            raw = data.get(key)
            return [MissionTimelineEvent.from_json(e) for e in raw] if isinstance(raw, list) else []

        return cls(
            command=cmd.get("command"),
            initiator=cmd.get("initiator"),
            command_time=cmd.get("time"),
            event=_events("event"),
            fin_events=_events("finEvents"),
            future_events=_events("futureEvents"),
            mission_id=data.get("mission_id"),
            n_missions=data.get("nMssn"),
            version=data.get("ver"),
            timeline_request_id=data.get("timelineRequestId"),
        )
