"""The live map of a Prime robot: it sends its position only while it is asked to."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator, Callable
from datetime import UTC, datetime

from ._prime_repair import ConnectionRepair
from ._prime_session import PrimeSession
from ._prime_watch import TopicWatch, put_with_backpressure
from ._tasks import first_of
from .errors import closed_error
from .models import MapUpdateMessage, PositionUpdateMessage, parse_livemap_message_data
from .mqtt_client import ShadowResponse
from .rest import PrimeRestClient

#: The name that callers set a level for.
_LOGGER = logging.getLogger("roombapy_prime.prime_robot")

#: How long before the end of the live map stream it is asked for again.
_LIVEMAP_REFRESH_WINDOW_S: float = 10.0


class _StreamExpiry:
    """When the robot stops sending its live map, as it last said. Written and read
    in the event loop, so it needs no lock."""

    def __init__(self) -> None:
        self._expires_at: datetime | None = None

    def set_result_if_pending(self, expires_at: datetime) -> None:
        self._expires_at = expires_at

    def next_delay(self, fallback: float) -> float:
        """Seconds until the next request; `fallback` while the robot has not said
        when it stops. Between a second and an hour, so that a wrong time neither
        floods the server nor leaves the stream alone."""
        if self._expires_at is None:
            return fallback
        remaining = (
            self._expires_at - datetime.now(tz=UTC)
        ).total_seconds() - _LIVEMAP_REFRESH_WINDOW_S
        return min(max(remaining, 1.0), 3600.0)


def _live_map_receiver(
    queue: asyncio.Queue[PositionUpdateMessage | MapUpdateMessage],
    expiry: _StreamExpiry, topic: str,
) -> Callable[[ShadowResponse], None]:
    """The callback of the live map topic: reads a message and puts it into `queue`.
    One it cannot read is left out, since the next position says more than an end of
    the map. Called in the event loop it will be read in."""
    loop = asyncio.get_running_loop()
    skipped = 0

    def on_message(response: ShadowResponse) -> None:
        nonlocal skipped
        try:
            item = parse_livemap_message_data(response.payload)
        except ValueError as exc:
            # A robot with new messages would otherwise fill the log every second.
            level = logging.DEBUG if skipped else logging.WARNING
            skipped += 1
            _LOGGER.log(
                level, "watch_live_map(): left out a message it cannot read (%s). The live "
                "map goes on. Please report it with your robot's model and firmware.", exc,
            )
            return
        expires = getattr(item, "expires_at", None)
        if expires is not None:
            loop.call_soon_threadsafe(expiry.set_result_if_pending, expires)
        loop.call_soon_threadsafe(put_with_backpressure, queue, item, topic)

    return on_message


class LiveMap:
    """Keeps the robot sending, and hands out what it sends."""

    def __init__(
        self, session: PrimeSession, repair: ConnectionRepair, watch: TopicWatch,
        rest: PrimeRestClient,
    ) -> None:
        self._session = session
        self._repair = repair
        self._watch = watch
        self._rest = rest
        #: Requests that failed in a row.
        self._failures = 0

    async def _keep_alive(
        self, expiry: _StreamExpiry, reconnected: asyncio.Event, interval: float
    ) -> None:
        """Ask the robot for its live map, again and again, until cancelled."""
        while True:
            # Ask first, then wait: without a request nothing arrives.
            backoff: float | None = None
            try:
                await self._rest.get_live_map_stream(self._session.blid)
                self._failures = 0
            # Edge of a background task: whatever fails, the next try follows.
            except Exception as exc:
                self._failures += 1
                status = getattr(exc, "status", None)
                attempt = min(self._failures, 6)
                backoff = min(interval * (2 ** attempt), 300.0)
                # The limit counts for the whole account, so give other watchers room.
                if status == 429:
                    backoff = min(max(backoff, 60.0), 300.0)
                _LOGGER.warning(
                    "watch_live_map(): keep-alive ping failed (%d in a row, "
                    "HTTP %s), retrying in %.0fs -- the robot only publishes "
                    "while these pings succeed, so a run of failures means a "
                    "silent, empty stream rather than a slow one",
                    self._failures, status or "?", backoff,
                    exc_info=True,
                )
            # A reconnect ends the wait early, but not a back-off.
            if backoff is not None:
                await asyncio.sleep(backoff)
            else:
                try:
                    await asyncio.wait_for(
                        reconnected.wait(), timeout=expiry.next_delay(interval)
                    )
                except TimeoutError:
                    pass
            reconnected.clear()

    async def messages(
        self, queue_maxsize: int, keep_alive_interval: float
    ) -> AsyncGenerator[PositionUpdateMessage | MapUpdateMessage, None]:
        mqtt = await self._session.ready()
        topic = mqtt.livemap_topic(self._session.require_prefix("watch_live_map"))
        prefix = self._session.prefix
        queue: asyncio.Queue[PositionUpdateMessage | MapUpdateMessage] = asyncio.Queue(
            maxsize=queue_maxsize
        )
        expiry = _StreamExpiry()
        # After a reconnect the robot only sends again once it is asked.
        reconnected = asyncio.Event()
        on_message = _live_map_receiver(queue, expiry, topic)

        await self._session.subscribe(topic, prefix, on_message)
        generation = mqtt.generation
        keep_alive_task = asyncio.ensure_future(
            self._keep_alive(expiry, reconnected, keep_alive_interval)
        )
        try:
            while True:
                get_task = asyncio.ensure_future(queue.get())
                done = await first_of(get_task, *self._watch.ends_of(generation))
                if self._session.closed:
                    raise closed_error("This home")

                # The connection dropped; asking over REST would still succeed.
                if get_task not in done:
                    generation = await self._repair.resume_after_end(
                        generation, self._session.moved(topic, prefix), max_reconnect_backoff=60.0
                    )
                    reconnected.set()
                    continue

                yield get_task.result()
        finally:
            keep_alive_task.cancel()
            await asyncio.wait({keep_alive_task})
            await self._session.mqtt.unsubscribe(self._session.moved(topic, prefix), on_message)
