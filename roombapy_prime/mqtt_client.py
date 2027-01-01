"""The MQTT connection to iRobot's cloud, for Prime robots.

`PrimeRobot` is what applications use. This module opens the connection, reads
and writes shadows, publishes commands and hands out messages. It uses
aiomqtt, on the event loop.

The client id has to be the one from the login. A wildcard such as `shadow/#`
makes the cloud close the connection.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md
"""
from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import logging
import math
import os
import ssl
import time
from dataclasses import dataclass
from json.decoder import JSONDecodeError
from typing import Any, NoReturn
from collections.abc import Callable

import aiomqtt
import paho.mqtt.client as mqtt
from aiomqtt import MqttCodeError, MqttError
from aiomqtt.exceptions import MqttConnectError

from ._redact import mask_id as mask_id
from ._redact import redact_ids
from ._redact import redact_topic as redact_topic
from ._redact import redact_topics as redact_topics
from .errors import CloudError, CloudErrorReason

from .auth import ConnectionToken, _ssl_diagnosis

_LOGGER = logging.getLogger(__name__)

#: Seconds between pings, as in the iRobot app. iRobot's cloud closes a
#: connection that has been idle for CLOUD_IDLE_LIMIT_SEC.
KEEPALIVE_SEC = 20
#: Measured in Roomba+ issue 297.
CLOUD_IDLE_LIMIT_SEC = 60


def _suback_is_failure(reason_code: Any) -> bool:
    """Whether the broker refused the subscription (0x80 and above).

    paho passes objects, not numbers. An unknown type counts as no failure: a
    missed refusal does less harm than an exception here."""
    is_failure = getattr(reason_code, "is_failure", None)
    if isinstance(is_failure, bool):
        return is_failure
    raw = getattr(reason_code, "value", reason_code)
    try:
        return int(raw) >= 0x80
    except (TypeError, ValueError):
        _LOGGER.debug("roombapy-prime: unrecognized SUBACK reason code %r", reason_code)
        return False


class ShadowError(CloudError):
    """A connection, a shadow read or write, or a publish failed. `reason`
    says why; every raise names one."""


class SubscriptionRejectedError(CloudError):
    """A subscription failed. `reason` is SUBSCRIPTION_REJECTED when the
    cloud refused the topic, SUBSCRIPTION_NOT_SENT when the request never left.

    Not a ShadowError: every `watch_*()` call can raise it."""

    reason: CloudErrorReason = CloudErrorReason.SUBSCRIPTION_REJECTED


class ShadowSSLError(ShadowError):
    """iRobot's certificate could not be checked. `reason` tells a problem of
    this computer from an expired certificate."""

    reason: CloudErrorReason = CloudErrorReason.SSL_UNVERIFIED


class ShadowConnectionError(ShadowError):
    """No connection could be made. The cause may be iRobot's side or the
    local network. A broker that does not answer is a ShadowError with the
    reason TIMEOUT."""

    reason: CloudErrorReason = CloudErrorReason.CONNECTION_FAILED


def closed_error(what: str) -> ShadowConnectionError:
    return ShadowConnectionError(f"{what} was closed", reason=CloudErrorReason.NOT_CONNECTED)


def _raise_clear_ssl_error(exc: ssl.SSLError) -> NoReturn:
    """Raise the ShadowSSLError for a certificate failure."""
    reason, message = _ssl_diagnosis(exc)
    raise ShadowSSLError(message, reason=reason) from exc


def _raise_clear_connection_error(exc: OSError) -> NoReturn:
    """Raise the ShadowConnectionError for a connection that was not made."""
    raise ShadowConnectionError(
        "Could not connect to iRobot's cloud servers. This could be a "
        "temporary problem with iRobot's servers, or with your own "
        "internet connection -- check that other internet-dependent "
        "services are working, and try again in a few minutes."
    ) from exc


@dataclass
class ShadowResponse:
    """A message: the topic it came on, and its content as an object, or as
    text when it is not a JSON object."""

    topic: str
    payload: dict[str, Any] | str


def _shadow_base(blid: str, named: str | None) -> str:
    """The start of a shadow's topics; `named=None` is the unnamed shadow."""
    if named:
        return f"$aws/things/{blid}/shadow/name/{named}"
    return f"$aws/things/{blid}/shadow"


def _abandon(client: aiomqtt.Client) -> None:
    """Close what a failed connect may have left open, as well as possible.

    A late CONNACK still completes the connection, and nobody would own it.
    aiomqtt cannot close a client that failed to enter, so paho is asked
    directly."""
    # A cancelled wait leaves aiomqtt's future cancelled, and paho's disconnect
    # callback would raise before it closes the socket. A fresh future
    # avoids that.
    connected = getattr(client, "_connected", None)
    if isinstance(connected, asyncio.Future) and connected.cancelled():
        with contextlib.suppress(RuntimeError):
            client._connected = asyncio.get_running_loop().create_future()  # noqa: SLF001
    paho_client = getattr(client, "_client", None)
    if paho_client is None:
        return
    try:
        paho_client.disconnect()
    # Nobody waits for the end of this connection.
    except Exception:  # noqa: BLE001
        _LOGGER.debug("roombapy-prime: could not close an abandoned connection", exc_info=True)


def _raise_connect_error(exc: MqttError, timeout: float) -> NoReturn:
    """Raise the ShadowError for a failed connect.

    aiomqtt wraps each cause in MqttError and hides it from the traceback;
    `__context__` still has it."""
    original = exc.__cause__ or exc.__context__
    # First, because its context is a TimeoutError, which is an OSError. A
    # timeout of the socket has another text.
    if str(exc) == "Operation timed out":
        raise ShadowError(
            f"Connect timed out after {timeout}s", reason=CloudErrorReason.TIMEOUT
        ) from exc
    if isinstance(original, ssl.SSLError):
        _raise_clear_ssl_error(original)
    if isinstance(original, OSError):
        _raise_clear_connection_error(original)
    if isinstance(exc, MqttConnectError):
        raise ShadowError(
            f"Connect failed: {exc}", reason=CloudErrorReason.CONNECT_REFUSED
        ) from exc
    raise ShadowError(
        f"Connect failed: {exc}", reason=CloudErrorReason.CONNECTION_FAILED
    ) from exc


def _describe_disconnect(exc: BaseException | None) -> str | None:
    """The reason for a drop as text, None without one."""
    if exc is None:
        return None
    return str(exc) or type(exc).__name__


class _DebugOnlyLogger(logging.Logger):
    """Passes on what paho and aiomqtt log, at DEBUG and with ids masked: their lines
    name topics and the client id in full.

    They log each reset of a connection as an error. This library reports drops
    itself, with the broker's reason."""

    def __init__(self, target: logging.Logger) -> None:
        super().__init__(target.name)
        self._target = target

    def isEnabledFor(self, level: int) -> bool:  # noqa: N802 - logging's name
        return self._target.isEnabledFor(logging.DEBUG)

    def _log(
        self,
        level: int,
        msg: object,
        args: Any,
        exc_info: Any = None,
        extra: Any = None,
        stack_info: bool = False,
        stacklevel: int = 1,
    ) -> None:
        if self._target.isEnabledFor(logging.DEBUG):
            text = redact_ids(str(msg) % args if args else str(msg))
            self._target._log(  # noqa: SLF001
                logging.DEBUG, text, (), exc_info=exc_info, extra=extra,
                stack_info=stack_info, stacklevel=stacklevel + 1,
            )


#: Clean-up tasks nobody awaits, referenced until they finish.
_BACKGROUND: set[asyncio.Task[Any]] = set()


async def _close_quietly(client: aiomqtt.Client) -> None:
    try:
        await client.__aexit__(None, None, None)
    # Nobody waits for the end of this connection.
    except Exception:  # noqa: BLE001
        _LOGGER.debug("roombapy-prime: could not close a discarded connection", exc_info=True)


def _discard_late_connection(
    client: aiomqtt.Client, enter: asyncio.Future[Any], closings: list[asyncio.Task[Any]]
) -> None:
    """Close a connection whose connect() was cancelled.

    aiomqtt connects in a worker thread that a cancelled await does not stop, so
    the connection comes up with nobody holding it."""
    if enter.cancelled():
        _abandon(client)
        return
    if enter.exception() is not None:
        _abandon(client)
        return
    task = asyncio.ensure_future(_close_quietly(client))
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)
    closings.append(task)


class ConnectionShare:
    """What the robots on one connection share: the lock for repairing it and
    the record of its drops. So a drop is repaired and logged once."""

    def __init__(self) -> None:
        #: For repairing the connection and for renewing its token.
        self.lock = asyncio.Lock()
        #: The last connection whose drop was logged.
        self.drop_reported_generation = 0
        #: When recent drops happened, for the warning about too many.
        self.recent_drops: list[float] = []


class PrimeMqttClient:
    """One MQTT connection, for one robot or several.

    The cloud keeps one connection per client id, and one login gives all its
    robots the same id. So they share a connection: methods about a robot take
    `blid`, and `channel()` returns a view that fills it in.

    It notices a drop and reports it through `wait_for_disconnect()`.
    Repairing it is up to the watchers in prime_robot.py.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#the-mqtt-connection"""

    def __init__(self, token: ConnectionToken, endpoint: str, blid: str) -> None:
        self._token = token
        self._endpoint = endpoint
        self._blid = blid
        self.share = ConnectionShare()
        self._channels: list[RobotChannel] = []
        self._client: aiomqtt.Client | None = None
        self._connected = False
        #: Hands out messages; its end means that the connection has ended.
        self._pump_task: asyncio.Task[None] | None = None
        #: Waiters for one answer, removed by the first message on their topic.
        self._pending: dict[str, list[Callable[[ShadowResponse], None]]] = {}
        #: Callbacks of the watchers, until unsubscribe().
        self._persistent: dict[str, list[Callable[[ShadowResponse], None]]] = {}
        #: Answer topics that are subscribed, longest unused first. Subscribing one
        #: again can leave the next read without an answer.
        self._subscribed_topics: dict[str, None] = {}
        #: Subscriptions by topic; those still running have no SUBACK yet.
        self._subscribe_tasks: dict[str, asyncio.Task[Any]] = {}
        #: Topics of the last subscribe without a SUBACK in time.
        self.last_subscribe_unconfirmed: list[str] = []
        self.subscribe_unconfirmed_count = 0
        #: Keeps shadow requests and token swaps out of each other's way.
        self._lock = asyncio.Lock()
        #: One event for each waiting wait_for_disconnect().
        self._disconnect_waiters: list[asyncio.Event] = []
        #: One connect, reconnect or close at a time.
        self._reconnect_lock = asyncio.Lock()
        #: Counts successful connects.
        self._generation = 0
        #: How recent connections ended: (reason, deliberate) by generation.
        self._ends: dict[int, tuple[str, bool]] = {}
        #: Set by disconnect(). A closed client does not reconnect on its own.
        self._closed = False
        #: Counts disconnect() calls: a connect() opens only if none came after it.
        self._close_requests = 0
        self._reopened = asyncio.Event()
        #: Replaced and set when the connection comes up or is closed.
        self._state_changed = asyncio.Event()
        #: A cancelled connect that may still finish. The next one waits for it, or
        #: two connections would use one client id.
        self._late: tuple[asyncio.Future[Any], list[asyncio.Task[Any]], float] | None = None
        #: Subscriptions without a SUBACK. Cancelled only when the connection ends:
        #: aiomqtt logs the SUBACK of a cancelled one as an error.
        self._inflight: set[asyncio.Task[Any]] = set()

        #: Set while this library closes the connection itself.
        self._deliberate_disconnect = False
        self._was_deliberate = False
        self._disconnect_reason: str | None = None

    def _build_client(self, timeout: float) -> aiomqtt.Client:
        try:
            import certifi
            own = os.environ.get("SSL_CERT_FILE")
            ca_certs: str | None = own if own and os.path.isfile(own) else certifi.where()
        except ImportError:  # pragma: no cover - certifi is a dependency
            ca_certs = None
        return aiomqtt.Client(
            self._endpoint,
            443,
            identifier=self._token.client_id,
            protocol=aiomqtt.ProtocolVersion.V311,
            transport="websockets",
            websocket_path="/mqtt",
            websocket_headers={
                "x-amz-customauthorizer-name": self._token.iot_authorizer_name,
                "x-amz-customauthorizer-signature": self._token.iot_signature,
                "x-irobot-auth": self._token.iot_token,
            },
            # Loaded in aiomqtt's executor, so that it does not block the event loop.
            tls_params=aiomqtt.TLSParameters(
                ca_certs=ca_certs, tls_version=ssl.PROTOCOL_TLS_CLIENT
            ),
            keepalive=KEEPALIVE_SEC,
            # As in the iRobot app. With paho's 20, restoring many subscriptions would
            # queue.
            max_inflight_messages=1000,
            timeout=timeout,
            logger=_DebugOnlyLogger(_LOGGER.getChild("paho")),
        )

    async def connect(self, timeout: float = 10.0) -> None:
        """Open the connection and restore the subscriptions of running
        watchers. Does nothing when it is open: a second connection with the same
        client id would throw out the first.

        Raises ShadowError or a subclass."""
        # A disconnect() that comes while this runs must win.
        close_requests = self._close_requests
        async with self._reconnect_lock:
            if self._connected:
                _LOGGER.debug("roombapy-prime: connect() on a connected client -- nothing to do")
                if self._close_requests == close_requests:
                    self._set_closed(False)
                return
            await self._open(timeout)
            # Only now: a failed connect leaves a closed client closed.
            if self._close_requests == close_requests:
                self._set_closed(False)
            if self._persistent:
                await self._subscribe_and_wait(list(self._persistent), revive=False)

    async def _open(self, timeout: float) -> None:
        _LOGGER.debug(
            "roombapy-prime: connecting blid=%s with client_id=%s",
            mask_id(self._blid), mask_id(self._token.client_id),
        )
        await self._settle_late_connection()
        client = self._build_client(timeout)
        # A new session has no subscriptions.
        self._subscribed_topics.clear()
        # Shielded: a cancelled caller must not leave a handshake behind that
        # nobody owns.
        enter = asyncio.ensure_future(client.__aenter__())
        try:
            await asyncio.shield(enter)
        except asyncio.CancelledError:
            closings: list[asyncio.Task[Any]] = []
            if enter.done():
                _discard_late_connection(client, enter, closings)
            else:
                enter.add_done_callback(
                    functools.partial(_discard_late_connection, client, closings=closings)
                )
            self._late = (enter, closings, timeout)
            raise
        except MqttError as exc:
            _abandon(client)
            _raise_connect_error(exc, timeout)
        except BaseException:
            _abandon(client)
            raise
        self._client = client
        self._connected = True
        self._generation += 1
        self._pump_task = asyncio.get_running_loop().create_task(self._pump(client))
        self._signal_state_change()

    async def _settle_late_connection(self) -> None:
        """Wait until a cancelled connect and the close of its connection are
        done."""
        late, self._late = self._late, None
        if late is None:
            return
        enter, closings, timeout = late
        if not enter.done():
            await asyncio.wait({enter}, timeout=timeout + 5.0)
        # The callback of the connect schedules the close.
        await asyncio.sleep(0)  # the done-callback schedules the close
        if closings:
            await asyncio.wait(closings, timeout=5.0)

    def _set_closed(self, closed: bool) -> None:
        self._closed = closed
        if closed:
            self._reopened.clear()
        else:
            self._reopened.set()
        self._signal_state_change()

    def _signal_state_change(self) -> None:
        event, self._state_changed = self._state_changed, asyncio.Event()
        event.set()

    async def _pump(self, client: aiomqtt.Client) -> None:
        """Hand out each message until the connection ends, then report the end.
        The only reader of `client.messages`."""
        reason: str | None = None
        try:
            async for message in client.messages:
                self._dispatch(str(message.topic), message.payload)
        except MqttError as exc:
            # The cause holds the broker's reason. Our own close has none.
            reason = _describe_disconnect(exc.__cause__)
        finally:
            # Only the current connection reports, and only once.
            if client is self._client and self._connected:
                self._connection_lost(reason)

    def _connection_lost(self, reason: str | None) -> None:
        self._connected = False
        self._subscribed_topics.clear()
        inflight, self._inflight = self._inflight, set()
        for task in inflight:
            task.cancel()
        self._subscribe_tasks.clear()
        self._disconnect_reason = (
            "deliberate: token refresh or reconnect"
            if self._deliberate_disconnect
            else (reason or "Normal disconnection")
        )
        self._was_deliberate = self._deliberate_disconnect
        self._deliberate_disconnect = False
        self._ends[self._generation] = (self._disconnect_reason, self._was_deliberate)
        for old in [g for g in self._ends if g < self._generation - 8]:
            del self._ends[old]
        self._wake_waiters()

    def _wake_waiters(self) -> None:
        waiters, self._disconnect_waiters = self._disconnect_waiters, []
        for event in waiters:
            event.set()

    async def disconnect(self, deliberate: bool = True) -> None:
        """Close the connection for good: nothing reopens it until connect().

        Watchers wait; they do not report it as a drop. A reconnect in progress
        finishes first and is then closed. `deliberate=False` reports the close as a
        drop."""
        self._close_requests += 1
        self._set_closed(True)
        async with self._reconnect_lock:
            self._set_closed(True)
            await self._close(deliberate)
            await self._settle_late_connection()

    async def _close(self, deliberate: bool) -> None:
        """Close the connection. `deliberate` keeps the watchers from reporting a
        drop and from reconnecting."""
        client, pump = self._client, self._pump_task
        if client is None or not self._connected:
            return
        self._deliberate_disconnect = deliberate
        try:
            try:
                await client.__aexit__(None, None, None)
            except MqttError as exc:
                _LOGGER.debug("roombapy-prime: disconnect of a dead connection -- %s", exc)
            if pump is not None and not pump.done():
                # Its end records the drop as ours before anything reconnects. wait(),
                # because wait_for() would pass on the task's own cancellation.
                await asyncio.wait({pump}, timeout=5.0)
                if not pump.done():
                    pump.cancel()
            if self._connected and self._client is client:
                self._connection_lost(None)
        finally:
            # A connection that had dropped already reports nothing more, and the
            # flag would mark the next real drop as deliberate.
            self._deliberate_disconnect = False

    @property
    def generation(self) -> int:
        """Counts connections. A watcher remembers the one it watches."""
        return self._generation

    @property
    def client_id(self) -> str:
        """The client id from the login."""
        return self._token.client_id

    def covers(self, blid: str) -> bool:
        """Whether this connection's token is good for this robot."""
        return blid == self._blid or blid in (self._token.devices or ())

    def channel(self, blid: str) -> RobotChannel:
        """This robot's view of the connection, closed until its connect(). The
        connection closes with the last open channel."""
        view = RobotChannel(self, blid)
        self._channels.append(view)
        return view

    def _release(self, view: RobotChannel) -> bool:
        """Whether the channel now closing is the last open one."""
        return not any(c is not view and not c.closed_by_robot for c in self._channels)

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def closed(self) -> bool:
        """True from disconnect() until the next connect()."""
        return self._closed

    @property
    def disconnect_reason(self) -> str | None:
        """Why the last connection ended or the last reconnect failed."""
        return self._disconnect_reason

    def ended(self, generation: int) -> tuple[str, bool] | None:
        """How this connection ended, as (reason, deliberate). None while it is up
        or when it is too long ago."""
        return self._ends.get(generation)

    async def wait_until_settled(self) -> None:
        """Return once no connect, reconnect or close is in progress."""
        async with self._reconnect_lock:
            pass

    async def wait_for_state_change(self, timeout: float) -> None:
        """Return when the connection comes up or is closed for good, at the latest
        after `timeout`."""
        if self._connected or self._closed:
            return
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._state_changed.wait(), timeout)

    async def wait_until_open(self) -> None:
        """Return once the client is not closed."""
        while self._closed:
            await self._reopened.wait()

    #: How long before its expiry a token is renewed.
    REFRESH_MARGIN_SECONDS = 300

    def seconds_until_token_refresh_due(self) -> float | None:
        """Seconds until the token should be renewed, None when its expiry is not
        known."""
        remaining = self._token.seconds_until_expiry()
        if remaining is None:
            return None
        return max(remaining - self.REFRESH_MARGIN_SECONDS, 0.0)

    async def use_token(self, new_token: ConnectionToken) -> None:
        """Take a new token for the next connect(). `replace_token()` is for a connection
        that stands."""
        async with self._lock:
            self._token = new_token

    async def replace_token(self, new_token: ConnectionToken, timeout: float = 10.0) -> None:
        """Reconnect with a new token and restore the subscriptions. Waits for a
        running read or write, and the next one waits for it."""
        async with self._lock:
            self._token = new_token
            await self.reconnect(timeout=timeout, force=True)

    async def reconnect(
        self, timeout: float = 10.0, *, force: bool = False, if_generation: int | None = None
    ) -> None:
        """Connect again and restore the subscriptions.

        Callers are served one at a time. When a newer connection than
        `if_generation` is up already, nothing happens, except with `force`. A
        watcher that has been waiting should pass the generation it saw, or it
        tears down what somebody else has just repaired.

        A failure is reported like a drop, so that the watchers take over. Raises
        NOT_CONNECTED after disconnect() or before the first connect()."""
        if self._client is None:
            raise ShadowError(
                "Not connected. Call connect() first: shadows are read over MQTT, not REST.",
                reason=CloudErrorReason.NOT_CONNECTED,
            )
        generation = self._generation if if_generation is None else if_generation
        async with self._reconnect_lock:
            if self._closed:
                raise ShadowError(
                    "The connection was closed by disconnect(); call connect() to open it again.",
                    reason=CloudErrorReason.NOT_CONNECTED,
                )
            if not force and self._connected and self._generation != generation:
                return  # another caller reconnected while this one waited
            _LOGGER.info(
                "roombapy-prime MQTT: reconnecting (%d persistent subscription(s) to restore)",
                len(self._persistent),
            )
            await self._close(deliberate=True)
            self._connected = False
            try:
                await self._open(timeout)
            except BaseException as exc:
                self._disconnect_reason = (
                    f"reconnect failed: {exc}"
                    if isinstance(exc, ShadowError)
                    else "reconnect cancelled"
                )
                self._was_deliberate = False
                self._wake_waiters()
                raise
            # The list as it is now: a watcher may have registered meanwhile.
            await self._subscribe_and_wait(list(self._persistent), revive=False)

    #: How long a subscribe waits for its SUBACK.
    SUBACK_TIMEOUT_SECONDS = 3.0

    #: Answer topics kept subscribed between requests. AWS IoT allows 50
    #: subscriptions per connection; this leaves room for the watchers of five
    #: robots.
    GET_SUBSCRIPTION_CACHE = 16

    async def _subscribe_and_wait(
        self, topics: list[str], timeout: float | None = None, *, revive: bool = True
    ) -> None:
        """Subscribe and wait for the broker's confirmation (SUBACK), so that an
        answer cannot come before its subscription.

        Raises SubscriptionRejectedError when a request was not sent or was refused.
        A missing confirmation is only a warning: some sessions never send one and
        deliver all the same.

        `revive=False` is for calls from within a connect, which holds the lock a
        reconnect would wait for."""
        if timeout is None:
            timeout = self.SUBACK_TIMEOUT_SECONDS
        if revive and (self._client is None or not self._connected):
            await self.reconnect(timeout=timeout)
        client = self._client
        if client is None or not self._connected:
            raise ShadowError(
                "SUBSCRIBE has no connection to go out on.",
                reason=CloudErrorReason.CONNECTION_FAILED,
            )
        tasks: dict[str, asyncio.Task[Any]] = {}
        for topic in topics:
            task = asyncio.ensure_future(client.subscribe(topic, qos=1, timeout=math.inf))
            self._inflight.add(task)
            task.add_done_callback(self._inflight.discard)
            # An earlier one still waiting is left to finish, see _inflight.
            self._subscribe_tasks[topic] = task
            tasks[topic] = task
        try:
            if tasks:
                await asyncio.wait(tasks.values(), timeout=timeout)
        except BaseException:
            for topic, task in tasks.items():
                if not task.done():
                    task.add_done_callback(functools.partial(self._late_suback, topic))
            raise
        not_sent: dict[str, Any] = {}
        rejected: dict[str, Any] = {}
        unconfirmed: list[str] = []
        for topic, task in tasks.items():
            if not task.done() or task.cancelled():
                unconfirmed.append(topic)
                if not task.done():
                    task.add_done_callback(functools.partial(self._late_suback, topic))
                continue
            exc = task.exception()
            if isinstance(exc, MqttCodeError):
                not_sent[topic] = exc.rc
                continue
            if exc is not None:
                not_sent[topic] = str(exc)
                continue
            failed = [rc for rc in task.result() or () if _suback_is_failure(rc)]
            if failed:
                rejected[topic] = failed

        self.last_subscribe_unconfirmed = unconfirmed
        self.subscribe_unconfirmed_count += len(unconfirmed)
        if unconfirmed:
            _LOGGER.warning(
                "roombapy-prime: no SUBACK within %.1fs for %s -- proceeding, but a "
                "subscription that was never acknowledged delivers nothing and looks "
                "exactly like a robot with nothing to say.%s",
                timeout, redact_topics(unconfirmed),
                f" Last disconnect reason from the broker: {self._disconnect_reason}."
                if self._disconnect_reason else
                " The broker has not reported a disconnect, so the socket is"
                " probably still open and the subscription simply unanswered.",
            )
        if not_sent:
            raise SubscriptionRejectedError(
                f"SUBSCRIBE was never sent for "
                f"{ {redact_topic(t): c for t, c in not_sent.items()} } (paho error codes) -- the "
                "client reported a failure before anything reached the broker. "
                "Distinct from a rejection: the broker never saw this.",
                reason=CloudErrorReason.SUBSCRIPTION_NOT_SENT,
            )
        if rejected:
            raise SubscriptionRejectedError(
                f"Broker REJECTED subscription (SUBACK failure code) for: "
                f"{ {redact_topic(t): c for t, c in rejected.items()} }. "
                "This is a different, more specific finding than 'nothing arrived' -- "
                "the broker's own IoT policy denied this topic outright, not a silent "
                "absence of traffic on it."
            )

    def _late_suback(self, topic: str, task: asyncio.Task[Any]) -> None:
        """Log a confirmation that came after the wait."""
        if task.cancelled() or task.exception() is not None:
            return
        if any(_suback_is_failure(rc) for rc in task.result() or ()):
            _LOGGER.warning(
                "roombapy-prime: late SUBACK REJECTED the subscription to %s",
                redact_topic(topic),
            )
        else:
            _LOGGER.debug("roombapy-prime: late SUBACK for %s", redact_topic(topic))

    def resubscribe_still_unconfirmed(self) -> list[str]:
        """The watchers' topics that have no confirmation yet, checked now. A late
        one counts."""
        return [
            topic for topic in self._persistent
            if (task := self._subscribe_tasks.get(topic)) is not None and not task.done()
        ]

    @property
    def last_disconnect_was_deliberate(self) -> bool:
        """Whether this library closed the last connection itself."""
        return self._was_deliberate

    async def wait_for_disconnect(self, generation: int | None = None) -> str:
        """Return the reason once connection `generation` has ended, at once if it
        already has. So a watcher hears of a drop that came while it was busy.

        Without `generation` it waits for the next end of any connection."""
        if generation is None:
            event = asyncio.Event()
            self._disconnect_waiters.append(event)
            try:
                await event.wait()
            finally:
                if event in self._disconnect_waiters:
                    self._disconnect_waiters.remove(event)
            return self._disconnect_reason or "unknown"
        if self._connected and self._generation == generation:
            event = asyncio.Event()
            self._disconnect_waiters.append(event)
            try:
                await event.wait()
            finally:
                if event in self._disconnect_waiters:
                    self._disconnect_waiters.remove(event)
        end = self._ends.get(generation)
        if end is not None:
            return end[0]
        return self._disconnect_reason or "unknown"

    def _dispatch(self, topic: str, raw: Any) -> None:
        """Hand one message to its waiters and watchers."""
        payload: dict[str, Any] | str
        try:
            payload = json.loads(raw)
        except (JSONDecodeError, TypeError, ValueError):
            if isinstance(raw, (bytes, bytearray)):
                payload = bytes(raw).decode(errors="replace")
            else:
                payload = "" if raw is None else str(raw)
        response = ShadowResponse(topic=topic, payload=payload)
        # An exception here would end the message task, and the connection
        # would look alive and deliver nothing.
        for cb in self._pending.pop(topic, []):
            try:
                cb(response)
            # A caller's callback must not end the connection.
            except Exception:  # noqa: BLE001
                _LOGGER.exception(
                    "roombapy-prime: a shadow callback raised for %s -- "
                    "the message is lost, the connection is not",
                    redact_topic(topic),
                )
        # By pattern, because a watcher may have subscribed with a wildcard. A copy,
        # because a callback may start or stop a watcher.
        for pattern, cbs in list(self._persistent.items()):
            if mqtt.topic_matches_sub(pattern, topic):
                for cb in list(cbs):
                    try:
                        cb(response)
                    # As above.
                    except Exception:  # noqa: BLE001
                        _LOGGER.exception(
                            "roombapy-prime: a watcher raised for %s -- "
                            "the message is lost, the connection is not",
                            redact_topic(topic),
                        )

    async def _publish(
        self, topic: str, payload: str | bytes, timeout: float = 5.0
    ) -> None:
        """Publish and wait for the broker's confirmation (PUBACK). Raises
        ShadowError without one, so that a request that never left is not taken for
        a robot that does not answer."""
        client = self._client
        if client is None or not self._connected:
            raise ShadowError(
                f"PUBLISH to {redact_topic(topic)} has no connection to go out on.",
                reason=CloudErrorReason.PUBLISH_NOT_DELIVERED,
            )
        try:
            await client.publish(topic, payload=payload, qos=1, timeout=timeout)
        except MqttCodeError as exc:
            # rc=4 only says that the connection was gone. The broker's reason came
            # earlier.
            why = (
                f" The broker's last disconnect reason was: {self._disconnect_reason}."
                if self._disconnect_reason else ""
            )
            raise ShadowError(
                f"PUBLISH to {redact_topic(topic)} was refused by the client (paho rc={exc.rc}) -- "
                f"the request never left, so a timeout below would mean nothing.{why}",
                reason=CloudErrorReason.PUBLISH_NOT_DELIVERED,
            ) from exc
        except MqttError as exc:
            raise ShadowError(
                f"PUBLISH to {redact_topic(topic)} was not acknowledged within {timeout}s -- "
                "the connection accepts messages and is not delivering them.",
                reason=CloudErrorReason.PUBLISH_NOT_DELIVERED,
            ) from exc

    def shadow_topic(
        self, suffix: str, named: str | None = None, *, blid: str | None = None
    ) -> str:
        """A shadow topic, for example `$aws/things/{blid}/shadow/update/delta`."""
        return f"{_shadow_base(blid or self._blid, named)}/{suffix}"

    def livemap_topic(self, irbt_topic_prefix: str, *, blid: str | None = None) -> str:
        """The topic of position and map. The key in the message tells which."""
        return f"{irbt_topic_prefix}/things/{blid or self._blid}/livemap/update"

    def cmd_topic(self, irbt_topic_prefix: str, *, blid: str | None = None) -> str:
        """The topic for mission commands. They do not go through the shadow."""
        return f"{irbt_topic_prefix}/things/{blid or self._blid}/cmd"

    def mission_timeline_topic(
        self, irbt_topic_prefix: str, *, report: bool = True, blid: str | None = None
    ) -> str:
        """The topic of the mission timeline, or with `report=False` the one that
        asks for it."""
        direction = "report" if report else "request"
        return f"{irbt_topic_prefix}/things/{blid or self._blid}/mission/timeline/{direction}"

    def dock_report_topic(
        self, irbt_topic_prefix: str, report_type: str | None = None, *, blid: str | None = None
    ) -> str:
        """The topic of one kind of dock report, or of all of them.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#topics"""
        segment = report_type if report_type else "+"
        return f"{irbt_topic_prefix}/things/{blid or self._blid}/dock/{segment}/report"

    async def request_mission_timeline(
        self, irbt_topic_prefix: str, request_id: int, *, blid: str | None = None
    ) -> bool:
        """Ask for the mission timeline now. Returns True once the broker has the
        request, else raises ShadowError. An idle robot does not answer.

        The report carries the same `request_id`, so use each one once."""
        topic = self.mission_timeline_topic(irbt_topic_prefix, report=False, blid=blid)
        payload = json.dumps({"timelineRequestId": request_id}).encode()
        if self._client is None:
            raise ShadowError(
                "Not connected. connect() must have been called before requesting a "
                "mission timeline -- the request goes over MQTT.",
                reason=CloudErrorReason.NOT_CONNECTED,
            )
        await self._publish(topic, payload)
        return True

    def rejected_report_topic(self, irbt_topic_prefix: str, *, blid: str | None = None) -> str:
        """The topic on which a robot would report a rejected command. From the
        app's native library; no message on it has been recorded."""
        return f"{irbt_topic_prefix}/things/{blid or self._blid}/rejected/report"

    async def publish_cmd(
        self, irbt_topic_prefix: str, command: str, initiator: str = "localApp",
        *, blid: str | None = None,
    ) -> bool:
        """Sends a command to the robot, which may start to move:
        `{"command", "initiator", "time"}` on the command topic, `time` in
        Unix seconds. Returns what publish_cmd_payload() returns."""
        return await self.publish_cmd_payload(
            irbt_topic_prefix, {"command": command, "initiator": initiator}, blid=blid
        )

    async def publish_cmd_payload(
        self, irbt_topic_prefix: str, payload: dict[str, Any], *, confirm_timeout: float = 5.0,
        blid: str | None = None,
    ) -> bool:
        """Sends any payload to the robot as a command, so it may start to
        move. Adds `time` (Unix seconds) if it is missing.

        Returns whether the broker confirmed it within `confirm_timeout`.
        That is delivery to the broker, not a reaction of the robot; there
        is no answer topic for commands.

        Raises ShadowError when connect() was never called."""
        if self._client is None:
            raise ShadowError(
                "Not connected. Call connect() first: commands go over MQTT.",
                reason=CloudErrorReason.NOT_CONNECTED,
            )
        # Only without a connection: a stop() must not wait for the answer to a read.
        if not self._connected:
            async with self._lock:
                if not self._connected:
                    _LOGGER.info(
                        "roombapy-prime: connection was not alive before publish -- reconnecting"
                    )
                    await self.reconnect(timeout=confirm_timeout)

        topic = self.cmd_topic(irbt_topic_prefix, blid=blid)
        full_payload = {**payload}
        full_payload.setdefault("time", int(time.time()))
        try:
            await self._publish(topic, json.dumps(full_payload), timeout=confirm_timeout)
        except ShadowError as exc:
            _LOGGER.debug("roombapy-prime: command publish not confirmed -- %s", exc)
            return False
        return True

    async def subscribe(self, topic: str, callback: Callable[[ShadowResponse], None]) -> None:
        """Call `callback` for each message on this topic until unsubscribe().

        A topic may have several callbacks; it is subscribed once. They run on the
        event loop and must not block. One that raises is logged and skipped."""
        if self._client is None or not self._connected:
            await self.reconnect()
        # Registered only after the subscription worked: a registered topic is not
        # subscribed again. If the connection was replaced meanwhile, the new one
        # does not know the topic, so subscribe there too.
        is_new_topic = topic not in self._persistent
        if is_new_topic:
            while True:
                generation = self._generation
                await self._subscribe_and_wait([topic])
                if not self._connected or self._generation == generation:
                    break
        callbacks = self._persistent.setdefault(topic, [])
        # Once, or each message would arrive twice.
        if callback not in callbacks:
            callbacks.append(callback)

    def move_topics(self, old: str, new: str) -> None:
        """Keep what is subscribed under the start `old` under `new` from now on. The next
        connection subscribes to that; this one goes on listening to the old topics."""
        for topic in [one for one in self._persistent if one.startswith(old)]:
            moved = self._persistent.setdefault(new + topic[len(old):], [])
            moved.extend(one for one in self._persistent.pop(topic) if one not in moved)
            self._subscribe_tasks.pop(topic, None)

    async def unsubscribe(self, topic: str, callback: Callable[[ShadowResponse], None]) -> None:
        """Remove this callback, and the subscription with the last one. Does not
        raise, because it runs in `finally` blocks."""
        callbacks = self._persistent.get(topic)
        if callbacks is None:
            return
        if callback in callbacks:
            callbacks.remove(callback)
        if callbacks:
            return
        self._persistent.pop(topic, None)
        self._subscribe_tasks.pop(topic, None)
        # A request may rely on this subscription for its answer, see _request().
        if any(mqtt.topic_matches_sub(topic, answer) for answer in self._pending):
            async with self._lock:
                pass
        if self._client is None or not self._connected or topic in self._persistent:
            return
        try:
            await self._client.unsubscribe(topic, timeout=3.0)
        except MqttError as exc:
            _LOGGER.debug(
                "roombapy-prime: unsubscribe from %s not confirmed -- %s", redact_topic(topic), exc,
            )

    def _covered_by_watcher(self, topic: str) -> bool:
        """Whether a running watcher already receives this topic."""
        return any(
            callbacks and mqtt.topic_matches_sub(pattern, topic)
            for pattern, callbacks in self._persistent.items()
        )

    async def _request(
        self,
        base: str,
        request: str,
        payload: str | bytes,
        answers: tuple[str, ...],
        timeout: float,
    ) -> ShadowResponse:
        """Send one shadow request and return the first answer. Call it with the
        lock held."""
        if not self._connected:
            await self.reconnect(timeout=timeout)
        loop = asyncio.get_running_loop()
        answered: asyncio.Future[ShadowResponse] = loop.create_future()

        def _capture(resp: ShadowResponse) -> None:
            if not answered.done():
                answered.set_result(resp)

        topics = []
        for suffix in answers:
            topic = f"{base}/{suffix}"
            self._pending.setdefault(topic, []).append(_capture)
            topics.append(topic)
        try:
            # Topics a watcher receives anyway are left out: AWS IoT delivers a message
            # once for each subscription that matches it.
            fresh = [
                t for t in topics
                if t not in self._subscribed_topics and not self._covered_by_watcher(t)
            ]
            for topic in topics:
                if topic in self._subscribed_topics:
                    self._subscribed_topics[topic] = self._subscribed_topics.pop(topic)
            if fresh:
                session = self._client
                await self._subscribe_and_wait(fresh)
                if self._client is session and self._connected:
                    self._subscribed_topics.update(dict.fromkeys(fresh))
            try:
                await self._publish(f"{base}/{request}", payload)
            except ShadowError:
                if not answered.done():
                    raise
            await self._answer_or_end(answered, timeout)
            if answered.done():
                return answered.result()
            if not self._connected:
                raise ShadowConnectionError(
                    f"The connection dropped before the answer to {request.upper()} on "
                    f"{redact_topic(base)}",
                    reason=CloudErrorReason.CONNECTION_BROKEN,
                )
            raise ShadowError(
                f"No response to {request.upper()} on {redact_topic(base)} within {timeout}s",
                reason=CloudErrorReason.TIMEOUT,
            )
        finally:
            for topic in topics:
                waiters = self._pending.get(topic)
                if waiters and _capture in waiters:
                    waiters.remove(_capture)
                    if not waiters:
                        self._pending.pop(topic, None)
            task = asyncio.current_task()
            if task is None or not task.cancelling():
                await self._release_oldest_answers()

    async def _answer_or_end(self, answered: asyncio.Future[Any], timeout: float) -> None:
        """Wait for the answer, until the timeout or the end of the connection: no answer
        comes after that, and a reconnect waits for the lock that the request holds."""
        ended = asyncio.ensure_future(self.wait_for_disconnect(self._generation))
        try:
            await asyncio.wait(
                {answered, ended}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        finally:
            ended.cancel()

    async def _release_oldest_answers(self) -> None:
        """Unsubscribe the answer topics not used for longest, beyond
        GET_SUBSCRIPTION_CACHE.

        Topics in use stay. One whose release was not confirmed stays recorded as
        subscribed. Runs with the lock held, so that the next subscription cannot
        overtake it."""
        excess = len(self._subscribed_topics) - self.GET_SUBSCRIPTION_CACHE
        if excess <= 0:
            return
        client = self._client
        if client is None or not self._connected:
            return
        for topic in list(self._subscribed_topics):
            if excess <= 0:
                break
            if self._pending.get(topic) or topic in self._persistent:
                continue
            inflight = self._subscribe_tasks.get(topic)
            if inflight is not None and not inflight.done():
                continue
            try:
                await client.unsubscribe(topic, timeout=3.0)
            except MqttError as exc:
                _LOGGER.debug(
                    "roombapy-prime: releasing %s not confirmed -- %s",
                    redact_topic(topic), exc,
                )
                continue
            if self._client is not client:
                return
            self._subscribed_topics.pop(topic, None)
            if self._subscribe_tasks.get(topic) is inflight:
                self._subscribe_tasks.pop(topic, None)
            excess -= 1

    async def get_shadow(
        self, named: str | None = None, timeout: float = 8.0, *, blid: str | None = None
    ) -> ShadowResponse:
        """Read a shadow; `named=None` is the unnamed one.

        Raises ShadowError. The reason TIMEOUT does not tell whether the robot
        lacks this shadow or the answer was lost.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#shadows"""
        async with self._lock:
            base = _shadow_base(blid or self._blid, named)
            response = await self._request(
                base, "get", b"", ("get/accepted", "get/rejected"), timeout,
            )
            if response.topic.endswith("/get/rejected"):
                raise ShadowError(
                    f"GET rejected: {response.payload}", reason=CloudErrorReason.SHADOW_REJECTED
                )
            return response

    async def update_shadow(
        self, desired: dict[str, Any], named: str | None = None, timeout: float = 8.0,
        *, blid: str | None = None,
    ) -> ShadowResponse:
        """Ask for a change in a shadow and return the cloud's answer. That the
        cloud accepts it does not say that the robot acts on it.

        Raises ShadowError."""
        async with self._lock:
            base = _shadow_base(blid or self._blid, named)
            response = await self._request(
                base, "update", json.dumps({"state": {"desired": desired}}),
                ("update/accepted", "update/rejected", "update/delta"), timeout,
            )
            if response.topic.endswith("/update/rejected"):
                raise ShadowError(
                    f"UPDATE rejected: {response.payload}", reason=CloudErrorReason.SHADOW_REJECTED
                )
            return response


class RobotChannel:
    """One robot's view of a connection it may share with others.

    It has what PrimeRobot needs of PrimeMqttClient, with the robot's id filled
    in. It opens and closes for this robot alone; drops, token and reconnects
    are those of the shared connection."""

    REFRESH_MARGIN_SECONDS = PrimeMqttClient.REFRESH_MARGIN_SECONDS

    def __init__(self, connection: PrimeMqttClient, blid: str) -> None:
        self.connection = connection
        self.blid = blid
        self.closed_by_robot = True
        self._reopened = asyncio.Event()

    async def connect(self, timeout: float = 10.0) -> None:
        """Open the shared connection unless it is up."""
        await self.connection.connect(timeout)
        if self not in self.connection._channels:  # noqa: SLF001 - its own registry
            self.connection._channels.append(self)  # noqa: SLF001
        self.closed_by_robot = False
        self._reopened.set()

    async def disconnect(self, deliberate: bool = True) -> None:
        """Close this channel, and the connection with the last open one."""
        last = self.connection._release(self)  # noqa: SLF001 - its own registry
        self.closed_by_robot = True
        self._reopened.clear()
        with contextlib.suppress(ValueError):
            self.connection._channels.remove(self)  # noqa: SLF001
        if last:
            await self.connection.disconnect(deliberate)

    @property
    def closed(self) -> bool:
        return self.closed_by_robot or self.connection.closed

    async def wait_until_open(self) -> None:
        while self.closed_by_robot:
            await self._reopened.wait()
        await self.connection.wait_until_open()

    async def wait_for_state_change(self, timeout: float) -> None:
        if self.closed_by_robot:
            return
        await self.connection.wait_for_state_change(timeout)

    @property
    def share(self) -> ConnectionShare:
        return self.connection.share

    @property
    def _token(self) -> ConnectionToken:
        """The connection's token."""
        return self.connection._token  # noqa: SLF001 - a view of it

    @property
    def client_id(self) -> str:
        return self.connection.client_id

    @property
    def generation(self) -> int:
        return self.connection.generation

    @property
    def connected(self) -> bool:
        return self.connection.connected

    @property
    def disconnect_reason(self) -> str | None:
        return self.connection.disconnect_reason

    def ended(self, generation: int) -> tuple[str, bool] | None:
        return self.connection.ended(generation)

    async def wait_until_settled(self) -> None:
        await self.connection.wait_until_settled()

    async def wait_for_disconnect(self, generation: int | None = None) -> str:
        return await self.connection.wait_for_disconnect(generation)

    def seconds_until_token_refresh_due(self) -> float | None:
        return self.connection.seconds_until_token_refresh_due()

    async def use_token(self, new_token: ConnectionToken) -> None:
        await self.connection.use_token(new_token)

    async def replace_token(self, new_token: ConnectionToken, timeout: float = 10.0) -> None:
        await self.connection.replace_token(new_token, timeout)

    async def reconnect(
        self, timeout: float = 10.0, *, force: bool = False, if_generation: int | None = None
    ) -> None:
        await self.connection.reconnect(timeout, force=force, if_generation=if_generation)

    def resubscribe_still_unconfirmed(self) -> list[str]:
        return self.connection.resubscribe_still_unconfirmed()

    async def subscribe(self, topic: str, callback: Callable[[ShadowResponse], None]) -> None:
        await self.connection.subscribe(topic, callback)

    async def unsubscribe(self, topic: str, callback: Callable[[ShadowResponse], None]) -> None:
        await self.connection.unsubscribe(topic, callback)

    def move_topics(self, old_prefix: str, new_prefix: str) -> None:
        """Take this robot's watchers to the topics under another prefix."""
        robot = f"/things/{self.blid}/"
        self.connection.move_topics(old_prefix + robot, new_prefix + robot)

    def shadow_topic(self, suffix: str, named: str | None = None) -> str:
        return self.connection.shadow_topic(suffix, named, blid=self.blid)

    def livemap_topic(self, irbt_topic_prefix: str) -> str:
        return self.connection.livemap_topic(irbt_topic_prefix, blid=self.blid)

    def cmd_topic(self, irbt_topic_prefix: str) -> str:
        return self.connection.cmd_topic(irbt_topic_prefix, blid=self.blid)

    def mission_timeline_topic(self, irbt_topic_prefix: str, *, report: bool = True) -> str:
        return self.connection.mission_timeline_topic(
            irbt_topic_prefix, report=report, blid=self.blid
        )

    def dock_report_topic(self, irbt_topic_prefix: str, report_type: str | None = None) -> str:
        return self.connection.dock_report_topic(irbt_topic_prefix, report_type, blid=self.blid)

    def rejected_report_topic(self, irbt_topic_prefix: str) -> str:
        return self.connection.rejected_report_topic(irbt_topic_prefix, blid=self.blid)

    async def request_mission_timeline(self, irbt_topic_prefix: str, request_id: int) -> bool:
        return await self.connection.request_mission_timeline(
            irbt_topic_prefix, request_id, blid=self.blid
        )

    async def publish_cmd(
        self, irbt_topic_prefix: str, command: str, initiator: str = "localApp"
    ) -> bool:
        return await self.connection.publish_cmd(
            irbt_topic_prefix, command, initiator, blid=self.blid
        )

    async def publish_cmd_payload(
        self, irbt_topic_prefix: str, payload: dict[str, Any], *, confirm_timeout: float = 5.0,
    ) -> bool:
        return await self.connection.publish_cmd_payload(
            irbt_topic_prefix, payload, confirm_timeout=confirm_timeout, blid=self.blid
        )

    async def get_shadow(self, named: str | None = None, timeout: float = 8.0) -> ShadowResponse:
        return await self.connection.get_shadow(named, timeout, blid=self.blid)

    async def update_shadow(
        self, desired: dict[str, Any], named: str | None = None, timeout: float = 8.0
    ) -> ShadowResponse:
        return await self.connection.update_shadow(desired, named, timeout, blid=self.blid)
