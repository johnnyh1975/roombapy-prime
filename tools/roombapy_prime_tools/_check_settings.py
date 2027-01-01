"""roombapy-prime-check: change a setting, see whether the robot takes it, put it back."""
from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, cast

from roombapy_prime import ClassicRobot, PrimeRobot, Robot
from roombapy_prime.models.robot_settings import SettingsChanges

from ._checks import Checks
from ._cli import finish

#: How long a setting may take until the robot reports it.
SETTING = 10.0


@dataclass(frozen=True)
class _Setting:
    """One setting, or several that a robot takes only together, and another value for it."""

    label: str
    names: tuple[str, ...]
    other: Callable[..., tuple[object, ...]]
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
    _Setting("Passes", ("no_auto_passes", "two_pass"), _other_passes),
    _Setting("Child lock", ("child_lock",), _opposite),
    _Setting("Volume", ("audio_volume",), lambda now: (now - 10 if now > 10 else now + 10,)),
    _Setting("Save energy on the dock", ("eco_charge",), _opposite, advanced=True),
    _Setting("When the dock empties the bin", ("autoevac_freq",), _next_of(0, 1), advanced=True),
    _Setting("When the pad is washed", ("pad_wash_return",), _next_of(0, 2), advanced=True),
    _Setting("Hours of drying the pad", ("pad_dry_duration",), _next_of(4, 3), advanced=True),
)
#: By the keys a Classic robot reports. It ignores half a pair.
_CLASSIC = (
    _Setting("Suction", ("carpetBoost", "vacHigh"), lambda boost, _high: (not boost, False)),
    _Setting("Passes", ("noAutoPasses", "twoPass"), _other_passes),
    _Setting("Child lock", ("childLock",), _opposite),
    _Setting("Stop at a full bin", ("binPause",), _opposite),
    _Setting("Edge cleaning", ("openOnly",), _opposite),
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

    async def read(self) -> dict[str, Any]:
        # Waits for those that are still on their way after the connection.
        return await self._local._reported(  # noqa: SLF001
            *(name for one in self.known for name in one.names))

    async def change(self, values: Mapping[str, object]) -> None:
        client = await self._local._connected()  # noqa: SLF001
        await client.set_preferences(dict(values))  # type: ignore[arg-type]
        try:
            async with asyncio.timeout(SETTING):
                while any(client.reported.get(name) != value for name, value in values.items()):
                    await asyncio.sleep(0.05)
        except TimeoutError:
            raise TimeoutError(f"the robot did not report it within {SETTING:g} s") from None


async def check_settings(checks: Checks, robot: Robot, *, advanced: bool) -> None:
    """Change each setting, see whether the robot takes it, and put it back."""
    way = _PrimeSettings(robot) if isinstance(robot, PrimeRobot) else (
        _ClassicSettings(robot) if isinstance(robot, ClassicRobot) else None)
    now = None if way is None else await checks.run("Read the settings", way.read, lambda _: "")
    if way is None or now is None:
        return
    for one in (one for one in way.known if advanced or not one.advanced):
        before = {name: now.get(name) for name in one.names}
        if None in before.values():
            checks.add(one.label, "SKIPPED", "precondition missing: the robot does not report it")
            continue
        other = dict(zip(one.names, one.other(*before.values()), strict=True))
        try:
            await checks.run(
                one.label, lambda other=other: way.change(other),  # type: ignore[misc]
                lambda _, before=before, other=other:  # type: ignore[misc]
                f"confirmed: {_values(before)} to {_values(other)}")
        finally:
            await finish(_put_back(checks, way, one, before), "The setting is being put back.")


async def _put_back(
    checks: Checks, way: _PrimeSettings | _ClassicSettings, one: _Setting,
    before: dict[str, Any],
) -> None:
    try:
        await way.change(before)
    except Exception as err:  # noqa: BLE001 - whatever failed, the person has to know
        checks.left.append(f"{one.label}: {_values(before)}")
        checks.add(f"{one.label}, put back", "FAILED", f"{type(err).__name__}: {err}")


def _values(of: Mapping[str, object]) -> str:
    return ", ".join(f"{name}={value}" for name, value in of.items())
