"""Reading and changing a shadow: a request, and the one answer that belongs to it."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Callable
from typing import Any

from aiomqtt import MqttError

from ._mqtt_connection import MqttConnection
from ._mqtt_subscriptions import ShadowResponse, MqttSubscriptions
from ._mqtt_topics import shadow_base
from ._mqtt_turns import Turns
from ._redact import redact_topic
from .errors import CloudErrorReason, ShadowConnectionError, ShadowError

#: The name that callers set a level for.
_LOGGER = logging.getLogger("roombapy_prime.mqtt_client")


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

    async def get(
        self, blid: str, named: str | None, timeout: float
    ) -> ShadowResponse:
        async with self._turns.request(blid):
            base = shadow_base(blid, named)
            response = await self._request(
                blid, base, "get", b"", ("get/accepted", "get/rejected"), timeout,
            )
            if response.topic.endswith("/get/rejected"):
                raise ShadowError(
                    f"GET rejected: {response.payload}", reason=CloudErrorReason.SHADOW_REJECTED
                )
            return response

    async def update(
        self, blid: str, desired: dict[str, Any], named: str | None, timeout: float
    ) -> ShadowResponse:
        async with self._turns.request(blid):
            base = shadow_base(blid, named)
            response = await self._request(
                blid, base, "update", json.dumps({"state": {"desired": desired}}),
                ("update/accepted", "update/rejected", "update/delta"), timeout,
            )
            if response.topic.endswith("/update/rejected"):
                raise ShadowError(
                    f"UPDATE rejected: {response.payload}", reason=CloudErrorReason.SHADOW_REJECTED
                )
            return response

    async def _request(
        self,
        blid: str,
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
            # Topics a watcher receives anyway are left out: AWS IoT delivers a message
            # once for each subscription that matches it.
            fresh = [
                t for t in topics
                if t not in self._subscriptions.answers and not self._subscriptions.covers(t)
            ]
            for topic in topics:
                if topic in self._subscriptions.answers:
                    self._subscriptions.answers[topic] = self._subscriptions.answers.pop(topic)
            if fresh:
                session = self._connection.client
                await self._subscriptions.request(fresh)
                if self._connection.client is session and self._connection.connected:
                    self._subscriptions.answers.update(dict.fromkeys(fresh, blid))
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
                waiters = self._subscriptions.waiters.get(topic)
                if waiters and _capture in waiters:
                    waiters.remove(_capture)
                    if not waiters:
                        self._subscriptions.waiters.pop(topic, None)
            task = asyncio.current_task()
            if task is None or not task.cancelling():
                await self._release_oldest_answers(blid)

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

    async def _release_oldest_answers(self, blid: str) -> None:
        """Unsubscribe the answer topics not used for longest, beyond `keep`.

        Topics in use stay. One whose release was not confirmed stays recorded as
        subscribed. Runs in the turn of `blid`, and a topic of another robot is released
        in that one's turn, so that the next subscription cannot overtake it."""
        answers = self._subscriptions.answers
        if len(answers) <= self._keep():
            return
        client = self._connection.client
        if client is None or not self._connection.connected:
            return
        for topic, owner in list(answers.items()):
            if len(answers) <= self._keep():
                break
            # Another robot may have released it meanwhile.
            if topic not in answers:
                continue
            if self._subscriptions.waiters.get(topic) or topic in self._subscriptions.watchers:
                continue
            inflight = self._subscriptions.tasks.get(topic)
            if inflight is not None and not inflight.done():
                continue
            turn = self._turns.of(owner)
            if owner != blid and turn.locked():
                continue
            try:
                async with turn if owner != blid else contextlib.nullcontext():
                    await client.unsubscribe(topic, timeout=3.0)
            except MqttError as exc:
                _LOGGER.debug(
                    "roombapy-prime: releasing %s not confirmed -- %s",
                    redact_topic(topic), exc,
                )
                continue
            if self._connection.client is not client:
                return
            answers.pop(topic, None)
            if self._subscriptions.tasks.get(topic) is inflight:
                self._subscriptions.tasks.pop(topic, None)
