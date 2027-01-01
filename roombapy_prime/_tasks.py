"""Waiting for several things at once."""
from __future__ import annotations

import asyncio
from typing import Any


async def first_of(*tasks: asyncio.Future[Any]) -> set[asyncio.Future[Any]]:
    """Wait for the first task, then cancel the others and wait for their end.

    asyncio.wait() raises only our own cancellation, not theirs, so that one is
    not mistaken for the other."""
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except BaseException:
        for task in tasks:
            task.cancel()
        raise
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.wait(pending)
    return done
