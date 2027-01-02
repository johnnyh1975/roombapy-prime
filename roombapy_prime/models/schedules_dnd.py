"""Schedules, quiet times and automations.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import time
from enum import StrEnum
from typing import Any, overload

from .cleaning_options import CleaningOptions
from .enums_common import _enum_or_none
from .mission_control import RoutineCommand
from .rooms import Room, read_cleaning

from ._shape import _as_list, _as_dict
__all__ = [
    "Automation",
    "DNDDailySchedule",
    "DNDEndsAt",
    "DNDStatusResponse",
    "QuietTimes",
    "HouseholdSchedule",
    "HouseholdScheduleUpdate",
    "Schedule",
    "ScheduleDateEntry",
    "ScheduleFrequency",
    "ScheduleOptions",
    "ScheduleTime",
    "SchedulesList",
    "SchedulesResponse",
    "parse_automations",
]


class ScheduleFrequency(StrEnum):
    """How often a schedule runs. There is no value for "daily": use `WEEKLY` with
    seven days."""

    BI_WEEKLY = "BI_WEEKLY"
    MONTHLY = "MONTHLY"
    ONCE = "ONCE"
    WEEKLY = "WEEKLY"


@dataclass(frozen=True)
class ScheduleTime:
    """Days and time of a schedule. `day` holds numbers, 0 is SUNDAY; Python starts
    on Monday."""

    day: list[Any] = field(default_factory=list)
    hour: int | None = None
    min: int | None = None

    def to_json(self) -> dict[str, Any]:
        body: dict[str, Any] = {"day": self.day}
        if self.hour is not None:
            body["hour"] = self.hour
        if self.min is not None:
            body["min"] = self.min
        return body

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ScheduleTime:
        if not isinstance(data, dict):
            return cls()
        return cls(day=_as_list(data.get("day")), hour=data.get("hour"), min=data.get("min"))


@dataclass(frozen=True)
class ScheduleDateEntry:
    """A date with a time, for the first or last day of a schedule."""

    day_of_month: int | None = None
    hour: int | None = None
    min: int | None = None
    month: int | None = None
    year: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ScheduleDateEntry:
        if not isinstance(data, dict):
            return cls()
        return cls(
            day_of_month=data.get("dayOfMonth"),
            hour=data.get("hour"),
            min=data.get("min"),
            month=data.get("month"),
            year=data.get("year"),
        )

    def to_json(self) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if self.day_of_month is not None:
            body["dayOfMonth"] = self.day_of_month
        if self.hour is not None:
            body["hour"] = self.hour
        if self.min is not None:
            body["min"] = self.min
        if self.month is not None:
            body["month"] = self.month
        if self.year is not None:
            body["year"] = self.year
        return body


def _unwrap_commands(raw: Any) -> list[Any]:
    """The commands without the object `{"command": ...}` around each. Entries that
    are no objects are left out."""
    return [
        entry.get("command", entry)
        for entry in (raw if isinstance(raw, list) else [])
        if isinstance(entry, dict)
    ]


@dataclass(frozen=True)
class ScheduleOptions:
    """One schedule. All fields are optional here, but not for the server: build a
    new schedule from an existing one.

    `commands` and `end_commands` are kept as they were sent.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#fields-of-a-schedule"""

    #: `robot_id` on the wire.
    asset_id: str | None = field(default=None, repr=False)
    name: str | None = None
    frequency: ScheduleFrequency | None = None
    start: ScheduleTime | None = None
    end: ScheduleTime | None = None
    after: ScheduleDateEntry | None = None
    until: ScheduleDateEntry | None = None
    commands: list[RoutineCommand] = field(default_factory=list)
    end_commands: list[RoutineCommand] = field(default_factory=list)
    append: list[Any] = field(default_factory=list)
    exclude: list[Any] = field(default_factory=list)
    created_time: str | None = None
    deleted: bool | None = None
    enabled: bool | None = None
    force_cloud: bool | None = None
    reminder: int | None = None
    #: What the server sent and this class does not name. It is sent back
    #: unchanged, so that a change loses nothing.
    unknown_fields: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        # First, so that a named field wins.
        body: dict[str, Any] = dict(self.unknown_fields)
        if self.asset_id is not None:
            body["robot_id"] = self.asset_id
        if self.name is not None:
            body["name"] = self.name
        if self.frequency is not None:
            # A value this library does not know is read as plain text.
            body["frequency"] = str(self.frequency)
        if self.start is not None:
            body["start"] = self.start.to_json()
        if self.end is not None:
            body["end"] = self.end.to_json()
        if self.after is not None:
            body["after"] = self.after.to_json()
        if self.until is not None:
            body["until"] = self.until.to_json()
        if self.commands:
            body["commands"] = [
                {"command": c.to_json() if hasattr(c, "to_json") else c} for c in self.commands
            ]
        if self.end_commands:
            body["end_commands"] = [
                {"command": c.to_json() if hasattr(c, "to_json") else c} for c in self.end_commands
            ]
        if self.append:
            body["append"] = self.append
        if self.exclude:
            body["exclude"] = self.exclude
        if self.created_time is not None:
            body["created_time"] = self.created_time
        if self.deleted is not None:
            body["deleted"] = self.deleted
        if self.enabled is not None:
            body["enabled"] = self.enabled
        if self.force_cloud is not None:
            body["force_cloud"] = self.force_cloud
        if self.reminder is not None:
            body["reminder"] = self.reminder
        return body

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ScheduleOptions:
        if not isinstance(data, dict):
            return cls()
        known = {
            "robot_id", "name", "frequency", "start", "end", "after",
            "until", "commands", "end_commands", "append", "exclude",
            "created_time", "deleted", "enabled", "force_cloud", "reminder",
        }
        extras = {k: v for k, v in data.items() if k not in known}

        start_data = data.get("start")
        end_data = data.get("end")
        after_data = data.get("after")
        until_data = data.get("until")
        return cls(
            unknown_fields=extras,
            asset_id=data.get("robot_id"),
            name=data.get("name"),
            frequency=_enum_or_none(ScheduleFrequency, data.get("frequency")),
            start=ScheduleTime.from_json(start_data) if start_data else None,
            end=ScheduleTime.from_json(end_data) if end_data else None,
            after=ScheduleDateEntry.from_json(after_data) if after_data else None,
            until=ScheduleDateEntry.from_json(until_data) if until_data else None,
            commands=_unwrap_commands(data.get("commands")),
            end_commands=_unwrap_commands(data.get("end_commands")),
            append=_as_list(data.get("append")),
            exclude=_as_list(data.get("exclude")),
            created_time=data.get("created_time"),
            deleted=data.get("deleted"),
            enabled=data.get("enabled"),
            force_cloud=data.get("force_cloud"),
            reminder=data.get("reminder"),
        )


@dataclass(frozen=True)
class HouseholdSchedule:
    """A schedule with its id, as `update_schedules()` sends it."""

    schedule_id: str
    options: ScheduleOptions

    def to_json(self) -> dict[str, Any]:
        return {"schedule_id": self.schedule_id, "options": self.options.to_json()}

    @overload
    @classmethod
    def from_json(cls, data: dict[str, Any]) -> HouseholdSchedule: ...

    @overload
    @classmethod
    def from_json(cls, data: object) -> HouseholdSchedule | None: ...

    @classmethod
    def from_json(cls, data: object) -> HouseholdSchedule | None:
        """None for anything that is no object."""
        if not isinstance(data, dict):
            return None
        return cls(
            # Beside the options, or inside them since app 3.0.0.
            schedule_id=(
                data.get("schedule_id")
                or _as_dict(data.get("options")).get("schedule_id")
                or ""
            ),
            options=ScheduleOptions.from_json(_as_dict(data.get("options"))),
        )


@dataclass(frozen=True)
class HouseholdScheduleUpdate:
    """Known from the app, with the same fields as `HouseholdSchedule`."""

    schedule_id: str
    options: ScheduleOptions

    def to_json(self) -> dict[str, Any]:
        return {"schedule_id": self.schedule_id, "options": self.options.to_json()}


@dataclass(frozen=True)
class SchedulesList:
    """A group of schedules. `update_schedules()` and `delete_schedule()` take its
    `household_schedule_id`. `HouseholdSchedule.from_json()` reads the entries."""

    household_schedule_id: str | None = None
    schedules: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> SchedulesList:
        if not isinstance(data, dict):
            return cls()
        schedules = data.get("schedules")
        return cls(
            household_schedule_id=data.get("household_schedule_id"),
            schedules=schedules if isinstance(schedules, list) else [],
        )


@dataclass(frozen=True)
class SchedulesResponse:
    """The schedules of a household, in groups."""

    household_schedules: list[SchedulesList] = field(default_factory=list)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> SchedulesResponse:
        raw = data.get("household_schedules") if isinstance(data, dict) else None
        if not isinstance(raw, list):
            return cls()
        return cls(household_schedules=[
            SchedulesList.from_json(s) for s in raw if isinstance(s, dict)
        ])


def clock_time(hour: Any, minute: Any) -> time | None:
    """A time of day, None when it is not one."""
    try:
        return time(hour, 0 if minute is None else minute)
    except (TypeError, ValueError, OverflowError):
        return None


def _clock_of(minutes: Any) -> time | None:
    """A time of day from minutes since midnight."""
    return clock_time(*divmod(minutes, 60)) if type(minutes) is int else None


@dataclass(frozen=True)
class Schedule:
    """A schedule, as `robot.list_schedules()` and `rest.list_schedules()` give it. A Prime
    robot's belong to the household; a Classic robot keeps its own.

    The `schedule_id` of a Classic robot's is made of its days and time and changes with them:
    after a change take the one that `change_schedule()` returns.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#read-the-schedule"""

    schedule_id: str
    #: The group it is in, for `delete_schedule()` and `update_schedules()`. This and the
    #: next are None for a Classic robot.
    household_schedule_id: str | None = field(default=None, repr=False)
    household_id: str | None = field(default=None, repr=False)
    #: The `blid` of the robot it is for.
    robot_id: str | None = field(default=None, repr=False)
    name: str | None = None
    enabled: bool | None = None
    frequency: ScheduleFrequency | str | None = None
    #: As in Python, 0 is MONDAY.
    weekdays: list[int] = field(default_factory=list)
    #: On the robot's clock.
    start: time | None = None
    #: The rooms and zones it cleans. None when it names none: see `cleans_all`.
    rooms: list[Room] | None = None
    #: How it cleans each of the `rooms`, in the same order.
    options: list[CleaningOptions] = field(default_factory=list)
    #: Whether it cleans the whole house. None when this library cannot read what it cleans.
    cleans_all: bool | None = None
    #: Everything, as the cloud has it (`ScheduleOptions`; there 0 is Sunday) or a Classic robot.
    stored: ScheduleOptions | dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_entry(
        cls, household_id: str, household_schedule_id: str, entry: HouseholdSchedule
    ) -> Schedule:
        """One entry of a group."""
        options = entry.options
        days = options.start.day if options.start else []
        cleans = read_cleaning(map(_as_dict, options.commands), prime=True)
        return cls(
            schedule_id=entry.schedule_id,
            household_schedule_id=household_schedule_id,
            household_id=household_id,
            robot_id=options.asset_id,
            name=options.name,
            enabled=options.enabled,
            frequency=options.frequency,
            weekdays=sorted((day - 1) % 7 for day in days if type(day) is int and 0 <= day < 7),
            start=clock_time(options.start.hour, options.start.min) if options.start else None,
            rooms=cleans.rooms, options=cleans.options, cleans_all=cleans.cleans_all,
            stored=options,
        )


def read_schedules(household_id: str, response: SchedulesResponse) -> list[Schedule]:
    """The schedules of all groups. One without ids is left out: nothing can be done
    with it."""
    return [
        Schedule.from_entry(household_id, group.household_schedule_id, entry)
        for group in response.household_schedules if group.household_schedule_id
        for entry in map(HouseholdSchedule.from_json, filter(_is_object, group.schedules))
        if entry.schedule_id
    ]


def _is_object(value: object) -> bool:
    return isinstance(value, dict)


@dataclass(frozen=True)
class DNDStatusResponse:
    """The quiet times of a household; `start` and `end` have them as clock times.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#fields-of-quiet-times"""

    daily_start: int | None = None
    daily_end: int | None = None
    ends_at: int | None = None
    status: dict[str, Any] = field(default_factory=dict)

    @property
    def start(self) -> time | None:
        """When it gets quiet every day; None when no time is set."""
        return _clock_of(self.daily_start)

    @property
    def end(self) -> time | None:
        """When the quiet ends every day; None when no time is set."""
        return _clock_of(self.daily_end)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> DNDStatusResponse:
        if not isinstance(data, dict):
            return cls()
        return cls(
            daily_start=data.get("dailyStart"),
            daily_end=data.get("dailyEnd"),
            ends_at=data.get("endsAt"),
            status=_as_dict(data.get("status")),
        )


@dataclass(frozen=True)
class QuietTimes:
    """When the robots of a household stay quiet every day, on the clock of the robots."""

    #: Both are None when no time is set.
    start: time | None
    end: time | None
    #: All that the cloud sent, also what is set for once.
    stored: DNDStatusResponse = field(repr=False, compare=False)


@dataclass(frozen=True)
class DNDDailySchedule:
    """Quiet times for every day, in minutes since midnight. `from_clock()` counts
    them. Not to be sent together with `DNDEndsAt`."""

    daily_start: int
    daily_end: int

    @classmethod
    def from_clock(
        cls, start_hour: int, start_minute: int, end_hour: int, end_minute: int
    ) -> DNDDailySchedule:
        """From hours and minutes. Raises ValueError for a time that does not exist."""
        for hour, minute in ((start_hour, start_minute), (end_hour, end_minute)):
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                raise ValueError(f"not a clock time: {hour}:{minute}")
        return cls(
            daily_start=start_hour * 60 + start_minute,
            daily_end=end_hour * 60 + end_minute,
        )

    def to_json(self) -> dict[str, Any]:
        return {"dailyStart": self.daily_start, "dailyEnd": self.daily_end}


@dataclass(frozen=True)
class DNDEndsAt:
    """Quiet once, until a moment, probably in milliseconds since 1970. Not to be
    sent together with `DNDDailySchedule`."""

    ends_at: int

    def to_json(self) -> dict[str, Any]:
        return {"endsAt": self.ends_at}


@dataclass(frozen=True)
class Automation:
    """A rule of another service or a place, no schedule. The keys are from the app;
    no rule has been seen in an answer.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#automations"""

    automation_id: str | None = None
    automation_type: str | None = None
    automation_source: str | None = None
    enabled: bool | None = None
    one_time: bool | None = None
    days: list[Any] = field(default_factory=list)
    time_window: dict[str, Any] | None = None
    service_details: dict[str, Any] | None = None
    favorite_id: str | None = None
    robot_commands: list[Any] = field(default_factory=list)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Automation:
        if not isinstance(data, dict):
            return cls()
        days = data.get("days")
        commands = data.get("robot_commands")
        return cls(
            automation_id=data.get("automation_id"),
            automation_type=data.get("automation_type"),
            automation_source=data.get("automation_source"),
            enabled=data.get("enabled"),
            one_time=data.get("one_time"),
            days=days if isinstance(days, list) else [],
            time_window=data.get("time_window"),
            service_details=data.get("service_details"),
            favorite_id=data.get("favorite_id"),
            robot_commands=commands if isinstance(commands, list) else [],
        )


def parse_automations(data: Any) -> list[Automation]:
    """The rules in an answer of `get_automations_raw()`: from a list, or from the
    first list inside an object. Only empty answers have been seen."""
    if isinstance(data, list):
        entries = data
    elif isinstance(data, dict):
        found = next(
            (value for value in data.values() if isinstance(value, list)), None
        )
        entries = found if found is not None else []
    else:
        return []
    return [
        Automation.from_json(entry) for entry in entries if isinstance(entry, dict)
    ]
