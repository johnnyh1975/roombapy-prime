"""Mission commands: `RoutineCommand`, `Region` and `CommandParams`.

How to use them, and what robots do with them:
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum, IntFlag, StrEnum
from typing import Any, overload

from .enums_common import _enum_or_none
from .geometry import Position

__all__ = [
    "CarpetBoostSettings",
    "CleaningMode",
    "CleaningPasses",
    "CommandParams",
    "CommandPolygon",
    "CommandPolygonMetadata",
    "LiquidAmountLevel",
    "MissionCommandType",
    "MissionPreferenceSelector",
    "MissionPreferenceSwitcher",
    "MissionPreferenceSwitcherType",
    "MopInstallDetails",
    "OperatingMode",
    "OperatingModeBitmask",
    "PadCategory",
    "PadWetnessParam",
    "Region",
    "RegionType",
    "RobotReadinessState",
    "RoutineCommand",
    "RoutineTypeParam",
    "SoftwareScrub",
    "SuctionLevel",
    "VacuumPowerLevel",
]


class MissionCommandType(StrEnum):
    """What a robot can be told to do. `send_simple_command()` takes any
    of them; `find`, `start`, `stop`, `pause`, `resume` and `dock` are
    confirmed on robots."""

    CLEAN = "clean"
    QUICK = "quick"
    SPOT = "spot"
    DOCK = "dock"
    START = "start"
    PAUSE = "pause"
    RESUME = "resume"
    STOP = "stop"
    WAKE = "wake"
    #: Restarts the robot; it is offline for about a minute.
    RESET = "reset"
    FIND = "find"
    WIPE = "wipe"
    IPDONE = "ipdone"
    PROVDONE = "provdone"
    RECHRG = "rechrg"
    TRAIN = "train"
    EVAC = "evac"
    STOPEVAC = "stopevac"
    QUERYDOCK = "querydock"
    TIDY = "tidy"
    VIEWPOINT = "viewpoint"
    STARTLOG = "startlog"
    SKIP = "skip"
    FLREFILL = "flrefill"
    WASHPAD = "washpad"
    POINT_CLEAN = "point_clean"
    DRYPAD = "drypad"
    STOPPADDRY = "stoppaddry"
    FLUSHSLUICE = "flushsluice"
    #: Do Not Disturb on and off at once. They carry no times; those are
    #: set with `set_dnd_settings()`.
    START_DND = "start_dnd"
    STOP_DND = "stop_dnd"
    CLEAN_SPOT = "point_clean"
    START_CLEAN = "start_clean"


@dataclass(frozen=True)
class RoutineCommand:
    """A command for rooms and zones, sent with
    `PrimeRobot.send_routine_command_via_cmd_topic()`.

    WITHOUT `regions` THE ROBOT CLEANS THE WHOLE HOUSE, whatever
    `command_type` says, and the same can happen without `map_id`.

    `regions`, `params` and `id_multipolys` take the typed objects or
    raw dicts. Which fields a robot needs:
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#fields-of-a-room-command"""

    command_type: MissionCommandType
    asset_id: str = field(repr=False)
    map_id: str | None = None
    #: 1 cleans the regions in the listed order, 0 leaves the order to the
    #: robot. Known from Classic robots.
    ordered: int = 0
    id_multipolys: list[CommandPolygon] | list[dict[str, Any]] | None = None
    params: CommandParams | dict[str, Any] | None = None
    regions: list[Region] | list[dict[str, Any]] | None = None
    pmap_version_id: str | None = None
    #: Has no effect on a robot. For the whole house use
    #: `send_simple_command("start")`.
    clean_all: bool = False
    spot_geometry: dict[str, Any] | None = None
    favorite_id: str | None = None
    #: Required for room commands, or the robot ignores them.
    #: `send_routine_command_via_cmd_topic()` always sends "localApp".
    initiator: str | None = None
    #: Wire key "id". The app does not send it; it is kept so that a stored
    #: favorite is written back unchanged.
    command_id: str | None = None

    def to_json(self, legacy_map_keys: bool = False) -> dict[str, Any]:
        """The command as JSON.

        `legacy_map_keys` also writes the older `pmap_id` and
        `user_pmapv_id` beside the new keys. Some robots need them; which
        ones is not known, and the confirmed commands went without. So it
        is off unless a caller asks for it."""
        body: dict[str, Any] = {
            # A stored favorite can hold a command that is not in the enum, or
            # none. It is sent as it came.
            "command": (
                self.command_type.value
                if hasattr(self.command_type, "value")
                else self.command_type
            ),
            # `robot_id` and `select_all` are not in the app's command. The
            # commands confirmed on robots contained them, so they stay until
            # one without them is confirmed too.
            "robot_id": self.asset_id,
            "ordered": self.ordered,
            # Never True beside regions: if some firmware does read it, the
            # robot would clean the whole house instead of the room.
            "select_all": self.clean_all and not self.regions,
        }
        if self.map_id is not None:
            body["p2map_id"] = self.map_id
            if legacy_map_keys:
                body["pmap_id"] = self.map_id
        if self.id_multipolys is not None:
            body["id_multipolys"] = [
                p.to_json() if hasattr(p, "to_json") else p for p in self.id_multipolys
            ]
        if self.params is not None:
            body["params"] = self.params.to_json() if hasattr(self.params, "to_json") else self.params
        # None and [] both leave the key out, as the app does: the missing key
        # means the whole house, and how a robot reads [] is not known.
        if self.regions:
            body["regions"] = [r.to_json() if hasattr(r, "to_json") else r for r in self.regions]
        if self.pmap_version_id is not None:
            body["user_p2mapv_id"] = self.pmap_version_id
            if legacy_map_keys:
                body["user_pmapv_id"] = self.pmap_version_id
        if self.spot_geometry is not None:
            body["geom"] = self.spot_geometry
        if self.favorite_id is not None:
            body["favorite_id"] = self.favorite_id
        if self.command_id is not None:
            body["id"] = self.command_id
        if self.initiator is not None:
            body["initiator"] = self.initiator
        return body

    def to_shadow_desired(self) -> dict[str, Any]:
        """The command wrapped for the shadow (`state.desired.cmd`). Robots do
        not take commands there; use the methods of `PrimeRobot`."""
        return {"cmd": self.to_json()}


class RegionType(StrEnum):
    """What a region is: a room of the map (RID), a zone of the map (ZID) or
    a temporary zone (TID).

    A temporary zone takes an id from 160 to 199 and a `CommandPolygon`
    with the same id. None has been sent to a robot from here.

    Classic firmware also knows "wid" and "tag". The Prime app sends
    neither, so they are left out."""

    RID = "rid"
    TID = "tid"
    ZID = "zid"


@dataclass(frozen=True)
class PadWetnessParam:
    """How wet the robot mops, one level per kind of pad.

    THE SCALES DIFFER:

        disposable, reusable   0 damp      1 moderate  2 wet       3 invalid
        pad_plate              0 invalid   1 damp      2 moderate  3 wet

    The app changes one level and sends all three back."""

    disposable: int | None = None
    pad_plate: int | None = None
    reusable: int | None = None

    def to_json(self) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if self.disposable is not None:
            body["disposable"] = self.disposable
        if self.pad_plate is not None:
            body["padPlate"] = self.pad_plate
        if self.reusable is not None:
            body["reusable"] = self.reusable
        return body

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PadWetnessParam:
        if not isinstance(data, dict):
            return cls()
        return cls(
            disposable=data.get("disposable"),
            pad_plate=data.get("padPlate"),
            reusable=data.get("reusable"),
        )


class CleaningMode(StrEnum):
    """The cleaning modes of the app's settings screen, by name."""

    MOP = "Mop"
    MOPPING = "Mopping"
    VAC_THEN_MOP = "VacThenMop"
    VACUUM = "Vacuum"
    VACUUM_AND_MOP = "VacuumAndMop"


class CleaningPasses(StrEnum):
    """One or two passes, as the app's settings screen names them."""

    DOUBLE = "Double"
    SINGLE = "Single"


class LiquidAmountLevel(StrEnum):
    """Amount of water, as the app's settings screen names it. The app uses the
    same three for mopping and for combined cleaning."""

    HIGH = "High"
    LOW = "Low"
    NORMAL = "Normal"


class SoftwareScrub(StrEnum):
    """Scrubbing on or off, as the app's settings screen names it."""

    OFF = "Off"
    ON = "On"


class VacuumPowerLevel(StrEnum):
    """Suction, as the app's settings screen names it."""

    HIGH = "High"
    LOW = "Low"
    NORMAL = "Normal"
    QUIET = "Quiet"


class MissionPreferenceSwitcherType(StrEnum):
    """The on/off settings of the app's settings screen."""

    CAREFUL_DRIVE = "CarefulDrive"
    EDGE_CLEAN = "EdgeClean"
    OBSTACLE_DETECTION = "ObstacleDetection"
    PAD_WASH_AFTER = "PadWashAfter"


@dataclass(frozen=True)
class MissionPreferenceSwitcher:
    """One on/off setting and its state."""

    preference_type: MissionPreferenceSwitcherType
    is_on: bool

    def to_json(self) -> dict[str, Any]:
        return {"type": self.preference_type.value, "isOn": self.is_on}


@dataclass(frozen=True)
class MissionPreferenceSelector:
    """One setting with several choices. `selected` is an index into
    `possible_values`. The type stays a string, because the app's list of
    types is open."""

    preference_type: str
    possible_values: list[Any] = field(default_factory=list)
    selected: int = 0

    def to_json(self) -> dict[str, Any]:
        return {"type": self.preference_type, "possibleValues": self.possible_values, "selected": self.selected}


@dataclass(frozen=True)
class CommandPolygonMetadata:
    """The piece of furniture a temporary zone belongs to."""

    furniture_id: int

    def to_json(self) -> dict[str, Any]:
        return {"furniture_id": self.furniture_id}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CommandPolygonMetadata | None:
        """The metadata, or None when there is none: a robot without furniture
        on its map has no valid value."""
        if not isinstance(data, dict) or "furniture_id" not in data:
            return None
        return cls(furniture_id=data["furniture_id"])


@dataclass(frozen=True)
class CommandPolygon:
    """The outline of a temporary zone. Its id is that of the `Region` with
    type TID."""

    polygon_id: str
    poly: list[Position] = field(default_factory=list)
    metadata: CommandPolygonMetadata | None = None

    def to_json(self) -> dict[str, Any]:
        body: dict[str, Any] = {"id": self.polygon_id, "poly": [list(p) for p in self.poly]}
        if self.metadata is not None:
            body["metadata"] = self.metadata.to_json()
        return body


class OperatingMode(IntEnum):
    """What a robot does in a room: `CommandParams(operating_mode=OperatingMode.MOP)`. What
    it is doing now has other numbers.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#choose-how-to-clean"""

    VACUUM = 2
    MOP = 4
    #: A Classic robot gets 6 for it, as from its app.
    VACUUM_AND_MOP = 32
    VACUUM_THEN_MOP = 512

    @classmethod
    def of(cls, number: int) -> OperatingMode:
        """The mode of a command, also of one of a Classic robot. Raises ValueError."""
        return cls.VACUUM_AND_MOP if number == 6 else cls(number)


class OperatingModeBitmask(IntFlag):
    """Operating modes as bits, to take a number apart or to build one.

    THE SAME NAME STANDS FOR THREE THINGS on the wire, and "vacuum and mop
    at once" differs between them:

        in a command             32 (the app sends 6, both work)
        in the mission status    6 = VACUUMING | MOP_ONLY
        in `cap.oMode`           bit 32, among all modes the robot has

    A number can hold a bit without a name here; it is kept."""

    TRAVELING = 1
    VACUUMING = 2
    MOP_ONLY = 4
    VIDEO_STREAMING = 8
    AIR_PURIFYING = 16
    VAC_MOP_COMBO_ONLY = 32
    SCRUBBING = 64
    MOWING = 128
    MOPPING = 256
    VAC_THEN_MOP = 512


class MopInstallDetails(IntEnum):
    """How many of a robot's two mop pads are mounted. `PadCategory` says
    which kind.

    INVALID is -1; read as unsigned it is 18446744073709551615. No field
    that carries this has been found, so no parser uses it."""

    INVALID = -1
    NONE = 0
    ONLY_LEFT = 1
    ONLY_RIGHT = 2
    INSTALLED = 3


class PadCategory(StrEnum):
    """Which pad is fitted. PAD_PLATE is the plate without a pad.

    Prime robots send these in the mission history and in
    `detectedPad`. Classic robots use other words there ("reusable",
    "wet")."""

    DISP_DRY = "dispDry"
    DISP_WET = "dispWet"
    REUSABLE_DRY = "reusableDry"
    REUSABLE_WET = "reusableWet"
    PAD_PLATE = "padPlate"
    NO_PAD = "noPad"
    INVALID = "invalid"


class RobotReadinessState(IntEnum):
    """Why a robot refuses to start (`notReady`, `condNotReady`).

    THE NUMBERS ARE POSITIONS IN THE APP'S LIST, NOT WIRE VALUES. A
    Classic robot sends a value above 10 raised by 3: 22 here is 25 on
    the wire. What Prime sends is not known.

    The app has 80 reasons; only those with a known name are listed."""

    NONE = 0
    MISCONFIGURED = 9
    INVALID_COMMAND = 11
    INVALID_PAD = 17
    MAP_VERSION_MISMATCH = 22
    TANK_LOW = 23
    NO_PAD = 24
    PRECHECK_REFUSED = 50
    UNUSABLE_MAP = 72
    NO_VAC_WITH_PAD = 75
    NO_MOP_WITHOUT_PAD = 76
    DOCK_UPDATE = 79

    @classmethod
    def name_for(cls, value: int | None) -> str:
        """The name of a reason, or "UNKNOWN_<number>"; never a guess."""
        if value is None:
            return "None"
        try:
            return cls(value).name
        except ValueError:
            return f"UNKNOWN_{value}"


class RoutineTypeParam(StrEnum):
    """What kind of routine a command is, sent as the word. The app also
    numbers them internally; the numbers are not sent."""

    FIRST_RUN = "FIRST_RUN"
    CLEAN_ALL = "CLEAN_ALL"
    CLEAN_DIRTY = "CLEAN_DIRTY"
    REPLAY = "REPLAY"
    SPOT_CLEAN = "SPOT_CLEAN"
    UNKNOWN = "UNKNOWN"


class SuctionLevel(IntEnum):
    """Values of `CommandParams.suction_level`. INVALID marks an error; it
    does not mean "automatic"."""

    INVALID = 0
    LOW = 1
    MEDIUM = 2
    HIGH = 3
    TURBO = 4


class CarpetBoostSettings(IntEnum):
    """Unused in the app, and not connected to `CommandParams.carpet_boost`,
    which is a yes/no. Kept because it is public."""

    PERFORMANCE = 0
    ECO = 1
    AUTO = 2


@dataclass(frozen=True)
class CommandParams:
    """How a mission or a region is cleaned. Every field is optional; one
    that is None is not sent.

    Values and their meaning:
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#cleaning-parameters"""

    adaptive_cleaning: bool | None = None
    bin_pause: bool | None = None
    capture_mode: int | None = None
    carpet_boost: bool | None = None
    clean_score_id: str | None = None
    cleaning_profile: str | None = None
    eco_charge: bool | None = None
    execute_in_place: bool | None = None
    gentle_mode: int | None = None
    heated_water: int | None = None
    edge_only: int | None = None
    #: Only for the whole mission, not for a region.
    quiet: int | None = None
    #: `cap.sealForce` and `cap.waterSpray` say whether a robot has these.
    seal_force: int | None = None
    spray: int | None = None
    manual_update: bool | None = None
    monitor_mode: int | None = None
    no_koz: int | None = None
    #: Not the same setting as `no_persistent_pass`.
    no_auto_passes: bool | None = None
    no_persistent_pass: bool | None = None
    odoa_mode: int | None = None
    open_only: bool | None = None
    #: One of `OperatingMode`.
    operating_mode: int | None = None
    pad_wash_after: int | None = None
    pad_wash_area: int | None = None
    pad_wetness: PadWetnessParam | None = None
    rank_overlap: int | None = None
    replay_of: str | None = None
    #: See `RoutineTypeParam`.
    routine_type: str | None = None
    room_confine: bool | None = None
    rotate: int | None = None
    #: Whether the command differs from the favorite it comes from. The app
    #: calculates it from the number, order and settings of the regions;
    #: leave a favorite's command unchanged and it stays right.
    routine_modified: bool | None = None
    schedule_hold: bool | None = None
    scrub: int | None = None
    smart_clean_id: str | None = None
    speed: int | None = None
    stream_on_route: bool | None = None
    suction_level: int | None = None
    timebox_minutes: int | None = None
    translate: int | None = None
    two_pass: bool | None = None
    vac_high: bool | None = None
    velocity_left: int | None = None
    velocity_right: int | None = None

    def to_json(self) -> dict[str, Any]:
        """Only the fields that are set.

        The keys are those of the app's serializer. The server drops an
        unknown key without an error."""
        raw = {
            "adaptive": self.adaptive_cleaning,
            "binPause": self.bin_pause,
            "capture_mode": self.capture_mode,
            "carpetBoost": self.carpet_boost,
            "clean_score_id": self.clean_score_id,
            "profile": self.cleaning_profile,
            "ecoCharge": self.eco_charge,
            "execute_in_place": self.execute_in_place,
            "gentleMode": self.gentle_mode,
            "heatedWater": self.heated_water,
            "edgeOnly": self.edge_only,
            "quiet": self.quiet,
            "sealForce": self.seal_force,
            "spray": self.spray,
            "manUpd": self.manual_update,
            "monitor_mode": self.monitor_mode,
            "noKOZ": self.no_koz,
            "noAutoPasses": self.no_auto_passes,
            "noPP": self.no_persistent_pass,
            "odoaMode": self.odoa_mode,
            "openOnly": self.open_only,
            "operatingMode": self.operating_mode,
            "padWashAfter": self.pad_wash_after,
            "padWashArea": self.pad_wash_area,
            "padWetness": self.pad_wetness.to_json() if self.pad_wetness is not None else None,
            "rankOverlap": self.rank_overlap,
            "replay_of": self.replay_of,
            "routine_type": self.routine_type,
            "room_confine": self.room_confine,
            "rot": self.rotate,
            "routine_modified": self.routine_modified,
            "schedHold": self.schedule_hold,
            "swScrub": self.scrub,
            "smart_clean_id": self.smart_clean_id,
            "speed": self.speed,
            "stream_on_route": self.stream_on_route,
            "suctionLevel": self.suction_level,
            "timebox": self.timebox_minutes,
            "trans": self.translate,
            "twoPass": self.two_pass,
            "vacHigh": self.vac_high,
            "vleft": self.velocity_left,
            "vright": self.velocity_right,
        }
        return {k: v for k, v in raw.items() if v is not None}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CommandParams:
        """Counterpart to to_json(), for answers that contain parameters."""
        if not isinstance(data, dict):
            return cls()
        pad_wetness_data = data.get("padWetness")
        pad_wetness = None
        if isinstance(pad_wetness_data, dict) and pad_wetness_data:
            pad_wetness = PadWetnessParam(
                disposable=pad_wetness_data.get("disposable"),
                pad_plate=pad_wetness_data.get("padPlate"),
                reusable=pad_wetness_data.get("reusable"),
            )
        return cls(
            adaptive_cleaning=data.get("adaptive"),
            bin_pause=data.get("binPause"),
            capture_mode=data.get("capture_mode"),
            carpet_boost=data.get("carpetBoost"),
            clean_score_id=data.get("clean_score_id"),
            cleaning_profile=data.get("profile"),
            eco_charge=data.get("ecoCharge"),
            execute_in_place=data.get("execute_in_place"),
            gentle_mode=data.get("gentleMode"),
            heated_water=data.get("heatedWater"),
            edge_only=data.get("edgeOnly"),
            quiet=data.get("quiet"),
            seal_force=data.get("sealForce"),
            spray=data.get("spray"),
            manual_update=data.get("manUpd"),
            monitor_mode=data.get("monitor_mode"),
            no_koz=data.get("noKOZ"),
            no_auto_passes=data.get("noAutoPasses"),
            no_persistent_pass=data.get("noPP"),
            odoa_mode=data.get("odoaMode"),
            open_only=data.get("openOnly"),
            operating_mode=data.get("operatingMode"),
            pad_wash_after=data.get("padWashAfter"),
            pad_wash_area=data.get("padWashArea"),
            pad_wetness=pad_wetness,
            rank_overlap=data.get("rankOverlap"),
            replay_of=data.get("replay_of"),
            routine_type=data.get("routine_type"),
            room_confine=data.get("room_confine"),
            rotate=data.get("rot"),
            routine_modified=data.get("routine_modified"),
            schedule_hold=data.get("schedHold"),
            scrub=data.get("swScrub"),
            smart_clean_id=data.get("smart_clean_id"),
            speed=data.get("speed"),
            stream_on_route=data.get("stream_on_route"),
            suction_level=data.get("suctionLevel"),
            timebox_minutes=data.get("timebox"),
            translate=data.get("trans"),
            two_pass=data.get("twoPass"),
            vac_high=data.get("vacHigh"),
            velocity_left=data.get("vleft"),
            velocity_right=data.get("vright"),
        )


@dataclass(frozen=True)
class Region:
    """A room or zone in a command, with its own parameters if it has any."""

    region_id: str
    region_type: RegionType
    #: Wire key `region_name`: the name the mission timeline shows for a zone.
    region_label: str | None = None
    #: Wire key `region_type`, which is not this class's `region_type` (wire
    #: key `type`). Its purpose is unknown.
    region_kind: str | None = None
    name: str | None = None
    params: CommandParams | None = None

    def to_json(self) -> dict[str, Any]:
        """The region as JSON. Raises ValueError when `region_id` is empty: a
        robot accepts such a command and does something else."""
        if not self.region_id:
            raise ValueError(
                "region_id is empty, so this command names no room. A "
                "region command with no id is accepted by the robot and "
                "does something other than what was asked."
            )
        body: dict[str, Any] = {"region_id": self.region_id, "type": self.region_type.value}
        if self.region_label is not None:
            body["region_name"] = self.region_label
        if self.region_kind is not None:
            body["region_type"] = self.region_kind
        if self.name is not None:
            body["name"] = self.name
        if self.params is not None:
            body["params"] = self.params.to_json()
        return body

    @overload
    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Region: ...

    @overload
    @classmethod
    def from_json(cls, data: object) -> Region | None: ...

    @classmethod
    def from_json(cls, data: object) -> Region | None:
        # A Region needs an id, so there is no empty one to return.
        if not isinstance(data, dict):
            return None
        params_data = data.get("params")
        return cls(
            region_id=data.get("region_id") or data.get("id", ""),
            region_type=_enum_or_none(RegionType, data.get("type")) or RegionType.RID,
            name=data.get("name"),
            region_label=data.get("region_name"),
            params=CommandParams.from_json(params_data) if params_data else None,
        )
