"""What CleaningOptions are in the command for a room, of a Prime and of a Classic robot.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#choose-how-to-clean
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ._commands import check_choice, check_switch
from .errors import InvalidArgumentError, NotSupportedError
from .models import (
    CleaningOptions,
    CommandParams,
    OperatingMode,
    MopWetness,
    PadWetnessParam,
    Passes,
    RoomMetadataEntry,
    SuctionPower,
)
from .models.robot_settings import MOP_WETNESS_LEVELS, SETTING_CHOICES

_PRIME_MODES = {
    OperatingMode.VACUUM: 2,
    OperatingMode.MOP: 4,
    OperatingMode.VACUUM_AND_MOP: 32,
    OperatingMode.VACUUM_THEN_MOP: 512,
}
#: The number for each mode, and the bits of `cap.oMode` of which a robot needs one pair.
_CLASSIC_MODES: Mapping[str, tuple[int, tuple[int, ...]]] = {
    OperatingMode.VACUUM: (2, (2,)),
    OperatingMode.MOP: (4, (4,)),
    OperatingMode.VACUUM_AND_MOP: (6, (6, 32)),
    OperatingMode.VACUUM_THEN_MOP: (512, (6, 512)),
}
_CHOICES = {
    "mode": OperatingMode, "passes": Passes, "suction_power": SuctionPower,
    "mop_wetness": MopWetness}


def options_by_room(
    rooms: Sequence[str | RoomMetadataEntry],
    options: CleaningOptions | Sequence[CleaningOptions | None] | None,
) -> Sequence[CleaningOptions | None]:
    """The options for each room, with values that exist. Raises InvalidArgumentError, also
    without a room and when the two lists do not fit."""
    if not rooms:
        raise InvalidArgumentError(
            "No room was given. To clean the whole house use start(), or a schedule "
            "without rooms."
        )
    if options is None or isinstance(options, CleaningOptions):
        options = [options] * len(rooms)
    if not isinstance(options, Sequence) or not all(
            isinstance(one, CleaningOptions | None) for one in options):
        raise InvalidArgumentError(
            "options is a CleaningOptions, such as CleaningOptions(mode=\"mop\"), "
            f"or a list with one for each room; not {options!r}")
    if len(options) != len(rooms):
        raise InvalidArgumentError(
            f"options has {len(options)} entries for {len(rooms)} rooms. Give one for each, "
            "None for the robot's own, or a single one for all."
        )
    for how in options:
        for name, choices in _CHOICES.items():
            if (value := getattr(how, name, None)) is not None:
                check_choice(name, value, choices)
        for name in ("scrub", "gentle_mode"):
            if (value := getattr(how, name, None)) is not None:
                check_switch(name, value)
    return options


def modes_of(able: object) -> list[OperatingMode] | None:
    """The modes of a robot with this `cap.oMode`, None when it does not say."""
    if type(able) is not int or able <= 0:
        return None
    return [mode for mode in OperatingMode
            if any(able & bits == bits for bits in _CLASSIC_MODES[mode][1])]


def _need_mode(mode: str, able: object) -> None:
    known = modes_of(able)
    if known is not None and mode not in known:
        raise NotSupportedError(
            f"This robot cannot {mode.replace('_', ' ')}. Its supported_modes: {', '.join(known)}.")


def prime_params(how: CleaningOptions | None, able: object = None) -> CommandParams | None:
    """The parameters of one room of a Prime robot; `able` is its `cap.oMode`. Raises
    NotSupportedError."""
    if how is None or how == CleaningOptions():
        return None
    if how.mode is not None:
        _need_mode(how.mode, able)
    if how.gentle_mode is not None:
        raise NotSupportedError(
            "A Prime robot has no gentle_mode. suction_power=\"low\" is the least suction.")
    if how.passes == Passes.AUTO:
        raise NotSupportedError(
            "A Prime robot takes passes=\"one\" or \"two\" for a room. Without passes it does "
            "what its settings say.")
    wet = None if how.mop_wetness is None else MOP_WETNESS_LEVELS[MopWetness(how.mop_wetness)]
    return CommandParams(
        operating_mode=None if how.mode is None else _PRIME_MODES[OperatingMode(how.mode)],
        two_pass=None if how.passes is None else how.passes == Passes.TWO,
        suction_level=None if how.suction_power is None else (
            SETTING_CHOICES["suction_power"][SuctionPower(how.suction_power)]["suctionLevel"]),
        # The pads of a Prime robot count differently, and it uses the level of the one it has.
        pad_wetness=None if wet is None else PadWetnessParam(
            disposable=wet - 1, pad_plate=wet, reusable=wet - 1),
        scrub=None if how.scrub is None else int(how.scrub),
    )


def classic_params(
    how: CleaningOptions | None, robot: Mapping[str, bool], able: object
) -> dict[str, Any]:
    """The `params` of one room of a Classic robot: how to clean it, and for the rest the
    passes of the `robot`. `able` is its `cap.oMode`. Raises NotSupportedError."""
    if how is None:
        return dict(robot)
    if how.suction_power is not None:
        raise NotSupportedError(
            "A Classic robot has no suction_power. For less suction use gentle_mode=True, for "
            "more change_settings(suction_mode=\"high\").")
    params: dict[str, Any] = dict(
        robot if how.passes is None else SETTING_CHOICES["passes"][Passes(how.passes)])
    if how.mode is not None:
        _need_mode(how.mode, able)
        params["operatingMode"] = _CLASSIC_MODES[how.mode][0]
    if how.scrub is not None:
        params["swScrub"] = int(how.scrub)
    if how.mop_wetness is not None:
        wet = MOP_WETNESS_LEVELS[MopWetness(how.mop_wetness)]
        params["padWetness"] = {"disposable": wet, "reusable": wet}
    if how.gentle_mode is not None:
        params["gentleMode"] = int(how.gentle_mode)
    return params
