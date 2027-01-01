"""The report of roombapy-prime-check: one line for each thing it tried."""
from __future__ import annotations

import errno
import re
import time
import traceback
from collections.abc import Awaitable, Callable
from pathlib import PurePath
from typing import TypeVar

from roombapy_prime import CloudError, CloudErrorReason, CommandError
from roombapy_prime.models import CurrentStateShadow

from ._stop import Stopper
from .diagnostics import Report

_T = TypeVar("_T")

#: What an error can carry from somebody's home, whatever it is about.
_PRIVATE = re.compile(
    r"""(?<!\w)'[^']*'(?!\w) | "[^"]*"                 # names, as the library quotes them
    | \w+://\S+                                       # addresses, signed ones above all
    | [\w.+-]+@[\w-]+\.[\w.-]+                        # e-mail
    | \d{1,3}(?:\.\d{1,3}){3}                         # IPv4
    | (?<![\w:])[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,}[0-9a-f]*  # IPv6, MAC
    | (?:[a-z]:)?[\\/](?:users|home)[\\/][^\\/:'"]+\S* # the folder of a person
    | (?:[a-z]:)?[\\/][\w.~-]+[\\/]\S*                # other paths
    | …\w{1,4}                                        # the end of a robot id
    | (?=[\w+/=-]*\d)[\w+/=-]{16,}                    # ids and tokens
    """, re.VERBOSE | re.IGNORECASE)


class CheckError(Exception):
    """A check that failed, with a text of this program, which has nothing private."""


class Checks:
    """The report of one run, without the texts that belong to somebody."""

    def __init__(self, report: Report) -> None:
        self.report = report
        self.sku = "robot"
        self.stopper = Stopper()
        #: What may not be as before, by what it is about. Written down before something
        #: is changed, and taken out once it is as it was.
        self.left: dict[str, str] = {}
        self.opened = False
        self.stopped = False
        #: Whether the robot answered at all, and whether an error said that it cannot.
        self.reached = False
        self.unreachable = False
        #: Whether iRobot refused the login.
        self.refused = False
        #: The last error of `run()`, and what an error says to do on this computer.
        self.error: Exception | None = None
        self.advice = ""
        self._private: set[str] = set()

    def hide(self, *texts: str | None) -> None:
        self._private.update(text for text in texts if text)

    def add(self, name: str, status: str, detail: str = "") -> None:
        # Whole words: a robot can be called "on".
        for text in sorted(self._private, key=len, reverse=True):
            detail = re.sub(
                rf"(?<!\w){re.escape(text)}(?!\w)", "[hidden]", detail, flags=re.IGNORECASE)
        self.report.add(name, status, detail)

    def told(self, err: Exception) -> str:
        """An error for the report. Only the library's own texts are known well enough to
        be shown, and those without names and addresses."""
        kind = type(err).__name__
        if isinstance(err, CheckError):
            return str(err)
        if isinstance(err, CloudError):
            self.unreachable |= err.reason in (
                CloudErrorReason.CONNECTION_FAILED, CloudErrorReason.CONNECT_REFUSED)
            self.refused |= err.reason is CloudErrorReason.CREDENTIALS_REJECTED
            if err.reason.startswith("ssl_"):  # Has paths of this computer, so not in the report.
                self.advice = str(err)
            seen = f" ({shown(err.state)})" if isinstance(err, CommandError) and err.state else ""
            return f"{kind}, {err.reason}: {_PRIVATE.sub('[hidden]', str(err))}{seen}"
        if isinstance(err, OSError) and err.errno:
            return f"{kind} {errno.errorcode.get(err.errno, err.errno)}"
        ours = [f"{PurePath(at.filename).name}:{at.lineno}"
                for at in traceback.extract_tb(err.__traceback__) if "roombapy" in at.filename]
        return " in ".join([kind, *ours[-1:]])

    async def run(
        self, name: str, work: Callable[[], Awaitable[_T]], tell: Callable[[_T], str]
    ) -> _T | None:
        """The answer of one call, None after an error, which is a result as well."""
        begun, self.error = time.monotonic(), None
        try:
            answer = await work()
            took = time.monotonic() - begun
            self.add(name, "OK", f"{took:.2f} s, {tell(answer)}")
            return answer
        except Exception as err:  # noqa: BLE001 - whatever fails is the result
            took, self.error = time.monotonic() - begun, err
            missing = isinstance(err, CloudError) and err.reason is CloudErrorReason.NOT_SUPPORTED
            self.add(name, "SKIPPED" if missing else "FAILED", f"{took:.2f} s, {self.told(err)}")
            return None


def shown(state: CurrentStateShadow) -> str:
    mission = state.clean_mission_status
    return (
        f"{state.activity or 'unknown'}, battery {state.bat_pct} %, "
        f"phase={mission and mission.phase} cycle={mission and mission.cycle} "
        f"error={mission and mission.error}"
    )
