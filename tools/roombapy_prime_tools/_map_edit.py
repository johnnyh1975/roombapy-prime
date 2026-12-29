"""Sending an edit of a real map, for the tools that put the map back afterwards."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from roombapy_prime import InvalidArgumentError
from roombapy_prime.models import MapEditResult, MapEditStatus
from roombapy_prime.rest_client import RestHTTPError

#: What Ctrl+C becomes: the first inside a request, the second at a question.
INTERRUPTS = (KeyboardInterrupt, EOFError, asyncio.CancelledError)


@dataclass(frozen=True)
class EditOutcome:
    """What came of an edit. Without an `error` the server took it."""

    answer: Any = None
    error: str | None = None
    #: The server said no, so the map is as before. After any other error, such as a
    #: timeout, the edit may have been made.
    refused: bool = False

    @property
    def new_version(self) -> str | None:
        """The version the edit made. The one from the command line still shows the map
        as it was before."""
        return self.answer.get("p2mapv_id") if isinstance(self.answer, dict) else None


async def send_edit(robot: Any, p2map_id: str, command: Any, **options: Any) -> EditOutcome:
    """Send an edit and wait for its end, also after a Ctrl+C: nobody would know then
    whether the map was changed."""
    request = asyncio.ensure_future(robot.edit_map(p2map_id, command, **options))
    while not request.done():
        try:
            await asyncio.wait({request})
        except asyncio.CancelledError:
            print("\nInterrupted. Waiting for the answer to what was sent, so that the map can be put back.")
    try:
        answer = request.result()
    except Exception as exc:  # noqa: BLE001 - whatever fails is the result
        refused = isinstance(exc, InvalidArgumentError) or (
            isinstance(exc, RestHTTPError) and 400 <= exc.status < 500
        )
        return EditOutcome(error=f"{type(exc).__name__}: {exc}", refused=refused)
    result = MapEditResult.from_json(answer)
    if result.is_error or result.status in (MapEditStatus.FAIL, MapEditStatus.CANCEL):
        reason = " ".join(str(p) for p in (result.status, result.error_code, result.error_message) if p is not None)
        # With a new version something was made after all.
        return EditOutcome(answer, f"the server refused it: {reason}", refused=result.map_version_id is None)
    return EditOutcome(answer)
