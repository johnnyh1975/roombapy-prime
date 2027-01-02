"""How to clean, for one command or one room of it.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#choose-how-to-clean"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal

from .robot_settings import (
    MOP_WETNESS_LEVELS,
    SETTING_CHOICES,
    MopWetness,
    Passes,
    SuctionPower,
)

__all__ = ["CleaningOptions", "OperatingMode"]


class OperatingMode(StrEnum):
    """What a robot does in a room."""

    VACUUM = "vacuum"
    MOP = "mop"
    #: Both at once.
    VACUUM_AND_MOP = "vacuum_and_mop"
    VACUUM_THEN_MOP = "vacuum_then_mop"


@dataclass(frozen=True, kw_only=True)
class CleaningOptions:
    """How to clean: `CleaningOptions(mode="mop", passes="two")`. What is None is left to the
    settings of the robot. `clean_rooms()` and the schedules take it, for all rooms or for each.

    Which robot takes what:
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#choose-how-to-clean"""

    mode: OperatingMode | Literal["vacuum", "mop", "vacuum_and_mop", "vacuum_then_mop"] | None = None
    #: A Prime robot takes "one" and "two".
    passes: Passes | Literal["auto", "one", "two"] | None = None
    #: Prime only.
    suction_power: SuctionPower | Literal["low", "medium", "high", "turbo"] | None = None
    #: With whatever pad is on the robot.
    mop_wetness: MopWetness | Literal["damp", "moderate", "wet"] | None = None
    scrub: bool | None = None
    #: Classic only: less suction and brush.
    gentle_mode: bool | None = None


#: The modes in a command. A Prime robot has 32 for both at once, a Classic one 6.
_MODES = {
    2: OperatingMode.VACUUM, 4: OperatingMode.MOP, 6: OperatingMode.VACUUM_AND_MOP,
    32: OperatingMode.VACUUM_AND_MOP, 512: OperatingMode.VACUUM_THEN_MOP,
}


def _number(value: object) -> int | None:
    return value if type(value) is int else None


def _switch(value: object) -> bool | None:
    """Robots send 0 and 1 as well as False and True."""
    return bool(value) if type(value) in (bool, int) and value in (0, 1) else None


def _passes(params: dict[str, Any], *, prime: bool) -> Passes | None:
    two = _switch(params.get("twoPass"))
    if prime:
        return None if two is None else Passes.TWO if two else Passes.ONE
    # Two passes can come alone: then it is not the robot that decides.
    sent = {"noAutoPasses": _switch(params.get("noAutoPasses", two or None)), "twoPass": two}
    return next((one for one in Passes if SETTING_CHOICES["passes"][one] == sent), None)


def _wetness(pads: object, *, prime: bool) -> MopWetness | None:
    if not isinstance(pads, dict):
        return None
    level = _number(pads.get("padPlate")) if prime else None
    if level is None:
        # The pads of a Prime robot start at 0.
        level = next((number + prime for key in ("disposable", "reusable")
                      if (number := _number(pads.get(key))) is not None), None)
    return next((one for one in MopWetness if MOP_WETNESS_LEVELS[one] == level), None)


def read_options(params: object, *, prime: bool) -> CleaningOptions:
    """How one room of a stored command is cleaned. What it does not say, or says with a
    number that this library does not know, is None."""
    if not isinstance(params, dict):
        return CleaningOptions()
    suction = _number(params.get("suctionLevel")) if prime else None
    return CleaningOptions(
        mode=_MODES.get(_number(params.get("operatingMode")) or 0),
        passes=_passes(params, prime=prime),
        suction_power=next(
            (one for one in SuctionPower
             if SETTING_CHOICES["suction_power"][one] == {"suctionLevel": suction}), None),
        mop_wetness=_wetness(params.get("padWetness"), prime=prime),
        scrub=_switch(params.get("swScrub")),
        gentle_mode=None if prime else _switch(params.get("gentleMode")),
    )
