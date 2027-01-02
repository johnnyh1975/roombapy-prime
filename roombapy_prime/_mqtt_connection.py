"""One MQTT connection to iRobot's cloud: opened, closed, opened again, and how it ended.

It knows nothing of robots and subscriptions; `PrimeMqttClient` puts the two together.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#the-mqtt-connection
"""
from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
import os
import ssl
from typing import Any, NoReturn, Protocol

import aiomqtt
from aiomqtt import MqttCodeError, MqttError
from aiomqtt.exceptions import MqttConnectError

from ._redact import mask_id, redact_ids, redact_topic
from .auth import ConnectionToken, _ssl_diagnosis
from .errors import (
    ErrorReason,
    ShadowConnectionError,
    ShadowError,
    ShadowSSLError,
    copy_of,
)

#: The name that callers set a level for.
_LOGGER = logging.getLogger("roombapy_prime.mqtt_client")

#: Seconds between pings, as in the iRobot app. iRobot's cloud closes a
#: connection that has been idle for CLOUD_IDLE_LIMIT_SEC.
KEEPALIVE_SEC = 20
#: Measured in Roomba+ issue 297.
CLOUD_IDLE_LIMIT_SEC = 60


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


def _mind_its_end(client: aiomqtt.Client) -> None:
    """A connection that was cut short can end with an error, and asyncio reports one that
    nobody has read."""
    ended = getattr(client, "_disconnected", None)
    if isinstance(ended, asyncio.Future):
        ended.add_done_callback(lambda end: end.cancelled() or end.exception())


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
            f"iRobot's cloud did not answer the connection within {timeout:g} s. Try again in "
            "a few minutes. Two programs on one account need an app_id each, or the cloud "
            "keeps only one of them.", reason=ErrorReason.TIMEOUT
        ) from exc
    if isinstance(original, ssl.SSLError):
        _raise_clear_ssl_error(original)
    if isinstance(original, OSError):
        _raise_clear_connection_error(original)
    if isinstance(exc, MqttConnectError):
        raise ShadowError(
            "iRobot's cloud refused the connection, usually because the login is no longer "
            f"valid. Log in again and reconnect. ({exc})",
            reason=ErrorReason.CONNECT_REFUSED,
        ) from exc
    raise ShadowError(
        f"The connection to iRobot's cloud failed. Try again in a few minutes. ({exc})",
        reason=ErrorReason.CONNECTION_FAILED,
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


class Listener(Protocol):
    """Who uses a connection: gets its messages and hears of a new or ended connection."""

    def watched(self) -> int:
        """How many subscriptions a new connection has to restore."""

    def deliver(self, topic: str, raw: Any) -> None:
        """A message has arrived."""

    def forget(self) -> None:
        """Nothing is subscribed any more: the connection ended or a new one opens."""

    def lost(self) -> None:
        """The connection has ended, and no confirmation comes any more."""

    async def restore(self) -> None:
        """The connection is up: subscribe again."""


class MqttConnection:
    """The connection. `listener` is set before the first connect()."""

    listener: Listener

    def __init__(self, token: ConnectionToken, endpoint: str, blid: str) -> None:
        self.token = token
        self._endpoint = endpoint
        self._blid = blid
        self.client: aiomqtt.Client | None = None
        self.connected = False
        #: Hands out messages; its end means that the connection has ended.
        self._pump_task: asyncio.Task[None] | None = None
        #: One event for each waiting wait_for_disconnect().
        self._disconnect_waiters: list[asyncio.Event] = []
        #: One connect, reconnect or close at a time.
        self._reconnect_lock = asyncio.Lock()
        #: Counts successful connects.
        self.generation = 0
        #: How many attempts to connect have failed; the last one's error, token and timeout.
        self._failures = 0
        self._last_failure: tuple[ShadowError, ConnectionToken, float] | None = None
        #: How recent connections ended: (reason, deliberate) by generation.
        self._ends: dict[int, tuple[str, bool]] = {}
        #: Set by disconnect(). a closed connection does not reconnect on its own.
        self.closed = False
        #: Counts disconnect() calls: a connect() opens only if none came after it.
        self._close_requests = 0
        self._reopened = asyncio.Event()
        #: Replaced and set when the connection comes up or is closed.
        self._state_changed = asyncio.Event()
        #: A cancelled connect that may still finish. The next one waits for it, or
        #: two connections would use one client id.
        self._late: tuple[asyncio.Future[Any], list[asyncio.Task[Any]], float] | None = None
        #: Set while this library closes the connection itself.
        self._deliberate_disconnect = False
        self.was_deliberate = False
        #: Why the last connection ended or the last reconnect failed.
        self.disconnect_reason: str | None = None

    def build(self, timeout: float) -> aiomqtt.Client:
        try:
            import certifi
            own = os.environ.get("SSL_CERT_FILE")
            ca_certs: str | None = own if own and os.path.isfile(own) else certifi.where()
        except ImportError:  # pragma: no cover - certifi is a dependency
            ca_certs = None
        return aiomqtt.Client(
            self._endpoint,
            443,
            identifier=self.token.client_id,
            protocol=aiomqtt.ProtocolVersion.V311,
            transport="websockets",
            websocket_path="/mqtt",
            websocket_headers={
                "x-amz-customauthorizer-name": self.token.iot_authorizer_name,
                "x-amz-customauthorizer-signature": self.token.iot_signature,
                "x-irobot-auth": self.token.iot_token,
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
        failures = self._failures
        async with self._reconnect_lock:
            if self.connected:
                _LOGGER.debug("roombapy-prime: connect() on a connected client -- nothing to do")
                if self._close_requests == close_requests:
                    self._set_closed(False)
                return
            self._share_failure(since=failures, timeout=timeout)
            await self._open(timeout)
            # Only now: a failed connect leaves a closed client closed.
            if self._close_requests == close_requests:
                self._set_closed(False)
            if self.listener.watched():
                await self.listener.restore()

    def _share_failure(self, *, since: int, timeout: float) -> None:
        """Raise the failure of an attempt that ended while this caller waited for its turn.
        Each robot of a home would otherwise wait for a whole attempt of its own, one after
        the other. Not when there is a new token since, or when the attempt had less time than
        this caller gives."""
        if self._failures != since and self._last_failure is not None:
            error, token, waited = self._last_failure
            too_short = error.reason is ErrorReason.TIMEOUT and waited < timeout
            if token is self.token and not too_short:
                raise copy_of(error)

    @property
    def token_refused(self) -> bool:
        """Whether the cloud refused the current token at the last attempt to connect."""
        if self._last_failure is None:
            return False
        error, token, _ = self._last_failure
        return token is self.token and error.reason is ErrorReason.CONNECT_REFUSED

    async def _open(self, timeout: float) -> None:
        token = self.token
        try:
            await self._open_once(timeout)
        except ShadowError as err:
            self._failures += 1
            self._last_failure = (copy_of(err), token, timeout)
            raise
        self._last_failure = None

    async def _open_once(self, timeout: float) -> None:
        _LOGGER.debug(
            "roombapy-prime: connecting blid=%s with client_id=%s",
            mask_id(self._blid), mask_id(self.token.client_id),
        )
        await self._settle_late_connection()
        client = self.build(timeout)
        _mind_its_end(client)
        # A new session has no subscriptions.
        self.listener.forget()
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
        self.client = client
        self.connected = True
        self.generation += 1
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
        await asyncio.sleep(0)
        if closings:
            await asyncio.wait(closings, timeout=5.0)

    def _set_closed(self, closed: bool) -> None:
        self.closed = closed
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
                self.listener.deliver(str(message.topic), message.payload)
        except MqttError as exc:
            # The cause holds the broker's reason. Our own close has none.
            reason = _describe_disconnect(exc.__cause__)
        finally:
            # Only the current connection reports, and only once.
            if client is self.client and self.connected:
                self._connection_lost(reason)

    def _connection_lost(self, reason: str | None) -> None:
        self.connected = False
        self.listener.forget()
        self.listener.lost()
        self.disconnect_reason = (
            "deliberate: token refresh or reconnect"
            if self._deliberate_disconnect
            else (reason or "Normal disconnection")
        )
        self.was_deliberate = self._deliberate_disconnect
        self._deliberate_disconnect = False
        self._ends[self.generation] = (self.disconnect_reason, self.was_deliberate)
        for old in [g for g in self._ends if g < self.generation - 8]:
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
        client, pump = self.client, self._pump_task
        if client is None or not self.connected:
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
            if self.connected and self.client is client:
                self._connection_lost(None)
        finally:
            # A connection that had dropped already reports nothing more, and the
            # flag would mark the next real drop as deliberate.
            self._deliberate_disconnect = False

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
        if self.connected or self.closed:
            return
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(timeout):
                await self._state_changed.wait()

    async def wait_until_open(self) -> None:
        """Return once the client is not closed."""
        while self.closed:
            await self._reopened.wait()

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
        if self.client is None:
            raise ShadowError(
                "Not connected. Call connect() first; a robot of open_home() connects by itself.",
                reason=ErrorReason.NOT_CONNECTED,
            )
        generation = self.generation if if_generation is None else if_generation
        failures = self._failures
        async with self._reconnect_lock:
            if self.closed:
                raise ShadowError(
                    "The connection was closed by disconnect(); call connect() to open it again.",
                    reason=ErrorReason.NOT_CONNECTED,
                )
            if not force and self.connected and self.generation != generation:
                return  # another caller reconnected while this one waited
            if not self.connected:
                self._share_failure(since=failures, timeout=timeout)
            _LOGGER.info(
                "roombapy-prime MQTT: reconnecting (%d persistent subscription(s) to restore)",
                self.listener.watched(),
            )
            await self._close(deliberate=True)
            self.connected = False
            try:
                await self._open(timeout)
            except BaseException as exc:
                self.disconnect_reason = (
                    f"reconnect failed: {exc}"
                    if isinstance(exc, ShadowError)
                    else "reconnect cancelled"
                )
                self.was_deliberate = False
                self._wake_waiters()
                raise
            await self.listener.restore()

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
            return self.disconnect_reason or "unknown"
        if self.connected and self.generation == generation:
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
        return self.disconnect_reason or "unknown"

    async def publish(
        self, topic: str, payload: str | bytes, timeout: float = 5.0
    ) -> None:
        """Publish and wait for the broker's confirmation (PUBACK). Raises
        ShadowError without one, so that a request that never left is not taken for
        a robot that does not answer."""
        client = self.client
        if client is None or not self.connected:
            raise ShadowError(
                "Not sent: the connection to iRobot's cloud is down. Try again; the next "
                f"call reconnects. (PUBLISH to {redact_topic(topic)})",
                reason=ErrorReason.PUBLISH_NOT_DELIVERED,
            )
        try:
            await client.publish(topic, payload=payload, qos=1, timeout=timeout)
        except MqttCodeError as exc:
            # rc=4 only says that the connection was gone. The broker's reason came
            # earlier.
            why = (
                f", last disconnect: {self.disconnect_reason}" if self.disconnect_reason else ""
            )
            raise ShadowError(
                "Not sent: the connection to iRobot's cloud had just dropped. Try again; the "
                f"next call reconnects. (PUBLISH to {redact_topic(topic)}, paho rc={exc.rc}{why})",
                reason=ErrorReason.PUBLISH_NOT_DELIVERED,
            ) from exc
        except MqttError as exc:
            raise ShadowError(
                f"iRobot's cloud did not confirm the message within {timeout:g} s, so it may not "
                "have arrived. Look at the robot's state before you send it again. "
                f"(PUBLISH to {redact_topic(topic)})",
                reason=ErrorReason.PUBLISH_NOT_DELIVERED,
            ) from exc
