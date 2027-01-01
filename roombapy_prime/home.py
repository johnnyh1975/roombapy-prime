"""All robots of one account, Prime and Classic, with the same calls.

`open_home()` logs in and hands out a `Home`. What a robot can do beyond the calls that
both kinds have is on `PrimeRobot` and the REST clients; the way there is
`robot.prime()` and `home.account`.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md
"""
from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncGenerator, Sequence
from dataclasses import dataclass

import aiohttp

from ._redact import mask_id
from .account import CLASSIC, DEFAULT_APP_ID, PRIME, CloudAccount
from .auth import DEFAULT_REQUEST_TIMEOUT, RobotLoginEntry
from .errors import (
    CloudError,
    InvalidArgumentError,
    NotSupportedError,
    UnknownRobotError,
)
from .models import (
    CurrentStateShadow,
    MissionHistoryEntry,
    P2MapVersion,
    RegionType,
    RobotPartsInfo,
    RoomMetadataEntry,
)
from .prime_robot import PrimeRobot
from .rest import ClassicRestClient, PrimeRestClient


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


class HomeRobot:
    """One robot of a home, of either kind. Get it from `home.robot()` or `home.robots`.

    History, rooms and parts work for both kinds, and raise NotSupportedError for a model
    that is not known. State and commands work where
    `can_control` is True, and raise NotSupportedError elsewhere. The connection for
    them is made at the first such call and kept until the home is closed."""

    def __init__(self, account: CloudAccount, blid: str) -> None:
        self._account = account
        self.blid = blid

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.name!r} {self.sku} {mask_id(self.blid)}>"

    @property
    def _entry(self) -> RobotLoginEntry:
        return self._account.robots[self.blid]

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
        return self._account.generation(self.blid)

    @property
    def can_control(self) -> bool:
        """Whether this robot's state and commands work here."""
        return False

    def _not_supported(self, what: str) -> NotSupportedError:
        return NotSupportedError(
            f"{what} does not work for {self.name!r} ({self.sku}), a robot of the kind "
            f"{self.generation or 'unknown'}"
        )

    def _rest(self, what: str) -> ClassicRestClient | PrimeRestClient:
        if self.generation is None:
            raise self._not_supported(what)
        return self._account.rest(self.blid)

    # --- what both kinds have in the cloud --------------------------------

    async def get_missions(
        self, *, limit: int | None = None, before: int | None = None,
        include_canceled: bool = False,
    ) -> list[MissionHistoryEntry]:
        """The past missions, newest first. `before` is the `start_time` of one: only
        older ones come back. Raises RestError."""
        return await self._rest("get_missions()").get_missions(
            self.blid, limit=limit, before=before, include_canceled=include_canceled)

    async def get_parts(self) -> RobotPartsInfo:
        """How worn the parts are. Raises RestError."""
        return await self._rest("get_parts()").get_robot_parts(self.blid)

    async def get_rooms(self) -> list[HomeRoom]:
        """The rooms and zones of all its maps; empty for a robot without maps. Raises
        RestError."""
        raise self._not_supported("get_rooms()")

    # --- the robot itself -------------------------------------------------

    async def prime(self) -> PrimeRobot:
        """The connected `PrimeRobot` behind this one, for all that only Prime robots
        have. Raises NotSupportedError for any other."""
        raise self._not_supported("prime()")

    async def get_current_state(self) -> CurrentStateShadow:
        """Battery, dock and what the robot is doing. Raises ShadowError."""
        raise self._not_supported("get_current_state()")

    async def watch_current_state(self) -> AsyncGenerator[CurrentStateShadow, None]:
        """The state: as it is now, and again whenever something in it changes."""
        raise self._not_supported("watch_current_state()")
        yield  # Makes this a generator, as the real ones are.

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

    async def clean_rooms(
        self, rooms: Sequence[str | HomeRoom], *, ordered: bool = False,
        wait: float | None = None,
    ) -> CurrentStateShadow | None:
        """Cleans these rooms or zones, and no others: names as in the app, or entries of
        `get_rooms()`. `ordered=True` keeps this order. `wait` as in `start()`.

        Raises InvalidArgumentError and sends nothing when a room is in doubt."""
        raise self._not_supported("clean_rooms()")


class _PrimeHomeRobot(HomeRobot):
    """Over the cloud, through a PrimeRobot that is connected when it is needed."""

    def __init__(self, account: CloudAccount, blid: str) -> None:
        super().__init__(account, blid)
        self._robot: PrimeRobot | None = None
        self._connecting = asyncio.Lock()

    @property
    def can_control(self) -> bool:
        return True

    async def get_rooms(self) -> list[HomeRoom]:
        rest = self._account.prime_rest()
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
        async with self._connecting:
            if self._robot is None:
                robot = await self._account.prime_robot(self.blid, auto_refresh=True)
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
            [room if isinstance(room, str) else RoomMetadataEntry(
                room_id=room.room_id, name=room.name,
                region_type=RegionType.ZID if room.is_zone else RegionType.RID,
            ) for room in rooms],
            home=P2MapVersion(p2map_id=map_id) if map_id is not None else None,
            ordered=ordered, wait=wait,
        )


class _ClassicHomeRobot(HomeRobot):
    """What the cloud has about a Classic robot."""

    async def get_rooms(self) -> list[HomeRoom]:
        return [
            HomeRoom(
                room_id=room.region_id, name=room.name, is_zone=is_zone,
                map_id=one.map_id, map_name=one.name,
            )
            for one in await self._account.classic_rest().list_maps(self.blid) if one.map_id
            for is_zone, listed in ((False, one.rooms), (True, one.zones))
            for room in listed if room.region_id is not None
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


_KINDS: dict[str | None, type[HomeRobot]] = {PRIME: _PrimeHomeRobot, CLASSIC: _ClassicHomeRobot}


class Home:
    """The robots of one account. Get it from `open_home()`; a program that has a
    `CloudAccount` already can build it from that. One per account, for its robots keep
    their connection."""

    def __init__(self, account: CloudAccount) -> None:
        #: For everything that is not here: the REST clients, quiet times, schedules.
        self.account = account
        self._robots: dict[str, HomeRobot] = {}

    @property
    def robots(self) -> list[HomeRobot]:
        """All robots of the account, Prime and Classic."""
        for blid in self.account.robots:
            if blid not in self._robots:
                kind = _KINDS.get(self.account.generation(blid), HomeRobot)
                self._robots[blid] = kind(self.account, blid)
        return [self._robots[blid] for blid in self.account.robots]

    def robot(self, name: str | None = None) -> HomeRobot:
        """The robot with this name or id; without one the only robot there is.

        Raises UnknownRobotError when there is none, and InvalidArgumentError when
        several fit."""
        robots = self.robots
        found = robots if name is None else (
            [one for one in robots if one.blid == name]
            or [one for one in robots if one.name == name]
        )
        if len(found) == 1:
            return found[0]
        known = ", ".join(repr(one.name) for one in robots) or "none"
        if not found:
            raise UnknownRobotError(f"No robot {name!r} on this account. It has: {known}.")
        raise InvalidArgumentError(f"Several robots fit; say which by its name or id: {known}.")

    async def get_current_states(self) -> list[RobotReport]:
        """The state of every robot that `can_control`, asked for at the same time. A robot
        that does not answer has an `error` and does not stop the others."""
        async def ask(robot: HomeRobot) -> RobotReport:
            try:
                return RobotReport(robot, state=await robot.get_current_state())
            except CloudError as err:
                return RobotReport(robot, error=err)

        return list(await asyncio.gather(*(ask(one) for one in self.robots if one.can_control)))

    async def watch_current_states(self) -> AsyncGenerator[RobotReport, None]:
        """The state of every robot that `can_control`: each one as it is now, and again
        whenever something in it changes. Ends when you leave it.

        A robot that cannot be watched reports its `error` once, and the others go on."""
        # One place for each robot: a slow caller gets the newest state of each, and
        # none is lost to a robot that reports more often.
        waiting: dict[str, RobotReport] = {}
        news = asyncio.Event()

        async def watch(robot: HomeRobot) -> None:
            try:
                async with contextlib.aclosing(robot.watch_current_state()) as states:
                    async for state in states:
                        waiting[robot.blid] = RobotReport(robot, state=state)
                        news.set()
            except CloudError as err:
                waiting[robot.blid] = RobotReport(robot, error=err)

        tasks = [
            asyncio.ensure_future(watch(one)) for one in self.robots if one.can_control
        ]
        for task in tasks:
            task.add_done_callback(lambda _done: news.set())
        try:
            while True:
                # Cleared before it looks, so that nothing arrives unnoticed.
                news.clear()
                while waiting:
                    yield waiting.pop(next(iter(waiting)))
                if all(task.done() for task in tasks):
                    break
                await news.wait()
            for task in tasks:
                task.result()  # An error nobody expected reaches the caller.
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def close(self) -> None:
        """End the connections of all robots."""
        self._robots.clear()
        await self.account.close()

    async def __aenter__(self) -> Home:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()


@contextlib.asynccontextmanager
async def open_home(
    username: str,
    password: str,
    country_code: str,
    *,
    session: aiohttp.ClientSession | None = None,
    app_id: str = DEFAULT_APP_ID,
    request_timeout: float | None = DEFAULT_REQUEST_TIMEOUT,
) -> AsyncGenerator[Home, None]:
    """Log in, and close everything afterwards:
    `async with open_home(username, password, "DE") as home:`.

    `country_code` is the country of the iRobot account, as two letters. Without a
    `session` one is made and closed again; a session of yours stays open. The others as
    in `CloudAccount.login()`.

    Raises AuthError; its `reason` says why. Do not repeat a refused login: each attempt
    counts towards locking the account.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md"""
    async with contextlib.AsyncExitStack() as stack:
        if session is None:
            session = await stack.enter_async_context(aiohttp.ClientSession())
        account = await CloudAccount.login(
            session, username, password, country_code,
            app_id=app_id, request_timeout=request_timeout,
        )
        yield await stack.enter_async_context(Home(account))
