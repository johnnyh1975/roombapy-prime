"""The schedules that a Classic robot keeps itself, in its two forms.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#schedules-of-a-classic-robot
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import time
from typing import Any

from .errors import InvalidArgumentError, NotSupportedError
from .models import Schedule, ScheduleFrequency
from .models.schedules_dnd import clock_time

#: An object with one time for each weekday: the 900 series and older.
_BY_DAY = "cleanSchedule"
#: A list of entries: the i, s and j series.
_ENTRIES = "cleanSchedule2"
KEYS = (_BY_DAY, _ENTRIES)
#: The `type` of an entry that cleans once; any other is weekly.
_ONCE = 1
#: 0 is Sunday for the robot, and Monday here.
_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _ours(day: int) -> int:
    return (day - 1) % 7


def _by_day(held: Mapping[str, Any]) -> list[tuple[int, Any, Any, bool]]:
    """Each weekday as the robot counts them: its number, hour, minute and whether it cleans."""
    cycle, hours, minutes = (held.get(key) for key in ("cycle", "h", "m"))
    if not (isinstance(cycle, list) and isinstance(hours, list) and isinstance(minutes, list)):
        return []
    return [(day, hour, minute, what == "start") for day, (what, hour, minute)
            in enumerate(zip(cycle[:7], hours, minutes, strict=False))]


def _schedule(blid: str, days: list[int], start: time, stored: dict[str, Any], *,
              enabled: bool | None, once: bool = False) -> Schedule:
    weekdays = sorted(map(_ours, days))
    return Schedule(
        schedule_id=f"{'-'.join(_NAMES[day] for day in weekdays)}-{start:%H%M}", household_schedule_id="",
        household_id="", robot_id=blid, enabled=enabled,
        frequency=ScheduleFrequency.ONCE if once else ScheduleFrequency.WEEKLY,
        weekdays=weekdays, start=start, stored=stored)


def _from_entry(blid: str, entry: Any) -> Schedule | None:
    when = entry.get("start") if isinstance(entry, dict) else None
    if not isinstance(when, dict) or not isinstance(when.get("day"), list):
        return None
    days = [day for day in when["day"] if type(day) is int and 0 <= day < 7]
    start = clock_time(when.get("hour"), when.get("min"))
    if not days or start is None:
        return None
    enabled = entry.get("enabled")
    return _schedule(
        blid, days, start, entry, enabled=enabled if isinstance(enabled, bool) else None,
        once=entry.get("type") == _ONCE)


def _form(reported: Mapping[str, Any]) -> str:
    """The key this robot keeps its schedules under. Raises NotSupportedError."""
    if isinstance(reported.get(_ENTRIES), list):
        return _ENTRIES
    if isinstance(reported.get(_BY_DAY), dict):
        return _BY_DAY
    raise NotSupportedError("This robot reports no schedule on the local network")


def read(blid: str, reported: Mapping[str, Any]) -> list[Schedule]:
    """Raises NotSupportedError for a robot that reports none, not even an empty one."""
    key = _form(reported)
    if key == _ENTRIES:
        found = [one for entry in reported[key] if (one := _from_entry(blid, entry))]
    else:
        found = [
            _schedule(blid, [day], start, {"day": day}, enabled=True)
            for day, hour, minute, cleans in _by_day(reported[key])
            if cleans and (start := clock_time(hour, minute)) is not None
        ]
    return sorted(found, key=lambda one: (one.weekdays, one.start))


def is_switched(reported: Mapping[str, Any], desired: Mapping[str, Any], schedule: Schedule,
                enabled: bool) -> bool:
    """Whether the robot reports it on, or off, as `desired` was sent. Of several that are
    alike as many as were sent."""
    stored = schedule.stored or {}

    def count(held: Mapping[str, Any]) -> int:
        if isinstance(entries := held.get(_ENTRIES), list):
            return sum(_without_enabled(entry) == _without_enabled(stored)
                       and entry.get("enabled") is enabled
                       for entry in entries if isinstance(entry, dict))
        days = held.get(_BY_DAY)
        return sum(day == stored.get("day") and cleans is enabled
                   for day, _hour, _minute, cleans in _by_day(days if isinstance(days, dict) else {}))

    return count(reported) >= count(desired)


def _without_enabled(entry: Any) -> Any:
    return {k: v for k, v in entry.items() if k != "enabled"} if isinstance(entry, dict) else entry


def switched(
    reported: Mapping[str, Any], schedule: Schedule, enabled: bool
) -> dict[str, Any]:
    """Everything the robot holds, with this one on or off: it takes its schedules only as a
    whole. Raises InvalidArgumentError when the schedule is not there any more."""
    key, stored = _form(reported), schedule.stored or {}
    held = reported[key]
    if key == _BY_DAY:
        for day, hour, minute, _cleans in _by_day(held):
            if day == stored.get("day") and clock_time(hour, minute) == schedule.start:
                cycle = list(held["cycle"])
                cycle[day] = "start" if enabled else "none"
                return {key: {**held, "cycle": cycle}}
    else:
        same = [place for place, entry in enumerate(held)
                if stored and _without_enabled(entry) == _without_enabled(stored)]
        if same:
            # Of two that are alike, the one that is not so yet.
            place = next((one for one in same if held[one].get("enabled") is not enabled), same[0])
            changed = {**held[place], "enabled": enabled}
            return {key: [*held[:place], changed, *held[place + 1:]]}
    raise InvalidArgumentError(
        f"The robot does not have the schedule {schedule.schedule_id!r} any more; read them "
        "again with list_schedules().")
