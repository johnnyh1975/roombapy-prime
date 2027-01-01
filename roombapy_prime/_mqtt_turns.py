"""Whose turn it is on the connection that several robots share."""
from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncGenerator


class Turns:
    """Requests of one robot go one after the other, those of different robots side by
    side. Who needs the connection for itself waits for all of them."""

    def __init__(self) -> None:
        self._robots: dict[str, asyncio.Lock] = {}
        #: Held by who has the connection for itself; a new request waits for it.
        self._alone = asyncio.Lock()
        self._running = 0
        self._idle = asyncio.Event()
        self._idle.set()

    def of(self, blid: str) -> asyncio.Lock:
        """Held while this robot has a request."""
        return self._robots.setdefault(blid, asyncio.Lock())

    @contextlib.asynccontextmanager
    async def request(self, blid: str) -> AsyncGenerator[None, None]:
        """This robot's turn for one request."""
        async with self.of(blid):
            async with self._alone:
                self._running += 1
                self._idle.clear()
            try:
                yield
            finally:
                self._running -= 1
                if not self._running:
                    self._idle.set()

    @contextlib.asynccontextmanager
    async def alone(self) -> AsyncGenerator[None, None]:
        """Once every running request has ended, and until the end of the block no new
        one starts. Not from within a request, which would wait for itself."""
        async with self._alone:
            await self._idle.wait()
            yield
