"""How to clean, for one command or one room of it.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#choose-how-to-clean"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from .robot_settings import PadWetness, Passes, SuctionPower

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
    #: For the pad that is on the robot.
    pad_wetness: PadWetness | Literal["damp", "moderate", "wet"] | None = None
    scrub: bool | None = None
    #: Classic only: less suction and brush.
    gentle_mode: bool | None = None
