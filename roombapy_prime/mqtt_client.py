"""The MQTT connection to iRobot's cloud, for Prime robots.

`PrimeRobot` is what applications use. This module puts together the connection
(`_mqtt_connection`), its subscriptions (`_mqtt_subscriptions`) and the reading and writing
of shadows (`_mqtt_requests`), and publishes commands. It uses aiomqtt, on the event
loop.

The client id has to be the one from the login. A wildcard such as `shadow/#`
makes the cloud close the connection.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Callable
from typing import Any

from . import _mqtt_topics
from ._mqtt_connection import CLOUD_IDLE_LIMIT_SEC as CLOUD_IDLE_LIMIT_SEC
from ._mqtt_connection import KEEPALIVE_SEC as KEEPALIVE_SEC
from ._mqtt_connection import MqttConnection
from ._mqtt_requests import ShadowRequests
from ._mqtt_subscriptions import ShadowResponse as ShadowResponse
from ._mqtt_subscriptions import MqttSubscriptions
from ._mqtt_turns import Turns
from ._redact import mask_id as mask_id
from ._redact import redact_topic as redact_topic
from ._redact import redact_topics as redact_topics
from .auth import ConnectionToken
from .errors import RoombaError as RoombaError
from .errors import ErrorReason
from .errors import ShadowConnectionError as ShadowConnectionError
from .errors import ShadowError as ShadowError
from .errors import ShadowSSLError as ShadowSSLError
from .errors import SubscriptionRejectedError as SubscriptionRejectedError
from .errors import closed_error as closed_error

_LOGGER = logging.getLogger(__name__)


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
        #: Why the connection cannot be repaired, None when it stands or may soon.
        self.outage: RoombaError | None = None
        self._outage_changed = asyncio.Event()

    def set_outage(self, error: RoombaError | None) -> None:
        """Tell every watcher. The same error again is no news."""
        if error is self.outage or (
                error is not None and self.outage is not None
                and type(error) is type(self.outage) and error.reason is self.outage.reason):
            return
        self.outage = error
        self._outage_changed.set()
        self._outage_changed = asyncio.Event()

    async def wait_for_outage(self, known: RoombaError | None) -> RoombaError:
        """The next outage that is not `known`."""
        while self.outage is None or self.outage is known:
            await self._outage_changed.wait()
        return self.outage


class PrimeMqttClient:
    """One MQTT connection, for one robot or several.

    The cloud keeps one connection per client id, and one login gives all its
    robots the same id. So they share a connection: methods about a robot take
    `blid`, and `channel()` returns a view that fills it in.

    It notices a drop and reports it through `wait_for_disconnect()`.
    Repairing it is up to the watchers, see `_prime_repair`.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#the-mqtt-connection"""

    REFRESH_MARGIN_SECONDS = 300
    SUBACK_TIMEOUT_SECONDS = 3.0
    #: Answer topics that stay subscribed between requests. AWS IoT allows 50
    #: subscriptions per connection; the others are for the watchers. One token covers five
    #: robots, and a request has up to three answer topics.
    GET_SUBSCRIPTION_CACHE = 16

    def __init__(self, token: ConnectionToken, endpoint: str, blid: str) -> None:
        self._blid = blid
        self.share = ConnectionShare()
        self._channels: list[RobotChannel] = []
        self._connection = MqttConnection(token, endpoint, blid)
        #: Keeps shadow requests and token swaps out of each other's way.
        self._turns = Turns()
        self._subscriptions = MqttSubscriptions(
            self._connection, self._turns, lambda: self.SUBACK_TIMEOUT_SECONDS
        )
        self._requests = ShadowRequests(
            self._connection, self._subscriptions, self._turns, lambda: self.GET_SUBSCRIPTION_CACHE
        )

    @property
    def generation(self) -> int:
        """Counts connections. A watcher remembers the one it watches."""
        return self._connection.generation

    @property
    def _token(self) -> ConnectionToken:
        return self._connection.token

    @property
    def client_id(self) -> str:
        """The client id from the login."""
        return self._connection.token.client_id

    def covers(self, blid: str) -> bool:
        """Whether this connection's token is good for this robot."""
        return blid == self._blid or blid in (self._connection.token.devices or ())

    def channel(self, blid: str) -> RobotChannel:
        """This robot's view of the connection, closed until its connect(). The
        connection closes with the last open channel."""
        view = RobotChannel(self, blid)
        self._channels.append(view)
        return view

    def channels_in_use(self, view: RobotChannel) -> set[str]:
        """The robots of this channel and of every other one that is open."""
        return {c.blid for c in self._channels if c is view or c.opening or not c.closed_by_robot}

    def _release(self, view: RobotChannel) -> bool:
        """Whether the channel now closing is the last one that is open or about to be."""
        return not any(
            c is not view and (c.opening or not c.closed_by_robot) for c in self._channels)

    @property
    def connected(self) -> bool:
        return self._connection.connected

    @property
    def closed(self) -> bool:
        """True from disconnect() until the next connect()."""
        return self._connection.closed

    @property
    def disconnect_reason(self) -> str | None:
        """Why the last connection ended or the last reconnect failed."""
        return self._connection.disconnect_reason

    @property
    def last_disconnect_was_deliberate(self) -> bool:
        """Whether this library closed the last connection itself."""
        return self._connection.was_deliberate

    @property
    def last_subscribe_unconfirmed(self) -> list[str]:
        """Topics of the last subscribe without a SUBACK in time."""
        return self._subscriptions.last_unconfirmed

    @property
    def subscribe_unconfirmed_count(self) -> int:
        """How many subscriptions had no SUBACK in time."""
        return self._subscriptions.unconfirmed_count

    async def connect(self, timeout: float = 10.0) -> None:
        """Open the connection and restore the subscriptions of running
        watchers. Does nothing when it is open: a second connection with the same
        client id would throw out the first.

        Raises ShadowError or a subclass."""
        await self._connection.connect(timeout)

    async def disconnect(self, deliberate: bool = True) -> None:
        """Close the connection for good: nothing reopens it until connect().

        Watchers wait; they do not report it as a drop. A reconnect in progress
        finishes first and is then closed. `deliberate=False` reports the close as a
        drop."""
        await self._connection.disconnect(deliberate)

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
        await self._connection.reconnect(timeout, force=force, if_generation=if_generation)

    def ended(self, generation: int) -> tuple[str, bool] | None:
        """How this connection ended, as (reason, deliberate). None while it is up
        or when it is too long ago."""
        return self._connection.ended(generation)

    async def wait_until_settled(self) -> None:
        """Return once no connect, reconnect or close is in progress."""
        await self._connection.wait_until_settled()

    async def wait_for_state_change(self, timeout: float) -> None:
        """Return when the connection comes up or is closed for good, at the latest
        after `timeout`."""
        await self._connection.wait_for_state_change(timeout)

    async def wait_until_open(self) -> None:
        """Return once the client is not closed."""
        await self._connection.wait_until_open()

    async def wait_for_disconnect(self, generation: int | None = None) -> str:
        """Return the reason once connection `generation` has ended, at once if it
        already has. So a watcher hears of a drop that came while it was busy.

        Without `generation` it waits for the next end of any connection."""
        return await self._connection.wait_for_disconnect(generation)

    def seconds_until_token_refresh_due(self) -> float | None:
        """Seconds until the token should be renewed, None when its expiry is not
        known."""
        remaining = self._connection.token.seconds_until_expiry()
        if remaining is None:
            return None
        return max(remaining - self.REFRESH_MARGIN_SECONDS, 0.0)

    @property
    def token_refused(self) -> bool:
        """Whether the cloud refused the current token at the last attempt to connect. It can
        do that before the token expires."""
        return self._connection.token_refused

    async def use_token(self, new_token: ConnectionToken) -> None:
        """Take a new token for the next connect(). `replace_token()` is for a connection
        that stands."""
        async with self._turns.alone():
            self._connection.token = new_token

    async def replace_token(self, new_token: ConnectionToken, timeout: float = 10.0) -> None:
        """Reconnect with a new token and restore the subscriptions. Waits for a
        running read or write, and the next one waits for it."""
        async with self._turns.alone():
            self._connection.token = new_token
            await self.reconnect(timeout=timeout, force=True)

    async def subscribe(self, topic: str, callback: Callable[[ShadowResponse], None]) -> None:
        """Call `callback` for each message on this topic until unsubscribe().

        A topic may have several callbacks; it is subscribed once. They run on the
        event loop and must not block. One that raises is logged and skipped."""
        await self._subscriptions.subscribe(topic, callback)

    async def unsubscribe(self, topic: str, callback: Callable[[ShadowResponse], None]) -> None:
        """Remove this callback, and the subscription with the last one. Does not
        raise, because it runs in `finally` blocks."""
        await self._subscriptions.unsubscribe(topic, callback)

    def move_topics(self, old: str, new: str) -> None:
        """Keep what is subscribed under the start `old` under `new` from now on. The next
        connection subscribes to that; this one goes on listening to the old topics."""
        self._subscriptions.move_topics(old, new)

    def resubscribe_still_unconfirmed(self) -> list[str]:
        """The watchers' topics that have no confirmation yet, checked now. A late
        one counts."""
        return self._subscriptions.unconfirmed()

    async def get_shadow(
        self, named: str | None = None, timeout: float = 8.0, *, blid: str | None = None
    ) -> ShadowResponse:
        """Read a shadow; `named=None` is the unnamed one.

        Raises ShadowError. The reason TIMEOUT does not tell whether the robot
        lacks this shadow or the answer was lost.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#shadows"""
        return await self._requests.get(blid or self._blid, named, timeout)

    async def update_shadow(
        self, desired: dict[str, Any], named: str | None = None, timeout: float = 8.0,
        *, blid: str | None = None,
    ) -> ShadowResponse:
        """Ask for a change in a shadow and return the cloud's answer. That the
        cloud accepts it does not say that the robot acts on it.

        Raises ShadowError."""
        robot = blid or self._blid
        return await self._requests.update(robot, desired, named, timeout)

    def shadow_topic(
        self, suffix: str, named: str | None = None, *, blid: str | None = None
    ) -> str:
        """A shadow topic, for example `$aws/things/{blid}/shadow/update/delta`."""
        return f"{_mqtt_topics.shadow_base(blid or self._blid, named)}/{suffix}"

    def livemap_topic(self, irbt_topic_prefix: str, *, blid: str | None = None) -> str:
        """The topic of position and map. The key in the message tells which."""
        return _mqtt_topics.livemap(irbt_topic_prefix, blid or self._blid)

    def cmd_topic(self, irbt_topic_prefix: str, *, blid: str | None = None) -> str:
        """The topic for mission commands. They do not go through the shadow."""
        return _mqtt_topics.command(irbt_topic_prefix, blid or self._blid)

    def mission_timeline_topic(
        self, irbt_topic_prefix: str, *, report: bool = True, blid: str | None = None
    ) -> str:
        """The topic of the mission timeline, or with `report=False` the one that
        asks for it."""
        direction = "report" if report else "request"
        return _mqtt_topics.mission_timeline(irbt_topic_prefix, blid or self._blid, direction)

    def dock_report_topic(
        self, irbt_topic_prefix: str, report_type: str | None = None, *, blid: str | None = None
    ) -> str:
        """The topic of one kind of dock report, or of all of them.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#topics"""
        robot = blid or self._blid
        return _mqtt_topics.dock_report(irbt_topic_prefix, robot, report_type)

    def rejected_report_topic(self, irbt_topic_prefix: str, *, blid: str | None = None) -> str:
        """The topic on which a robot would report a rejected command. From the
        app's native library; no message on it has been recorded."""
        return _mqtt_topics.rejected_report(irbt_topic_prefix, blid or self._blid)

    async def request_mission_timeline(
        self, irbt_topic_prefix: str, request_id: int, *, blid: str | None = None
    ) -> bool:
        """Ask for the mission timeline now. Returns True once the broker has the
        request, else raises ShadowError. An idle robot does not answer.

        The report carries the same `request_id`, so use each one once."""
        topic = self.mission_timeline_topic(irbt_topic_prefix, report=False, blid=blid)
        payload = json.dumps({"timelineRequestId": request_id}).encode()
        if self._connection.client is None:
            raise ShadowError(
                "Not connected. Call connect() first; a robot of open_home() connects by itself.",
                reason=ErrorReason.NOT_CONNECTED,
            )
        await self._connection.publish(topic, payload)
        return True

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
        if self._connection.client is None:
            raise ShadowError(
                "Not connected. Call connect() first; a robot of open_home() connects by itself.",
                reason=ErrorReason.NOT_CONNECTED,
            )
        # Without a turn: a stop() must not wait for the answer to a read.
        if not self._connection.connected:
            _LOGGER.info("roombapy-prime: connection was not alive before publish -- reconnecting")
            await self.reconnect(timeout=confirm_timeout)

        topic = self.cmd_topic(irbt_topic_prefix, blid=blid)
        full_payload = {**payload}
        full_payload.setdefault("time", int(time.time()))
        try:
            await self._connection.publish(topic, json.dumps(full_payload), timeout=confirm_timeout)
        except ShadowError as exc:
            _LOGGER.debug("roombapy-prime: command publish not confirmed -- %s", exc)
            return False
        return True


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
        #: How many calls of connect() are running, and how often it was closed.
        self.opening = 0
        self._closes = 0
        self._reopened = asyncio.Event()

    async def connect(self, timeout: float = 10.0) -> None:
        """Open the shared connection unless it is up."""
        closes = self._closes
        if self not in self.connection._channels:  # noqa: SLF001 - its own registry
            self.connection._channels.append(self)  # noqa: SLF001
        self.opening += 1
        try:
            await self.connection.connect(timeout)
        finally:
            self.opening -= 1
        if self._closes != closes:
            # disconnect() came meanwhile, and wins.
            if self.connection._release(self):  # noqa: SLF001
                await self.connection.disconnect()
            return
        self.closed_by_robot = False
        self._reopened.set()

    async def disconnect(self, deliberate: bool = True) -> None:
        """Close this channel, and the connection with the last open one."""
        self._closes += 1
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

    @property
    def token_refused(self) -> bool:
        return self.connection.token_refused

    @property
    def covered(self) -> bool:
        """Whether the token names this robot, or no robots at all. One that joined the
        account later is not in the token of a connection that was there before."""
        named = self._token.devices
        return not named or self.blid in named

    def would_do(self, token: ConnectionToken) -> bool:
        """Whether this token names every robot that uses the connection."""
        return self.connection.channels_in_use(self) <= set(token.devices or ())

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
