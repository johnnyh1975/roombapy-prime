"""One iRobot account: one login, shared by every robot on it.

WHY IT EXISTS (0.4.0). Login, credentials and the session belong to the
ACCOUNT; only the robots differ. Until now this library offered one
entry point per Prime robot (PrimeFactory), and a Classic caller would
have needed a second one next to it -- two ways into the same account,
each with its own login. iRobot limits how many sessions an account may
hold, and the error it answers with (AuthRateLimitedError, "close the
iRobot app and try again") is exactly what two logins where one would do
brings closer.

CloudAccount is the one way in:

    account = await CloudAccount.login(session, username, password, "DE")
    account.robots                  # every robot on the account
    account.generation(blid)        # "prime", "classic", or None (unknown)
    account.rest(blid)              # ClassicRestClient or PrimeRestClient
    await account.prime_robot(blid) # PrimeRobot with MQTT, Prime only

WHAT IS DELIBERATELY NOT HERE: one robot class for both generations.
Such a class would carry methods that fail at runtime for one of them --
get_pmaps() on a Prime robot, MQTT commands on a Classic one. The clients
stay separate; the account only hands out the right one.

UNKNOWN IS AN ANSWER. The SKU tables are incomplete for models nobody has
tested. rest(blid) refuses a robot of unknown generation rather than
guess; a caller who knows better uses classic_rest() or prime_rest().

ONE RELOGIN FOR ALL CLIENTS. Every REST client this account hands out
relogs through the account on HTTP 403. Clients that hit 403 together
wait for a single login, and a client still holding credentials the
account has already replaced picks up the new ones instead of logging in
again.

ONE LOGIN FOR EVERY PRIME ROBOT TOO (0.5.0b2). prime_robot(auto_refresh=True)
gives the robot the account's relogin instead of one of its own. A robot
whose MQTT token is due takes the account's current login if that one
already carries a fresh token for it -- another robot logged in a moment
ago -- and only logs in when it does not. Three Prime robots from one
login refresh with one login, not three, and the robot's REST client
relogs through the account like every other client.

ONE MQTT CONNECTION FOR THEM AS WELL (0.9.0, #91). The login gives every
robot one connection token, with one client id, and AWS IoT drops the
older of two connections that use the same id. A connection per robot
made two Prime robots on one account evict each other every few seconds
(@mattdmrc, @Baby-scarf). prime_robot() now hands each robot a channel
of the account's connection for its token (PrimeMqttClient.channel());
robots of one token share it, and it closes with the last of them.

A FAILED LOGIN ANSWERS FOR HALF A MINUTE. Against a locked account every
attempt extends the lock; robots retrying on their own schedules would
keep it locked. The failure is handed to anyone asking within
FAILURE_REUSE_SECONDS instead of a new attempt.
"""
from __future__ import annotations

import asyncio
import functools
import time
from weakref import WeakSet
from typing import Any, TypeVar

import aiohttp

from .auth import (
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
from .errors import InvalidArgumentError
from .mqtt_client import PrimeMqttClient
from .prime_factory import build_prime_robot
from .prime_robot import PrimeRobot
from .rest import ClassicRestClient, CloudRestClient, PrimeRestClient

_ClientT = TypeVar("_ClientT", bound=CloudRestClient)

#: Generation names, as generation() returns them.
PRIME = "prime"
CLASSIC = "classic"

#: The app id login() uses unless told otherwise.
DEFAULT_APP_ID = _APP_ID


class CloudAccount:
    """An iRobot account after login. Build one with CloudAccount.login()."""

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
        #: The last failed login and when (monotonic), see _login().
        self._failure: tuple[float, Exception] | None = None
        #: When the current login was made (monotonic). The one handed
        #: in counts as made now: login() builds the account right after.
        self._login_at = time.monotonic()
        #: The MQTT connections Prime robots share, one per client id
        #: (0.9.0) -- see prime_robot().
        self._connections: list[PrimeMqttClient] = []
        # Observe successful account logins for companions too, including
        # REST-only renewals. No routing state or connection lock is shared.
        self._prime_robots: WeakSet[PrimeRobot] = WeakSet()
        #: The id this account logged in with. Classic's mission history
        #: sends it again, so the Classic client gets it too.
        self.app_id = app_id
        #: Seconds per HTTP request, for every login this account makes
        #: and every client it hands out (None: no limit).
        self.request_timeout = request_timeout

    async def close(self) -> None:
        """Disconnects every robot this account built and closes their
        shared connections (1.0). Idempotent. The aiohttp session is the
        caller's and stays open.

        Until 1.0 nothing did this: a caller had to disconnect each robot,
        and the account kept its connections listed for good."""
        for robot in list(self._prime_robots):
            await robot.disconnect()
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
        """Logs in once and returns the account. Raises the auth errors
        login() raises (AuthCredentialsError, AuthRateLimitedError, ...)."""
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
        """The current login -- replaced whenever the account relogs."""
        return self._login_result

    @property
    def robots(self) -> dict[str, RobotLoginEntry]:
        """Every robot on the account, keyed by BLID."""
        return self._login_result.robots

    def generation(self, blid: str) -> str | None:
        """PRIME, CLASSIC, or None when the SKU is in neither table.
        Raises KeyError for a BLID that is not on this account."""
        entry = self.robots.get(blid)
        if entry is None:
            raise KeyError(f"{mask_id(blid)} is not a robot on this account")
        if is_prime_sku(entry.sku):
            return PRIME
        if is_classic_sku(entry.sku):
            return CLASSIC
        return None

    def classic_rest(self) -> ClassicRestClient:
        """A Classic REST client on this account's session and login."""
        return self._attach(ClassicRestClient(
            self._session,
            self._login_result.http_base_auth,
            self._login_result.credentials,
            app_id=self.app_id,
            request_timeout=self.request_timeout,
        ))

    def prime_rest(self) -> PrimeRestClient:
        """A Prime REST client on this account's session and login."""
        return self._attach(PrimeRestClient(
            self._session,
            self._login_result.http_base_auth,
            self._login_result.credentials,
            request_timeout=self.request_timeout,
        ))

    async def get_associated_robots_raw(self) -> Any:
        """The account's robot associations, as the Prime app lists
        them -- see CloudRestClient.get_associated_robots_raw(). NEW in
        0.7.1. Generation-neutral: the call belongs to the account, not
        to a robot, so it works when the login listed none."""
        client = self._attach(CloudRestClient(
            self._session,
            self._login_result.http_base_auth,
            self._login_result.credentials,
            request_timeout=self.request_timeout,
        ))
        return await client.get_associated_robots_raw()

    def rest(self, blid: str) -> ClassicRestClient | PrimeRestClient:
        """The REST client for this robot's generation. Raises
        ValueError when the generation is unknown -- see the module
        docstring for why that is not guessed."""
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
        """A PrimeRobot for this BLID, built from this account's login --
        no second login. Refuses a robot known to be Classic, unless
        allow_classic.

        auto_refresh=True: the robot renews its MQTT token through this
        account, and its REST client relogs through it on HTTP 403 --
        see the module docstring.

        allow_classic=True (0.9.4): build it for a Classic robot all the
        same, over the cloud. 0.9.3 moved the Vac and Combo Essential to
        Classic, and a caller that had set one up this way before -- where
        it worked -- lost it outright. Whether a Classic robot answers
        everything a PrimeRobot asks is not known: the Essentials took its
        commands, and on some the cloud refused the status subscriptions.
        The caller decides, and says so."""
        if self.generation(blid) == CLASSIC and not allow_classic:
            raise InvalidArgumentError(
                f"{mask_id(blid)} is a Classic robot; PrimeRobot is for Prime robots"
            )
        robot = await build_prime_robot(
            mqtt_client=self._connection_for(blid).channel(blid),
            session=self._session,
            username=self._username,
            password=self._password,
            country_code=self._country_code,
            blid=blid,
            login_result=self._login_result,
            relogin=functools.partial(self._prime_relogin, blid) if auto_refresh else None,
            app_id=self.app_id,
            request_timeout=self.request_timeout,
        )
        if auto_refresh:
            self._attach(robot._rest)  # noqa: SLF001 - the account owns its clients' relogin
        self._prime_robots.add(robot)
        return robot

    def _connection_for(self, blid: str) -> PrimeMqttClient:
        """The connection a robot shares with the others of its token
        (0.9.0): the one already using the token's client id, else one
        whose token names the robot, else a new one.

        BY THE ID A CONNECTION USES NOW, so one whose token was renewed is
        found. And by the robots its token names as well: should a new
        login ever bring a new client id, a robot added after it must
        still join the connection of its companions -- a second
        connection would take that id over at its first renewal, and the
        two would evict each other again."""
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

    #: A token with more than this many seconds left is fresh enough to
    #: hand to a robot whose own is due. One minute above the robot's own
    #: refresh margin, so a token handed over is not due again at once.
    PRIME_TOKEN_FRESH_SECONDS = PrimeMqttClient.REFRESH_MARGIN_SECONDS + 60

    #: How long a failed login answers for everyone who asks.
    FAILURE_REUSE_SECONDS = 30.0

    async def _prime_relogin(self, blid: str) -> LoginResult:
        """A login whose MQTT token for `blid` is fresh: the current one
        if it already is (another robot just logged in), a new one if not.
        One login for every robot that asks at once."""
        async with self._relogin_lock:
            remaining = self._login_result.token_for_blid(blid).seconds_until_expiry()
            if remaining is not None and remaining > self.PRIME_TOKEN_FRESH_SECONDS:
                return self._login_result
            await self._login()
            return self._login_result

    async def ensure_mqtt_token(
        self, blid: str, min_remaining: float = PRIME_TOKEN_FRESH_SECONDS
    ) -> LoginResult:
        """The login, made again first if the MQTT token for `blid` has
        less than `min_remaining` seconds left (1.0).

        A token without a stated expiry is judged by the login's age:
        a login younger than `min_remaining` counts as fresh. Robots
        asking at once share one new login, and a failed login answers
        for FAILURE_REUSE_SECONDS, as for every login of this account --
        against a locked account each attempt extends the lock.

        For an application that hands a robot a token itself, before
        connecting it. A robot built with auto_refresh renews its own."""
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
        """Logs in again now, with the same app id, and returns the new
        login. Clients relog on their own on HTTP 403; this is for a
        caller that knows the login has gone stale."""
        async with self._relogin_lock:
            await self._login()
            return self._login_result

    def _attach(self, client: _ClientT) -> _ClientT:
        """Routes the client's 403 relogin through the account."""
        async def relogin() -> LoginResult:
            return await self._refresh(client._credentials)

        client._relogin = relogin
        return client

    async def _refresh(self, stale: CloudCredentials) -> LoginResult:
        """One login for however many clients noticed at once. A client
        whose credentials the account has already replaced gets the
        current login without a new one."""
        async with self._relogin_lock:
            if self._login_result.credentials is not stale:
                return self._login_result
            await self._login()
            return self._login_result

    async def _login(self) -> LoginResult:
        """A new login -- or the last failure, if it is recent. Called
        under the relogin lock."""
        now = time.monotonic()
        if self._failure is not None and now - self._failure[0] < self.FAILURE_REUSE_SECONDS:
            raise self._failure[1]
        try:
            result = await login(
                self._session, self._username, self._password, self._country_code,
                app_id=self.app_id, request_timeout=self.request_timeout,
            )
        except Exception as exc:
            self._failure = (time.monotonic(), exc)
            raise
        self._failure = None
        self._login_at = time.monotonic()
        # Observers may read login_result or build a new handle immediately.
        # Publish the snapshot first, under the same existing account lock.
        self._login_result = result
        for robot in tuple(self._prime_robots):
            robot._check_topic_prefix(result)
        return result
