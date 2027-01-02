"""What a planned cleaning of a Prime robot looks like in the cloud.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#fields-of-a-schedule
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import time
from typing import Any

from ._commands import with_new_params, with_old_params
from .errors import ErrorReason, InvalidArgumentError, NotSupportedError
from .models import (
    CommandParams,
    Room,
    RoutineCommand,
    ScheduleFrequency,
    ScheduleOptions,
    ScheduleTime,
)
from .models._shape import _as_list
from .models.rooms import read_cleaning
from .rest import PrimeRestClient

#: What the app writes for one that the user did not name.
_NO_NAME = "Regular Schedule"


async def schedule_command(rest: PrimeRestClient, command: RoutineCommand) -> RoutineCommand:
    """A command for rooms in the form that the cloud took for a schedule: with the version of
    the map, and with the mark of a cleaning that somebody put together."""
    known = await rest.get_map_metadata(command.map_id or "")
    return replace(
        command, pmap_version_id=known.current_map_version, params={"routine_modified": True})


def new_options(
    blid: str, weekdays: Sequence[int], start: time, name: str | None, enabled: bool,
    command: RoutineCommand,
) -> ScheduleOptions:
    return ScheduleOptions(
        asset_id=blid, name=_NO_NAME if name is None else name,
        frequency=ScheduleFrequency.WEEKLY, enabled=enabled, commands=[command],
        start=ScheduleTime(day=_from_sunday(weekdays), hour=start.hour, min=start.minute))


def changed_options(
    options: dict[str, Any], weekdays: Sequence[int] | None, start: time | None,
    name: str | None, enabled: bool | None, command: RoutineCommand | None, *, keep_params: bool,
) -> dict[str, Any]:
    """The same with these changes; what is None stays as it was sent. With `keep_params` a
    room that it has already is cleaned as before. Raises NotSupportedError for the time of
    one that cleans once: its date is in another field."""
    changed = dict(options)
    if weekdays is not None or start is not None:
        if options.get("frequency") == ScheduleFrequency.ONCE:
            raise NotSupportedError(
                "This schedule cleans once, on its date. Remove it and add another one")
        when = options.get("start")
        changed["start"] = {
            **(when if isinstance(when, dict) else {}),
            **({} if weekdays is None else {"day": _from_sunday(weekdays)}),
            **({} if start is None else {"hour": start.hour, "min": start.minute}),
        }
    if name is not None:
        changed["name"] = name
    if enabled is not None:
        changed["enabled"] = enabled
    if command is not None:
        new = command.to_json()
        if keep_params:
            new = with_old_params(new, _commands_of(options), "p2map_id")
        changed["commands"] = [{"command": new}]
    return changed


def with_other_options(
    options: dict[str, Any], rooms: Sequence[Room], params: Sequence[CommandParams | None]
) -> dict[str, Any]:
    """The same with the `rooms` that it has cleaned in another way. Raises
    InvalidArgumentError when it has others by now."""
    known = _commands_of(options)
    now = read_cleaning(known, prime=True).rooms or []
    if len(known) != 1 or [_key(one) for one in now] != [_key(one) for one in rooms]:
        raise InvalidArgumentError(
            "This schedule cleans other rooms by now; read it again with list_schedules().",
            reason=ErrorReason.SCHEDULE_UNKNOWN)
    command = with_new_params(known[0], [how.to_json() if how else {} for how in params])
    return {**options, "commands": [{"command": command}]}


def _key(room: Room) -> tuple[str, str, bool]:
    return room.map_id, room.room_id, room.is_zone


def _commands_of(options: dict[str, Any]) -> list[dict[str, Any]]:
    wrapped = [one.get("command") for one in _as_list(options.get("commands")) if isinstance(one, dict)]
    return [one for one in wrapped if isinstance(one, dict)]


def _from_sunday(weekdays: Sequence[int]) -> list[int]:
    """On the wire the week starts on Sunday."""
    return sorted((day + 1) % 7 for day in weekdays)
