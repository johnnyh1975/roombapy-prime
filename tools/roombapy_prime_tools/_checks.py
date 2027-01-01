"""The report of roombapy-prime-check: one line for each thing it tried."""
from __future__ import annotations

import re
import time
from collections.abc import Awaitable, Callable
from typing import TypeVar

from roombapy_prime import CommandError
from roombapy_prime.models import CurrentStateShadow

from .diagnostics import Report

_T = TypeVar("_T")


class Checks:
    """The report of one run, without the texts that belong to somebody."""

    def __init__(self, report: Report) -> None:
        self.report = report
        self.sku = "robot"
        #: Settings that have to be put back by hand.
        self.left: list[str] = []
        self._private: set[str] = set()

    def hide(self, *texts: str | None) -> None:
        self._private.update(text for text in texts if text)

    def add(self, name: str, status: str, detail: str = "") -> None:
        # Whole words: a robot can be called "on".
        for text in sorted(self._private, key=len, reverse=True):
            detail = re.sub(rf"(?<!\w){re.escape(text)}(?!\w)", "[hidden]", detail)
        self.report.add(name, status, detail)

    async def run(
        self, name: str, work: Callable[[], Awaitable[_T]], tell: Callable[[_T], str]
    ) -> _T | None:
        """The answer of one call, None after an error, which is a result as well."""
        begun = time.monotonic()
        try:
            answer = await work()
            took = time.monotonic() - begun
            self.add(name, "OK", f"{took:.2f} s, {tell(answer)}")
            return answer
        except Exception as err:  # noqa: BLE001 - whatever fails is the result
            took = time.monotonic() - begun
            seen = f" ({shown(err.state)})" if isinstance(err, CommandError) and err.state else ""
            self.add(name, "FAILED", f"{took:.2f} s, {type(err).__name__}: {err}{seen}")
            return None


def shown(state: CurrentStateShadow) -> str:
    mission = state.clean_mission_status
    return (
        f"{state.activity or 'unknown'}, battery {state.bat_pct} %, "
        f"phase={mission and mission.phase} cycle={mission and mission.cycle} "
        f"error={mission and mission.error}"
    )
