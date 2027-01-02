"""What a changed setting of a Classic robot is on the wire, and whether the robot has it.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#settings-of-a-classic-robot
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ._commands import check_setting
from .errors import InvalidArgumentError, NotSupportedError
from .models import ClassicSettingsChanges, MopWetness, PadWetnessParam, PrimeSettingsChanges
from .models.robot_settings import MOP_WETNESS_LEVELS, SETTING_CHOICES

#: The key for each name in ClassicSettingsChanges whose value goes out as it is.
_KEYS = {
    "child_lock": "childLock",
    "eco_charge": "ecoCharge",
    "lane_overlap": "rankOverlap",
    "schedules_on_hold": "schedHold",
    "stop_when_bin_full": "binPause",
}
_PADS = ("disposable", "reusable")


def _wetness(value: str | PadWetnessParam, reported: Mapping[str, Any]) -> dict[str, Any]:
    """All pads, for they go out together."""
    now = reported.get("padWetness")
    now = now if isinstance(now, dict) else {}
    # A Combo Essential has a pad plate only. A Braava reports one, too, and has none.
    pads = _PADS if not now or any(pad in now for pad in _PADS) else ("padPlate",)
    if not isinstance(value, PadWetnessParam):
        return dict.fromkeys(pads, MOP_WETNESS_LEVELS[MopWetness(value)])
    levels = value.to_json()
    if not levels or not set(levels) <= set(pads):
        takes = "disposable=..., reusable=..." if pads == _PADS else "pad_plate=..."
        raise InvalidArgumentError(
            f"pad_wetness of this robot takes PadWetnessParam({takes})")
    both = {**now, **levels}
    return {pad: both[pad] for pad in pads if both.get(pad) is not None}


def _wire(name: str, value: Any, reported: Mapping[str, Any]) -> dict[str, Any]:
    """One setting by the keys of this robot. What stands together goes out together."""
    if name in SETTING_CHOICES:
        return dict(SETTING_CHOICES[name][value])
    if name == "clean_edges":
        return {"openOnly": not value}
    if name in ("mop_wetness", "pad_wetness"):
        return {"padWetness": _wetness(value, reported)}
    if name == "gentle_mode":
        key = "gentleMode" if "gentleMode" in reported else "gentle"
        return {key: int(value) if type(reported.get(key)) is int else value}
    return {_KEYS[name]: value}


def to_wire(changes: Mapping[str, Any], reported: Mapping[str, Any]) -> dict[str, Any]:
    """These settings as one message, for a robot that reports this. Raises
    InvalidArgumentError, and NotSupportedError for one that the robot does not have."""
    if not changes:
        raise InvalidArgumentError("No setting was given")
    desired: dict[str, Any] = {}
    for name, value in changes.items():
        if name not in ClassicSettingsChanges.__annotations__:
            if name in PrimeSettingsChanges.__annotations__:
                raise NotSupportedError(f"{name} is a setting of Prime robots")
            raise InvalidArgumentError(
                f"{name!r} cannot be changed on a Classic robot. These can: "
                f"{', '.join(sorted(ClassicSettingsChanges.__annotations__))}.")
        check_setting(name, value, ClassicSettingsChanges)
        wire = _wire(name, value, reported)
        # A j7 and a j9 say null for `openOnly`. Of two that stand together both have to have
        # a value.
        if any(reported.get(key) is None if len(wire) > 1 else key not in reported for key in wire):
            raise NotSupportedError(
                f"This robot does not report {name}, so it does not have that setting")
        desired |= wire
    return desired


def missing(changes: Mapping[str, Any], reported: Mapping[str, Any]) -> list[str]:
    """The names whose new value the robot does not report yet."""
    def has(key: str, wanted: object) -> bool:
        now = reported.get(key)
        if isinstance(now, dict) and isinstance(wanted, dict):
            return all(now.get(part) == value for part, value in wanted.items())
        return bool(now == wanted)

    return [name for name, value in changes.items()
            if not all(has(key, wanted) for key, wanted in _wire(name, value, reported).items())]
