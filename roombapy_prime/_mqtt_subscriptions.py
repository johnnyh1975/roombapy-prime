"""What is subscribed on the connection, and who gets each message."""
from __future__ import annotations

import asyncio
import functools
import json
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from json.decoder import JSONDecodeError
from typing import Any

import paho.mqtt.client as mqtt
from aiomqtt import MqttCodeError, MqttError

from ._mqtt_connection import MqttConnection
from ._mqtt_turns import Turns
from ._redact import redact_topic, redact_topics
from ._tasks import first_of
from .errors import ErrorReason, ShadowError, SubscriptionRejectedError

#: The name that callers set a level for.
_LOGGER = logging.getLogger("roombapy_prime.mqtt_client")


@dataclass
class ShadowResponse:
    """A message: the topic it came on, and its content as an object, or as
    text when it is not a JSON object."""

    topic: str
    payload: dict[str, Any] | str

    def __repr__(self) -> str:
        return f"ShadowResponse(topic={redact_topic(self.topic)!r}, payload={self.payload!r})"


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


class MqttSubscriptions:
    """The watchers, who get every message on their topic, and those who wait for one
    answer."""

    def __init__(
        self, connection: MqttConnection, turns: Turns, suback_timeout: Callable[[], float],
    ) -> None:
        self._connection = connection
        connection.listener = self
        self._turns = turns
        self._suback_timeout = suback_timeout
        #: Waiters for one answer, removed by the first message on their topic.
        self.waiters: dict[str, list[Callable[[ShadowResponse], None]]] = {}
        #: Callbacks of the watchers, until unsubscribe().
        self.watchers: dict[str, list[Callable[[ShadowResponse], None]]] = {}
        #: Answer topics that are subscribed or about to be, longest unused first. False
        #: where that is not certain: the next request makes it anew.
        self.answers: dict[str, bool] = {}
        #: Subscriptions by topic; those still running have no SUBACK yet.
        self.tasks: dict[str, asyncio.Task[Any]] = {}
        #: Subscriptions without a SUBACK. Cancelled only when the connection ends:
        #: aiomqtt logs the SUBACK of a cancelled one as an error.
        self._inflight: set[asyncio.Task[Any]] = set()
        #: Topics of the last subscribe without a SUBACK in time.
        self.last_unconfirmed: list[str] = []
        self.unconfirmed_count = 0

    def watched(self) -> int:
        return len(self.watchers)

    def forget(self) -> None:
        self.answers.clear()

    def lost(self) -> None:
        inflight, self._inflight = self._inflight, set()
        for task in inflight:
            task.cancel()
        self.tasks.clear()

    async def restore(self) -> None:
        # The list as it is now: a watcher may have registered meanwhile.
        await self.request(list(self.watchers), revive=False)

    def deliver(self, topic: str, raw: Any) -> None:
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
        for cb in self.waiters.pop(topic, []):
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
        for pattern, cbs in list(self.watchers.items()):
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

    async def request(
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
            timeout = self._suback_timeout()
        if revive and (self._connection.client is None or not self._connection.connected):
            await self._connection.reconnect(timeout=timeout)
        client = self._connection.client
        if client is None or not self._connection.connected:
            raise ShadowError(
                "The connection to iRobot's cloud is down, so nothing can be listened to. Try "
                "again in a few minutes.",
                reason=ErrorReason.CONNECTION_FAILED,
            )
        tasks: dict[str, asyncio.Task[Any]] = {}
        for topic in topics:
            task = asyncio.ensure_future(client.subscribe(topic, qos=1, timeout=math.inf))
            self._inflight.add(task)
            task.add_done_callback(self._inflight.discard)
            # An earlier one still waiting is left to finish, see _inflight.
            self.tasks[topic] = task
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

        self.last_unconfirmed = unconfirmed
        self.unconfirmed_count += len(unconfirmed)
        if unconfirmed and not self._connection.closed:
            _LOGGER.warning(
                "roombapy-prime: no SUBACK within %.1fs for %s -- proceeding, but a "
                "subscription that was never acknowledged delivers nothing and looks "
                "exactly like a robot with nothing to say.%s",
                timeout, redact_topics(unconfirmed),
                f" Last disconnect reason from the broker: {self._connection.disconnect_reason}."
                if self._connection.disconnect_reason else
                " The broker has not reported a disconnect, so the socket is"
                " probably still open and the subscription simply unanswered.",
            )
        if not_sent:
            raise SubscriptionRejectedError(
                "Could not listen to the robot: the connection to iRobot's cloud had just "
                "dropped. Try again. (SUBSCRIBE not sent, paho rc by topic: "
                f"{ {redact_topic(t): c for t, c in not_sent.items()} })",
                reason=ErrorReason.SUBSCRIPTION_NOT_SENT,
            )
        if rejected:
            raise SubscriptionRejectedError(
                "iRobot's cloud does not let this account listen to this. Trying again does not "
                "help; do without this watch. (SUBSCRIBE rejected, code by topic: "
                f"{ {redact_topic(t): c for t, c in rejected.items()} })"
            )

    def accepted(self, topic: str) -> bool:
        """Whether the broker may have this subscription: not when it refused it, or when
        the request was never sent."""
        task = self.tasks.get(topic)
        if task is None or not task.done() or task.cancelled():
            return True
        return task.exception() is None and not any(
            _suback_is_failure(code) for code in task.result() or ())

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

    def unconfirmed(self) -> list[str]:
        """The watchers' topics that have no confirmation yet, checked now. A late
        one counts."""
        return [
            topic for topic in self.watchers
            if (task := self.tasks.get(topic)) is not None and not task.done()
        ]

    async def subscribe(self, topic: str, callback: Callable[[ShadowResponse], None]) -> None:
        """Call `callback` for each message on this topic until unsubscribe().

        A topic may have several callbacks; it is subscribed once. They run on the
        event loop and must not block. One that raises is logged and skipped."""
        if self._connection.client is None or not self._connection.connected:
            await self._connection.reconnect()
        # Registered only after the subscription worked: a registered topic is not
        # subscribed again. If the connection was replaced meanwhile, the new one
        # does not know the topic, so subscribe there too.
        is_new_topic = topic not in self.watchers
        if is_new_topic:
            while True:
                generation = self._connection.generation
                await self.request([topic])
                if not self._connection.connected or self._connection.generation == generation:
                    break
        callbacks = self.watchers.setdefault(topic, [])
        # Once, or each message would arrive twice.
        if callback not in callbacks:
            callbacks.append(callback)

    def move_topics(self, old: str, new: str) -> None:
        """Keep what is subscribed under the start `old` under `new` from now on. The next
        connection subscribes to that; this one goes on listening to the old topics."""
        for topic in [one for one in self.watchers if one.startswith(old)]:
            moved = self.watchers.setdefault(new + topic[len(old):], [])
            moved.extend(one for one in self.watchers.pop(topic) if one not in moved)
            self.tasks.pop(topic, None)

    async def unsubscribe(self, topic: str, callback: Callable[[ShadowResponse], None]) -> None:
        """Remove this callback, and the subscription with the last one. Does not
        raise, because it runs in `finally` blocks."""
        callbacks = self.watchers.get(topic)
        if callbacks is None:
            return
        if callback in callbacks:
            callbacks.remove(callback)
        if callbacks:
            return
        self.watchers.pop(topic, None)
        self.tasks.pop(topic, None)
        # A request may rely on this subscription for its answer, see `_mqtt_requests.py`.
        if any(mqtt.topic_matches_sub(topic, answer) for answer in self.waiters):
            async with self._turns.alone():
                pass
        connection = self._connection
        if connection.client is None or not connection.connected or topic in self.watchers:
            return
        self.answers.pop(topic, None)
        try:
            leaving = asyncio.ensure_future(connection.client.unsubscribe(topic, timeout=3.0))
            # When the connection ends first, nobody confirms it any more.
            if leaving in await first_of(leaving, asyncio.ensure_future(
                    connection.wait_for_disconnect(connection.generation))):
                leaving.result()
        except MqttError as exc:
            _LOGGER.debug(
                "roombapy-prime: unsubscribe from %s not confirmed -- %s", redact_topic(topic), exc,
            )

    def covers(self, topic: str) -> bool:
        """Whether a running watcher already receives this topic."""
        return any(
            callbacks and mqtt.topic_matches_sub(pattern, topic)
            for pattern, callbacks in self.watchers.items()
        )
