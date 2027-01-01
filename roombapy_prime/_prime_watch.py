"""The messages of a topic, for the `watch_*()` calls of a Prime robot."""
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncGenerator
from typing import Any, TypeVar

from ._prime_repair import ConnectionRepair
from ._prime_session import PrimeSession
from ._redact import redact_topic
from ._tasks import first_of
from .errors import closed_error
from .mqtt_client import ShadowResponse

#: The name that callers set a level for.
_LOGGER = logging.getLogger("roombapy_prime.prime_robot")

_QueueItemT = TypeVar("_QueueItemT")


def put_with_backpressure(
    queue: asyncio.Queue[_QueueItemT], item: _QueueItemT, topic: str
) -> bool:
    """Put an item into a watcher's queue; a full one loses its oldest item,
    which is logged. For state and position the newest counts. Returns whether
    one was lost."""
    lost = queue.full()
    if lost:
        try:
            dropped = queue.get_nowait()
            if isinstance(dropped, Exception):
                _LOGGER.error(
                    "watch_*() queue for topic %s full -- an ERROR was dropped "
                    "while discarding the oldest entry (not just a routine "
                    "message): %r. The caller missed this error signal.",
                    redact_topic(topic),
                    dropped,
                )
            else:
                _LOGGER.warning(
                    "watch_*() queue for topic %s full -- oldest entry "
                    "dropped to make room (consumer is falling behind)",
                    redact_topic(topic),
                )
        except asyncio.QueueEmpty:
            pass
    queue.put_nowait(item)
    return lost


class TopicWatch:
    """Listens to topics on the robot's connection, and goes on after a drop."""

    def __init__(self, session: PrimeSession, repair: ConnectionRepair) -> None:
        self._session = session
        self._repair = repair

    async def messages(
        self,
        topic: str,
        *,
        queue_maxsize: int,
        max_reconnect_backoff: float,
    ) -> AsyncGenerator[ShadowResponse, None]:
        """The messages of a topic, see messages_and_gaps()."""
        async with contextlib.aclosing(self.messages_and_gaps(
            topic, queue_maxsize=queue_maxsize, max_reconnect_backoff=max_reconnect_backoff
        )) as inner:
            async for response in inner:
                if response is not None:
                    yield response

    async def messages_and_gaps(
        self,
        topic: str,
        *,
        queue_maxsize: int,
        max_reconnect_backoff: float,
    ) -> AsyncGenerator[ShadowResponse | None, None]:
        """The loop behind the `watch_*()` calls: yields the messages of a topic and
        carries on after a drop. Ends only when the caller leaves it.

        None stands where messages can be missing: at the start, after a drop of the
        connection, and where a slow caller lost some."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[ShadowResponse] = asyncio.Queue(maxsize=queue_maxsize)

        lost = False

        def _put(response: ShadowResponse) -> None:
            nonlocal lost
            lost = put_with_backpressure(queue, response, topic) or lost

        def _on_message(response: ShadowResponse) -> None:
            loop.call_soon_threadsafe(_put, response)

        prefix = self._session.prefix
        mqtt = await self._session.ready()
        await self._session.subscribe(topic, prefix, _on_message)
        generation = mqtt.generation
        try:
            yield None
            while True:
                get_task = asyncio.ensure_future(queue.get())
                done = await first_of(get_task, *self.ends_of(generation))
                if self._session.closed:
                    raise closed_error("This home")

                if get_task in done:
                    # A drop that came with this message is reported by the next wait.
                    if lost:
                        lost = False
                        yield None
                    yield get_task.result()
                    continue

                generation = await self._repair.resume_after_end(
                    generation, self._session.moved(topic, prefix), max_reconnect_backoff
                )
                yield None
        finally:
            await self._session.mqtt.unsubscribe(self._session.moved(topic, prefix), _on_message)

    def ends_of(self, generation: int) -> tuple[asyncio.Future[Any], ...]:
        """What ends the wait for a message: the end of this connection, or of the home."""
        return (asyncio.ensure_future(self._session.mqtt.wait_for_disconnect(generation)),
                asyncio.ensure_future(self._session.gone.wait()))
