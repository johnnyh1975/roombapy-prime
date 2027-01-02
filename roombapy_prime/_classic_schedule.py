"""The schedules that a Classic robot keeps itself, in its two forms.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#schedules-of-a-classic-robot
"""
from __future__ import annotations

import copy
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import time
from typing import Any

from ._commands import with_new_params, with_old_params
from .errors import ErrorReason, InvalidArgumentError, NotSupportedError
from .models import Schedule, ScheduleFrequency
from .models._shape import _as_list
from .models.rooms import StoredCleaning, read_cleaning
from .models.schedules_dnd import clock_time

#: An object with one time for each weekday: the 900 series and older.
_BY_DAY = "cleanSchedule"
#: A list of entries: the i, s and j series.
_ENTRIES = "cleanSchedule2"
KEYS = (_BY_DAY, _ENTRIES)
#: The `type` of an entry that cleans once; any other is weekly.
_ONCE = 1
#: How many entries a robot takes; it refuses a longer list as a whole.
_MOST = 21
#: Minutes between two cleanings of one day, in the firmware and in the app.
_APART = 180
_WHOLE_HOUSE = StoredCleaning(cleans_all=True)
#: 0 is Sunday for the robot, and Monday here.
_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _is_day(day: object) -> bool:
    return type(day) is int and 0 <= day < 7


def _ours(day: int) -> int:
    return (day - 1) % 7


def _theirs(day: int) -> int:
    return (day + 1) % 7


def _by_day(held: Mapping[str, Any]) -> list[tuple[int, Any, Any, bool]]:
    """Each weekday as the robot counts them: its number, hour, minute and whether it cleans."""
    cycle, hours, minutes = (held.get(key) for key in ("cycle", "h", "m"))
    if not (isinstance(cycle, list) and isinstance(hours, list) and isinstance(minutes, list)):
        return []
    return [(day, hour, minute, what == "start") for day, (what, hour, minute)
            in enumerate(zip(cycle[:7], hours, minutes, strict=False))]


def _schedule(blid: str, days: list[int], start: time, stored: dict[str, Any], *,
              enabled: bool | None, once: bool = False,
              cleans: StoredCleaning = _WHOLE_HOUSE) -> Schedule:
    weekdays = sorted(map(_ours, days))
    return Schedule(
        schedule_id=f"{'-'.join(_NAMES[day] for day in weekdays)}-{start:%H%M}",
        robot_id=blid, enabled=enabled,
        frequency=ScheduleFrequency.ONCE if once else ScheduleFrequency.WEEKLY,
        weekdays=weekdays, start=start, stored=stored, **cleans._asdict())


def _read(blid: str, entry: dict[str, Any], days: list[int], start: time) -> Schedule:
    enabled = entry.get("enabled")
    return _schedule(
        blid, [day for day in days if _is_day(day)], start, entry, enabled=enabled if isinstance(enabled, bool) else None,
        once=entry.get("type") == _ONCE, cleans=read_cleaning([_command_of(entry)], prime=False))


def _from_entry(blid: str, entry: Any) -> Schedule | None:
    when = entry.get("start") if isinstance(entry, dict) else None
    if not isinstance(when, dict) or not isinstance(when.get("day"), list):
        return None
    days = list(filter(_is_day, when["day"]))
    start = clock_time(when.get("hour"), when.get("min"))
    if not days or start is None:
        return None
    return _read(blid, entry, days, start)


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
            _schedule(blid, [day], start, {"days": [day]}, enabled=True)
            for day, hour, minute, cleans in _by_day(reported[key])
            if cleans and (start := clock_time(hour, minute)) is not None
        ]
    return sorted(found, key=lambda one: (one.weekdays, one.start))


def _command_of(entry: Mapping[str, Any]) -> dict[str, Any]:
    """What an entry cleans. Some robots keep it as text, with ' for "."""
    command = entry.get("cmd")
    if command is None and isinstance(text := entry.get("cmdStr"), str):
        try:
            command = json.loads(text.replace("'", '"'))
        except ValueError:
            command = {"command": text}
    return command if isinstance(command, dict) else {}


def _what(entry: Any, *, switch: bool = True) -> str:
    """What counts when an entry is looked for in the answer: on or off, when, and what it
    cleans how. The robot may write the rest in another way. Without `switch`, on or off does
    not count."""
    if not isinstance(entry, dict):
        return ""
    when, command = entry.get("start"), _command_of(entry)
    when = when if isinstance(when, dict) else {}
    days = when.get("day")
    return json.dumps([
        entry.get("enabled") if switch else None, entry.get("type") == _ONCE,
        sorted(days, key=str) if isinstance(days, list) else days, when.get("hour"), when.get("min"),
        *(command.get(key) or None for key in ("command", "favorite_id", "params", "pmap_id")),
        bool(command.get("ordered")),
        [[one.get(key) for key in ("region_id", "type", "params")] if isinstance(one, dict) else one
         for one in _as_list(command.get("regions"))],
    ], sort_keys=True)


def _listed(reported: Mapping[str, Any]) -> list[str]:
    """Everything the robot holds, each one as it counts."""
    if isinstance(entries := reported.get(_ENTRIES), list):
        return [_what(entry) for entry in entries]
    held = reported.get(_BY_DAY)
    # Of a day that is off the time does not count.
    return [
        f"{day}: {hour}:{minute}" if cleans else f"{day}: off"
        for day, hour, minute, cleans in _by_day(held)
    ] if isinstance(held, dict) else []


@dataclass(frozen=True)
class Edit:
    """One change: all that the robot is sent, and how to see that it has it."""

    desired: dict[str, Any]
    before: list[str]
    #: The schedule as it is then.
    schedule: Schedule

    def is_done(self, said: Mapping[str, Any]) -> bool:
        """Whether all that the change brought is there, and all that it took is gone. What
        somebody else changes at the same time does not count."""
        now, after = _listed(said), _listed(self.desired)
        return all(
            now.count(one) >= after.count(one) if after.count(one) > self.before.count(one)
            else now.count(one) <= after.count(one)
            for one in {*after, *self.before} if after.count(one) != self.before.count(one))

    def held(self, said: Mapping[str, Any]) -> Schedule:
        """The schedule as the robot wrote it, which can be another form than the one sent."""
        entries = said.get(_ENTRIES)
        for entry in entries if isinstance(entries, list) else []:
            if _what(entry) == _what(self.schedule.stored):
                return _from_entry(self.schedule.robot_id or "", copy.deepcopy(entry)) or self.schedule
        return self.schedule


def _gone(schedule: Schedule) -> InvalidArgumentError:
    return InvalidArgumentError(
        f"The robot does not have the schedule {schedule.schedule_id!r} any more; read them "
        "again with list_schedules().", reason=ErrorReason.SCHEDULE_UNKNOWN)


def _stored(schedule: Schedule) -> dict[str, Any]:
    return schedule.stored if isinstance(schedule.stored, dict) else {}


def _place(held: list[Any], schedule: Schedule, enabled: bool | None = None) -> int:
    """Where the entry is. Of two that are alike, the one that is not `enabled` so yet."""
    stored = _stored(schedule)
    same = [place for place, entry in enumerate(held)
            if stored and _without_enabled(entry) == _without_enabled(stored)]
    # The robot may have written it in another way since.
    same = same or [place for place, entry in enumerate(held)
                    if stored and _what(entry, switch=False) == _what(stored, switch=False)]
    if not same:
        raise _gone(schedule)
    wanted = [one for one in same if (
        held[one].get("enabled") is not enabled if enabled is not None
        else held[one].get("enabled") is stored.get("enabled"))]
    return (wanted or same)[0]


def _without_enabled(entry: Any) -> Any:
    return {k: v for k, v in entry.items() if k != "enabled"} if isinstance(entry, dict) else entry


def _week(held: Mapping[str, Any]) -> dict[str, list[Any]]:
    """The three lists with seven days each; a robot without a schedule may send shorter ones."""
    full = {}
    for key, empty in (("cycle", "none"), ("h", 0), ("m", 0)):
        known = held.get(key)
        full[key] = [*(known if isinstance(known, list) else []), *[empty] * 7][:7]
    return full


def _days_of(held: Mapping[str, Any], schedule: Schedule) -> list[int]:
    """The days of a schedule, as the robot counts them, when they are all still so."""
    days: list[int] = _stored(schedule).get("days") or []
    known = {day: clock_time(hour, minute) for day, hour, minute, _cleans in _by_day(held)}
    if not days or any(known.get(day) != schedule.start for day in days):
        raise _gone(schedule)
    return days


def _set_days(held: Mapping[str, Any], days: Iterable[int], start: time, *, on: bool) -> dict[str, Any]:
    week = _week(held)
    for day in days:
        week["cycle"][day] = "start" if on else "none"
        week["h"][day], week["m"][day] = start.hour, start.minute
    return {**held, **week}


def _free(held: Mapping[str, Any], days: Iterable[int], start: time) -> None:
    """Raises InvalidArgumentError for a day that cleans already: it has only one time."""
    taken = [_NAMES[_ours(day)] for day, _hour, _minute, cleans in _by_day(held)
             if cleans and day in set(days)]
    if taken:
        raise InvalidArgumentError(
            f"This robot cleans once a day, and has a schedule on {', '.join(taken)} already. "
            "Change that one.")


def _far_enough(held: list[Any], days: Iterable[int], start: time) -> None:
    """Raises InvalidArgumentError when another cleaning is too near, as the app does."""
    for entry in held:
        when = entry.get("start") if isinstance(entry, dict) else None
        other = clock_time(when.get("hour"), when.get("min")) if isinstance(when, dict) else None
        if other is None or not isinstance(when, dict) or not isinstance(when.get("day"), list):
            continue
        apart = abs((other.hour - start.hour) * 60 + other.minute - start.minute)
        if apart < _APART and set(when["day"]) & set(days):
            raise InvalidArgumentError(
                f"Another cleaning is planned for {other:%H:%M} on one of these days. The robot "
                f"needs {_APART // 60} hours between two.")


def switched(reported: Mapping[str, Any], schedule: Schedule, enabled: bool) -> Edit:
    """This one on or off. Raises InvalidArgumentError when it is not there any more."""
    key = _form(reported)
    held, before = reported[key], _listed(reported)
    now = replace(schedule, enabled=enabled)
    if key == _BY_DAY:
        days, start = _days_of(held, schedule), schedule.start or time()
        return Edit({key: _set_days(held, days, start, on=enabled)}, before, now)
    place = _place(held, schedule, enabled)
    return Edit({key: _with(held, place, {**held[place], "enabled": enabled})}, before, now)


def _with(held: list[Any], place: int, *entries: Any) -> list[Any]:
    return [*held[:place], *entries, *held[place + 1:]]


def added(
    blid: str, reported: Mapping[str, Any], weekdays: Iterable[int], start: time, *,
    enabled: bool, command: Mapping[str, Any] | None,
) -> Edit:
    """One more, for the whole house or as `command` says. Raises InvalidArgumentError when
    the robot has no place for it, and NotSupportedError when it keeps no rooms."""
    key = _form(reported)
    held, before = reported[key], _listed(reported)
    days = sorted(map(_theirs, weekdays))
    if key == _BY_DAY:
        _no_rooms(command)
        if not enabled:
            raise NotSupportedError("This robot forgets a day that is off; add it when it is on")
        _free(held, days, start)
        return Edit({key: _set_days(held, days, start, on=enabled)}, before,
                    _schedule(blid, days, start, {"days": days}, enabled=enabled))
    if len(held) >= _MOST:
        raise InvalidArgumentError(f"The robot holds {_MOST} schedules and no more; remove one")
    _far_enough(held, days, start)
    entry = {
        "enabled": enabled, "type": 0,
        "start": {"day": days, "hour": start.hour, "min": start.minute},
        "cmd": {"command": "start", **(command or {})},
    }
    return Edit({key: [*held, entry]}, before, _read(blid, entry, days, start))


def changed(
    blid: str, reported: Mapping[str, Any], schedule: Schedule, weekdays: Iterable[int] | None,
    start: time | None, command: Mapping[str, Any] | None, *, enabled: bool | None = None,
    keep_params: bool = False, params: Sequence[Mapping[str, Any]] | None = None,
) -> Edit:
    """This one at another time, on other days, with other rooms, or on or off as well. With
    `keep_params` a room that it has already is cleaned as before. `params` is how to clean
    the rooms that it has. Raises as `added()`."""
    key = _form(reported)
    held, before = reported[key], _listed(reported)
    then = start or schedule.start or time()
    if key == _BY_DAY:
        _no_rooms(command)
        old = _days_of(held, schedule)
        days = old if weekdays is None else sorted(map(_theirs, weekdays))
        _free(held, set(days) - set(old), then)
        states = {cleans for day, _hour, _minute, cleans in _by_day(held) if day in old}
        if len(states) != 1 and enabled is None:
            raise InvalidArgumentError(
                f"Only some days of the schedule {schedule.schedule_id!r} are still on; read them "
                "again with list_schedules() and change each.")
        on = states.pop() if enabled is None else enabled
        without = _set_days(held, old, schedule.start or time(), on=False)
        return Edit({key: _set_days(without, days, then, on=on)}, before,
                    _schedule(blid, days, then, {"days": days}, enabled=on))
    place = _place(held, schedule)
    entry = copy.deepcopy(held[place])
    days = entry["start"]["day"] if weekdays is None else sorted(map(_theirs, weekdays))
    if weekdays is not None or start is not None:
        # What the app has put nearer together may stay so.
        new = days if then != schedule.start else set(days) - set(entry["start"]["day"])
        _far_enough(_with(held, place), new, then)
        entry["start"] |= {"day": days, "hour": then.hour, "min": then.minute}
    if enabled is not None:
        entry["enabled"] = enabled
    if command is not None:
        if keep_params:
            command = with_old_params(command, [_command_of(entry)], "pmap_id")
        entry.pop("cmdStr", None)
        entry["cmd"] = {"command": "start", **command}
    elif params is not None:
        command = with_new_params(_command_of(entry), params)
        entry.pop("cmdStr", None)
        entry["cmd"] = command
    return Edit({key: _with(held, place, entry)}, before, _read(blid, entry, days, then))


def removed(reported: Mapping[str, Any], schedule: Schedule) -> Edit:
    """Without this one. Raises InvalidArgumentError when it is not there any more."""
    key = _form(reported)
    held, before = reported[key], _listed(reported)
    if key == _BY_DAY:
        days, start = _days_of(held, schedule), schedule.start or time()
        return Edit({key: _set_days(held, days, start, on=False)}, before, schedule)
    return Edit({key: _with(held, _place(held, schedule))}, before, schedule)


def _no_rooms(command: Mapping[str, Any] | None) -> None:
    if command:
        raise NotSupportedError("This robot keeps one time for each day, and no rooms")
