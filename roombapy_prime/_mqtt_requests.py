"""Reading and changing a shadow: a request, and the one answer that belongs to it."""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any

from aiomqtt import MqttError

from ._mqtt_connection import MqttConnection
from ._mqtt_subscriptions import ShadowResponse, MqttSubscriptions
from ._mqtt_topics import shadow_base
from ._mqtt_turns import Turns
from ._redact import redact_ids, redact_secrets, redact_topic
from .errors import (
    ErrorReason,
    ShadowConnectionError,
    ShadowError,
    SubscriptionRejectedError,
    reason_for_status,
)

#: The name that callers set a level for.
_LOGGER = logging.getLogger("roombapy_prime.mqtt_client")


def _refusal(response: ShadowResponse) -> str:
    """What the cloud said, without secrets and ids: applications log it."""
    return redact_ids(str(redact_secrets(response.payload)))


def _rejected(response: ShadowResponse, request: str, otherwise: str) -> ShadowError:
    """The error for a refused request. Too many at once, or a fault of the cloud, say nothing
    about what was asked for."""
    code = response.payload.get("code") if isinstance(response.payload, dict) else None
    reason, text = ErrorReason.SHADOW_REJECTED, otherwise
    if isinstance(code, int) and (code == 429 or code >= 500):
        reason = reason_for_status(code)
        text = ("iRobot's cloud got too many requests at once; try again in a few seconds."
                if code == 429 else "iRobot's cloud has a problem; try again in a few minutes.")
    return ShadowError(f"{text} ({request} rejected: {_refusal(response)})", reason=reason)


class ShadowRequests:
    """`keep` is the number of answer topics that stay subscribed."""

    def __init__(
        self, connection: MqttConnection, subscriptions: MqttSubscriptions,
        turns: Turns, keep: Callable[[], int],
    ) -> None:
        self._connection = connection
        self._subscriptions = subscriptions
        self._keep = keep
        self._turns = turns
        #: Answer topics whose release is not confirmed yet.
        self._leaving: dict[str, asyncio.Event] = {}

    async def get(
        self, blid: str, named: str | None, timeout: float
    ) -> ShadowResponse:
        async with self._turns.request(blid):
            base = shadow_base(blid, named)
            response = await self._request(
                base, "get", b"", ("get/accepted", "get/rejected"), timeout,
            )
            if response.topic.endswith("/get/rejected"):
                raise _rejected(
                    response, "GET", f"iRobot's cloud refused to read {named or 'the state'}; "
                    "this robot may not have it.")
            return response

    async def update(
        self, blid: str, desired: dict[str, Any], named: str | None, timeout: float
    ) -> ShadowResponse:
        async with self._turns.request(blid):
            base = shadow_base(blid, named)
            response = await self._request(
                base, "update", json.dumps({"state": {"desired": desired}}),
                ("update/accepted", "update/rejected", "update/delta"), timeout,
            )
            if response.topic.endswith("/update/rejected"):
                raise _rejected(
                    response, "UPDATE", "iRobot's cloud refused the change to "
                    f"{named or 'the state'}. Check the names and values you sent.")
            return response

    async def _request(
        self,
        base: str,
        request: str,
        payload: str | bytes,
        answers: tuple[str, ...],
        timeout: float,
    ) -> ShadowResponse:
        """Send one shadow request and return the first answer. Call it in
        this robot's turn."""
        if not self._connection.connected:
            await self._connection.reconnect(timeout=timeout)
        loop = asyncio.get_running_loop()
        answered: asyncio.Future[ShadowResponse] = loop.create_future()

        def _capture(resp: ShadowResponse) -> None:
            if not answered.done():
                answered.set_result(resp)

        topics = []
        for suffix in answers:
            topic = f"{base}/{suffix}"
            self._subscriptions.waiters.setdefault(topic, []).append(_capture)
            topics.append(topic)
        try:
            await self._subscribe_answers(topics)
            try:
                await self._connection.publish(f"{base}/{request}", payload)
            except ShadowError:
                if not answered.done():
                    raise
            await self._answer_or_end(answered, timeout)
            if answered.done():
                return answered.result()
            if not self._connection.connected:
                raise ShadowConnectionError(
                    "The connection to iRobot's cloud dropped before the answer. Ask again; the "
                    f"next call reconnects. ({request.upper()} on {redact_topic(base)})",
                    reason=ErrorReason.CONNECTION_BROKEN,
                )
            # Perhaps the subscription is gone; the next request makes it anew.
            held = self._subscriptions.answers
            held.update({topic: False for topic in topics if topic in held})
            raise ShadowError(
                f"iRobot's cloud did not answer within {timeout:g} s: the answer was lost, or this "
                "robot does not have what was asked for. Ask once more, then go on without it. "
                f"({request.upper()} on {redact_topic(base)})",
                reason=ErrorReason.TIMEOUT,
            )
        finally:
            for topic in topics:
                waiters = self._subscriptions.waiters.get(topic)
                if waiters and _capture in waiters:
                    waiters.remove(_capture)
                    if not waiters:
                        self._subscriptions.waiters.pop(topic, None)

    async def _answer_or_end(self, answered: asyncio.Future[Any], timeout: float) -> None:
        """Wait for the answer, until the timeout or the end of the connection: no answer
        comes after that, and a new token waits for the end of the request."""
        connection = self._connection
        ended = asyncio.ensure_future(connection.wait_for_disconnect(connection.generation))
        try:
            await asyncio.wait(
                {answered, ended}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        finally:
            ended.cancel()

    async def _subscribe_answers(self, topics: list[str]) -> None:
        """Subscribe the answer topics that are not yet.

        They are noted before anything waits, so that requests of several robots
        together keep to the limit."""
        held = self._subscriptions.answers
        # Topics a watcher receives anyway are left out: AWS IoT delivers a message
        # once for each subscription that matches it.
        fresh = [t for t in topics if not held.get(t) and not self._subscriptions.covers(t)]
        # Subscribing what is subscribed can leave a read without its answer.
        doubtful = [t for t in fresh if t in held]
        for topic in topics:
            if topic in held:
                held[topic] = held.pop(topic)
        if not fresh:
            return
        oldest = self._oldest(len(fresh) - len(doubtful))
        for topic in oldest:
            del held[topic]
        held.update(dict.fromkeys(fresh, False))
        await asyncio.gather(*(self._release(topic) for topic in (*oldest, *doubtful)))
        for topic in fresh:
            if (leaving := self._leaving.get(topic)) is not None:
                await leaving.wait()
        session = self._connection.client
        try:
            await self._subscriptions.request(fresh)
        except SubscriptionRejectedError:
            for topic in fresh:
                if not self._subscriptions.accepted(topic):
                    held.pop(topic, None)
            raise
        if self._connection.client is session and self._connection.connected:
            held.update(dict.fromkeys(fresh, True))

    def _oldest(self, room: int) -> list[str]:
        """The answer topics to give up so that `room` more fit, longest unused first.
        Those of a request or a watcher stay."""
        subscriptions = self._subscriptions
        held = subscriptions.answers
        excess = max(len(held) + room - self._keep(), 0)
        unused = [
            topic for topic in held
            if not subscriptions.waiters.get(topic) and topic not in subscriptions.watchers
            and ((task := subscriptions.tasks.get(topic)) is None or task.done())
        ]
        return unused[:excess]

    async def _release(self, topic: str) -> None:
        """Unsubscribe an answer topic. Who wants it meanwhile waits for the end, or the
        release could overtake the new subscription."""
        client = self._connection.client
        if client is None or not self._connection.connected:
            return
        ended = self._leaving[topic] = asyncio.Event()
        self._subscriptions.tasks.pop(topic, None)
        released = False
        try:
            await client.unsubscribe(topic, timeout=3.0)
            released = True
        except MqttError as exc:
            _LOGGER.debug(
                "roombapy-prime: releasing %s not confirmed -- %s", redact_topic(topic), exc,
            )
        finally:
            if self._leaving.get(topic) is ended:
                del self._leaving[topic]
            held = self._subscriptions.answers
            if not released and topic not in held and self._connection.client is client:
                # It may still count at the broker: first in line for the next release.
                later = dict(held)
                held.clear()
                held.update({topic: False, **later})
            ended.set()
