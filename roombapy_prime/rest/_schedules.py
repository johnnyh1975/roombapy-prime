"""Changes in a group of schedules, which the cloud takes only as a whole.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#change-a-schedule
"""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from ..errors import InvalidArgumentError
from ..models import HouseholdSchedule, Schedule, ScheduleOptions
from .errors import RestError

if TYPE_CHECKING:
    from .prime import PrimeRestClient


async def change_entry(
    rest: PrimeRestClient, schedule: Schedule, change: Callable[[dict[str, Any]], dict[str, Any]]
) -> Schedule:
    """`change` makes the new options of this one from those it has now; the others of its
    group stay. Raises InvalidArgumentError and sends nothing when it is gone."""
    async with rest._schedule_lock:
        entries = await _group_of(rest, schedule)
        for entry in entries:
            if entry["schedule_id"] == schedule.schedule_id:
                entry["options"] = change(entry["options"])
                changed = HouseholdSchedule.from_json(entry)
        await rest._put_schedules(schedule.household_id, schedule.household_schedule_id, entries)
    return Schedule.from_entry(schedule.household_id, schedule.household_schedule_id, changed)


async def remove_entry(rest: PrimeRestClient, schedule: Schedule) -> None:
    """Deletes this one, and its group when nothing else is in it. Raises as
    `change_entry()`."""
    async with rest._schedule_lock:
        entries = await _group_of(rest, schedule)
        others = [one for one in entries if one["schedule_id"] != schedule.schedule_id]
        if others:
            await rest._put_schedules(
                schedule.household_id, schedule.household_schedule_id, others)
        else:
            await rest.delete_schedule(schedule.household_id, schedule.household_schedule_id)


async def add_entry(
    rest: PrimeRestClient, household_id: str, options: ScheduleOptions
) -> Schedule:
    """One more, in a group of its own, as the cloud has it then."""
    answer = await rest.create_schedules(household_id, [options])
    group = answer.get("household_schedule_id")
    try:
        listed = await rest.list_schedules(household_id)
    except RestError as err:
        raise RestError(
            f"The cloud took the schedule, and could not be read after it ({err}). Look with "
            "list_schedules() before you add it again.", status=err.status, reason=err.reason) from err
    for one in listed:
        if one.household_schedule_id == group:
            return one
    raise RestError(
        "The cloud took the schedule, and does not list it yet. Look with list_schedules() "
        "before you add it again.", raw_response=str(answer)[:300])


async def _group_of(rest: PrimeRestClient, schedule: Schedule) -> list[dict[str, Any]]:
    """The entries of its group, as they were sent, so that nothing this library does not know
    gets lost."""
    response = await rest.get_schedules(schedule.household_id)
    entries = next((
        group.schedules for group in response.household_schedules
        if group.household_schedule_id == schedule.household_schedule_id
    ), [])
    readable = [
        {"schedule_id": known.schedule_id, "options": dict(entry["options"])}
        for entry in entries
        if (known := HouseholdSchedule.from_json(entry)) and isinstance(entry.get("options"), dict)
    ]
    if schedule.schedule_id not in [
        one["schedule_id"] for one in readable if one["options"].get("deleted") is not True]:
        raise InvalidArgumentError(
            f"The schedule {schedule.name!r} is no longer there; read them again with "
            "list_schedules().")
    if len(readable) != len(entries):
        raise RestError(
            "The group of this schedule holds an entry that cannot be read, and sending "
            "the others back would delete it. Nothing was sent.",
            raw_response=str(entries)[:300])
    return readable
