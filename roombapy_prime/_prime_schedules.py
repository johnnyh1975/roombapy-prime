"""What a planned cleaning of a Prime robot looks like in the cloud.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#fields-of-a-schedule
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import time
from typing import Any

from .errors import NotSupportedError
from .models import RoutineCommand, ScheduleFrequency, ScheduleOptions, ScheduleTime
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
    name: str | None, command: RoutineCommand | None,
) -> dict[str, Any]:
    """The same with these changes; what is None stays as it was sent. Raises
    NotSupportedError for the time of one that cleans once: its date is in another field."""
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
    if command is not None:
        changed["commands"] = [{"command": command.to_json()}]
    return changed


def _from_sunday(weekdays: Sequence[int]) -> list[int]:
    """On the wire the week starts on Sunday."""
    return sorted((day + 1) % 7 for day in weekdays)
