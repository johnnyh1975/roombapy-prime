"""roombapy-prime-check: change a setting, see whether the robot takes it, put it back."""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, cast

from roombapy_prime import ClassicRobot, PrimeRobot, Robot
from roombapy_prime.models.robot_settings import CommonSettingsChanges

from ._checks import CheckError, Checks

#: How long a setting may take until the robot reports it.
SETTING = 10.0
#: How long to go on putting a setting back, through a lost connection too.
RESTORE = 120.0
RETRY = 2.0


#: What the iRobot app calls them.
_IN_THE_APP = {"auto": "automatic", "carpet": "automatic", "normal": "low"}


def _plain(*values: object) -> str:
    """As a person would say it."""
    return ", ".join(
        {True: "on", False: "off"}[value] if isinstance(value, bool)
        else _IN_THE_APP.get(str(value), str(value))
        for value in values)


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


def _next_of(*values: object) -> Callable[[object], tuple[object, ...]]:
    """Another of these values, which every model with this setting takes."""
    return lambda now: (next(value for value in values if value != now),)


def _suction(now: str) -> tuple[object, ...]:
    return ("normal" if now == "carpet" else "carpet",)


def _passes(now: str) -> tuple[object, ...]:
    """One pass in place of automatic, and automatic in place of a fixed number."""
    return ("one" if now == "auto" else "auto",)


#: By the names of `change_settings()`.
_PRIME = (
    _Setting("Suction", ("suction_power",), _next_of("low", "medium")),
    _Setting("More suction", ("suction_mode",), _suction),
    _Setting("Passes", ("passes",), _passes),
    _Setting("Child lock", ("child_lock",), _opposite),
    _Setting("Volume", ("audio_volume",), lambda now: (now - 10 if now > 10 else now + 10,)),
    _Setting("Save energy on the dock", ("eco_charge",), _opposite, advanced=True),
    _Setting("When the dock empties the bin", ("bin_emptying",),
             _next_of("every_mission", "every_second_mission"), advanced=True),
    _Setting("When the pad is washed", ("pad_washing",), _next_of("every_room", "by_area"),
             advanced=True),
    _Setting("Hours of drying the pad", ("pad_drying_hours",), _next_of(4, 3), advanced=True),
)
_CLASSIC = (
    _Setting("Suction", ("suction_mode",), _suction),
    _Setting("Passes", ("passes",), _passes),
    _Setting("Child lock", ("child_lock",), _opposite),
    _Setting("Stop at a full bin", ("stop_when_bin_full",), _opposite),
    _Setting("Edge cleaning", ("clean_edges",), _opposite),
    _Setting("Save energy on the dock", ("eco_charge",), _opposite, advanced=True),
)


class _Way:
    """The settings of a robot, with the library's own calls."""

    def __init__(self, robot: Robot, known: tuple[_Setting, ...]) -> None:
        self._robot = robot
        self.known = known

    async def read(self) -> dict[str, Any]:
        settings = await self._robot.get_current_settings()
        read = {name: getattr(settings, name) for one in self.known for name in one.names}
        if read.get("bin_emptying") == "by_area":  # The area is what puts it back.
            read["bin_emptying"] = f"{settings.bin_emptying_square_feet} square feet"
        return read

    async def change(self, values: Mapping[str, object]) -> None:
        area, _, unit = str(values.get("bin_emptying")).partition(" ")
        if unit:
            values = {"bin_emptying_square_feet": int(area)}
        await self._robot.change_settings(wait=SETTING, **cast(CommonSettingsChanges, values))


def _of(one: _Setting, read: Mapping[str, Any]) -> dict[str, Any] | None:
    """What was read of this setting, None when the robot does not report it."""
    values = {name: read.get(name) for name in one.names}
    return values if None not in values.values() else None


def _listed(known: tuple[_Setting, ...], read: Mapping[str, Any]) -> str:
    """Every setting with what it is now."""
    found = {one.label: _of(one, read) for one in known}
    said = [f"{one.label}: {one.say(*values.values())}"
            for one in known if (values := found[one.label]) is not None]
    missing = [label for label, values in found.items() if values is None]
    return "; ".join(said + ([f"not reported: {', '.join(missing)}"] if missing else []))


async def check_settings(checks: Checks, robot: Robot, *, advanced: bool) -> None:
    """Change each setting, see whether the robot takes it, and put it back."""
    if not isinstance(robot, (PrimeRobot, ClassicRobot)):
        return
    way = _Way(robot, _PRIME if isinstance(robot, PrimeRobot) else _CLASSIC)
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
