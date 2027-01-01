"""All robots of a home, Prime and Classic, with the same calls.

`open_home()` hands out a `Home`, with an iRobot account or without. Each robot is an object of its kind:
`PrimeHomeRobot`, `ClassicSmartHomeRobot` or `ClassicEphemeralHomeRobot`. What they all can
is on `HomeRobot`, and what needs a map of rooms on `RoomRobot`.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Coroutine, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Any, ClassVar, Literal, TypeVar, overload

import aiohttp

from ._classic_local import (
    RETRY_FIRST,
    RETRY_MOST,
    ClassicLocal,
    as_prime_map,
    classic_room_start,
    closed_error,
    need_roombapy,
)
from ._commands import (
    DOCKING,
    PAUSED,
    RESUMED,
    Done,
    has_begun,
    loosely,
    map_with,
    params_by_room,
    send_and_wait,
    stopped,
)
from ._redact import mask_id
from .account import CLASSIC, DEFAULT_APP_ID, PRIME, CloudAccount
from .auth import DEFAULT_REQUEST_TIMEOUT, RobotCapabilities, RobotLoginEntry, is_prime_sku
from .errors import (
    CloudError,
    CloudErrorReason,
    CommandError,
    InvalidArgumentError,
    NotSupportedError,
    UnknownRobotError,
)
from .models import (
    CurrentStateShadow,
    MissionHistoryEntry,
    RegionType,
    RobotActivity,
    RobotPartsInfo,
    RoomMetadataEntry,
)
from .prime_robot import PrimeRobot
from .rest import ClassicRestClient, PrimeRestClient

if TYPE_CHECKING:
    from roombapy import RoombaClient

_LOGGER = logging.getLogger(__name__)

#: How long a Classic robot may take to pause before it is stopped and sent home.
_PAUSE_TIMEOUT = 10.0

#: When a Classic robot has done a command.
_DONE: dict[str, Done] = {
    "start": has_begun, "pause": PAUSED, "resume": RESUMED, "stop": stopped, "dock": DOCKING}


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
class HomeRoom:
    """A room or a zone. An id counts only on its map: room 5 of two maps are two
    rooms, and a map can have a room 5 and a zone 5."""

    room_id: str
    #: None when it was never named in the app.
    name: str | None
    is_zone: bool
    map_id: str
    map_name: str | None


@dataclass(frozen=True)
class RobotReport:
    """What one robot of a home reports: its state, or why there is none."""

    robot: HomeRobot
    state: CurrentStateShadow | None = None
    error: CloudError | None = None
    #: As `HomeRobot.is_online()`; None when that is not known. The state of a robot that
    #: is not online is its last one.
    online: bool | None = None


def _online_after(robot: HomeRobot, error: CloudError) -> bool | None:
    """What an error says about `online`: a local robot that cannot be reached is not."""
    lost = robot.connection == "local" and error.reason in (
        CloudErrorReason.CONNECTION_FAILED, CloudErrorReason.NOT_CONNECTED)
    return False if lost else None


class _Newest:
    """The newest report of one robot, put together from its state and its connection, for
    a caller who takes it when there is time. A robot that cannot be reached is tried
    again, except after a refused login: each attempt counts towards locking the account."""

    def __init__(self, robot: HomeRobot, news: asyncio.Event) -> None:
        #: What is followed; after use_local() it is another.
        self.source = robot._source()
        self._robot = robot
        self._report = RobotReport(robot)
        self._news = news
        self._waiting = False
        self._connection_known = False
        self._connection: asyncio.Future[None] | None = None
        self.task = self._started(self._follow())

    def _started(self, work: Coroutine[Any, Any, None]) -> asyncio.Future[None]:
        task = asyncio.ensure_future(work)
        task.add_done_callback(lambda _done: self._news.set())
        return task

    def _set(self, **new: Any) -> None:
        self._report = replace(self._report, **new)
        # Only a state ends an error, not a connection that stands again.
        self._waiting = self._report.state is not None or "error" in new
        self._news.set()

    async def _follow(self) -> None:
        pause = RETRY_FIRST
        while True:
            self._connection_known = False
            self._connection = connection = self._started(self._watch_connection())
            try:
                async with contextlib.aclosing(self._robot.watch_current_state()) as states:
                    async for state in states:
                        pause = RETRY_FIRST
                        # A robot that reports here is there.
                        here = {"online": True} if self._robot.connection == "local" else {}
                        self._set(state=state, error=None, **here)
            except CloudError as err:
                # Once, and not again with every attempt.
                if self._report.error is None or self._report.error.reason is not err.reason:
                    self._set(state=None, online=_online_after(self._robot, err), error=err)
                if err.reason is CloudErrorReason.CREDENTIALS_REJECTED:
                    return
            finally:
                connection.cancel()
                await asyncio.wait({connection})
            await asyncio.sleep(pause)
            pause = min(2 * pause, RETRY_MOST)

    async def _watch_connection(self) -> None:
        try:
            async with contextlib.aclosing(self._robot.watch_online()) as changes:
                async for online in changes:
                    self._connection_known = True
                    self._set(online=online)
        except CloudError as err:
            _LOGGER.debug("roombapy-prime: whether %s is online is not known: %s",
                          mask_id(self._robot.blid), err)
        self._connection_known = True
        self._news.set()

    def take(self) -> RobotReport | None:
        """The report if it is a new one. A state waits until the connection is known."""
        for task in (self.task, self._connection):
            if task is not None and task.done() and not task.cancelled():
                task.result()  # An error nobody expected reaches the caller.
        if not self._waiting or (self._report.error is None and not self._connection_known):
            return None
        self._waiting = False
        return self._report


class HomeRobot:
    """One robot of a home. Get it from `home.robot()` or `home.robots`; how it is built
    is not part of the stable API.

    Every robot is of one of the kinds below; only one of an unknown model is a plain
    `HomeRobot`, and cannot be read or controlled. State and commands work where
    `can_control` is True, and raise NotSupportedError elsewhere: for a Prime robot at
    once, for a Classic robot after `use_local()`. The connection for them is made at the
    first such call and kept until the home is closed."""

    #: One of the four kinds; each has its class.
    kind: ClassVar[RobotKind] = RobotKind.UNKNOWN

    def __init__(
        self, account: CloudAccount | None, blid: str, entry: RobotLoginEntry | None = None
    ) -> None:
        """`entry` is for a robot that the account does not have."""
        self._account = account
        self._own_entry = entry
        self._last_listed: RobotLoginEntry | None = None
        self._closed = False
        #: Tells the home that the way to the robot is another one.
        self._way_changed: Callable[[], None] = lambda: None
        self.blid = blid

    def __repr__(self) -> str:
        named = repr(self._entry.name) if self._entry.name else "without a name"
        return f"<{type(self).__name__} {named} {self.sku} {mask_id(self.blid)}>"

    @property
    def _entry(self) -> RobotLoginEntry:
        listed = self._account.robots.get(self.blid) if self._account is not None else None
        # A robot that has left the account keeps its name for whoever still holds it.
        self._last_listed = listed or self._last_listed
        return listed or self._own_entry or self._last_listed or RobotLoginEntry()

    @property
    def _label(self) -> str:
        """The name for messages, which end up in logs: never the whole id."""
        return repr(self._entry.name) if self._entry.name else mask_id(self.blid)

    def _source(self) -> object | None:
        """What the state comes from, None without one."""
        return None

    @property
    def on_account(self) -> bool:
        """Whether the account of the home has this robot. History, parts and rooms come
        from there; for a robot that is only known locally they raise NotSupportedError."""
        return self._account is not None and self.blid in self._account.robots

    @property
    def name(self) -> str:
        """As in the app; the id for a robot without a name."""
        return self._entry.name or self.blid

    @property
    def sku(self) -> str | None:
        """The model, such as "G185020"."""
        return self._entry.sku

    @property
    def generation(self) -> str | None:
        """"prime", "classic", or None when the model is not known. `kind` says more."""
        return None

    @property
    def can_control(self) -> bool:
        """Whether this robot's state and commands work here."""
        return self.connection is not None

    @property
    def connection(self) -> Literal["local", "cloud"] | None:
        """The way state and commands take, None where there is none."""
        return None

    def _not_supported(self, what: str) -> NotSupportedError:
        return NotSupportedError(
            f"{what} does not work for {self._label} ({self.sku}), a robot of the kind "
            f"{self.kind}"
        )

    def _cloud(self, what: str) -> CloudAccount:
        if self._account is None or not self.on_account:
            raise NotSupportedError(
                f"{what} reads iRobot's cloud, and {self._label} is not on an account of this "
                "home: open the home with the account it is registered to")
        return self._account

    def _rest(self, what: str) -> ClassicRestClient | PrimeRestClient:
        raise self._not_supported(what)

    # --- from the cloud ---------------------------------------------------

    async def get_missions(
        self, *, limit: int | None = None, before: int | None = None,
        include_canceled: bool = False,
    ) -> list[MissionHistoryEntry]:
        """The past missions, newest first. `before` is the `start_time` of one: only
        older ones come back. Raises RestError, and NotSupportedError without
        `on_account`."""
        return await self._rest("get_missions()").get_missions(
            self.blid, limit=limit, before=before, include_canceled=include_canceled)

    async def get_parts(self) -> RobotPartsInfo:
        """How worn the parts are. Raises as `get_missions()`."""
        return await self._rest("get_parts()").get_robot_parts(self.blid)

    # --- the robot itself -------------------------------------------------

    async def _close(self) -> None:
        """End the connection for good."""
        self._closed = True

    async def get_current_state(self) -> CurrentStateShadow:
        """Battery, dock and what the robot is doing. Raises ShadowError."""
        raise self._not_supported("get_current_state()")

    async def watch_current_state(self) -> AsyncGenerator[CurrentStateShadow, None]:
        """The state: as it is now, and again whenever something in it changes."""
        raise self._not_supported("watch_current_state()")
        yield  # Makes this a generator, as the real ones are.

    async def is_online(self) -> bool | None:
        """Whether the robot can be reached: a Prime robot by iRobot's cloud, a Classic
        robot at its address. None when the cloud does not know. Raises ShadowError.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#know-whether-it-is-online"""
        raise self._not_supported("is_online()")

    async def watch_online(self) -> AsyncGenerator[bool | None, None]:
        """`is_online()`: as it is now, and again whenever it changes."""
        raise self._not_supported("watch_online()")
        yield

    @overload
    async def start(self, *, wait: None = None) -> None: ...

    @overload
    async def start(self, *, wait: float) -> CurrentStateShadow: ...

    async def start(self, *, wait: float | None = None) -> CurrentStateShadow | None:
        """Cleans the whole house. Without `wait` the call ends when the command was
        taken; `wait=60` waits after that up to a minute until the robot does it, and
        returns its state. Raises CommandError when it does not.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#know-whether-it-worked"""
        return await self._do("start", wait)

    @overload
    async def pause(self, *, wait: None = None) -> None: ...

    @overload
    async def pause(self, *, wait: float) -> CurrentStateShadow: ...

    async def pause(self, *, wait: float | None = None) -> CurrentStateShadow | None:
        """Pauses the robot where it is. `wait` as in `start()`."""
        return await self._do("pause", wait)

    @overload
    async def resume(self, *, wait: None = None) -> None: ...

    @overload
    async def resume(self, *, wait: float) -> CurrentStateShadow: ...

    async def resume(self, *, wait: float | None = None) -> CurrentStateShadow | None:
        """Makes a paused robot go on. `wait` as in `start()`."""
        return await self._do("resume", wait)

    @overload
    async def stop(self, *, wait: None = None) -> None: ...

    @overload
    async def stop(self, *, wait: float) -> CurrentStateShadow: ...

    async def stop(self, *, wait: float | None = None) -> CurrentStateShadow | None:
        """Ends the mission; the robot stays where it is. `wait` as in `start()`."""
        return await self._do("stop", wait)

    @overload
    async def dock(self, *, wait: None = None) -> None: ...

    @overload
    async def dock(self, *, wait: float) -> CurrentStateShadow: ...

    async def dock(self, *, wait: float | None = None) -> CurrentStateShadow | None:
        """Sends the robot to its dock. `wait` as in `start()`."""
        return await self._do("dock", wait)

    async def _do(self, command: str, wait: float | None) -> CurrentStateShadow | None:
        raise self._not_supported(f"{command}()")

    async def find(self) -> None:
        """Makes the robot chime."""
        raise self._not_supported("find()")


class RoomRobot(HomeRobot):
    """A robot that keeps maps and can be sent to a room: every Prime robot, and a Classic
    robot with Smart Maps."""

    async def get_rooms(self) -> list[HomeRoom]:
        """The rooms and zones of all its maps; empty while it has no map. Raises as
        `get_missions()`."""
        raise self._not_supported("get_rooms()")

    @overload
    async def clean_rooms(
        self, rooms: Sequence[str | HomeRoom], *, ordered: bool = False, wait: None = None,
    ) -> None: ...

    @overload
    async def clean_rooms(
        self, rooms: Sequence[str | HomeRoom], *, ordered: bool = False, wait: float,
    ) -> CurrentStateShadow: ...

    async def clean_rooms(
        self, rooms: Sequence[str | HomeRoom], *, ordered: bool = False,
        wait: float | None = None,
    ) -> CurrentStateShadow | None:
        """Cleans these rooms or zones, and no others: names as in the app, or entries of
        `get_rooms()`. `ordered=True` keeps this order. `wait` as in `start()`.

        Raises InvalidArgumentError and sends nothing when a room is in doubt."""
        return await self._clean(rooms, ordered, wait)

    async def _clean(
        self, rooms: Sequence[str | HomeRoom], ordered: bool, wait: float | None
    ) -> CurrentStateShadow | None:
        raise self._not_supported("clean_rooms()")


class PrimeHomeRobot(RoomRobot):
    """A Prime robot, over the cloud."""

    kind = RobotKind.PRIME

    def __init__(
        self, account: CloudAccount | None, blid: str, entry: RobotLoginEntry | None = None
    ) -> None:
        super().__init__(account, blid, entry)
        self._robot: PrimeRobot | None = None
        #: The newest, with its connection or still without one, and older ones.
        self._made: list[PrimeRobot] = []
        self._connecting = asyncio.Lock()

    @property
    def generation(self) -> str | None:
        return PRIME

    def _source(self) -> object | None:
        return self

    @property
    def connection(self) -> Literal["local", "cloud"] | None:
        return "cloud"

    def _rest(self, what: str) -> PrimeRestClient:
        return self._cloud(what).prime_rest()

    async def get_rooms(self) -> list[HomeRoom]:
        rest = self._rest("get_rooms()")
        maps = [one for one in await rest.list_maps(self.blid) if one.p2map_id]
        rooms = await asyncio.gather(*(rest.get_rooms(one.p2map_id) for one in maps))
        return [
            HomeRoom(
                room_id=str(room.room_id), name=room.name,
                is_zone=room.region_type == RegionType.ZID,
                map_id=one.p2map_id, map_name=one.name,
            )
            for one, listed in zip(maps, rooms, strict=True) for room in listed
        ]

    async def prime(self) -> PrimeRobot:
        """The connected `PrimeRobot` behind this one, for all that only Prime robots
        have. Raises ShadowError when it cannot be connected."""
        async with self._connecting:
            if self._closed:
                raise closed_error("This home")
            if self._robot is not None and not self._robot.topic_prefix_changed:
                return self._robot
            if not self._made or self._made[-1] is self._robot:
                # The older one stays connected for those who watch it: only commands
                # need the new topic prefix.
                self._made.append(
                    await self._cloud("prime()").prime_robot(self.blid, auto_refresh=True))
            robot = self._made[-1]
            await robot.connect()
            if self._closed:
                await robot.disconnect()
                raise closed_error("This home")
            self._robot = robot
            return robot

    async def _close(self) -> None:
        self._closed = True
        for robot in self._made:
            await robot.disconnect()

    async def get_current_state(self) -> CurrentStateShadow:
        return await (await self.prime()).get_current_state()

    async def watch_current_state(self) -> AsyncGenerator[CurrentStateShadow, None]:
        robot = await self.prime()
        async with contextlib.aclosing(robot.watch_current_state()) as states:
            async for state in states:
                yield state

    async def is_online(self) -> bool | None:
        return await (await self.prime()).is_online()

    async def watch_online(self) -> AsyncGenerator[bool | None, None]:
        robot = await self.prime()
        async with contextlib.aclosing(robot.watch_online()) as changes:
            async for online in changes:
                yield online

    async def _do(self, command: str, wait: float | None) -> CurrentStateShadow | None:
        robot = await self.prime()
        call: Callable[..., Awaitable[CurrentStateShadow | None]] = getattr(robot, command)
        return await call(wait=wait)

    async def find(self) -> None:
        await (await self.prime()).find()

    async def _clean(
        self, rooms: Sequence[str | HomeRoom], ordered: bool, wait: float | None
    ) -> CurrentStateShadow | None:
        map_id = one_map_of(rooms)
        entries = _as_entries(rooms)
        on_map = None
        if map_id is not None:
            maps = await self._rest("clean_rooms()").list_maps(self.blid)
            on_map = next((one for one in maps if one.p2map_id == map_id), None)
            if on_map is None:
                raise InvalidArgumentError(
                    f"These rooms are on a map that {self._label} does not have. Take them "
                    "from the get_rooms() of this robot")
        return await (await self.prime()).clean_rooms(
            entries, on_map=on_map, ordered=ordered, wait=wait)


class ClassicHomeRobot(HomeRobot):
    """A Classic robot: history and parts from the cloud, state and commands on the local
    network. It is always a `ClassicSmartHomeRobot` or a `ClassicEphemeralHomeRobot`."""

    def __init__(
        self, account: CloudAccount | None, blid: str, entry: RobotLoginEntry | None = None
    ) -> None:
        super().__init__(account, blid, entry)
        self._local: ClassicLocal | None = None
        self._switching = asyncio.Lock()
        #: The one that is just asked who it is.
        self._tried: ClassicLocal | None = None

    def _source(self) -> object | None:
        return self._local

    @property
    def generation(self) -> str | None:
        return CLASSIC

    @property
    def connection(self) -> Literal["local", "cloud"] | None:
        return "local" if self._local is not None else None

    def _rest(self, what: str) -> ClassicRestClient:
        return self._cloud(what).classic_rest()

    def _way(self, what: str) -> ClassicLocal:
        if self._closed:
            raise closed_error("This home")
        if self._local is None:
            raise NotSupportedError(
                f"{what} needs the address of {self._label}, a Classic robot: call use_local() "
                "first")
        return self._local

    async def use_local(self, robot: str | RoombaClient) -> None:
        """Control it on the local network, without the cloud. `robot` is its address, or
        a RoombaClient that you connect and disconnect yourself: a robot takes only one
        local connection at a time. Sends nothing yet. Call it again for a new address.

        Raises ImportError without the extra `roombapy-prime[local]`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md#control-a-classic-robot"""
        password = self._entry.password
        if isinstance(robot, str) and robot:
            need_roombapy()
            if not password:
                raise InvalidArgumentError(
                    f"No local password is known for {self._label}; pass a RoombaClient")
        if not isinstance(robot, str) and robot.blid != self.blid:
            raise InvalidArgumentError(f"This RoombaClient is not the one of {self._label}")
        await self._control(_local_way(robot, self.blid, password or ""))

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
                said = await _who(local) if ask else {}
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

    async def get_current_state(self) -> CurrentStateShadow:
        async with contextlib.aclosing(self._way("get_current_state()").watch()) as states:
            return await anext(states)

    async def watch_current_state(self) -> AsyncGenerator[CurrentStateShadow, None]:
        async with contextlib.aclosing(self._way("watch_current_state()").watch()) as states:
            async for state in states:
                yield state

    async def is_online(self) -> bool | None:
        return await self._way("is_online()").is_online()

    async def watch_online(self) -> AsyncGenerator[bool | None, None]:
        async with contextlib.aclosing(self._way("watch_online()").watch_online()) as changes:
            async for online in changes:
                yield online

    async def _command(
        self, name: str, wait: float | None, done: Done, params: dict[str, Any] | None = None,
        *, verb: str | None = None,
    ) -> CurrentStateShadow | None:
        way = self._way(f"{name}()")
        return await send_and_wait(
            name, lambda: way.send(verb or name, params), way.watch, wait, done)

    async def _do(self, command: str, wait: float | None) -> CurrentStateShadow | None:
        if command == "dock":
            await self._pause_first()
        return await self._command(command, wait, _DONE[command])

    async def _pause_first(self) -> None:
        """A Classic robot that cleans is paused before it is sent home, as Roomba+ does."""
        self._way("dock()")
        if (await self.get_current_state()).activity is not RobotActivity.CLEANING:
            return
        try:
            await self._command("pause", _PAUSE_TIMEOUT, PAUSED)
        except CommandError as err:
            if err.reason is not CloudErrorReason.ROBOT_DID_NOT_REACT:
                raise
            await self._command("stop", None, stopped)

    async def find(self) -> None:
        await self._command("find", None, has_begun)


class ClassicSmartHomeRobot(ClassicHomeRobot, RoomRobot):
    """A Classic robot that keeps maps of rooms: the i, j and s series, the Braava m6 and
    the Combos of the j series. It is one before it has learned its first map, too."""

    kind = RobotKind.CLASSIC_SMART

    async def get_rooms(self) -> list[HomeRoom]:
        return [
            HomeRoom(
                room_id=room.region_id, name=room.name, is_zone=is_zone,
                map_id=one.map_id, map_name=one.name,
            )
            for one in await self._rest("get_rooms()").list_maps(self.blid) if one.map_id
            for is_zone, listed in ((False, one.rooms), (True, one.zones))
            for room in listed if room.region_id is not None
        ]

    async def _clean(
        self, rooms: Sequence[str | HomeRoom], ordered: bool, wait: float | None
    ) -> CurrentStateShadow | None:
        way = self._way("clean_rooms()")
        map_id = one_map_of(rooms)
        entries = _as_entries(rooms)
        params_by_room(entries, None)  # Raises for no room at all.
        maps = {
            one.map_id: one for one in await self._rest("clean_rooms()").list_maps(self.blid)
            if one.map_id and map_id in (None, one.map_id)
        }
        chosen = map_with([as_prime_map(one) for one in maps.values()], entries)
        params = classic_room_start(
            maps[chosen.p2map_id], entries,
            ordered=ordered, passes=await way.passes())
        return await self._command("clean_rooms", wait, has_begun, params, verb="start")


class ClassicEphemeralHomeRobot(ClassicHomeRobot):
    """A Classic robot that keeps no map, so it cannot be sent to a room: the 600, 900
    and e series and the Essentials."""

    kind = RobotKind.CLASSIC_EPHEMERAL


def _local_way(robot: str | RoombaClient, blid: str, password: str) -> ClassicLocal:
    if not isinstance(robot, str):
        return ClassicLocal(client=robot, blid=blid, password=password)
    if not robot:
        raise InvalidArgumentError("The address is empty")
    need_roombapy()
    return ClassicLocal(address=robot, blid=blid, password=password)


async def _who(local: ClassicLocal) -> dict[str, Any]:
    """What the robot says it is. Raises ShadowError, and NotSupportedError for a Prime
    robot."""
    said = await local.who()
    _refuse_prime(said.get("sku"))
    return said


def _refuse_prime(sku: str | None) -> None:
    if is_prime_sku(sku):
        raise NotSupportedError(
            f"add_local() is for Classic robots, and {sku} is a Prime robot: it is controlled "
            "over the cloud, so open the home with its account")


def _as_entries(rooms: Sequence[str | HomeRoom]) -> list[str | RoomMetadataEntry]:
    for room in rooms:
        if not isinstance(room, (str, HomeRoom)):
            raise InvalidArgumentError(
                f"A room is a name or an entry of get_rooms(), not a {type(room).__name__}")
    return [
        room if isinstance(room, str) else RoomMetadataEntry(
            room_id=room.room_id, name=room.name,
            region_type=RegionType.ZID if room.is_zone else RegionType.RID,
        )
        for room in rooms
    ]


def one_map_of(rooms: Sequence[str | HomeRoom]) -> str | None:
    """The map all these rooms are on, None when only names were given. Raises
    InvalidArgumentError for rooms of several maps."""
    if isinstance(rooms, str):
        raise InvalidArgumentError("rooms is a list of rooms, not one text")
    maps = {room.map_id for room in rooms if isinstance(room, HomeRoom)}
    if len(maps) > 1:
        raise InvalidArgumentError("These rooms are on different maps; a robot cleans one at a time")
    return next(iter(maps), None)


#: First letters of Classic models that keep no map, for a robot that does not say: seen
#: on a 980, a 600 and a Combo Essential; the Vac Essential and the e series from iRobot's
#: descriptions. Any other counts as one with maps: without one it has just no rooms.
_NO_MAPS = ("R", "Y", "Q", "E")

_KindT = TypeVar("_KindT", bound=HomeRobot)


def _kind(generation: str | None, entry: RobotLoginEntry) -> type[HomeRobot]:
    """By what the robot can do, not by whether it has a map now: an object cannot change
    its kind when the first map is learned."""
    if generation == PRIME:
        return PrimeHomeRobot
    return _classic_kind(entry) if generation == CLASSIC else HomeRobot


def _classic_kind(entry: RobotLoginEntry) -> type[ClassicHomeRobot]:
    if entry.cap is None or entry.cap == RobotCapabilities():
        smart = not (entry.sku or "").upper().startswith(_NO_MAPS)
    else:
        smart = isinstance(entry.cap.room_maps, int) and entry.cap.room_maps > 0
    return ClassicSmartHomeRobot if smart else ClassicEphemeralHomeRobot


class Home:
    """The robots of an iRobot account, and those added with `add_local()`. Get it from
    `open_home()`; a program that has a `CloudAccount` already can build it from that, and
    closes that account itself. One per account, for its robots keep their connection."""

    def __init__(self, account: CloudAccount | None = None) -> None:
        self._account = account
        self._robots: dict[str, HomeRobot] = {}
        self._closed = False
        #: One add_local() at a time for each robot.
        self._adding: dict[str, asyncio.Lock] = {}
        self._asked: set[ClassicLocal] = set()
        #: Those who watch all robots and have to learn of another one.
        self._watching: set[asyncio.Event] = set()

    def _changed(self) -> None:
        for news in self._watching:
            news.set()

    def _keep(self, robot: HomeRobot) -> None:
        robot._way_changed = self._changed
        self._robots[robot.blid] = robot
        self._changed()

    @property
    def has_account(self) -> bool:
        """Whether `account` is there."""
        return self._account is not None

    @property
    def account(self) -> CloudAccount:
        """For everything that is not here: the REST clients, quiet times, schedules. Raises
        NotSupportedError in a home without an account."""
        if self._account is None:
            raise NotSupportedError(
                "This home has no iRobot account; open it with open_home(username, password, "
                "country_code)")
        return self._account

    @property
    def robots(self) -> list[HomeRobot]:
        """All robots: those of the account first, then those only known locally. One that
        leaves the account stays here while it is controlled locally."""
        listed = self._account.robots if self._account is not None else {}
        for blid, entry in listed.items():
            if self._account is not None and blid not in self._robots:
                kind = _kind(self._account.generation(blid), entry)
                self._keep(kind(self._account, blid))
        return [self._robots[blid] for blid in listed] + [
            one for blid, one in self._robots.items()
            if blid not in listed and (one._own_entry or one.connection == "local")]

    async def add_local(
        self, robot: str | RoombaClient, blid: str = "", password: str = "", *,
        sku: str | None = None, name: str | None = None,
    ) -> ClassicHomeRobot:
        """Add a Classic robot on the local network. It needs no account. `robot` is its
        address, with the robot's id and its local password, or a connected RoombaClient.

        Without `sku` this connects, and the robot says itself what it is called and can
        do. With its model as `sku`, and a `name`, nothing is sent yet: that is for a robot
        you know from last time, which may be switched off now.

        One that the account has too stays one robot, and its password is known then. When
        this fails, a robot that was here before is controlled as before.

        Raises ShadowError when it does not answer, InvalidArgumentError without an id or
        a password, NotSupportedError for a Prime robot, and ImportError without the extra
        `roombapy-prime[local]`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md#a-robot-without-an-account"""
        blid = blid if isinstance(robot, str) else robot.blid
        _refuse_prime(sku)
        async with self._adding.setdefault(blid, asyncio.Lock()):
            if self._closed:
                raise closed_error("This home")
            known = next((one for one in self.robots if one.blid == blid), None)
            if isinstance(known, PrimeHomeRobot):
                raise known._not_supported("add_local()")
            if isinstance(robot, str):
                password = password or (known is not None and known._entry.password) or ""
                if not blid or not password:
                    raise InvalidArgumentError(
                        "add_local() needs the robot's id and its local password")
            local = _local_way(robot, blid, password)
            given = {"id": blid, "password": password, "sku": sku, "name": name}
            if isinstance(known, ClassicHomeRobot):
                said = await known._control(local, ask=not sku)
                if known._own_entry is not None:
                    known._own_entry = RobotLoginEntry.from_json(said or given)
                return known
            entry = RobotLoginEntry.from_json(given if sku else await self._ask(local))
            added = _classic_kind(entry)(self._account, blid, entry)
            added._local = local
            self._keep(added)
            return added

    async def _ask(self, local: ClassicLocal) -> dict[str, Any]:
        self._asked.add(local)
        try:
            return await _who(local)
        except BaseException:
            await local.close()
            raise
        finally:
            self._asked.discard(local)

    @overload
    def robot(self, name: str | None = None) -> HomeRobot: ...

    @overload
    def robot(self, name: str | None, of_type: type[_KindT]) -> _KindT: ...

    @overload
    def robot(self, *, of_type: type[_KindT]) -> _KindT: ...

    def robot(
        self, name: str | None = None, of_type: type[HomeRobot] = HomeRobot
    ) -> HomeRobot:
        """The robot with this name or id; without one the only robot there is. Capitals in
        a name do not count. `of_type` is the class that it has to be, for the calls that only
        this one has: `home.robot("Rosie", PrimeHomeRobot)`.

        Raises UnknownRobotError when there is none, InvalidArgumentError when several
        fit, and NotSupportedError when it is of another kind."""
        robots = self.robots
        named = robots if name is None else (
            [one for one in robots if one.blid == name]
            or [one for one in robots if one.name == name]
            or [one for one in robots if loosely(one.name) == loosely(name)]
        )
        found = [one for one in named if isinstance(one, of_type)]
        if len(found) == 1:
            return found[0]
        known = ", ".join(one._label for one in robots) or "none"
        if not named:
            raise UnknownRobotError(f"No robot {name!r} in this home. It has: {known}.")
        if not found:
            others = ", ".join(f"{one._label} is a {type(one).__name__}" for one in named)
            raise NotSupportedError(f"No {of_type.__name__} here: {others}")
        raise InvalidArgumentError(f"Several robots fit; say which by its name or id: {known}.")

    async def get_current_states(self) -> list[RobotReport]:
        """The state of every robot that `can_control`, asked for at the same time. A robot
        that does not answer has an `error` and does not stop the others."""
        async def ask(robot: HomeRobot) -> RobotReport:
            try:
                state = await robot.get_current_state()
            except CloudError as err:
                return RobotReport(robot, online=_online_after(robot, err), error=err)
            try:
                return RobotReport(robot, state=state, online=await robot.is_online())
            except CloudError:
                return RobotReport(robot, state=state)

        return list(await asyncio.gather(*(ask(one) for one in self.robots if one.can_control)))

    async def watch_current_states(self) -> AsyncGenerator[RobotReport, None]:
        """The state of every robot that `can_control`: each one as it is now, and again
        whenever something in it changes or it goes on or offline. Ends when you leave it
        or the home is closed.

        A robot that cannot be reached reports its `error` once and is tried again, first
        after 5 seconds and later every minute; one that refuses the login or its password
        is not. Robots that get controllable later are followed, too."""
        # One place for each robot: a slow caller gets the newest state of each, and
        # none is lost to a robot that reports more often.
        news = asyncio.Event()
        self._watching.add(news)
        followed: dict[HomeRobot, _Newest] = {}
        try:
            while not self._closed:
                # Cleared before it looks, so that nothing arrives unnoticed.
                news.clear()
                robots = self.robots
                for robot, one in list(followed.items()):
                    if robot not in robots or robot._source() is not one.source:
                        await _stop(followed.pop(robot))
                for robot in robots:
                    if robot not in followed and robot._source() is not None:
                        followed[robot] = _Newest(robot, news)
                for robot, one in list(followed.items()):
                    # The caller may have changed the way with the last report.
                    report = one.take() if robot._source() is one.source else None
                    if report is not None:
                        yield report
                if not self._closed:
                    await news.wait()
        finally:
            self._watching.discard(news)
            await asyncio.gather(*(_stop(one) for one in followed.values()))

    async def close(self) -> None:
        """End the connections of all robots, and every `watch_current_states()`. Nothing
        connects again. An account that you gave to `Home()` stays open."""
        self._closed = True
        self._changed()
        await asyncio.gather(
            *(one.close() for one in self._asked), *(one._close() for one in self._robots.values()))

    async def __aenter__(self) -> Home:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()


async def _stop(one: _Newest) -> None:
    one.task.cancel()
    await asyncio.wait({one.task})


#: Not None: a variable of the environment that is missing must not open an empty home.
_NOT_GIVEN: Any = ...
#: One of its own: CodeQL follows a shared default from `password` into the log line that
#: names the country.
_NO_COUNTRY: Any = ...


@overload
def open_home() -> contextlib.AbstractAsyncContextManager[Home]: ...


@overload
def open_home(
    username: str,
    password: str,
    country_code: str,
    *,
    session: aiohttp.ClientSession | None = None,
    app_id: str = DEFAULT_APP_ID,
    request_timeout: float | None = DEFAULT_REQUEST_TIMEOUT,
) -> contextlib.AbstractAsyncContextManager[Home]: ...


@contextlib.asynccontextmanager
async def open_home(
    username: str = _NOT_GIVEN,
    password: str = _NOT_GIVEN,
    country_code: str = _NO_COUNTRY,
    *,
    session: aiohttp.ClientSession | None = None,
    app_id: str = DEFAULT_APP_ID,
    request_timeout: float | None = DEFAULT_REQUEST_TIMEOUT,
) -> AsyncGenerator[Home, None]:
    """Log in, and close everything afterwards:
    `async with open_home(username, password, "DE") as home:`. Without arguments the home
    has no account and no login, and is for robots that you add with `home.add_local()`.

    `country_code` is the country of the iRobot account, as two letters. Without a
    `session` one is made and closed again; a session of yours stays open. The others as
    in `CloudAccount.login()`.

    Raises AuthError; its `reason` says why. Do not repeat a refused login: each attempt
    counts towards locking the account.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md"""
    async with contextlib.AsyncExitStack() as stack:
        if username is _NOT_GIVEN and password is _NOT_GIVEN and country_code is _NO_COUNTRY:
            yield await stack.enter_async_context(Home())
            return
        if (username is _NOT_GIVEN or password is _NOT_GIVEN or country_code is _NO_COUNTRY
                or not username or not password or not country_code):
            raise InvalidArgumentError(
                "open_home() needs username, password and country_code, or none of them")
        if session is None:
            session = await stack.enter_async_context(aiohttp.ClientSession())
        account = await CloudAccount.login(
            session, username, password, country_code,
            app_id=app_id, request_timeout=request_timeout,
        )
        await stack.enter_async_context(account)
        yield await stack.enter_async_context(Home(account))
