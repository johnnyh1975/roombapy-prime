"""One iRobot account: one login, shared by every robot on it.

There is no robot class for both generations on purpose. It would carry calls
that fail for one of them; the account hands out the client that fits.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md
"""
from __future__ import annotations

import asyncio
import functools
import logging
import time
from weakref import WeakSet
from typing import Any, Protocol, TypeVar

import aiohttp

from .auth import (
    AuthCredentialsError,
    _APP_ID,
    DEFAULT_REQUEST_TIMEOUT,
    CloudCredentials,
    LoginResult,
    RobotLoginEntry,
    is_classic_sku,
    is_prime_sku,
    login,
)
from ._redact import mask_id
from .errors import InvalidArgumentError, UnknownRobotError, copy_of
from .mqtt_client import PrimeMqttClient, RobotChannel
from .prime_factory import assemble_prime_robot
from .prime_robot import PrimeRobot
from .rest import ClassicRestClient, CloudRestClient, PrimeRestClient

_LOGGER = logging.getLogger(__name__)

_ClientT = TypeVar("_ClientT", bound=CloudRestClient)

class _Session(Protocol):
    """The connection of one robot."""

    async def disconnect(self) -> None: ...


#: What `generation()` returns.
PRIME = "prime"
CLASSIC = "classic"

#: The app id of a login that names none.
DEFAULT_APP_ID = _APP_ID


class CloudAccount:
    """An iRobot account after login, for Prime and Classic robots. Build one
    with `CloudAccount.login()`, and only one per account: it shares the login
    between everything it hands out.

    `request_timeout` is in seconds per HTTP request, None for no limit. As a
    context manager it closes the robots on leaving, not the session."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str,
        password: str,
        country_code: str,
        login_result: LoginResult,
        *,
        app_id: str = DEFAULT_APP_ID,
        request_timeout: float | None = DEFAULT_REQUEST_TIMEOUT,
    ) -> None:
        self._session = session
        self._username = username
        self._password = password
        self._country_code = country_code
        self._login_result = login_result
        self._relogin_lock = asyncio.Lock()
        #: Robots of one household share groups of schedules, see PrimeRestClient.
        self._schedule_lock = asyncio.Lock()
        #: The last failed login and when, on the monotonic clock.
        self._failure: tuple[float, Exception] | None = None
        self._login_at = time.monotonic()
        #: When a client last had the login renewed after an HTTP 403.
        self._login_for_403_at: float | None = None
        #: When the login was last renewed because the cloud refused a token that had time left.
        self._login_for_refused_token_at: float | None = None
        #: Set after each login.
        self._waiting_for_logins: set[asyncio.Event] = set()
        #: One per client id; robots of a token share one.
        self._connections: list[PrimeMqttClient] = []
        # Told after each login, so that they notice a new topic prefix.
        self._prime_robots: WeakSet[PrimeRobot] = WeakSet()
        #: One can outlive its robot until the next refresh of its token.
        self._prime_sessions: WeakSet[_Session] = WeakSet()
        #: Classic's mission history sends it again with every request.
        self.app_id = app_id
        self.request_timeout = request_timeout

    async def close(self) -> None:
        """Disconnect every robot of this account. May be called twice. The
        aiohttp session is yours and stays open."""
        for robot in list(self._prime_robots):
            await robot.disconnect()
        for session in list(self._prime_sessions):
            await session.disconnect()
        for connection in self._connections:
            if not connection.closed:
                await connection.disconnect()
        self._connections.clear()

    async def __aenter__(self) -> CloudAccount:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()

    @classmethod
    async def login(
        cls,
        session: aiohttp.ClientSession,
        username: str,
        password: str,
        country_code: str,
        *,
        app_id: str = DEFAULT_APP_ID,
        request_timeout: float | None = DEFAULT_REQUEST_TIMEOUT,
    ) -> CloudAccount:
        """Log in and return the account.

        `country_code` is the account's country as two letters. `app_id` names
        this program to iRobot's cloud; two programs running at once need
        different ones. Raises AuthError; its `reason` says why.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#log-in"""
        result = await login(
            session, username, password, country_code,
            app_id=app_id, request_timeout=request_timeout,
        )
        return cls(
            session, username, password, country_code, result,
            app_id=app_id, request_timeout=request_timeout,
        )

    @property
    def login_result(self) -> LoginResult:
        """The current login. Another object after each renewal."""
        return self._login_result

    @property
    def robots(self) -> dict[str, RobotLoginEntry]:
        """The robots of the account by id (BLID)."""
        return self._login_result.robots

    def generation(self, blid: str) -> str | None:
        """"prime", "classic", or None when the model is not known. Do not take
        None for either. Raises UnknownRobotError for a robot of another account."""
        entry = self.robots.get(blid)
        if entry is None:
            raise UnknownRobotError(f"{mask_id(blid)} is not a robot on this account")
        if is_prime_sku(entry.sku):
            return PRIME
        if is_classic_sku(entry.sku):
            return CLASSIC
        return None

    def classic_rest(self) -> ClassicRestClient:
        """A REST client for the account's Classic robots."""
        return self._attach(ClassicRestClient(
            self._session,
            self._login_result.http_base_auth,
            self._login_result.credentials,
            app_id=self.app_id,
            request_timeout=self.request_timeout,
        ))

    def prime_rest(self) -> PrimeRestClient:
        """A REST client for the account's Prime robots."""
        client = self._attach(PrimeRestClient(
            self._session,
            self._login_result.http_base_auth,
            self._login_result.credentials,
            request_timeout=self.request_timeout,
        ))
        client._schedule_lock = self._schedule_lock
        return client

    async def get_associated_robots_raw(self) -> Any:
        """The robots of the account as the Prime app lists them, unparsed.

        Works when the login listed none. `count_associated_robots()` counts
        them. Known from the app, not called on a real account."""
        client = self._attach(CloudRestClient(
            self._session,
            self._login_result.http_base_auth,
            self._login_result.credentials,
            request_timeout=self.request_timeout,
        ))
        return await client.get_associated_robots_raw()

    def rest(self, blid: str) -> ClassicRestClient | PrimeRestClient:
        """The REST client that fits this robot. Raises InvalidArgumentError when
        its generation is unknown; `classic_rest()` and `prime_rest()` are for
        callers who know it."""
        generation = self.generation(blid)
        if generation == PRIME:
            return self.prime_rest()
        if generation == CLASSIC:
            return self.classic_rest()
        raise InvalidArgumentError(
            f"sku={self.robots[blid].sku!r} of {mask_id(blid)} is in neither SKU table; "
            "use classic_rest() or prime_rest() if you know which it is"
        )

    async def prime_robot(
        self, blid: str, *, auto_refresh: bool = False, allow_classic: bool = False
    ) -> PrimeRobot:
        """A robot to connect to over the cloud. Does not log in again and does
        not connect; call `connect()` on it.

        `auto_refresh=True` renews the login before it expires, about every
        hour. Without it the connection cannot be rebuilt after that.

        Raises InvalidArgumentError for a Classic robot. `allow_classic=True`
        builds it all the same: Combo Essentials took commands this way, but for
        some the cloud refused to report their state.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#stay-connected"""
        if self.generation(blid) == CLASSIC and not allow_classic:
            raise InvalidArgumentError(
                f"{mask_id(blid)} is a Classic robot; PrimeRobot is for Prime robots"
            )
        return self._prime_robot(
            blid, channel=self._connection_for(blid).channel(blid), auto_refresh=auto_refresh)

    def _robot_of_home(self, blid: str) -> PrimeRobot:
        """One that connects itself, at its first call."""
        return self._prime_robot(blid, channel=None, auto_refresh=True)

    def _prime_robot(
        self, blid: str, *, channel: RobotChannel | None, auto_refresh: bool
    ) -> PrimeRobot:
        robot = assemble_prime_robot(
            self._session, self._login_result, blid,
            mqtt_client=channel,
            relogin=functools.partial(self._prime_relogin, blid) if auto_refresh else None,
            request_timeout=self.request_timeout,
            from_classic=self.generation(blid) == CLASSIC,
            listed=lambda: self.robots,
            open_channel=(
                None if channel is not None
                else lambda: self._connection_for(blid).channel(blid)),
        )
        if auto_refresh:
            self._attach(robot._rest)  # noqa: SLF001 - the account owns its clients' relogin
        self._prime_robots.add(robot)
        self._prime_sessions.add(robot._session)  # noqa: SLF001 - closed with the account
        return robot

    def _connection_for(self, blid: str) -> PrimeMqttClient:
        """The connection this robot shares with the others of its token.

        Found by the client id in use, then by the robots a token names: a
        second connection with the same client id would throw out the first."""
        token = self._login_result.token_for_blid(blid)
        for connection in self._connections:
            if connection.client_id == token.client_id:
                return connection
        for connection in self._connections:
            if connection.covers(blid):
                return connection
        connection = PrimeMqttClient(token, self._login_result.mqtt_endpoint, blid)
        self._connections.append(connection)
        return connection

    #: Above the robot's own margin, so that a token handed over is not due
    #: again at once.
    PRIME_TOKEN_FRESH_SECONDS = PrimeMqttClient.REFRESH_MARGIN_SECONDS + 60

    #: How long a failed login answers for everyone who asks. Robots retrying on
    #: their own would keep a locked account locked.
    FAILURE_REUSE_SECONDS = 30.0

    #: The same for a refused login: a locked account or a wrong password. Each
    #: attempt counts towards the lock, and a robot asks every minute.
    REFUSAL_REUSE_SECONDS = 15 * 60.0

    async def _prime_relogin(self, blid: str) -> LoginResult:
        """A login with a fresh MQTT token for this robot: the current one if
        another robot has just logged in, else a new one."""
        async with self._relogin_lock:
            token = self._login_result.token_for_blid(blid)
            remaining = token.seconds_until_expiry()
            refused = any(
                connection.token_refused and connection._token is token  # noqa: SLF001 - ours
                for connection in self._connections)
            if refused:
                now = time.monotonic()
                last = self._login_for_refused_token_at
                if last is not None and now - last < self.REFUSAL_REUSE_SECONDS:
                    # The last login did not help, so the cause is another one.
                    return self._login_result
                _LOGGER.info(
                    "roombapy-prime: the cloud refused a token before its time was over; "
                    "logging in again")
                await self._login()
                self._login_for_refused_token_at = now
            elif remaining is None or remaining <= self.PRIME_TOKEN_FRESH_SECONDS:
                await self._login()
            return self._login_result

    async def ensure_mqtt_token(
        self, blid: str, min_remaining: float = PRIME_TOKEN_FRESH_SECONDS
    ) -> LoginResult:
        """The login, renewed first if the MQTT token of this robot has less than
        `min_remaining` seconds left.

        For an application that hands a token to a robot itself. A robot with
        `auto_refresh` does not need it. A token without an expiry is judged by
        the age of the login. Raises AuthError, and UnknownRobotError for a robot
        of another account."""
        self.generation(blid)
        async with self._relogin_lock:
            remaining = self._login_result.token_for_blid(blid).seconds_until_expiry()
            if remaining is None:
                fresh = time.monotonic() - self._login_at < min_remaining
            else:
                fresh = remaining >= min_remaining
            if not fresh:
                await self._login()
            return self._login_result

    async def relogin(self) -> LoginResult:
        """Log in again now and return the new login. Clients do this on their
        own on HTTP 403. Raises AuthError, for 30 seconds the same one again.

        After a refused login the robots and clients wait 15 minutes before they
        try again; this call does not."""
        async with self._relogin_lock:
            await self._login(asked_by_caller=True)
            return self._login_result

    def _attach(self, client: _ClientT) -> _ClientT:
        """Let the client renew its login through the account."""
        async def relogin() -> LoginResult:
            return await self._refresh(client._credentials)

        client._relogin = relogin
        return client

    async def _refresh(self, stale: CloudCredentials) -> LoginResult:
        """The current login if it is newer than the caller's credentials, else a
        new one. Clients that ask together share it.

        A 403 that a new login does not cure is not worth one per call."""
        async with self._relogin_lock:
            if self._login_result.credentials is not stale:
                return self._login_result
            now = time.monotonic()
            if (self._login_for_403_at is not None
                    and now - self._login_for_403_at < self.REFUSAL_REUSE_SECONDS):
                # The last login did not help, so the call itself is refused.
                return self._login_result
            await self._login()
            self._login_for_403_at = now
            return self._login_result

    async def _login(self, *, asked_by_caller: bool = False) -> LoginResult:
        """Log in, or raise the last failure again if it is recent. Call it with
        the lock held."""
        if self._failure is not None:
            failed_at, failure = self._failure
            refused = isinstance(failure, AuthCredentialsError) and not asked_by_caller
            reuse = self.REFUSAL_REUSE_SECONDS if refused else self.FAILURE_REUSE_SECONDS
            if time.monotonic() - failed_at < reuse:
                raise copy_of(failure)
        try:
            result = await login(
                self._session, self._username, self._password, self._country_code,
                app_id=self.app_id, request_timeout=self.request_timeout,
            )
        # Kept for the next caller, and raised.
        except Exception as exc:
            self._failure = (time.monotonic(), copy_of(exc))
            raise
        self._failure = None
        self._login_at = time.monotonic()
        # Before the robots are told: they may read it.
        self._login_result = result
        for robot in tuple(self._prime_robots):
            robot._session.check_prefix(result)
        # It can list other robots.
        for news in self._waiting_for_logins:
            news.set()
        return result
