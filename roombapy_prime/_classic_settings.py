"""What a changed setting of a Classic robot is on the wire, and whether the robot has it.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#settings-of-a-classic-robot
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ._commands import check_setting
from .errors import InvalidArgumentError, NotSupportedError
from .models import ClassicSettingsChanges, PadWetnessParam

#: The key for each name in ClassicSettingsChanges; `gentle_mode` and `pad_wetness` are apart.
_KEYS = {
    "bin_pause": "binPause",
    "carpet_boost": "carpetBoost",
    "charge_light": "chrgLrPtrn",
    "child_lock": "childLock",
    "eco_charge": "ecoCharge",
    "no_auto_passes": "noAutoPasses",
    "odoa_mode": "odoaMode",
    "open_only": "openOnly",
    "rank_overlap": "rankOverlap",
    "sched_hold": "schedHold",
    "two_pass": "twoPass",
    "vac_high": "vacHigh",
}
#: The robot drops one of these that comes alone, without an answer. The second counts only
#: with the first as it is here.
_PAIRS = (("noAutoPasses", True, "twoPass"), ("carpetBoost", False, "vacHigh"))
_PADS = ("disposable", "reusable")


def _key_of(name: str, reported: Mapping[str, Any]) -> str:
    if name == "gentle_mode":
        return "gentleMode" if "gentleMode" in reported else "gentle"
    return "padWetness" if name == "pad_wetness" else _KEYS[name]


def _wetness(value: PadWetnessParam, reported: Mapping[str, Any]) -> dict[str, Any]:
    """All pads, for they go out together."""
    now = reported.get("padWetness")
    now = now if isinstance(now, dict) else {}
    # A Combo Essential has a pad plate only. A Braava reports one, too, and has none.
    pads = _PADS if not now or any(pad in now for pad in _PADS) else ("padPlate",)
    levels = value.to_json()
    if not levels or not set(levels) <= set(pads):
        takes = "disposable=..., reusable=..." if pads == _PADS else "pad_plate=..."
        raise InvalidArgumentError(f"pad_wetness of this robot takes PadWetnessParam({takes})")
    both = {**now, **levels}
    return {pad: both[pad] for pad in pads if both.get(pad) is not None}


def _in_pairs(desired: dict[str, Any], reported: Mapping[str, Any]) -> dict[str, Any]:
    """The other one of a pair: so that the change has an effect, else as the robot has it."""
    for first, needed, second in _PAIRS:
        for half, other in ((first, second), (second, first)):
            if half in desired and other not in desired and reported.get(other) is None:
                raise NotSupportedError(
                    f"The robot takes {half} only together with {other}, and does not report "
                    "that one")
        if desired.get(second) is True and desired.get(first, needed) is not needed:
            names = {key: name for name, key in _KEYS.items()}
            raise InvalidArgumentError(
                f"{names[second]}=True counts only with {names[first]}={needed}")
        if first in desired and second not in desired:
            desired[second] = bool(reported[second]) and desired[first] is needed
        elif second in desired and first not in desired:
            desired[first] = needed if desired[second] else reported[first]
    return desired


def to_wire(changes: Mapping[str, Any], reported: Mapping[str, Any]) -> dict[str, Any]:
    """These settings as one message, for a robot that reports this. Raises
    InvalidArgumentError, and NotSupportedError for one that the robot does not have."""
    if not changes:
        raise InvalidArgumentError("No setting was given")
    desired: dict[str, Any] = {}
    for name, value in changes.items():
        if name not in _KEYS and name not in ("gentle_mode", "pad_wetness"):
            raise InvalidArgumentError(
                f"{name!r} cannot be changed on a Classic robot. These can: "
                f"{', '.join(sorted([*_KEYS, 'gentle_mode', 'pad_wetness']))}.")
        check_setting(name, value, ClassicSettingsChanges)
        key = _key_of(name, reported)
        if key not in reported:
            raise NotSupportedError(
                f"This robot does not report {name}, so it does not have that setting")
        if name == "pad_wetness":
            value = _wetness(value, reported)
        elif name == "gentle_mode" and type(reported[key]) is int:
            value = int(value)
        desired[key] = value
    return _in_pairs(desired, reported)


def missing(changes: Mapping[str, Any], desired: Mapping[str, Any],
            reported: Mapping[str, Any]) -> list[str]:
    """The names whose new value the robot does not report yet."""
    def has(key: str) -> bool:
        now, wanted = reported.get(key), desired.get(key)
        if isinstance(now, dict) and isinstance(wanted, dict):
            return all(now.get(part) == value for part, value in wanted.items())
        return bool(now == wanted)

    return [name for name in changes if not has(_key_of(name, reported))]
