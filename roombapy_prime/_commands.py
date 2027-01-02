"""What commands and settings send, and when a robot of either kind has done it."""
from __future__ import annotations

import asyncio
import contextlib
import re
import unicodedata
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import time
from typing import Any, get_type_hints

from ._tasks import end
from .errors import RoombaError, ErrorReason, CommandError, InvalidArgumentError, NotSupportedError
from .models import (
    BinEmptying,
    ClassicSettingsChanges,
    CommandParams,
    RobotState,
    ErrorText,
    FavoriteV1,
    MissionCommandType,
    MopWetness,
    PadWetnessParam,
    P2MapVersion,
    Region,
    RegionType,
    RobotActivity,
    RobotSettings,
    RoomMetadataEntry,
    RoutineCommand,
    PrimeSettingsChanges,
)
from .models._shape import _as_list
from .models.robot_settings import MOP_WETNESS_LEVELS, SETTING_CHOICES, SETTING_NAMES
from .models.shadow_state import OPEN_CYCLES

#: Whether the robot has done it, from the state before the command and the one now.
Done = Callable[[RobotState, RobotState], bool]

_AT_THE_DOCK = frozenset({
    RobotActivity.DOCKED, RobotActivity.EMPTYING_BIN, RobotActivity.WASHING_PAD,
    RobotActivity.DRYING_PAD, RobotActivity.REFILLING_TANK,
})


def _one_of(*activities: RobotActivity) -> Done:
    return lambda _before, now: now.activity in activities


PAUSED = _one_of(RobotActivity.PAUSED, RobotActivity.STOPPED)

#: The phase of a robot that was told to drive home.
_SENT_HOME = "hmUsrDock"

#: How long a robot that seems to have done it already may take to say otherwise.
_SETTLE = 3.0
#: How long the cloud may take to say whether the robot is online, after `wait`.
_ONLINE_ANSWER = 3.0


def _mission_is_open(state: RobotState) -> bool:
    status = state.clean_mission_status
    return status is not None and isinstance(status.cycle, str) and status.cycle in OPEN_CYCLES


def is_starting(state: RobotState) -> bool:
    """Whether a mission has been taken and the robot stands at the dock still. Classic
    robots with maps say so for half a second, without the time the mission began."""
    return (state.activity is RobotActivity.RECHARGING
            and state.clean_mission_status is not None
            and state.clean_mission_status.started_at is None)


async def once_it_drives(states: AsyncGenerator[RobotState, None]) -> RobotState:
    """The state now, or the next one when the robot is just starting."""
    async with contextlib.aclosing(states):
        state = await anext(states)
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(_SETTLE):
                while is_starting(state):
                    state = await anext(states)
    return state


def stopped(_before: RobotState, now: RobotState) -> bool:
    """Whether the mission is over. A robot also goes to its dock in the middle of one,
    to empty its bin or to wash the pad."""
    return now.activity is RobotActivity.STOPPED or (
        now.activity in _AT_THE_DOCK and not _mission_is_open(now))


def _sent_home(state: RobotState) -> bool:
    return (state.clean_mission_status is not None
            and state.clean_mission_status.phase == _SENT_HOME)


def resumed(_before: RobotState, now: RobotState) -> bool:
    """Whether the mission goes on. A robot can drive to the dock as part of it, but not
    when it was told to."""
    return now.activity is RobotActivity.CLEANING or (
        now.activity is RobotActivity.RETURNING and not _sent_home(now))


def docking(before: RobotState, now: RobotState) -> bool:
    """Whether the robot drives home or is there. In the middle of a mission it can be at
    the dock without the command, and goes on afterwards: then the mission has to end."""
    at_home = {RobotActivity.RETURNING, RobotActivity.RECHARGING, *_AT_THE_DOCK}
    if now.activity not in at_home:
        return False
    was_there_anyway = before.activity in at_home and _mission_is_open(before)
    return not was_there_anyway or _sent_home(now) or not _mission_is_open(now)


def has_begun(before: RobotState, now: RobotState) -> bool:
    """Whether a new mission runs. It can begin at the dock, for example by washing the
    pad. While an older one was open, a robot that cleans proves nothing: the number or
    the id of the mission has to change."""
    old, new = before.clean_mission_status, now.clean_mission_status
    comparable = False
    if old is not None and new is not None and _mission_is_open(now):
        for was, now_is in ((old.mission_id, new.mission_id), (old.n_missions, new.n_missions)):
            if was is not None and now_is is not None:
                comparable = True
                if was != now_is:
                    return True
    if comparable and _mission_is_open(before):
        return False
    return now.activity is RobotActivity.CLEANING and before.activity is not RobotActivity.CLEANING


def cleans_all(before: RobotState, now: RobotState) -> bool:
    """As `has_begun()`, for a start without rooms: a robot that is cleaning already has
    nothing left to do for it."""
    return has_begun(before, now) or (
        before.activity is RobotActivity.CLEANING and now.activity is RobotActivity.CLEANING)


#: When a robot has done a command, by the name of the method.
DONE: dict[str, Done] = {
    "start": cleans_all, "pause": PAUSED, "resume": resumed, "stop": stopped, "dock": docking}
#: Those that need a new mission.
_BEGINS = (has_begun, cleans_all)


def check_wait(wait: object) -> None:
    """Raise InvalidArgumentError for what is no number of seconds: after the command was
    sent it would be too late to say so."""
    if wait is None:
        return
    if isinstance(wait, bool) or not isinstance(wait, (int, float)) or not wait >= 0:
        raise InvalidArgumentError(f"wait takes seconds, such as wait=30, not {wait!r}")


async def asked(is_online: Callable[[], Awaitable[bool | None]]) -> bool | None:
    """Whether the robot is online, None when nobody says it in time."""
    with contextlib.suppress(RoombaError, TimeoutError):
        async with asyncio.timeout(_ONLINE_ANSWER):
            return await is_online()
    return None


async def send_and_wait(
    name: str, send: Callable[[], Awaitable[bool]],
    watch: Callable[[], AsyncGenerator[RobotState, None]],
    wait: float | None, done: Done,
    is_online: Callable[[], Awaitable[bool | None]] | None = None,
) -> RobotState | None:
    """Send a command, and with `wait` watch the state until the robot has done it.

    Listens first, so that a quick robot is not missed. `is_online` is for a robot whose
    last state can still be read when it is switched off. Raises CommandError, and
    InvalidArgumentError before anything is sent."""
    check_wait(wait)

    async def send_it() -> None:
        if not await send():
            raise CommandError(
                f"{name}() was not confirmed; the robot may not have got it. Check the "
                "connection before you send it again.",
                reason=ErrorReason.PUBLISH_NOT_DELIVERED,
            )

    if wait is None:
        await send_it()
        return None
    async with contextlib.aclosing(watch()) as states:
        before = await anext(states)
        await send_it()
        now = await _last_state(states, before, wait, done)
    it_did = done(before, now)
    if it_did and now is not before:
        return now
    # Nothing came from the robot itself: it may be switched off.
    online = await asked(is_online) if is_online is not None and now is before else None
    if it_did and online is not False:
        return now
    if online is False:
        raise CommandError(
            f"{name}() was sent, and the robot is offline. {_report(now)}",
            reason=ErrorReason.ROBOT_OFFLINE, state=now)
    why = f"did not do it within {wait:g} s"
    if done in _BEGINS and _mission_is_open(before) and _mission_is_open(now):
        why = ("is still busy with the mission from before; end that with stop() first, or go "
               "on with it with resume()")
    raise CommandError(
        f"{name}() was sent, and the robot {why}. {_report(now)}",
        reason=ErrorReason.ROBOT_DID_NOT_REACT, state=now)


async def _last_state(
    states: AsyncGenerator[RobotState, None], before: RobotState,
    wait: float, done: Done,
) -> RobotState:
    """The state with which the robot has done it, or the last one within `wait`.

    One that seems to have done it before the command was sent can still be about to
    leave that state, after a start() a moment ago. So it gets `_SETTLE` to say so. The
    same for one that has taken a mission and does not drive yet."""
    clock = asyncio.get_running_loop().time
    now, settled = before, clock() + (_SETTLE if done(before, before) else 0)
    coming: asyncio.Future[RobotState] | None = None
    try:
        async with asyncio.timeout(wait):
            while not done(before, now) or clock() < settled:
                coming = coming or asyncio.ensure_future(anext(states))
                await asyncio.wait(
                    {coming}, timeout=settled - clock() if done(before, now) else None)
                if coming.done():
                    was_starting = is_starting(now)
                    now, coming = coming.result(), None
                    if done in _BEGINS and is_starting(now) and not was_starting:
                        settled = clock() + _SETTLE
                    elif was_starting and not is_starting(now):
                        settled = clock()
    except TimeoutError:
        pass
    finally:
        if coming is not None:
            await end(coming)
    return now


def _report(state: RobotState) -> str:
    status = state.clean_mission_status
    not_ready, error = (
        (_named(status.not_ready, status.not_ready_text), _named(status.error, status.error_text))
        if status else ("", ""))
    return f"It reports: {state.activity or 'unknown'}" + "".join(
        f", {what}: {why}" for what, why in (("not ready", not_ready), ("error", error)) if why) + "."


def _named(number: int | None, text: ErrorText | None) -> str:
    """A number with iRobot's short name for it, where there is one; nothing for 0 and None."""
    if not number:
        return ""
    return f"{number} ({text.label})" if text else str(number)


def loosely(name: str | None) -> str | None:
    """A name as people mean it: capitals, spaces around it and the two ways to write an
    umlaut do not count."""
    if name is None:
        return None
    return " ".join(unicodedata.normalize("NFC", name).casefold().split())


def _meant(room: RoomMetadataEntry, wanted: str | RoomMetadataEntry) -> bool:
    if isinstance(wanted, str):
        return loosely(room.name) == loosely(wanted)
    # The name too: the same id on another map is another room. And the kind: room 5
    # and zone 5 can be on one map.
    return (
        # Some answers have the id as a number.
        str(room.room_id) == str(wanted.room_id)
        and wanted.name in (None, room.name)
        and wanted.region_type in (None, room.region_type)
    )


def _rooms_for(
    home: P2MapVersion, wanted: str | RoomMetadataEntry
) -> list[RoomMetadataEntry]:
    """The rooms that can be meant. One that is written just like that counts alone."""
    found = [room for room in home.rooms_metadata if _meant(room, wanted)]
    return [room for room in found if room.name == wanted] or found


def _shown(wanted: str | RoomMetadataEntry) -> str:
    return repr(wanted) if isinstance(wanted, str) else f"the room with the id {wanted.room_id!r}"


def room_on(home: P2MapVersion, wanted: str | RoomMetadataEntry) -> RoomMetadataEntry:
    """The one room or zone that is meant, on the map from `map_with()`. Raises
    InvalidArgumentError: a guess would clean another room, or the whole house."""
    found = _rooms_for(home, wanted)
    if len(found) != 1:
        raise InvalidArgumentError(
            f"{_shown(wanted)} is on this map {len(found)} times. Pass the entry "
            "from list_rooms() that you mean instead of the name."
        )
    return found[0]


def map_with(
    maps: Sequence[P2MapVersion], rooms: Sequence[str | RoomMetadataEntry]
) -> P2MapVersion:
    """The one map that has all these rooms. Raises InvalidArgumentError."""
    found = [home for home in maps if all(_rooms_for(home, wanted) for wanted in rooms)]
    if len(found) == 1:
        return found[0]
    if found:
        names = ", ".join(repr(home.name or home.p2map_id) for home in found)
        raise InvalidArgumentError(
            f"Several maps have these rooms: {names}. Pass the entries of "
            "list_rooms() that you mean instead of the names."
        )
    known = sorted({room.name for home in maps for room in home.rooms_metadata if room.name})
    missing = [one for one in rooms if not any(_rooms_for(home, one) for home in maps)]
    raise InvalidArgumentError(
        (f"No map of this robot has {' or '.join(map(_shown, missing))}. " if missing else
         "These rooms are on different maps; a robot cleans one map at a time. ")
        + f"The names it knows: {', '.join(map(repr, known)) or 'none'}.",
        reason=ErrorReason.ROOM_UNKNOWN if missing else None,
    )


def with_old_params(
    command: Mapping[str, Any], before: Iterable[Mapping[str, Any]], map_key: str
) -> dict[str, Any]:
    """The command, with each room that was cleaned before cleaned as it was then. `map_key`
    is the name of the map in both: the ids of rooms count for one map only."""
    def room(region: Mapping[str, Any]) -> tuple[str, str]:
        return str(region.get("region_id")), str(region.get("type") or RegionType.RID)

    old = {
        room(region): region["params"]
        for one in before if one.get(map_key) == command.get(map_key)
        for region in _as_list(one.get("regions"))
        if isinstance(region, dict) and region.get("params")
    }
    return {**command, "regions": [
        {**region, "params": old[room(region)]} if room(region) in old else region
        for region in command["regions"]]}


def with_new_params(
    command: Mapping[str, Any], params: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """The command for the same rooms, each cleaned as its `params` say. It has as many
    regions: they were read from it, or from one that was alike."""
    return {**command, "regions": [
        {**{key: value for key, value in region.items() if key != "params"},
         **({"params": how} if how else {})}
        for region, how in zip(command["regions"], params, strict=True)]}


def check_when(
    weekdays: Iterable[int] | None, start: time | None
) -> tuple[list[int] | None, time | None]:
    """The days in order, each once, and the time to the minute, as robots keep it. Raises
    InvalidArgumentError for one that is none, and for no days at all; None stays None."""
    days: list[int] | None = None
    if weekdays is not None:
        days = list(weekdays) if isinstance(weekdays, Iterable) else []
        # calendar.MONDAY is an int of its own from Python 3.12 on.
        if not days or any(
            isinstance(day, bool) or not isinstance(day, int) or not 0 <= day < 7 for day in days
        ):
            raise InvalidArgumentError(
                f"weekdays is a list of numbers from 0, Monday, to 6, Sunday; not {weekdays!r}")
        days = sorted(set(map(int, days)))
    if start is None:
        return days, None
    check_time("start", start)
    return days, time(start.hour, start.minute)


def check_new(weekdays: Iterable[int], start: time) -> tuple[list[int], time]:
    """As `check_when()`, for a schedule that needs both."""
    if weekdays is None or start is None:
        raise InvalidArgumentError("A new schedule needs weekdays and a start")
    days, at = check_when(weekdays, start)
    assert days is not None and at is not None
    return days, at


def check_time(name: str, value: object) -> None:
    if not isinstance(value, time) or value.tzinfo is not None:
        raise InvalidArgumentError(
            f"{name} is a datetime.time on the robot's clock, without a time zone; not {value!r}")


def room_command(
    blid: str, home: P2MapVersion, rooms: Sequence[str | RoomMetadataEntry],
    *, ordered: bool, params: Sequence[CommandParams | None],
) -> RoutineCommand:
    """The command for these rooms of one map. Raises InvalidArgumentError."""
    regions = []
    for wanted, how in zip(rooms, params, strict=True):
        room = room_on(home, wanted)
        if not room.room_id or not isinstance(room.region_type, RegionType):
            raise InvalidArgumentError(
                f"{room.name or room.room_id!r} has no id, or the map does not say whether it "
                "is a room or a zone. Build a RoutineCommand yourself if you know it."
            )
        regions.append(
            Region(region_id=str(room.room_id), region_type=room.region_type, params=how)
        )
    return RoutineCommand(
        command_type=MissionCommandType.START,
        asset_id=blid,
        map_id=home.p2map_id,
        ordered=int(ordered),
        regions=regions,
    )


def _names_regions(command: RoutineCommand) -> bool:
    """Whether each region is one that can be sent. What the cloud stored is not checked
    when it is read."""
    regions: Any = command.regions
    return isinstance(regions, list) and bool(regions) and all(
        isinstance(one, Region) or (isinstance(one, dict) and bool(one.get("region_id")))
        for one in regions)


def favorite_command(blid: str, favorite: FavoriteV1) -> RoutineCommand:
    """The stored command of a favorite. Raises InvalidArgumentError when there is not
    exactly one, when it is for another robot, and when it names places that cannot be
    sent: without them the robot would clean the whole house."""
    def refuse(why: str) -> InvalidArgumentError:
        return InvalidArgumentError(f"The favorite {favorite.name!r} {why}")

    if favorite.is_deleted:
        raise refuse("is deleted")
    if favorite.unreadable_commands:
        raise refuse("holds a command that could not be read; the rest would be half of it")
    if len(favorite.command_defs) != 1:
        raise refuse(
            f"holds {len(favorite.command_defs)} commands, and it is not known how the app "
            "runs those. Send the ones you want with send_routine_command_via_cmd_topic()."
        )
    command = favorite.command_defs[0]
    if not command.asset_id:
        raise refuse("does not say for which robot it is")
    if command.asset_id != blid:
        raise refuse("is for another robot")
    if command.regions is not None and not (_names_regions(command) or (
            command.regions == [] and command.clean_all)):
        raise refuse("names rooms in a form that cannot be sent")
    if not command.regions and (command.id_multipolys or command.spot_geometry):
        raise refuse("names a place in a form that no robot is known to take alone")
    if command.regions and not command.map_id:
        raise refuse("names rooms and not their map, and the robot would clean the whole house")
    return replace(command, asset_id=blid, favorite_id=favorite.favorite_id)


#: The key on the wire for each name in PrimeSettingsChanges whose value goes out as it is.
_SETTING_KEYS = {
    "audio_volume": "audio.volume",
    "child_lock": "childLock",
    "eco_charge": "ecoCharge",
    "map_upload_allowed": "mapUploadAllowed",
    "name": "name",
    "pad_drying_allowed": "padDryAllowed",
    "pad_drying_hours": "padDryDur",
    "pad_washing_allowed": "padWashAllowed",
    "pad_washing_minutes": "pwTimeInterval",
    "timezone": "timezone",
}
#: Yes or no here, 1 or 0 on the wire.
_SETTING_SWITCHES = {
    "boost_on_dirt": "dryDMode",
    "sanitize_next_mission": "sanitizationMode",
    "scrub": "swScrub",
}
#: Areas go out in tens of square feet. Each with the least that is one: below 10 the number for
#: the bin means something else.
_SETTING_AREAS = {
    "bin_emptying_square_feet": ("autoevacFreq", 100),
    "pad_washing_square_feet": ("pwAreaInterval", 10),
}


#: The least and the most. Within these a robot says itself what it takes: one was seen to dry
#: for 12 hours, which the app does not offer.
_SETTING_RANGES = {
    "audio_volume": (0, 100),
    "pad_drying_hours": (1, 24),
    "pad_washing_minutes": (1, 60),
}
#: "Europe/Berlin". Whether there is such a place only a robot says.
_TIMEZONE = re.compile(r"[A-Za-z_]+(/[A-Za-z0-9_+-]+)+|UTC|GMT")


_TAKES = {bool: "True or False", int: "a whole number", str: "a text"}


def check_choice(name: str, value: object, choices: Iterable[str]) -> None:
    """Raise InvalidArgumentError for a value that is none of these words."""
    if not isinstance(value, str) or value not in tuple(choices):
        *others, last = (repr(str(choice)) for choice in choices)
        raise InvalidArgumentError(f"{name} takes {', '.join(others)} or {last}, not {value!r}")


def check_switch(name: str, value: object) -> None:
    if not isinstance(value, bool):
        raise InvalidArgumentError(f"{name} takes True or False, not {value!r}")


def check_setting(name: str, value: object, changes: type) -> None:
    """Raise InvalidArgumentError for a value of another type than `changes` names: a robot
    can store it, report it back and do nothing with it."""
    if value is None:
        raise InvalidArgumentError(f"{name}=None is no value. For off use False or 0.")
    if name in SETTING_CHOICES:
        return check_choice(name, value, SETTING_CHOICES[name])
    if name == "mop_wetness":
        return check_choice(name, value, MopWetness)
    if name == "pad_wetness":
        if not isinstance(value, PadWetnessParam):
            raise InvalidArgumentError(
                f"pad_wetness takes a PadWetnessParam, not {value!r}. mop_wetness takes a word.")
        return None
    kind = get_type_hints(changes)[name]
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise InvalidArgumentError(
            f"{name} takes {_TAKES[kind]}, not {value!r}")
    if name in _SETTING_AREAS and isinstance(value, int):
        least = _SETTING_AREAS[name][1]
        if value < least or value % 10:
            raise InvalidArgumentError(
                f"{name} takes square feet in steps of 10, from {least} on; not {value!r}")
    if name in _SETTING_RANGES and isinstance(value, int):
        least, most = _SETTING_RANGES[name]
        if not least <= value <= most:
            raise InvalidArgumentError(f"{name} takes {least} to {most}, not {value!r}")
    if name == "timezone" and not _TIMEZONE.fullmatch(str(value)):
        raise InvalidArgumentError(f"timezone takes a name such as 'Europe/Berlin', not {value!r}")
    return None


def no_such_setting(name: str, changes: type, robot: str = "") -> InvalidArgumentError:
    """The error for a name that `change_settings()` does not know on this `robot`."""
    instead = " and ".join(
        one for one in SETTING_NAMES.get(name, ()) if one in changes.__annotations__)
    return InvalidArgumentError(
        f"{name!r} cannot be changed{robot}"
        + (f"; that is {instead} here." if instead else
           f". These can: {', '.join(sorted(changes.__annotations__))}."))


def _prime_wire(name: str, value: Any) -> dict[str, Any]:
    """One setting by its keys on the wire."""
    if name in SETTING_CHOICES:
        return dict(SETTING_CHOICES[name][value])
    if name in _SETTING_AREAS:
        return {_SETTING_AREAS[name][0]: value // 10}
    if name in _SETTING_SWITCHES:
        return {_SETTING_SWITCHES[name]: int(value)}
    if name == "mop_wetness":
        return {"padWetness.padPlate": MOP_WETNESS_LEVELS[value]}
    if name == "pad_wetness":
        if set(value.to_json()) != {"padPlate"}:
            raise InvalidArgumentError(
                "pad_wetness of a Prime robot takes PadWetnessParam(pad_plate=...) and no other pad")
        return {"padWetness.padPlate": value.pad_plate}
    return {_SETTING_KEYS[name]: value}


def settings_to_wire(changes: Mapping[str, Any]) -> dict[str, Any]:
    """The settings by their keys on the wire. Raises InvalidArgumentError, and
    NotSupportedError for one that only Classic robots have."""
    if not changes:
        raise InvalidArgumentError("No setting was given")
    desired: dict[str, Any] = {}
    for name, value in changes.items():
        if name == "schedules_on_hold":
            raise NotSupportedError(
                "A Prime robot ignores schedules_on_hold. Turn each schedule off with "
                "change_schedule(schedule, enabled=False)."
            )
        if name not in PrimeSettingsChanges.__annotations__:
            if name in ClassicSettingsChanges.__annotations__:
                raise NotSupportedError(f"{name} is a setting of Classic robots")
            raise no_such_setting(name, PrimeSettingsChanges)
        if name == "bin_emptying" and value == BinEmptying.BY_AREA:
            if "bin_emptying_square_feet" not in changes:
                raise InvalidArgumentError(
                    "bin_emptying=\"by_area\" needs bin_emptying_square_feet, which also goes alone")
            continue  # The area says it.
        check_setting(name, value, PrimeSettingsChanges)
        wire = _prime_wire(name, value)
        if desired.keys() & wire.keys():
            raise InvalidArgumentError(f"{name} and another setting here replace each other")
        desired |= wire
    return desired


def settings_not_in(settings: RobotSettings, changes: Mapping[str, Any]) -> list[str]:
    """The names whose new value the robot does not report yet."""
    missing = []
    for name, value in changes.items():
        now = getattr(settings, name)
        if name == "pad_wetness":
            now, value = now.pad_plate if now is not None else None, value.pad_plate
        if now != value:
            missing.append(name)
    return missing
