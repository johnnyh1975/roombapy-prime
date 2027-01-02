"""A Classic robot: history and parts from the cloud, state and commands on the local
network, through roombapy.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md#control-a-classic-robot
"""
from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable, Sequence
from datetime import time
from functools import partial
from typing import TYPE_CHECKING, Any, Literal, Unpack, overload

from . import _classic_schedule
from ._classic_local import (
    ClassicLocal,
    as_prime_map,
    check_address,
    classic_favorite_start,
    classic_room_start,
    need_roombapy,
    with_version,
)
from ._cleaning_options import options_by_room
from ._commands import (
    DONE,
    PAUSED,
    Done,
    check_wait,
    check_new,
    check_when,
    has_begun,
    map_with,
    once_it_drives,
    send_and_wait,
    stopped,
)
from .auth import RobotLoginEntry, is_prime_sku
from .errors import (
    ErrorReason,
    CommandError,
    InvalidArgumentError,
    NotSupportedError,
)
from .models import (
    ClassicFavorite,
    ClassicMap,
    ClassicRoom,
    ClassicSettingsChanges,
    CleaningOptions,
    RobotState,
    FloorPlan,
    RobotActivity,
    RobotSettings,
    Schedule,
)
from .mqtt_client import closed_error
from .rest import ClassicRestClient
from .robots import (
    Favorite,
    Listed,
    Robot,
    RobotKind,
    RobotMap,
    Room,
    SmartRobot,
    as_entries,
    check_change,
    check_enabled,
    check_rooms,
    classic_kind_of,
    need_map,
    one_map_of,
)

if TYPE_CHECKING:
    from roombapy import RoombaClient

#: How long a Classic robot may take to pause before it is stopped and sent home.
_PAUSE_TIMEOUT = 10.0


class ClassicRobot(Robot):
    """A Classic robot: history and parts from the cloud, state and commands on the local
    network. It is always a `ClassicSmartRobot` or a `ClassicEphemeralRobot`."""

    def __init__(
        self, blid: str, *, listed: Listed | None = None, entry: RobotLoginEntry | None = None,
        rest: Callable[[], ClassicRestClient] | None = None,
    ) -> None:
        super().__init__(blid, listed=listed, entry=entry)
        self._rest = rest
        self._local: ClassicLocal | None = None
        self._switching = asyncio.Lock()
        #: The one that is just asked who it is.
        self._tried: ClassicLocal | None = None

    def _source(self) -> object | None:
        return self._local

    @property
    def connection(self) -> Literal["local", "cloud"] | None:
        return "local" if self._local is not None else None

    @property
    def has_cloud_data(self) -> bool:
        return self._rest is not None and self.on_account

    def _cloud(self, what: str) -> ClassicRestClient:
        if self._closed:
            raise closed_error("This home")
        self._need_account(what)
        if self._rest is None:
            raise self._not_supported(what)
        return self._rest()

    def _way(self, what: str) -> ClassicLocal:
        if self._closed:
            raise closed_error("This home")
        if self._local is None:
            raise NotSupportedError(
                f"{what} needs the address of {self._label}, a Classic robot: call "
                "home.discover_local() or use_local() first")
        return self._local

    @overload
    async def use_local(self, address: str) -> None: ...

    @overload
    async def use_local(self, *, client: RoombaClient) -> None: ...

    async def use_local(
        self, address: str = "", *, client: RoombaClient | None = None
    ) -> None:
        """Control it on the local network, without the cloud, at this address. Or with a
        RoombaClient that you connect and disconnect yourself: a robot takes only one
        local connection at a time. Sends nothing yet. Call it again for a new address.

        Raises InvalidArgumentError when its local password is not known, and ImportError
        without the extra `roombapy-prime[local]`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md#control-a-classic-robot"""
        password = self._entry.password
        local = local_way(address, self.blid, password or "", client)
        if client is not None and client.blid != self.blid:
            raise InvalidArgumentError(f"This RoombaClient is not the one of {self._label}")
        if client is None and not password:
            raise InvalidArgumentError(
                f"No local password is known for {self._label}: give it with "
                "home.add_local(address, blid=..., password=...)")
        await self._control(local)

    async def _found_at(self, address: str) -> None:
        """Takes the address where it answered, unless it is controlled already."""
        if self._local is None or not self._local.stays_at(
                address, self._entry.password or ""):
            await self.use_local(address)

    def _take(self, local: ClassicLocal | None) -> None:
        self._local = local
        self._way_changed()

    async def _control(self, local: ClassicLocal, *, ask: bool = False) -> dict[str, Any]:
        """Takes the new way instead of the old one, with `ask` only when the robot
        answers there; what it says about itself comes back."""
        async with self._switching:
            if self._closed:
                raise closed_error("This home")
            old, self._tried = self._local, local
            try:
                # The old connection first: a robot takes only one.
                self._take(None)
                if old is not None:
                    await old.close()
                said = await who(local) if ask else {}
            except BaseException:
                await local.close()
                if old is not None and not self._closed:
                    self._take(old.again())
                raise
            finally:
                self._tried = None
            self._take(local)
            return said

    async def _close(self) -> None:
        self._closed = True
        if self._tried is not None:
            await self._tried.close()
        async with self._switching:
            local, self._local = self._local, None
            if local is not None:
                await local.close()

    async def get_current_state(self) -> RobotState:
        async with contextlib.aclosing(self._way("get_current_state()").watch()) as states:
            return await anext(states)

    async def watch_current_state(self) -> AsyncGenerator[RobotState, None]:
        async with contextlib.aclosing(self._way("watch_current_state()").watch()) as states:
            async for state in states:
                yield state

    async def get_current_settings(self) -> RobotSettings:
        return await self._way("get_current_settings()").settings()

    async def watch_current_settings(self) -> AsyncGenerator[RobotSettings, None]:
        way = self._way("watch_current_settings()")
        async with contextlib.aclosing(way.watch_settings()) as reports:
            async for settings in reports:
                yield settings

    @overload
    async def change_settings(
        self, *, wait: None = None, **changes: Unpack[ClassicSettingsChanges]
    ) -> None: ...

    @overload
    async def change_settings(
        self, *, wait: float, **changes: Unpack[ClassicSettingsChanges]
    ) -> RobotSettings: ...

    async def change_settings(
        self, *, wait: float | None = None, **changes: Unpack[ClassicSettingsChanges]
    ) -> RobotSettings | None:
        """Changes settings, by their names in RobotSettings: `change_settings(passes="two")`.
        Several go out together.

        Without `wait` the call ends when the change went out. `wait=10` waits up to 10
        seconds until the robot reports the new values, and returns its settings. A robot
        can drop a change without a word: only `wait` shows it.

        Raises InvalidArgumentError and sends nothing for a name that cannot be changed and
        for None, NotSupportedError for a setting that this robot does not report,
        CommandError when it did not report the change in time, and ShadowError.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#settings-of-a-classic-robot"""
        check_wait(wait)
        return await self._way("change_settings()").change_settings(changes, wait)

    async def list_schedules(self) -> list[Schedule]:
        return await self._with_room_names(await self._way("list_schedules()").schedules())

    async def add_schedule(
        self, weekdays: Iterable[int], start: time, *, name: str | None = None,
        enabled: bool = True,
    ) -> Schedule:
        return await self._add(self._way("add_schedule()"), weekdays, start, name, enabled, None)

    async def change_schedule(
        self, schedule: Schedule, *, weekdays: Iterable[int] | None = None,
        start: time | None = None, name: str | None = None, enabled: bool | None = None,
    ) -> Schedule:
        return await self._change(
            self._way("change_schedule()"), schedule, weekdays, start, name, enabled, None)

    async def remove_schedule(self, schedule: Schedule) -> None:
        way = self._way("remove_schedule()")
        self._check_schedule(schedule, self.blid)
        await way.edit_schedules(lambda reported: _classic_schedule.removed(reported, schedule))

    async def _add(
        self, way: ClassicLocal, weekdays: Iterable[int], start: time, name: str | None, enabled: bool,
        cleaning: Callable[[], Awaitable[dict[str, Any]]] | None,
    ) -> Schedule:
        """`cleaning` looks up the rooms, when everything else is in order."""
        days, at = check_new(weekdays, start)
        check_enabled(enabled)
        _no_name(name)
        command = await cleaning() if cleaning else None
        return await self._edited(way, lambda reported: _classic_schedule.added(
            self.blid, reported, days, at, enabled=enabled, command=command))

    async def _edited(self, way: ClassicLocal, edit: Callable[..., _classic_schedule.Edit]) -> Schedule:
        (schedule,) = await self._with_room_names([await way.edit_schedules(edit)])
        return schedule

    async def _change(
        self, way: ClassicLocal, schedule: Schedule, weekdays: Iterable[int] | None,
        start: time | None, name: str | None, enabled: bool | None,
        cleaning: Callable[[], Awaitable[dict[str, Any]]] | None, *, keep_params: bool = False,
        how: Sequence[CleaningOptions | None] | None = None,
    ) -> Schedule:
        """`how` cleans the rooms that it has in another way."""
        self._check_schedule(schedule, self.blid)
        days, at = check_when(weekdays, start)
        _no_name(name)
        if enabled is not None:
            check_enabled(enabled)
            if days is None and at is None and cleaning is None and how is None:
                return await self._edited(
                    way, lambda reported: _classic_schedule.switched(reported, schedule, enabled))
        check_change(days, at, enabled, cleaning, how)
        command = await cleaning() if cleaning else None
        params = None if how is None else await way.room_params(how)
        return await self._edited(way, lambda reported: _classic_schedule.changed(
            self.blid, reported, schedule, days, at, command, enabled=enabled,
            keep_params=keep_params, params=params))

    async def is_online(self) -> bool | None:
        return await self._way("is_online()").is_online()

    async def watch_online(self) -> AsyncGenerator[bool | None, None]:
        async with contextlib.aclosing(self._way("watch_online()").watch_online()) as changes:
            async for online in changes:
                yield online

    async def _command(
        self, name: str, wait: float | None, done: Done, params: dict[str, Any] | None = None,
        *, verb: str | None = None,
    ) -> RobotState | None:
        way = self._way(f"{name}()")
        return await send_and_wait(
            name, lambda: way.send(verb or name, params), way.watch, wait, done)

    async def _do(self, command: str, wait: float | None) -> RobotState | None:
        check_wait(wait)
        if command == "dock":
            await self._pause_first()
        return await self._command(command, wait, DONE[command])

    async def _pause_first(self) -> None:
        """A Classic robot that cleans is paused before it is sent home, as Roomba+ does."""
        way = self._way("dock()")
        if (await once_it_drives(way.watch())).activity is not RobotActivity.CLEANING:
            return
        try:
            await self._command("pause", _PAUSE_TIMEOUT, PAUSED)
        except CommandError as err:
            if err.reason is not ErrorReason.ROBOT_DID_NOT_REACT:
                raise
            await self._command("stop", None, stopped)

    @overload
    async def run_favorite(self, favorite: str | Favorite, *, wait: None = None) -> None: ...

    @overload
    async def run_favorite(
        self, favorite: str | Favorite, *, wait: float) -> RobotState: ...

    async def run_favorite(
        self, favorite: str | Favorite, *, wait: float | None = None
    ) -> RobotState | None:
        check_wait(wait)
        self._way("run_favorite()")
        if isinstance(favorite, str):
            favorite = await self._favorite_named(favorite)
        if not isinstance(favorite, Favorite) or not isinstance(favorite.stored, ClassicFavorite):
            raise InvalidArgumentError(
                "A favorite is a name, or an entry of this robot's list_favorites()")
        params = classic_favorite_start(self.blid, favorite.stored)
        if params.get("regions"):
            params = with_version(
                params, await self._cloud("run_favorite()").list_maps(self.blid))
        return await self._command("run_favorite", wait, has_begun, params, verb="start")

    async def find(self) -> None:
        await self._command("find", None, has_begun)


class ClassicSmartRobot(ClassicRobot, SmartRobot):
    """A Classic robot that keeps maps of rooms: the i, j and s series, the Braava m6 and
    the Combos of the j series. It is one before it has learned its first map, too."""

    kind = RobotKind.CLASSIC_SMART

    async def get_floor_plan(self, robot_map: RobotMap) -> FloorPlan:
        rest = self._cloud("get_floor_plan()")
        return self._named(await rest.get_floor_plan(self.blid, *self._plan_of(robot_map)), robot_map)

    async def _maps(self, name: str) -> list[RobotMap]:
        return [
            RobotMap(
                map_id=one.map_id, name=one.name or None, version=one.map_version, stored=one,
                rooms=_rooms_of(one, one.map_id, one.rooms, is_zone=False),
                zones=_rooms_of(one, one.map_id, one.zones, is_zone=True))
            for one in await self._cloud(name).list_maps(self.blid) if one.map_id
        ]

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
        start = await self._room_start(self._way("clean_rooms()"), "clean_rooms()", rooms, ordered, options)
        return await self._command("clean_rooms", wait, has_begun, start, verb="start")

    async def add_schedule(
        self, weekdays: Iterable[int], start: time, *, name: str | None = None,
        enabled: bool = True, rooms: Sequence[str | Room] | None = None, ordered: bool = False,
        options: CleaningOptions | Sequence[CleaningOptions | None] | None = None,
    ) -> Schedule:
        way = self._way("add_schedule()")
        check_rooms(rooms, ordered, options)
        return await self._add(way, weekdays, start, name, enabled, None if rooms is None else (
            partial(self._room_start, way, "add_schedule()", rooms, ordered, options)))

    async def change_schedule(
        self, schedule: Schedule, *, weekdays: Iterable[int] | None = None,
        start: time | None = None, name: str | None = None, enabled: bool | None = None,
        rooms: Sequence[str | Room] | None = None, ordered: bool = False,
        options: CleaningOptions | Sequence[CleaningOptions | None] | None = None,
    ) -> Schedule:
        way = self._way("change_schedule()")
        self._check_schedule(schedule, self.blid)
        check_rooms(rooms, ordered, options, schedule)
        return await self._change(
            way, schedule, weekdays, start, name, enabled, None if rooms is None else (
                partial(self._room_start, way, "change_schedule()", rooms, ordered, options)),
            keep_params=options is None,
            how=options_by_room(as_entries(schedule.rooms or []), options)
            if rooms is None and options is not None else None)

    async def _room_start(
        self, way: ClassicLocal, name: str, rooms: Sequence[str | Room], ordered: bool,
        options: CleaningOptions | Sequence[CleaningOptions | None] | None,
    ) -> dict[str, Any]:
        """What a start for these rooms carries beside the command."""
        map_id = one_map_of(rooms)
        entries = as_entries(rooms)
        how = options_by_room(entries, options)
        maps = {
            one.map_id: one for one in await self._cloud(name).list_maps(self.blid)
            if one.map_id and map_id in (None, one.map_id)
        }
        need_map(list(maps), rooms)
        chosen = map_with([as_prime_map(one) for one in maps.values()], entries)
        return classic_room_start(
            maps[chosen.p2map_id], entries,
            ordered=ordered, params=await way.room_params(how))


class ClassicEphemeralRobot(ClassicRobot):
    """A Classic robot that keeps no map, so it cannot be sent to a room: the 600, 900
    and e series and the Essentials."""

    kind = RobotKind.CLASSIC_EPHEMERAL


def _rooms_of(
    one: ClassicMap, map_id: str, listed: list[ClassicRoom], *, is_zone: bool
) -> list[Room]:
    return [
        Room(room_id=room.region_id, name=room.name or None, is_zone=is_zone, map_id=map_id,
             map_name=one.name or None)
        for room in listed if room.region_id is not None
    ]


def _no_name(name: str | None) -> None:
    if name is not None:
        raise NotSupportedError("A Classic robot keeps no names for its schedules")


def classic_robot(
    entry: RobotLoginEntry, blid: str, *, listed: Listed | None = None,
    rest: Callable[[], ClassicRestClient] | None = None, added: bool = False,
) -> ClassicRobot:
    """The object for a robot that is known to be a Classic one; `added` for one that was
    added by hand and keeps its own entry."""
    smart = classic_kind_of(entry) is RobotKind.CLASSIC_SMART
    return (ClassicSmartRobot if smart else ClassicEphemeralRobot)(
        blid, listed=listed, entry=entry if added else None, rest=rest)


def local_way(
    address: str, blid: str, password: str, client: RoombaClient | None
) -> ClassicLocal:
    if client is not None:
        if address:
            raise InvalidArgumentError("Give the address of the robot or a client, not both")
        return ClassicLocal(client=client, blid=blid, password=password)
    check_address(address)
    need_roombapy()
    return ClassicLocal(address=address, blid=blid, password=password)


async def who(local: ClassicLocal) -> dict[str, Any]:
    """What the robot says it is. Raises ShadowError, and NotSupportedError for a Prime
    robot."""
    said = await local.who()
    refuse_prime(said.get("sku"))
    return said


def refuse_prime(sku: str | None) -> None:
    if is_prime_sku(sku):
        raise NotSupportedError(
            f"add_local() is for Classic robots, and {sku} is a Prime robot: it is controlled "
            "over the cloud, so open the home with its account")
