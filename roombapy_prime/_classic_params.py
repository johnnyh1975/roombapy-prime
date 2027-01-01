"""How a Classic robot cleans a room, as its room commands carry it.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#choose-how-to-clean
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import fields
from typing import Any

from .errors import InvalidArgumentError, NotSupportedError
from .models import CommandParams, OperatingMode, PadWetnessParam

_TAKES = (
    "gentle_mode", "no_auto_passes", "operating_mode", "pad_wetness", "scrub", "two_pass")
#: The number for each mode, and the bits of `cap.oMode` of which a robot needs one pair.
_MODES: Mapping[int, tuple[int, tuple[int, ...]]] = {
    OperatingMode.VACUUM: (2, (2,)),
    OperatingMode.MOP: (4, (4,)),
    # 6 is the number of the app here.
    OperatingMode.VACUUM_AND_MOP: (6, (6, 32)),
    6: (6, (6, 32)),
    OperatingMode.VACUUM_THEN_MOP: (512, (6, 512)),
}


def _mode(wanted: int, able: object) -> int:
    if isinstance(wanted, bool) or wanted not in _MODES:
        raise InvalidArgumentError(
            f"operating_mode={wanted!r} is none of OperatingMode: "
            f"{', '.join(f'{one.name} ({one.value})' for one in OperatingMode)}")
    number, needed = _MODES[wanted]
    if type(able) is int and able > 0 and not any(able & bits == bits for bits in needed):
        raise NotSupportedError(
            f"This robot cannot {OperatingMode.of(wanted).name.lower().replace('_', ' ')}")
    return number


def _wetness(value: object) -> dict[str, int]:
    """For both pads: the robot uses the level of the one that is on it."""
    levels = value.to_json() if isinstance(value, PadWetnessParam) else {}
    if not levels or "padPlate" in levels:
        raise InvalidArgumentError(
            "pad_wetness of a Classic robot takes PadWetnessParam(disposable=..., reusable=...)")
    one = next(iter(levels.values()))
    return {"disposable": levels.get("disposable", one), "reusable": levels.get("reusable", one)}


def _passes(how: CommandParams, robot: Mapping[str, bool]) -> dict[str, bool]:
    """Both, for the robot looks at `twoPass` only when `noAutoPasses` is on."""
    auto, two = how.no_auto_passes, how.two_pass
    if auto is None and two is None:
        return dict(robot)
    if two and auto is False:
        raise InvalidArgumentError("two_pass=True counts only with no_auto_passes=True")
    if auto is False:
        return {"noAutoPasses": False, "twoPass": False}
    return {"noAutoPasses": True, "twoPass": robot.get("twoPass", False) if two is None else two}


def classic_params(
    how: CommandParams | None, robot: Mapping[str, bool], able: object
) -> dict[str, Any]:
    """The `params` of one room: how to clean it, and for the rest the passes of the `robot`.
    `able` is its `cap.oMode`. Raises InvalidArgumentError and NotSupportedError."""
    if how is None:
        return dict(robot)
    other = [one.name for one in fields(how)
             if one.name not in _TAKES and getattr(how, one.name) is not None]
    if other:
        raise InvalidArgumentError(
            f"The room command of a Classic robot does not take {', '.join(other)}. "
            f"It takes {', '.join(_TAKES)}.")
    for name in ("no_auto_passes", "two_pass"):
        if not isinstance(getattr(how, name), bool | None):
            raise InvalidArgumentError(f"{name} takes True or False, not {getattr(how, name)!r}")
    for name in ("gentle_mode", "scrub"):
        if getattr(how, name) not in (None, 0, 1):
            raise InvalidArgumentError(f"{name} takes 1 or 0, not {getattr(how, name)!r}")
    params: dict[str, Any] = _passes(how, robot)
    if how.operating_mode is not None:
        params["operatingMode"] = _mode(how.operating_mode, able)
    if how.scrub is not None:
        params["swScrub"] = int(how.scrub)
    if how.pad_wetness is not None:
        params["padWetness"] = _wetness(how.pad_wetness)
    if how.gentle_mode is not None:
        params["gentleMode"] = int(how.gentle_mode)
    return params
