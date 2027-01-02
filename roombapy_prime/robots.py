"""What every robot of a home can, and what one that keeps maps can: the base classes of
`PrimeRobot` and of the Classic robots, without the way to the robot itself.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncGenerator, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, time
from enum import StrEnum
from typing import Any, Literal, TypeVar, Unpack, overload

from ._cleaning_options import modes_of
from ._commands import loosely
from ._redact import mask_id
from .auth import RobotCapabilities, RobotLoginEntry, is_classic_sku, is_prime_sku
from .errors import ErrorReason, InvalidArgumentError, NotSupportedError, RoombaError
from .models import (
    ClassicFavorite,
    ClassicMap,
    CleaningOptions,
    CommonSettingsChanges,
    RobotState,
    FavoriteV1,
    FloorPlan,
    MissionHistoryEntry,
    OperatingMode,
    P2MapData,
    RegionType,
    RobotPart,
    RobotSettings,
    Room as Room,
    RoomMetadataEntry,
    RoutineCommand,
    Schedule,
)
from .models.favorites import stored_command
from .models.rooms import read_cleaning
from .rest import ClassicRestClient, PrimeRestClient

_LOGGER = logging.getLogger(__name__)

#: The robots of the account by id, as the newest login lists them.
Listed = Callable[[], Mapping[str, RobotLoginEntry]]


class RobotKind(StrEnum):
    """What kind of robot it is, as a text that can be stored and compared."""

    PRIME = "prime"
    #: A Classic robot that keeps maps of rooms.
    CLASSIC_SMART = "classic_smart"
    #: A Classic robot that forgets its map after each mission.
    CLASSIC_EPHEMERAL = "classic_ephemeral"
    #: A model that this library does not know.
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class RobotMap:
    """A map of a robot with its rooms, in the same form for both kinds.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#list-maps-and-rooms"""

    map_id: str
    #: None when it was never named in the app.
    name: str | None
    rooms: list[Room]
    zones: list[Room]
    #: The one to read the floor plan with: the last that the user's edits made, where the
    #: cloud names one. None for a map that is not ready.
    version: str | None
    #: The map as the account has it, with more than both kinds have in common.
    stored: P2MapData | ClassicMap = field(repr=False, compare=False)


@dataclass(frozen=True)
class Favorite:
    """A favorite of the app that is for one robot."""

    favorite_id: str
    name: str | None
    #: Not shown in the app. None when the cloud does not say.
    is_hidden: bool | None
    #: Everything the account has about it: a FavoriteV1 for a Prime robot.
    stored: FavoriteV1 | ClassicFavorite = field(repr=False)
    #: The rooms and zones it cleans. None when it names none: see `cleans_all`.
    rooms: list[Room] | None = None
    #: How it cleans each of the `rooms`, in the same order.
    options: list[CleaningOptions] = field(default_factory=list)
    #: Whether it cleans the whole house. None when this library cannot read what it cleans.
    cleans_all: bool | None = None


_Cleans = TypeVar("_Cleans", Schedule, Favorite)
#: How long a schedule, which a Classic robot has itself, waits for names from the cloud.
_NAMES_TIMEOUT = 10.0


class Robot:
    """One robot, with what all of them can. Get it from `home.robot()` or `home.robots`;
    how this class is built is not part of the stable API.

    Each robot is a `PrimeRobot`, a `ClassicSmartRobot` or a `ClassicEphemeralRobot`; only
    one of an unknown model is a plain `Robot`, and cannot be read or controlled. State
    and commands work where `can_control` is True, and raise NotSupportedError elsewhere:
    for a Prime robot at once, for a Classic robot after `use_local()`. A robot of a home
    connects at the first such call and stays connected until the home is closed."""

    #: Its id at iRobot. Do not log it as a whole.
    blid: str
    #: One of the four kinds, as a text.
    kind: RobotKind = RobotKind.UNKNOWN

    def __init__(
        self, blid: str, *, listed: Listed | None = None, entry: RobotLoginEntry | None = None
    ) -> None:
        """`listed` has the robots of the account; `entry` is for one that it does not have."""
        self.blid = blid
        self._listed = listed
        self._own_entry = entry
        self._last_listed: RobotLoginEntry | None = None
        self._closed = False
        #: The name in the login, and another one that the robot has told since.
        self._renamed: tuple[str | None, str] | None = None
        #: Tells the home that the way to the robot is another one.
        self._way_changed: Callable[[], None] = lambda: None

    def __repr__(self) -> str:
        named = repr(self._given_name) if self._given_name else "without a name"
        return f"<{type(self).__name__} {named} {self.sku} {mask_id(self.blid)}>"

    @property
    def _entry(self) -> RobotLoginEntry:
        listed = self._listed().get(self.blid) if self._listed is not None else None
        # A robot that has left the account keeps its name for whoever still holds it.
        self._last_listed = listed or self._last_listed
        return listed or self._own_entry or self._last_listed or RobotLoginEntry()

    @property
    def _given_name(self) -> str | None:
        listed = self._entry.name
        if self._renamed is not None and self._renamed[0] == listed:
            return self._renamed[1]
        return listed

    def _told(self, settings: RobotSettings) -> RobotSettings:
        """Take the name from the settings of the robot: the login can be older."""
        if isinstance(settings.name, str) and settings.name:
            self._renamed = (self._entry.name, settings.name)
        return settings

    @property
    def _label(self) -> str:
        """The name for messages, which end up in logs: never the whole id."""
        return repr(self._given_name) if self._given_name else mask_id(self.blid)

    def _source(self) -> object | None:
        """What the state comes from, None without one."""
        return None

    @property
    def on_account(self) -> bool:
        """Whether the account of the home has this robot. History, parts and rooms come
        from there; for a robot that is only known locally they raise NotSupportedError."""
        return self._listed is not None and self.blid in self._listed()

    @property
    def name(self) -> str:
        """As in the app; the id for a robot without a name. After a change it is the new one
        as soon as the settings are read, and after the next login."""
        return self._given_name or self.blid

    @property
    def sku(self) -> str | None:
        """The model, such as "G185020"."""
        return self._entry.sku

    @property
    def software_version(self) -> str | None:
        """The software of the robot, as the newest login or the robot itself has said it."""
        said = self._entry.software_version
        return said if isinstance(said, str) else None

    @property
    def supported_modes(self) -> list[OperatingMode] | None:
        """What `CleaningOptions(mode=...)` can be for it. None when the robot does not say:
        an older one that only vacuums, for example."""
        return modes_of(self._able)

    @property
    def _able(self) -> object:
        """`cap.oMode`, the sum of all modes it has."""
        return self._entry.cap.o_mode if self._entry.cap is not None else None

    @property
    def can_control(self) -> bool:
        """Whether this robot's state and commands work here."""
        return self.connection is not None

    @property
    def connection(self) -> Literal["local", "cloud"] | None:
        """The way state and commands take, None where there is none."""
        return None

    @property
    def has_cloud_data(self) -> bool:
        """Whether what iRobot's cloud keeps can be read here: past missions, parts, favorites,
        maps and the rooms to clean. It comes from the account: False for a robot that is only known locally, and for an unknown model."""
        return False

    def _not_supported(self, what: str) -> NotSupportedError:
        return NotSupportedError(
            f"{what} does not work for {self._label} ({self.sku}), a robot of the kind "
            f"{self.kind}"
        )

    def _need_account(self, what: str) -> None:
        if not self.on_account:
            raise NotSupportedError(
                f"{what} reads iRobot's cloud, and {self._label} is not on an account of this "
                "home: open the home with the account it is registered to")

    def _cloud(self, what: str) -> ClassicRestClient | PrimeRestClient:
        """The client for what iRobot's cloud keeps about this robot."""
        raise self._not_supported(what)

    # --- from the cloud ---------------------------------------------------

    async def list_missions(
        self, *, limit: int | None = None, before: datetime | int | None = None,
        include_cancelled: bool = False,
    ) -> list[MissionHistoryEntry]:
        """The past missions, newest first. `before` is the `started_at` of one: only
        older ones come back. Raises RestError, AuthError, and NotSupportedError without
        `on_account`."""
        return await self._cloud("list_missions()").list_missions(
            self.blid, limit=limit, before=before, include_cancelled=include_cancelled)

    async def list_parts(self) -> list[RobotPart]:
        """Its parts, and how worn each is. Raises as `list_missions()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/parts.md#read-the-counters"""
        return (await self._cloud("list_parts()").get_robot_parts(self.blid)).parts

    async def list_favorites(self) -> list[Favorite]:
        """The favorites of the app that are for this robot. Raises as `list_missions()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md#list-favorites"""
        stored = await self._cloud("list_favorites()").list_favorites()
        return await self._with_room_names(
            [one for favorite in stored if (one := _favorite_for(self.blid, favorite))])

    async def _with_room_names(self, found: list[_Cleans]) -> list[_Cleans]:
        """The same with the rooms as `list_rooms()` has them. Only the ids are stored with a
        cleaning. Without names when the account is not there to ask."""
        return found

    # --- the robot itself -------------------------------------------------

    async def _close(self) -> None:
        """End the connection for good."""
        self._closed = True

    async def get_current_state(self) -> RobotState:
        """Battery, dock and what the robot is doing. Raises ShadowError, and AuthError when
        a login has to be renewed and is not."""
        raise self._not_supported("get_current_state()")

    async def watch_current_state(self) -> AsyncGenerator[RobotState, None]:
        """The state: as it is now, and again whenever something in it changes."""
        raise self._not_supported("watch_current_state()")
        yield  # Makes this a generator, as the real ones are; so do those below.

    async def _states(self) -> AsyncGenerator[RobotState | RoombaError, None]:
        """As `watch_current_state()`, and the error while nothing can arrive."""
        async with contextlib.aclosing(self.watch_current_state()) as states:
            async for state in states:
                yield state

    async def get_current_settings(self) -> RobotSettings:
        """The settings of the robot; None for one that it does not have. Raises
        as `get_current_state()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#read-the-settings"""
        raise self._not_supported("get_current_settings()")

    async def watch_current_settings(self) -> AsyncGenerator[RobotSettings, None]:
        """The settings: as they are now, and again whenever one changes, also from the
        app."""
        raise self._not_supported("watch_current_settings()")
        yield

    @overload
    async def change_settings(
        self, *, wait: None = None, **changes: Unpack[CommonSettingsChanges]
    ) -> None: ...

    @overload
    async def change_settings(
        self, *, wait: float, **changes: Unpack[CommonSettingsChanges]
    ) -> RobotSettings: ...

    async def change_settings(
        self, *, wait: float | None = None, **changes: Unpack[CommonSettingsChanges]
    ) -> RobotSettings | None:
        """Changes settings, by their names in RobotSettings: `change_settings(eco_charge=True)`.
        `PrimeRobot` and `ClassicRobot` take more than these. Several go out together.

        Without `wait` the call ends when the change was taken. `wait=10` waits up to 10
        seconds until the robot reports the new values, and returns its settings.

        Raises InvalidArgumentError and sends nothing for a name that cannot be changed and
        for a value of another type or None, CommandError when the robot did not report the change in time, and
        ShadowError.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#change-a-setting"""
        raise self._not_supported("change_settings()")

    async def list_schedules(self) -> list[Schedule]:
        """The cleanings planned for this robot, also those that are off. They come from the
        account for a Prime robot, from the robot itself for a Classic one. The 600 and 900
        series forget a day that is off, so it is not listed.

        Raises ShadowError or RestError, and NotSupportedError for a robot that has none of
        its own.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#read-the-schedule"""
        raise self._not_supported("list_schedules()")

    async def add_schedule(
        self, weekdays: Iterable[int], start: time, *, name: str | None = None,
        enabled: bool = True,
    ) -> Schedule:
        """Plans a cleaning of the whole house for every week: `add_schedule([0, 3], time(9, 30))`
        is each Monday and Thursday, on the robot's clock. Returns it as the account or the
        robot has it. Only a Prime robot keeps a name.

        Raises InvalidArgumentError and sends nothing when the robot has no place for it, and
        NotSupportedError for what it cannot keep: a Prime robot needs `rooms`. CommandError
        when a Classic robot did not store it. Otherwise as `list_schedules()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#add-or-delete-a-schedule"""
        raise self._not_supported("add_schedule()")

    async def change_schedule(
        self, schedule: Schedule, *, weekdays: Iterable[int] | None = None,
        start: time | None = None, name: str | None = None, enabled: bool | None = None,
    ) -> Schedule:
        """Turns one of `list_schedules()` on or off with `enabled`, or gives it other days,
        another time or another name; what is not given stays. Returns it as it is then.
        Raises as `add_schedule()`, and InvalidArgumentError when it is not there any more.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#change-a-schedule"""
        raise self._not_supported("change_schedule()")

    async def remove_schedule(self, schedule: Schedule) -> None:
        """Deletes one of `list_schedules()`, and no other. Raises as
        `change_schedule()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#add-or-delete-a-schedule"""
        raise self._not_supported("remove_schedule()")

    def _check_schedule(self, schedule: object, *ids: str | None) -> None:
        if not isinstance(schedule, Schedule):
            raise InvalidArgumentError(
                f"A schedule is an entry of list_schedules(), not a {type(schedule).__name__}")
        if schedule.robot_id not in ids:
            raise InvalidArgumentError(
                f"This schedule is not one of {self._label}; take it from its list_schedules()")

    async def is_online(self) -> bool | None:
        """Whether the robot can be reached: a Prime robot by iRobot's cloud, a Classic
        robot at its address. None when the cloud does not know. Raises
        as `get_current_state()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#know-whether-it-is-online"""
        raise self._not_supported("is_online()")

    async def watch_online(self) -> AsyncGenerator[bool | None, None]:
        """`is_online()`: as it is now, and again whenever it changes."""
        raise self._not_supported("watch_online()")
        yield

    @overload
    async def start(self, *, wait: None = None) -> None: ...

    @overload
    async def start(self, *, wait: float) -> RobotState: ...

    async def start(self, *, wait: float | None = None) -> RobotState | None:
        """Cleans the whole house. Without `wait` the call ends when the command was
        taken; `wait=60` waits after that up to a minute until the robot does it, and
        returns its state; a robot that cleans already goes on, and has done it. Raises
        CommandError when it does not. A Prime robot that is offline takes a command without an
        error, and only `wait` shows it. With `wait` the state is
        read first, and nothing is sent when that fails (ShadowError).
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#know-whether-it-worked"""
        return await self._do("start", wait)

    @overload
    async def pause(self, *, wait: None = None) -> None: ...

    @overload
    async def pause(self, *, wait: float) -> RobotState: ...

    async def pause(self, *, wait: float | None = None) -> RobotState | None:
        """Pauses the robot where it is. `wait` as in `start()`."""
        return await self._do("pause", wait)

    @overload
    async def resume(self, *, wait: None = None) -> None: ...

    @overload
    async def resume(self, *, wait: float) -> RobotState: ...

    async def resume(self, *, wait: float | None = None) -> RobotState | None:
        """Makes a paused robot go on. `wait` as in `start()`."""
        return await self._do("resume", wait)

    @overload
    async def stop(self, *, wait: None = None) -> None: ...

    @overload
    async def stop(self, *, wait: float) -> RobotState: ...

    async def stop(self, *, wait: float | None = None) -> RobotState | None:
        """Ends the mission; the robot stays where it is. `wait` as in `start()`."""
        return await self._do("stop", wait)

    @overload
    async def dock(self, *, wait: None = None) -> None: ...

    @overload
    async def dock(self, *, wait: float) -> RobotState: ...

    async def dock(self, *, wait: float | None = None) -> RobotState | None:
        """Sends the robot to its dock. `wait` as in `start()`. A Classic robot that
        cleans is paused first, which can take ten seconds more."""
        return await self._do("dock", wait)

    async def _do(self, command: str, wait: float | None) -> RobotState | None:
        raise self._not_supported(f"{command}()")

    @overload
    async def run_favorite(self, favorite: str | Favorite, *, wait: None = None) -> None: ...

    @overload
    async def run_favorite(
        self, favorite: str | Favorite, *, wait: float) -> RobotState: ...

    async def run_favorite(
        self, favorite: str | Favorite, *, wait: float | None = None
    ) -> RobotState | None:
        """Runs a favorite: one of `list_favorites()`, or its name or id. The robot starts to
        clean. `wait` and errors as in `start()`.

        Raises InvalidArgumentError and sends nothing when it is in doubt which one is meant
        or what it cleans, and RestError when the account cannot be read.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#run-a-favorite"""
        raise self._not_supported("run_favorite()")

    async def _favorite_named(self, wanted: str) -> Favorite:
        known = await self.list_favorites()
        found = (
            [one for one in known if one.favorite_id == wanted]
            or [one for one in known if one.name == wanted]
            or [one for one in known if loosely(one.name) == loosely(wanted)]
        )
        if len(found) == 1:
            return found[0]
        if found:
            raise InvalidArgumentError(
                f"{len(found)} favorites of {self._label} are called {wanted!r}. Pass the entry "
                "of list_favorites() that you mean.")
        names = ", ".join(sorted(repr(one.name) for one in known if one.name)) or "none"
        raise InvalidArgumentError(
            f"{self._label} has no favorite {wanted!r}. It has: {names}.",
            reason=ErrorReason.FAVORITE_UNKNOWN)

    async def find(self) -> None:
        """Makes the robot chime."""
        raise self._not_supported("find()")


class SmartRobot(Robot):
    """A robot that keeps maps and can be sent to a room: every Prime robot, and a Classic
    robot with Smart Maps."""

    async def list_rooms(self) -> list[Room]:
        """The rooms and zones of all its maps; empty while it has no map. Raises as
        `list_missions()`."""
        return [
            room for one in await self._maps("list_rooms()") for room in (*one.rooms, *one.zones)]

    async def list_maps(self) -> list[RobotMap]:
        """Its maps, each with its rooms and zones; empty while it has none. Raises as
        `list_missions()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#list-maps-and-rooms"""
        return await self._maps("list_maps()")

    async def get_floor_plan(self, robot_map: RobotMap) -> FloorPlan:
        """The outlines of the rooms of one of `list_maps()`, in metres: x to the right, y
        upwards. Raises RestError, also when the cloud has none for this map, and
        InvalidArgumentError for a map without a version.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#read-the-floor-plan"""
        raise self._not_supported("get_floor_plan()")

    async def _with_room_names(self, found: list[_Cleans]) -> list[_Cleans]:
        if all(room.name for one in found for room in one.rooms or []):
            return found
        try:
            async with asyncio.timeout(_NAMES_TIMEOUT):
                listed = await self.list_rooms()
        except (RoombaError, TimeoutError) as err:
            _LOGGER.debug("roombapy-prime: no names for the rooms of %s: %s", self._label, err)
            return found
        known = {(room.map_id, room.room_id, room.is_zone): room for room in listed}
        return [
            one if one.rooms is None else replace(one, rooms=[
                known.get((room.map_id, room.room_id, room.is_zone), room) for room in one.rooms])
            for one in found]

    @staticmethod
    def _named(plan: FloorPlan, one: RobotMap) -> FloorPlan:
        """A plan can come without names that the list of the rooms has."""
        names = {room.room_id: room.name for room in one.rooms}
        return replace(plan, rooms=[
            replace(room, name=room.name or names.get(room.room_id)) for room in plan.rooms])

    def _plan_of(self, one: object) -> tuple[str, str]:
        if not isinstance(one, RobotMap):
            raise InvalidArgumentError(
                f"A map is an entry of list_maps(), not a {type(one).__name__}")
        if not one.version:
            raise InvalidArgumentError("This map has no version yet, so there is nothing to draw")
        return one.map_id, one.version

    async def _maps(self, name: str) -> list[RobotMap]:
        raise self._not_supported(name)

    @overload
    async def clean_rooms(
        self, rooms: Sequence[str | Room], *, ordered: bool = False, wait: None = None,
        options: CleaningOptions | Sequence[CleaningOptions | None] | None = None,
    ) -> None: ...

    @overload
    async def clean_rooms(
        self, rooms: Sequence[str | Room], *, ordered: bool = False, wait: float,
        options: CleaningOptions | Sequence[CleaningOptions | None] | None = None,
    ) -> RobotState: ...

    async def clean_rooms(
        self, rooms: Sequence[str | Room], *, ordered: bool = False, wait: float | None = None,
        options: CleaningOptions | Sequence[CleaningOptions | None] | None = None,
    ) -> RobotState | None:
        """Cleans these rooms or zones, and no others: names as in the app, or entries of
        `list_rooms()`. `ordered=True` keeps this order. `options` says how to clean: one for
        all, or a list with one for each room; without it the robot decides. `wait` as in
        `start()`.

        Raises InvalidArgumentError and sends nothing when a room is in doubt or `options` has
        something that this robot does not take, and NotSupportedError for a cleaning mode
        that it does not have; whether a Prime robot has it is not checked yet.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#choose-how-to-clean"""
        raise self._not_supported("clean_rooms()")

    async def add_schedule(
        self, weekdays: Iterable[int], start: time, *, name: str | None = None,
        enabled: bool = True, rooms: Sequence[str | Room] | None = None, ordered: bool = False,
        options: CleaningOptions | Sequence[CleaningOptions | None] | None = None,
    ) -> Schedule:
        """Plans a cleaning for every week: `add_schedule([0, 3], time(9, 30), rooms=["Hall"])`
        is each Monday and Thursday, on the robot's clock. `rooms`, `ordered` and `options` as in
        `clean_rooms()`; without `rooms` the whole house, which only a Classic robot can keep.
        Returns it as the account or the robot has it. Only a Prime robot keeps a `name`.

        Raises InvalidArgumentError and sends nothing when the robot has no place for it, and
        NotSupportedError for what it cannot keep. Otherwise as `clean_rooms()`, and
        CommandError when a Classic robot did not store it.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#add-or-delete-a-schedule"""
        raise self._not_supported("add_schedule()")

    async def change_schedule(
        self, schedule: Schedule, *, weekdays: Iterable[int] | None = None,
        start: time | None = None, name: str | None = None, enabled: bool | None = None,
        rooms: Sequence[str | Room] | None = None, ordered: bool = False,
        options: CleaningOptions | Sequence[CleaningOptions | None] | None = None,
    ) -> Schedule:
        """Turns one of `list_schedules()` on or off with `enabled`, or gives it other days,
        another time, another name or other rooms; what is not given stays. `options` alone
        cleans the rooms that it has in another way; with `rooms` and without `options` a room
        that was in it is cleaned as before. `ordered` belongs to `rooms`. Returns it as it is then. Raises
        as `add_schedule()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#change-a-schedule"""
        raise self._not_supported("change_schedule()")


def check_enabled(enabled: object) -> None:
    if not isinstance(enabled, bool):
        raise InvalidArgumentError(f"enabled is True or False, not {enabled!r}")


def check_rooms(rooms: object, ordered: bool, options: object, schedule: Schedule | None = None) -> None:
    """`ordered` and `options` without `rooms` would be lost without a word. A `schedule` can
    have rooms of its own for the options."""
    if rooms is None and (ordered or (
            options is not None and not (schedule is not None and schedule.rooms))):
        raise InvalidArgumentError("ordered and options say how to clean rooms; pass rooms too")


def check_change(*changes: object) -> None:
    if all(one is None for one in changes):
        raise InvalidArgumentError("Say what to change: enabled, weekdays, start, name, rooms or options")


def _favorite_for(blid: str, stored: FavoriteV1 | ClassicFavorite) -> Favorite | None:
    """None for one that is deleted, for other robots, or that does not say for which."""
    robots = [one.asset_id for one in stored.command_defs] if isinstance(
        stored, FavoriteV1) else [one.robot_id for one in stored.commands]
    if stored.is_deleted or not stored.favorite_id or blid not in robots:
        return None
    if isinstance(stored, FavoriteV1):
        commands = [_sent(one) for one in stored.command_defs] + [None] * stored.unreadable_commands
    else:
        commands = [stored_command(one) for one in stored.raw.get("commanddefs") or []]
    return Favorite(
        favorite_id=stored.favorite_id, name=stored.name, is_hidden=stored.is_hidden, stored=stored,
        **read_cleaning(commands, prime=isinstance(stored, FavoriteV1))._asdict())


def _sent(command: RoutineCommand) -> dict[str, Any] | None:
    """None for a command that names a room without an id."""
    try:
        return command.to_json()
    except ValueError:
        return None


def as_entries(rooms: Sequence[str | Room]) -> list[str | RoomMetadataEntry]:
    """Raises InvalidArgumentError for what is no room."""
    for room in rooms:
        if not isinstance(room, (str, Room)):
            raise InvalidArgumentError(
                f"A room is a name or an entry of list_rooms(), not a {type(room).__name__}")
    return [
        room if isinstance(room, str) else RoomMetadataEntry(
            room_id=room.room_id, name=room.name,
            region_type=RegionType.ZID if room.is_zone else RegionType.RID,
        )
        for room in rooms
    ]


def one_map_of(rooms: Sequence[str | Room]) -> str | None:
    """The map all these rooms are on, None when only names were given. Raises
    InvalidArgumentError for rooms of several maps."""
    if isinstance(rooms, str) or not isinstance(rooms, Sequence):
        what = "one text" if isinstance(rooms, str) else repr(rooms)
        raise InvalidArgumentError(f"rooms is a list of rooms, not {what}")
    maps = {room.map_id for room in rooms if isinstance(room, Room)}
    if len(maps) > 1:
        raise InvalidArgumentError("These rooms are on different maps; a robot cleans one at a time")
    return next(iter(maps), None)


def need_map(maps: Sequence[object], rooms: Sequence[str | Room]) -> None:
    """Raise InvalidArgumentError when the map of these rooms is not one of this robot."""
    named = next((room for room in rooms if isinstance(room, Room)), None)
    if named is not None and not maps:
        raise InvalidArgumentError(
            f"This robot has no map {named.map_name or named.map_id!r}: the rooms are those of "
            "another robot, or the map is gone. Take them from list_rooms() of this one.",
            reason=ErrorReason.ROOM_UNKNOWN)


#: First letters of Classic models that keep no map, for a robot that does not say: seen
#: on a 980, a 600 and a Combo Essential; the Vac Essential and the e series from iRobot's
#: descriptions. Any other counts as one with maps: without one it has just no rooms.
_NO_MAPS = ("R", "Y", "Q", "E")


def kind_of(entry: RobotLoginEntry) -> RobotKind:
    """By what the robot can do, not by whether it has a map now: an object cannot change
    its kind when the first map is learned."""
    if is_prime_sku(entry.sku):
        return RobotKind.PRIME
    return classic_kind_of(entry) if is_classic_sku(entry.sku) else RobotKind.UNKNOWN


def classic_kind_of(entry: RobotLoginEntry) -> RobotKind:
    """The kind of a robot that is known to be a Classic one."""
    if entry.cap is None or entry.cap == RobotCapabilities():
        smart = not (entry.sku or "").upper().startswith(_NO_MAPS)
    else:
        smart = isinstance(entry.cap.room_maps, int) and entry.cap.room_maps > 0
    return RobotKind.CLASSIC_SMART if smart else RobotKind.CLASSIC_EPHEMERAL
