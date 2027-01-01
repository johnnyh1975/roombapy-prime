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
from collections.abc import AsyncGenerator, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Literal, TypeVar, overload

import aiohttp

from ._classic_local import ClassicLocal, as_prime_map, classic_room_start, need_roombapy
from ._commands import (
    DOCKING,
    PAUSED,
    RESUMED,
    STOPPED,
    Done,
    has_begun,
    loosely,
    map_with,
    params_by_room,
    send_and_wait,
)
from ._redact import mask_id
from .account import CLASSIC, DEFAULT_APP_ID, PRIME, CloudAccount
from .auth import DEFAULT_REQUEST_TIMEOUT, RobotCapabilities, RobotLoginEntry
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
    P2MapVersion,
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
    #: As `HomeRobot.is_online()`; None when that is not known, and with an `error`.
    #: The state of a robot that is not online is its last one.
    online: bool | None = None


class _Newest:
    """The newest report of one robot, put together from its state and its connection, for
    a caller who takes it when there is time."""

    def __init__(self, robot: HomeRobot, news: asyncio.Event) -> None:
        self._report = RobotReport(robot)
        self._news = news
        self._waiting = False
        self._connection_known = False
        connection = asyncio.ensure_future(self._watch_connection())
        self.tasks = [asyncio.ensure_future(self._watch_state(connection)), connection]
        for task in self.tasks:
            task.add_done_callback(lambda _done: news.set())

    def _set(self, **new: Any) -> None:
        self._report = replace(self._report, **new)
        self._waiting = self._report.state is not None or self._report.error is not None
        self._news.set()

    async def _watch_state(self, connection: asyncio.Future[None]) -> None:
        try:
            async with contextlib.aclosing(self._report.robot.watch_current_state()) as states:
                async for state in states:
                    self._set(state=state)
        except CloudError as err:
            self._set(state=None, online=None, error=err)
        finally:
            connection.cancel()

    async def _watch_connection(self) -> None:
        try:
            async with contextlib.aclosing(self._report.robot.watch_online()) as changes:
                async for online in changes:
                    self._connection_known = True
                    self._set(online=online)
        except CloudError as err:
            _LOGGER.debug("roombapy-prime: whether %s is online is not known: %s",
                          mask_id(self._report.robot.blid), err)
            self._set(online=None)
        finally:
            self._connection_known = True

    def take(self) -> RobotReport | None:
        """The report if it is a new one. The first waits until the connection is known."""
        if not self._waiting or not self._connection_known:
            return None
        self._waiting = False
        return self._report


class HomeRobot:
    """One robot of a home. Get it from `home.robot()` or `home.robots`.

    Every robot is of one of the kinds below; only one of an unknown model is a plain
    `HomeRobot`, and cannot be read or controlled. State and commands work where
    `can_control` is True, and raise NotSupportedError elsewhere: for a Prime robot at
    once, for a Classic robot after `use_local()`. The connection for them is made at the
    first such call and kept until the home is closed."""

    def __init__(
        self, account: CloudAccount | None, blid: str, entry: RobotLoginEntry | None = None
    ) -> None:
        """`entry` is for a robot that the account does not have."""
        self._account = account
        self._own_entry = entry
        self.blid = blid

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.name!r} {self.sku} {mask_id(self.blid)}>"

    @property
    def _entry(self) -> RobotLoginEntry:
        listed = self._account.robots.get(self.blid) if self._account is not None else None
        entry = listed or self._own_entry
        if entry is None:
            raise UnknownRobotError(f"{mask_id(self.blid)} is no longer on the account")
        return entry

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
        """"prime", "classic", or None when the model is not known."""
        return self._account.generation(self.blid) if self._account is not None else None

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
            f"{what} does not work for {self.name!r} ({self.sku}), a robot of the kind "
            f"{self.generation or 'unknown'}"
        )

    def _cloud(self, what: str) -> CloudAccount:
        if self._account is None or not self.on_account:
            raise NotSupportedError(
                f"{what} reads iRobot's cloud, and {self.name!r} is not on an account of this "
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
        """End a connection that the account does not know."""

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

    async def start(self, *, wait: float | None = None) -> CurrentStateShadow | None:
        """Cleans the whole house. Without `wait` the call ends when the command was
        taken; `wait=60` waits up to a minute until the robot does it, and returns its
        state. Raises CommandError when it does not.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#know-whether-it-worked"""
        raise self._not_supported("start()")

    async def pause(self, *, wait: float | None = None) -> CurrentStateShadow | None:
        """Pauses the robot where it is. `wait` as in `start()`."""
        raise self._not_supported("pause()")

    async def resume(self, *, wait: float | None = None) -> CurrentStateShadow | None:
        """Makes a paused robot go on. `wait` as in `start()`."""
        raise self._not_supported("resume()")

    async def stop(self, *, wait: float | None = None) -> CurrentStateShadow | None:
        """Ends the mission; the robot stays where it is. `wait` as in `start()`."""
        raise self._not_supported("stop()")

    async def dock(self, *, wait: float | None = None) -> CurrentStateShadow | None:
        """Sends the robot to its dock. `wait` as in `start()`."""
        raise self._not_supported("dock()")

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

    async def clean_rooms(
        self, rooms: Sequence[str | HomeRoom], *, ordered: bool = False,
        wait: float | None = None,
    ) -> CurrentStateShadow | None:
        """Cleans these rooms or zones, and no others: names as in the app, or entries of
        `get_rooms()`. `ordered=True` keeps this order. `wait` as in `start()`.

        Raises InvalidArgumentError and sends nothing when a room is in doubt."""
        raise self._not_supported("clean_rooms()")


class PrimeHomeRobot(RoomRobot):
    """A Prime robot, over the cloud."""

    def __init__(
        self, account: CloudAccount | None, blid: str, entry: RobotLoginEntry | None = None
    ) -> None:
        super().__init__(account, blid, entry)
        self._robot: PrimeRobot | None = None
        self._connecting = asyncio.Lock()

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
            if self._robot is None:
                robot = await self._cloud("prime()").prime_robot(
                    self.blid, auto_refresh=True)
                await robot.connect()
                self._robot = robot
            return self._robot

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

    async def start(self, *, wait: float | None = None) -> CurrentStateShadow | None:
        return await (await self.prime()).start(wait=wait)

    async def pause(self, *, wait: float | None = None) -> CurrentStateShadow | None:
        return await (await self.prime()).pause(wait=wait)

    async def resume(self, *, wait: float | None = None) -> CurrentStateShadow | None:
        return await (await self.prime()).resume(wait=wait)

    async def stop(self, *, wait: float | None = None) -> CurrentStateShadow | None:
        return await (await self.prime()).stop(wait=wait)

    async def dock(self, *, wait: float | None = None) -> CurrentStateShadow | None:
        return await (await self.prime()).dock(wait=wait)

    async def find(self) -> None:
        await (await self.prime()).find()

    async def clean_rooms(
        self, rooms: Sequence[str | HomeRoom], *, ordered: bool = False,
        wait: float | None = None,
    ) -> CurrentStateShadow | None:
        map_id = one_map_of(rooms)
        return await (await self.prime()).clean_rooms(
            _as_entries(rooms),
            home=P2MapVersion(p2map_id=map_id) if map_id is not None else None,
            ordered=ordered, wait=wait,
        )


class ClassicHomeRobot(HomeRobot):
    """A Classic robot: history and parts from the cloud, state and commands on the local
    network. It is always a `ClassicSmartHomeRobot` or a `ClassicEphemeralHomeRobot`."""

    def __init__(
        self, account: CloudAccount | None, blid: str, entry: RobotLoginEntry | None = None
    ) -> None:
        super().__init__(account, blid, entry)
        self._local: ClassicLocal | None = None

    @property
    def generation(self) -> str | None:
        return CLASSIC

    @property
    def connection(self) -> Literal["local", "cloud"] | None:
        return "local" if self._local is not None else None

    def _rest(self, what: str) -> ClassicRestClient:
        return self._cloud(what).classic_rest()

    def _way(self, what: str) -> ClassicLocal:
        if self._local is None:
            raise NotSupportedError(
                f"{what} needs the address of {self.name!r}, a Classic robot: call use_local() "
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
                    f"No local password is known for {self.name!r}; pass a RoombaClient")
        if not isinstance(robot, str) and robot.blid != self.blid:
            raise InvalidArgumentError(f"This RoombaClient is not the one of {self.name!r}")
        await self._control(_local_way(robot, self.blid, password or ""))

    async def _control(self, local: ClassicLocal) -> None:
        # The old connection first: a robot takes only one.
        await self._close()
        self._local = local

    async def _close(self) -> None:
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

    async def start(self, *, wait: float | None = None) -> CurrentStateShadow | None:
        return await self._command("start", wait, has_begun)

    async def pause(self, *, wait: float | None = None) -> CurrentStateShadow | None:
        return await self._command("pause", wait, PAUSED)

    async def resume(self, *, wait: float | None = None) -> CurrentStateShadow | None:
        return await self._command("resume", wait, RESUMED)

    async def stop(self, *, wait: float | None = None) -> CurrentStateShadow | None:
        return await self._command("stop", wait, STOPPED)

    async def dock(self, *, wait: float | None = None) -> CurrentStateShadow | None:
        self._way("dock()")
        # A Classic robot that cleans is paused first, as Roomba+ does it.
        if (await self.get_current_state()).activity is RobotActivity.CLEANING:
            try:
                await self._command("pause", _PAUSE_TIMEOUT, PAUSED)
            except CommandError as err:
                if err.reason is not CloudErrorReason.ROBOT_DID_NOT_REACT:
                    raise
                await self._command("stop", None, STOPPED)
        return await self._command("dock", wait, DOCKING)

    async def find(self) -> None:
        await self._command("find", None, has_begun)


class ClassicSmartHomeRobot(ClassicHomeRobot, RoomRobot):
    """A Classic robot that keeps maps of rooms: the i, j and s series, the Braava m6 and
    the Combos of the j series. It is one before it has learned its first map, too."""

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

    async def clean_rooms(
        self, rooms: Sequence[str | HomeRoom], *, ordered: bool = False,
        wait: float | None = None,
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
    """A Classic robot that keeps no map, so it cannot be sent to a room: the 600 and 900
    series and the Essentials."""


def _local_way(robot: str | RoombaClient, blid: str, password: str) -> ClassicLocal:
    if not isinstance(robot, str):
        return ClassicLocal(client=robot, blid=blid, password=password)
    if not robot:
        raise InvalidArgumentError("The address is empty")
    need_roombapy()
    return ClassicLocal(address=robot, blid=blid, password=password)


def _as_entries(rooms: Sequence[str | HomeRoom]) -> list[str | RoomMetadataEntry]:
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
#: on a 980, a 600 and a Combo Essential; the Vac Essential from iRobot's description.
_NO_MAPS = ("R", "Y", "Q")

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
    `open_home()`; a program that has a `CloudAccount` already can build it from that. One
    per account, for its robots keep their connection."""

    def __init__(self, account: CloudAccount | None = None) -> None:
        self._account = account
        self._robots: dict[str, HomeRobot] = {}

    @property
    def has_account(self) -> bool:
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
        """All robots: those of the account first, then those only known locally."""
        listed = self._account.robots if self._account is not None else {}
        for blid, entry in listed.items():
            if self._account is not None and blid not in self._robots:
                kind = _kind(self._account.generation(blid), entry)
                self._robots[blid] = kind(self._account, blid)
        return [self._robots[blid] for blid in listed] + [
            one for blid, one in self._robots.items()
            if blid not in listed and one._own_entry is not None]

    async def add_local(
        self, robot: str | RoombaClient, blid: str = "", password: str = ""
    ) -> ClassicHomeRobot:
        """Add a Classic robot on the local network, and return it connected. It needs no
        account. `robot` is its address, with the robot's id and its local password, or a
        connected RoombaClient. The robot says itself what it is called and can do.

        One that the account has too stays one robot, and its password is known then.

        Raises ShadowError when it does not answer, InvalidArgumentError without an id or
        a password, NotSupportedError for a Prime robot, and ImportError without the extra
        `roombapy-prime[local]`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md#a-robot-without-an-account"""
        if not isinstance(robot, str):
            blid = robot.blid
        known = next((one for one in self.robots if one.blid == blid), None)
        if known is not None and known.generation == PRIME:
            raise known._not_supported("add_local()")
        if isinstance(robot, str):
            password = password or (known is not None and known._entry.password) or ""
            if not blid or not password:
                raise InvalidArgumentError(
                    "add_local() needs the robot's id and its local password")
        local = _local_way(robot, blid, password)
        if isinstance(known, ClassicHomeRobot):
            await known._control(local)
            entry = RobotLoginEntry.from_json(await local.who())
            if known._own_entry is not None:
                known._own_entry = entry
            return known
        try:
            entry = RobotLoginEntry.from_json(await local.who())
        except BaseException:
            await local.close()
            raise
        added = _classic_kind(entry)(self._account, blid, entry)
        await added._control(local)
        self._robots[blid] = added
        return added

    @overload
    def robot(self, name: str | None = None) -> HomeRobot: ...

    @overload
    def robot(self, name: str | None, kind: type[_KindT]) -> _KindT: ...

    @overload
    def robot(self, *, kind: type[_KindT]) -> _KindT: ...

    def robot(
        self, name: str | None = None, kind: type[HomeRobot] = HomeRobot
    ) -> HomeRobot:
        """The robot with this name or id; without one the only robot there is. Capitals in
        a name do not count. `kind` is the class that it has to be, for the calls that only
        this one has: `home.robot("Rosie", PrimeHomeRobot)`.

        Raises UnknownRobotError when there is none, InvalidArgumentError when several
        fit, and NotSupportedError when it is of another kind."""
        robots = self.robots
        named = robots if name is None else (
            [one for one in robots if one.blid == name]
            or [one for one in robots if one.name == name]
            or [one for one in robots if loosely(one.name) == loosely(name)]
        )
        found = [one for one in named if isinstance(one, kind)]
        if len(found) == 1:
            return found[0]
        known = ", ".join(repr(one.name) for one in robots) or "none"
        if not named:
            raise UnknownRobotError(f"No robot {name!r} in this home. It has: {known}.")
        if not found:
            others = ", ".join(f"{one.name!r} is a {type(one).__name__}" for one in named)
            raise NotSupportedError(f"No {kind.__name__} here: {others}")
        raise InvalidArgumentError(f"Several robots fit; say which by its name or id: {known}.")

    async def get_current_states(self) -> list[RobotReport]:
        """The state of every robot that `can_control`, asked for at the same time. A robot
        that does not answer has an `error` and does not stop the others."""
        async def ask(robot: HomeRobot) -> RobotReport:
            try:
                state = await robot.get_current_state()
            except CloudError as err:
                return RobotReport(robot, error=err)
            try:
                return RobotReport(robot, state=state, online=await robot.is_online())
            except CloudError:
                return RobotReport(robot, state=state)

        return list(await asyncio.gather(*(ask(one) for one in self.robots if one.can_control)))

    async def watch_current_states(self) -> AsyncGenerator[RobotReport, None]:
        """The state of every robot that `can_control`: each one as it is now, and again
        whenever something in it changes or it goes on or offline. Ends when you leave it.

        A robot that cannot be watched reports its `error` once, and the others go on."""
        # One place for each robot: a slow caller gets the newest state of each, and
        # none is lost to a robot that reports more often.
        news = asyncio.Event()
        followed = [_Newest(one, news) for one in self.robots if one.can_control]
        tasks = [task for one in followed for task in one.tasks]
        try:
            while True:
                # Cleared before it looks, so that nothing arrives unnoticed.
                news.clear()
                over = all(task.done() for task in tasks)
                for one in followed:
                    report = one.take()
                    if report is not None:
                        yield report
                for task in tasks:
                    if task.done() and not task.cancelled():
                        task.result()  # An error nobody expected reaches the caller.
                if over:
                    break
                await news.wait()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def close(self) -> None:
        """End the connections of all robots."""
        robots = list(self._robots.values())
        self._robots.clear()
        try:
            await asyncio.gather(*(one._close() for one in robots))
        finally:
            if self._account is not None:
                await self._account.close()

    async def __aenter__(self) -> Home:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()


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
        yield await stack.enter_async_context(Home(account))
