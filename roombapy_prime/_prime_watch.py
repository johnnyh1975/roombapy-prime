"""The messages of a topic, for the `watch_*()` calls of a Prime robot."""
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import Any, TypeVar

from ._prime_repair import ConnectionRepair
from ._prime_session import PrimeSession
from ._redact import redact_topic
from ._shadow_view import ShadowView
from ._tasks import end, first_of
from .errors import RoombaError, ShadowError, closed_error
from .mqtt_client import ShadowResponse

#: The name that callers set a level for.
_LOGGER = logging.getLogger("roombapy_prime.prime_robot")

#: Messages a slow caller may have waiting before the oldest is dropped.
DEFAULT_WATCH_QUEUE_MAXSIZE = 100
DEFAULT_MAX_RECONNECT_BACKOFF_SECONDS = 60.0

_QueueItemT = TypeVar("_QueueItemT")


def put_with_backpressure(
    queue: asyncio.Queue[_QueueItemT], item: _QueueItemT, topic: str, *, again: bool = False
) -> bool:
    """Put an item into a watcher's queue; a full one loses its oldest item,
    which is logged unless it happens `again`. For state and position the newest
    counts. Returns whether one was lost."""
    lost = queue.full()
    if lost:
        try:
            queue.get_nowait()
            _LOGGER.log(
                logging.DEBUG if again else logging.WARNING,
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
                if isinstance(response, ShadowResponse):
                    yield response

    async def messages_and_gaps(
        self,
        topic: str,
        *,
        queue_maxsize: int,
        max_reconnect_backoff: float,
    ) -> AsyncGenerator[ShadowResponse | RoombaError | None, None]:
        """The loop behind the `watch_*()` calls: yields the messages of a topic and
        carries on after a drop. Ends only when the caller leaves it.

        None stands where messages can be missing: at the start, after a drop of the
        connection, and where a slow caller lost some. An error says that the connection
        is down and why; None follows when it stands again."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[ShadowResponse] = asyncio.Queue(maxsize=queue_maxsize)

        lost = False

        def _put(response: ShadowResponse) -> None:
            nonlocal lost
            lost = put_with_backpressure(queue, response, topic, again=lost) or lost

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

                repair = asyncio.ensure_future(self._repair.resume_after_end(
                    generation, self._session.moved(topic, prefix), max_reconnect_backoff))
                try:
                    async for outage in self._outages_until(repair):
                        yield outage
                    generation = repair.result()
                finally:
                    await end(repair)
                yield None
        finally:
            await self._session.mqtt.unsubscribe(self._session.moved(topic, prefix), _on_message)

    async def shadow(
        self, blid: str, name: str, read: Callable[[str], Awaitable[ShadowResponse]],
    ) -> AsyncGenerator[dict[str, Any] | RoombaError, None]:
        """What the robot reports in this shadow, and the error while the connection cannot
        be repaired."""
        # Listens before it reads, so that nothing falls between the two. All names at
        # once, because then the watchers share one subscription and no message comes
        # twice.
        view = ShadowView()
        topic = f"$aws/things/{blid}/shadow/name/+/update/accepted"
        wanted = f"/shadow/name/{name}/update/accepted"
        have_read = False
        incomplete = True
        async with contextlib.aclosing(self.messages_and_gaps(
            topic, queue_maxsize=DEFAULT_WATCH_QUEUE_MAXSIZE,
            max_reconnect_backoff=DEFAULT_MAX_RECONNECT_BACKOFF_SECONDS,
        )) as inner:
            async for message in inner:
                if isinstance(message, RoombaError):
                    yield message
                    continue
                if message is None:
                    incomplete = True
                elif not message.topic.endswith(wanted):
                    continue
                if incomplete:
                    try:
                        view.replace((await read(name)).payload)
                        have_read, incomplete = True, False
                    except ShadowError as exc:
                        if not have_read:
                            raise
                        # The next update tries again.
                        _LOGGER.warning(
                            "roombapy-prime: could not read %s again after a gap (%s); "
                            "what changed meanwhile is missing until the next update",
                            name, exc,
                        )
                if message is not None:
                    view.update(message.payload)
                yield view.reported

    async def _outages_until(
        self, repair: asyncio.Future[int]
    ) -> AsyncGenerator[RoombaError, None]:
        """Why the repair does not succeed, each reason once, until it has."""
        known: RoombaError | None = None
        while True:
            news: asyncio.Future[Any] = asyncio.ensure_future(self._session.share.wait_for_outage(known))
            try:
                await asyncio.wait((repair, news), return_when=asyncio.FIRST_COMPLETED)
            finally:
                news.cancel()
            if repair.done():
                return
            known = news.result()
            yield known

    def ends_of(self, generation: int) -> tuple[asyncio.Future[Any], ...]:
        """What ends the wait for a message: the end of this connection, or of the home."""
        return (asyncio.ensure_future(self._session.mqtt.wait_for_disconnect(generation)),
                asyncio.ensure_future(self._session.gone.wait()))
