"""All robots of a home, Prime and Classic, with the same calls.

`open_home()` hands out a `Home`, with an iRobot account or without. Each robot is an
object of its kind: `PrimeRobot`, `ClassicSmartRobot` or `ClassicEphemeralRobot`.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from collections.abc import AsyncGenerator, Coroutine
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, TypeVar, overload

import aiohttp

from ._classic_local import RETRY_FIRST, RETRY_MOST, ClassicLocal
from ._commands import loosely
from ._discovery import search
from ._redact import mask_id
from ._tasks import end
from .account import DEFAULT_APP_ID, CloudAccount
from .auth import (
    DEFAULT_REQUEST_TIMEOUT,
    AuthCredentialsError,
    AuthRateLimitedError,
    RobotLoginEntry,
)
from .classic_robot import ClassicRobot, classic_robot, local_way, refuse_prime, who
from .errors import (
    RoombaError,
    ErrorReason,
    InvalidArgumentError,
    NotSupportedError,
    UnknownRobotError,
)
from .models import RobotState
from .mqtt_client import closed_error
from .prime_robot import PrimeRobot
from .robots import Robot, RobotKind, SmartRobot, kind_of

if TYPE_CHECKING:
    from roombapy import RoombaClient

_LOGGER = logging.getLogger(__name__)

@dataclass(frozen=True)
class RobotReport:
    """What one robot of a home reports: its state, or why there is none."""

    robot: Robot
    state: RobotState | None = None
    error: RoombaError | None = None
    #: As `Robot.is_online()`; None when that is not known. The state of a robot that
    #: is not online is its last one.
    is_online: bool | None = None


def _online_after(robot: Robot, error: RoombaError) -> bool | None:
    """What an error says about `is_online`: a local robot that cannot be reached is not."""
    lost = robot.connection == "local" and error.reason in (
        ErrorReason.CONNECTION_FAILED, ErrorReason.NOT_CONNECTED)
    return False if lost else None


def _refused(error: RoombaError) -> bool:
    """Whether trying again does harm: each login counts towards locking the account, and
    keeps a locked one locked; each is a session more when there are too many."""
    return (isinstance(error, (AuthCredentialsError, AuthRateLimitedError))
            or error.reason is ErrorReason.LOCAL_PASSWORD_REJECTED)


class _Newest:
    """The newest report of one robot, put together from its state and its connection, for
    a caller who takes it when there is time. A robot that cannot be reached is tried
    again, except after a refused login: each attempt counts towards locking the account."""

    def __init__(self, robot: Robot, news: asyncio.Event) -> None:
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
        # A connection that stands again does not end an error, so it is no news after one.
        # And it takes away no news that the caller has not seen yet.
        self._waiting = self._waiting or self._report.state is not None or "error" in new
        self._news.set()

    async def _follow(self) -> None:
        pause = RETRY_FIRST
        while True:
            self._connection_known = False
            self._connection = connection = self._started(self._watch_connection())
            try:
                async with contextlib.aclosing(self._robot._states()) as states:
                    async for state in states:
                        if isinstance(state, RoombaError):
                            self._cannot_be_reached(state)
                            if _refused(state):
                                return
                            continue
                        pause = RETRY_FIRST
                        # A robot that reports here is there.
                        here = {"is_online": True} if self._robot.connection == "local" else {}
                        self._set(state=state, error=None, **here)
            except RoombaError as err:
                self._cannot_be_reached(err)
                if _refused(err):
                    return
            finally:
                await end(connection)
            await asyncio.sleep(pause)
            pause = min(2 * pause, RETRY_MOST)

    def _cannot_be_reached(self, error: RoombaError) -> None:
        """Report it once, and not again with every attempt."""
        self._connection_known = False
        if self._report.error is None or self._report.error.reason is not error.reason:
            self._set(state=None, is_online=_online_after(self._robot, error), error=error)

    async def _watch_connection(self) -> None:
        pause = RETRY_FIRST
        while True:
            try:
                async with contextlib.aclosing(self._robot.watch_online()) as changes:
                    async for online in changes:
                        pause = RETRY_FIRST
                        # None beside an error is the same outage, no answer.
                        self._connection_known = online is not None or self._report.error is None
                        self._set(is_online=online)
            except RoombaError as err:
                _LOGGER.debug("roombapy-prime: whether %s is online is not known: %s",
                              mask_id(self._robot.blid), err)
                # The state does not wait for a connection that nobody can name.
                self._connection_known = True
                self._news.set()
                if _refused(err):
                    return
            await asyncio.sleep(pause)
            pause = min(2 * pause, RETRY_MOST)

    def take(self) -> RobotReport | None:
        """The report if it is a new one. A state waits until the connection is known."""
        for task in (self.task, self._connection):
            if task is not None and task.done() and not task.cancelled():
                task.result()  # An error nobody expected reaches the caller.
        if not self._waiting or (self._report.error is None and not self._connection_known):
            return None
        self._waiting = False
        return self._report


_KindT = TypeVar("_KindT", bound=Robot)


class Home:
    """The robots of an iRobot account, and those added with `add_local()`. Get it from
    `open_home()`; a program that has a `CloudAccount` already can build it from that, and
    closes that account itself. One per account, for its robots keep their connection."""

    def __init__(self, account: CloudAccount | None = None) -> None:
        self._account = account
        self._robots: dict[str, Robot] = {}
        self._closed = False
        #: One add_local() at a time for each robot.
        self._adding: dict[str, asyncio.Lock] = {}
        self._asked: set[ClassicLocal] = set()
        #: Those who watch all robots and have to learn of another one.
        self._watching: set[asyncio.Event] = set()

    def _changed(self) -> None:
        for news in self._watching:
            news.set()

    def _keep(self, robot: Robot) -> None:
        robot._way_changed = self._changed
        robot._closed = self._closed
        self._robots[robot.blid] = robot
        self._changed()

    @property
    def has_account(self) -> bool:
        """Whether `account` is there."""
        return self._account is not None

    @property
    def account(self) -> CloudAccount:
        """For everything that is not here: the REST clients, maps, quiet times. Raises
        NotSupportedError in a home without an account."""
        if self._account is None:
            raise NotSupportedError(
                "This home has no iRobot account; open it with open_home(username, password, "
                "country_code)")
        return self._account

    @property
    def robots(self) -> list[Robot]:
        """All robots: those of the account first, then those only known locally. One that
        leaves the account stays here while it is controlled locally."""
        listed = self._account.robots if self._account is not None else {}
        for blid, entry in listed.items():
            if self._account is not None and blid not in self._robots:
                self._keep(self._from_account(self._account, blid, entry))
        return [self._robots[blid] for blid in listed] + [
            one for blid, one in self._robots.items()
            if blid not in listed and (one._own_entry or one.connection == "local")]

    @staticmethod
    def _from_account(account: CloudAccount, blid: str, entry: RobotLoginEntry) -> Robot:
        kind = kind_of(entry)
        if kind is RobotKind.PRIME:
            return account._robot_of_home(blid)
        if kind is RobotKind.UNKNOWN:
            return Robot(blid, listed=lambda: account.robots)
        return classic_robot(
            entry, blid, listed=lambda: account.robots, rest=account.classic_rest)

    @overload
    async def add_local(
        self, address: str, *, blid: str, password: str = "",
        sku: str | None = None, name: str | None = None,
    ) -> ClassicRobot: ...

    @overload
    async def add_local(
        self, *, client: RoombaClient, sku: str | None = None, name: str | None = None,
    ) -> ClassicRobot: ...

    async def add_local(
        self, address: str = "", *, blid: str = "", password: str = "",
        client: RoombaClient | None = None, sku: str | None = None, name: str | None = None,
    ) -> ClassicRobot:
        """Add a Classic robot on the local network. It needs no account: give its address,
        its id and its local password, or a connected RoombaClient as `client`.

        Without `sku` this connects, and the robot says itself what it is called and can
        do. With its model as `sku`, and a `name`, nothing is sent yet: that is for a robot
        you know from last time, which may be switched off now.

        One that the account has too stays one robot, and needs no password here. When
        this fails, a robot that was here before is controlled as before.

        Raises ShadowError when it does not answer, InvalidArgumentError without an id or
        a password, NotSupportedError for a Prime robot, and ImportError without the extra
        `roombapy-prime[local]`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md#a-robot-without-an-account"""
        blid = blid if client is None else client.blid
        refuse_prime(sku)
        async with self._adding.setdefault(blid, asyncio.Lock()):
            if self._closed:
                raise closed_error("This home")
            _ = self.robots  # Takes up those that are new on the account.
            # Also one that has left it: whoever holds that object keeps the robot.
            known = self._robots.get(blid)
            if isinstance(known, PrimeRobot):
                raise known._not_supported("add_local()")
            if client is None:
                password = password or (known is not None and known._entry.password) or ""
                if not blid or not password:
                    raise InvalidArgumentError(
                        "add_local() needs the robot's id and its local password")
            local = local_way(address, blid, password, client)
            given = {"id": blid, "password": password, "sku": sku, "name": name}
            if isinstance(known, ClassicRobot):
                said = await known._control(local, ask=not sku)
                if known._own_entry is not None:
                    known._own_entry = RobotLoginEntry.from_json(said or given)
                return known
            entry = RobotLoginEntry.from_json(given if sku else await self._ask(local))
            account = self._account
            added = classic_robot(
                entry, blid, added=True,
                listed=None if account is None else lambda: account.robots,
                rest=None if account is None else account.classic_rest)
            added._local = local
            self._keep(added)
            return added

    async def discover_local(self, *, wait: float = 5.0) -> list[ClassicRobot]:
        """Look for the Classic robots of this home on the local network, and control those
        that answer there, as after `use_local()`. Call it again when a robot has a new
        address. Ends when all have answered, at the latest after `wait` seconds, and returns
        those that did. A robot whose connection stands keeps it.

        It leaves out a robot whose local password is not known. The search does not reach a
        robot in another network; give its address with `use_local()`.

        Raises ShadowConnectionError when the search cannot start, and ImportError without
        the extra `roombapy-prime[local]`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md#find-robots-on-your-network"""
        if self._closed:
            raise closed_error("This home")
        classic = [one for one in self.robots if isinstance(one, ClassicRobot)]
        wanted = {one.blid.casefold(): one for one in classic if one._entry.password}
        for one in classic:
            if not one._entry.password:
                _LOGGER.info("roombapy-prime: %s is not looked for: its local password is not "
                             "known", mask_id(one.blid))
        if not wanted:
            return []
        found = await search(
            wait, lambda found: self._closed or wanted.keys() <= found.keys())
        if self._closed:
            raise closed_error("This home")
        here = [(one, found[blid].address) for blid, one in wanted.items() if blid in found]
        for robot, address in here:
            await robot._found_at(address)
        return [robot for robot, _address in here]

    async def _ask(self, local: ClassicLocal) -> dict[str, Any]:
        self._asked.add(local)
        try:
            return await who(local)
        except BaseException:
            await local.close()
            raise
        finally:
            self._asked.discard(local)

    @overload
    def robot(self, name: str | None = None) -> Robot: ...

    @overload
    def robot(self, name: str | None, of_type: type[_KindT]) -> _KindT: ...

    @overload
    def robot(self, *, of_type: type[_KindT]) -> _KindT: ...

    def robot(
        self, name: str | None = None, of_type: type[Robot] = Robot
    ) -> Robot:
        """The robot with this name or id; without one the only robot there is. Capitals in
        a name do not count. `of_type` is the class that it has to be, for the calls that only
        this one has: `home.robot("Downstairs", PrimeRobot)`.

        Raises UnknownRobotError when there is none, InvalidArgumentError
        (ROBOT_AMBIGUOUS) when several fit, and NotSupportedError when it is of another kind."""
        if name is not None and not isinstance(name, str):
            raise InvalidArgumentError(f"A robot is its name or its id, not {name!r}")
        if not isinstance(of_type, type):
            raise InvalidArgumentError(f"of_type is a class, such as PrimeRobot, not {of_type!r}")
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
            why = ", which keeps no maps" if of_type is SmartRobot and len(named) == 1 else ""
            raise NotSupportedError(f"No {of_type.__name__} here: {others}{why}")
        raise InvalidArgumentError(
            f"Several robots fit; say which by its name or id: {known}.",
            reason=ErrorReason.ROBOT_AMBIGUOUS)

    async def get_current_states(self) -> list[RobotReport]:
        """The state of every robot that `can_control`, asked for at the same time. A robot
        that does not answer has an `error` and does not stop the others."""
        async def ask(robot: Robot) -> RobotReport:
            try:
                state = await robot.get_current_state()
            except RoombaError as err:
                return RobotReport(robot, is_online=_online_after(robot, err), error=err)
            try:
                return RobotReport(robot, state=state, is_online=await robot.is_online())
            except RoombaError:
                return RobotReport(robot, state=state)

        return list(await asyncio.gather(*(ask(one) for one in self.robots if one.can_control)))

    async def watch_current_states(self) -> AsyncGenerator[RobotReport, None]:
        """The state of every robot that `can_control`: each one as it is now, and again
        whenever something in it changes or it goes on or offline. Ends when you leave it
        or the home is closed.

        A robot that cannot be reached, now or later, reports its `error` once and is tried
        again, first after 5 seconds and later every minute; one that refuses the login or
        its password is not. Robots that get controllable later are followed, too.

        Raises ShadowConnectionError when the home is closed already."""
        if self._closed:  # Ending here would let a loop around this spin.
            raise closed_error("This home")
        # One place for each robot: a slow caller gets the newest state of each, and
        # none is lost to a robot that reports more often.
        news = asyncio.Event()
        self._watching.add(news)
        if self._account is not None:
            self._account._waiting_for_logins.add(news)
        followed: dict[Robot, _Newest] = {}
        try:
            while not self._closed:
                # Cleared before it looks, so that nothing arrives unnoticed.
                news.clear()
                robots = self.robots
                for robot, one in list(followed.items()):
                    if robot not in robots or robot._source() is not one.source:
                        await end(followed.pop(robot).task)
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
            if self._account is not None:
                self._account._waiting_for_logins.discard(news)
            # All at once and before the first wait: this can be cancelled while it waits.
            for one in followed.values():
                one.task.cancel()
            await asyncio.gather(*(end(one.task) for one in followed.values()))

    async def close(self) -> None:
        """End the connections of all robots, and every `watch_current_states()`. Nothing
        connects again. An account that you gave to `Home()` stays open."""
        self._closed = True
        # Before the first wait: also when this is cancelled, nothing connects again.
        for robot in self._robots.values():
            robot._closed = True
        self._changed()
        await asyncio.gather(
            *(one.close() for one in self._asked), *(one._close() for one in self._robots.values()))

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
    `session` one is made and closed again; a session of yours stays open. `app_id`
    tells programs on one account apart: two that run at the same time need one each. The
    others as in `CloudAccount.login()`.

    Raises AuthError; its `reason` says why. Do not repeat a refused login: each attempt
    counts towards locking the account. Raises InvalidArgumentError when one of the three
    is missing or empty, or the country is not two letters.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md"""
    async with contextlib.AsyncExitStack() as stack:
        if username is _NOT_GIVEN and password is _NOT_GIVEN and country_code is _NO_COUNTRY:
            yield await stack.enter_async_context(Home())
            return
        if (username is _NOT_GIVEN or password is _NOT_GIVEN or country_code is _NO_COUNTRY
                or not username or not password or not country_code):
            raise InvalidArgumentError(
                "open_home() needs username, password and country_code, or none of them")
        if not re.fullmatch(r"\s*[A-Za-z]{2}\s*", str(country_code)):
            raise InvalidArgumentError(
                f"country_code is two letters, such as \"DE\", not {country_code!r}")
        if session is None:
            session = await stack.enter_async_context(aiohttp.ClientSession())
        account = await CloudAccount.login(
            session, username, password, country_code,
            app_id=app_id, request_timeout=request_timeout,
        )
        await stack.enter_async_context(account)
        yield await stack.enter_async_context(Home(account))
