"""Waiting for several things at once, and ending one."""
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


async def end(task: asyncio.Future[Any]) -> None:
    """Cancel it and wait for its end, also when the caller is cancelled meanwhile: what it
    holds cannot be closed before."""
    # A second cancel would interrupt the clean-up that the first one began.
    if not (isinstance(task, asyncio.Task) and task.cancelling()):
        task.cancel()
    cancelled: asyncio.CancelledError | None = None
    while not task.done():
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError as err:
            cancelled = err
    if cancelled is not None:
        raise cancelled
