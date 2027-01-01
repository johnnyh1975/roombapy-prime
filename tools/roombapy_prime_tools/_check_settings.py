"""roombapy-prime-check: change a setting, see whether the robot takes it, put it back."""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, cast

from roombapy_prime import ClassicRobot, PrimeRobot, Robot
from roombapy_prime.models.robot_settings import SettingsChanges

from ._checks import CheckError, Checks

#: How long a setting may take until the robot reports it.
SETTING = 10.0
#: How long to go on putting a setting back, through a lost connection too.
RESTORE = 120.0
RETRY = 2.0


def _plain(*values: object) -> str:
    """As a person would say it."""
    return ", ".join(
        {True: "on", False: "off"}[value] if isinstance(value, bool) else str(value)
        for value in values)


def _passes(fixed: bool, two: bool) -> str:
    return ("two" if two else "one") if fixed else "automatic"


def _classic_suction(automatic: bool, high: bool) -> str:
    return "automatic" if automatic else "high" if high else "low"


@dataclass(frozen=True)
class _Setting:
    """One setting, or several that a robot takes only together, and another value for it."""

    label: str
    names: tuple[str, ...]
    other: Callable[..., tuple[object, ...]]
    say: Callable[..., str] = _plain
    #: Only with --advanced.
    advanced: bool = False


def _opposite(now: bool) -> tuple[object, ...]:
    return (not now,)


def _next_of(*values: int) -> Callable[[int], tuple[object, ...]]:
    """Another of these values, which every model with this setting takes."""
    return lambda now: (next(value for value in values if value != now),)


def _other_passes(auto_off: bool, _two: bool) -> tuple[object, ...]:
    """One pass in place of automatic, and automatic in place of a fixed number."""
    return (not auto_off, False)


#: By the names of `change_settings()`.
_PRIME = (
    _Setting("Suction", ("suction_level",), lambda now: (now - 1 if now > 1 else now + 1,)),
    _Setting("More suction", ("vac_high",), _opposite),
    _Setting("More suction on carpet", ("carpet_boost",), _opposite),
    _Setting("Passes", ("no_auto_passes", "two_pass"), _other_passes, _passes),
    _Setting("Child lock", ("child_lock",), _opposite),
    _Setting("Volume", ("audio_volume",), lambda now: (now - 10 if now > 10 else now + 10,)),
    _Setting("Save energy on the dock", ("eco_charge",), _opposite, advanced=True),
    _Setting("When the dock empties the bin", ("autoevac_freq",), _next_of(0, 1), advanced=True),
    _Setting("When the pad is washed", ("pad_wash_return",), _next_of(0, 2), advanced=True),
    _Setting("Hours of drying the pad", ("pad_dry_duration",), _next_of(4, 3), advanced=True),
)
#: By the keys a Classic robot reports. It ignores half a pair.
_CLASSIC = (
    _Setting("Suction", ("carpetBoost", "vacHigh"), lambda boost, _high: (not boost, False),
             _classic_suction),
    _Setting("Passes", ("noAutoPasses", "twoPass"), _other_passes, _passes),
    _Setting("Child lock", ("childLock",), _opposite),
    _Setting("Stop at a full bin", ("binPause",), _opposite),
    _Setting("Edge cleaning", ("openOnly",), _opposite, lambda off: _plain(not off)),
    _Setting("Save energy on the dock", ("ecoCharge",), _opposite, advanced=True),
)


class _PrimeSettings:
    """The settings of a Prime robot, with the library's own calls."""

    known = _PRIME

    def __init__(self, robot: PrimeRobot) -> None:
        self._robot = robot

    async def read(self) -> dict[str, Any]:
        return dict(vars(await self._robot.get_current_settings()))

    async def change(self, values: Mapping[str, object]) -> None:
        await self._robot.change_settings(wait=SETTING, **cast(SettingsChanges, values))


class _ClassicSettings:
    """Those of a Classic robot. The library has no call for them, its roombapy client has."""

    known = _CLASSIC

    def __init__(self, robot: ClassicRobot) -> None:
        self._local = robot._way("check")  # noqa: SLF001 - the tools pin this exact core version
        self._names = [name for one in self.known for name in one.names]

    async def read(self) -> dict[str, Any]:
        # Waits for those that are still on their way after the connection, and only the
        # first time for those that this model does not have.
        found = await self._local._reported(*self._names)  # noqa: SLF001
        self._names = [name for name in self._names if found.get(name) is not None]
        return found

    async def change(self, values: Mapping[str, object]) -> None:
        client = await self._local._connected()  # noqa: SLF001
        await client.set_preferences(dict(values))  # type: ignore[arg-type]
        try:
            async with asyncio.timeout(SETTING):
                while any(client.reported.get(name) != value for name, value in values.items()):
                    await asyncio.sleep(0.05)
        except TimeoutError:
            raise CheckError(f"the robot did not report it within {SETTING:g} s") from None


_Way = _PrimeSettings | _ClassicSettings


def _of(one: _Setting, read: Mapping[str, Any]) -> dict[str, Any] | None:
    """What was read of this setting, None when the robot does not report it."""
    values = {name: read.get(name) for name in one.names}
    return values if all(isinstance(value, int) for value in values.values()) else None


def _listed(known: tuple[_Setting, ...], read: Mapping[str, Any]) -> str:
    """Every setting with what it is now."""
    found = {one.label: _of(one, read) for one in known}
    said = [f"{one.label}: {one.say(*values.values())}"
            for one in known if (values := found[one.label]) is not None]
    missing = [label for label, values in found.items() if values is None]
    return "; ".join(said + ([f"not reported: {', '.join(missing)}"] if missing else []))


async def check_settings(checks: Checks, robot: Robot, *, advanced: bool) -> None:
    """Change each setting, see whether the robot takes it, and put it back."""
    way: _Way | None = _PrimeSettings(robot) if isinstance(robot, PrimeRobot) else (
        _ClassicSettings(robot) if isinstance(robot, ClassicRobot) else None)
    if way is None:
        return
    known = way.known
    now = await checks.run("Read the settings", way.read, lambda read: _listed(known, read))
    if now is None:
        return
    first = {}
    for one in (one for one in known if advanced or not one.advanced):
        before = _of(one, now)
        if before is None:
            checks.add(one.label, "SKIPPED", "precondition missing: the robot does not report it")
            continue
        if checks.left:
            checks.add(one.label, "SKIPPED", "the setting before it is not put back")
            continue
        first.update(before)
        await _try(checks, way, one, before)
    await checks.run(
        "Settings as before", lambda: _compared(checks, way, first),
        lambda same: f"{same} settings read again")


async def _compared(checks: Checks, way: _Way, first: Mapping[str, Any]) -> int:
    now = await way.read()
    changed = [one for one in way.known
               if any(name in first and now.get(name) != first[name] for name in one.names)]
    for one in way.known:  # A put-back that was given up can have worked all the same.
        if one.names[0] in first and one not in changed:
            checks.left.pop(one.label, None)
    for one in changed:
        checks.left[one.label] = f"{one.label}: {one.say(*(first[name] for name in one.names))}"
    if changed:
        raise CheckError(f"not as before: {', '.join(one.label for one in changed)}")
    return len(first)


async def _try(checks: Checks, way: _Way, one: _Setting, before: dict[str, Any]) -> None:
    """One setting: there and back."""
    other = dict(zip(one.names, one.other(*before.values()), strict=True))
    checks.left[one.label] = f"{one.label}: {one.say(*before.values())}"
    took = None
    try:
        took = await checks.run(
            one.label, lambda: _changed(way, other),
            lambda _: f"confirmed: {_values(before)} to {_values(other)}")
    finally:
        await checks.stopper.finish(
            _put_back(checks, way, one, before, sure=took is not None),
            "The setting is being put back.")


async def _changed(way: _Way, values: Mapping[str, object]) -> bool:
    await way.change(values)
    return True


async def _put_back(
    checks: Checks, way: _Way, one: _Setting, before: dict[str, Any], *, sure: bool
) -> None:
    """Until the robot reports the old value. Not `sure` that it took the other one: it can
    still do so, and what it reports now says nothing yet."""
    until = time.monotonic() + RESTORE
    while True:
        try:
            async with asyncio.timeout(4 * SETTING):  # Without a connection it can wait for ever.
                await way.change(before)
                if not sure:
                    await asyncio.sleep(SETTING)
                now = await way.read()
            if all(now.get(name) == value for name, value in before.items()):
                del checks.left[one.label]
                return
            why = "the robot reports another value again"
        except Exception as err:  # noqa: BLE001 - whatever failed, the person has to know
            why = checks.told(err)
        if time.monotonic() >= until:
            checks.add(
                f"{one.label}, put back", "FAILED", f"it was {_values(before)}; {why}")
            return
        await asyncio.sleep(RETRY)


def _values(of: Mapping[str, object]) -> str:
    return ", ".join(f"{name}={value}" for name, value in of.items())
