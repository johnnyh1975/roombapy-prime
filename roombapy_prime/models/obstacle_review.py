"""The mission history's `odoaFeats`, and later the obstacle image review (1.0).

Part of roombapy_prime.models. ODOA is iRobot's object detection and
obstacle avoidance. A robot with a camera reports `odoaFeats` with every
mission: one small whole number per category (`cables`, `socks`,
`pet_waste`, `person`, `curtain`, `liquid`, `unknown` ...).

THESE ARE NOT DETECTION COUNTS. They were read as counts at first, from
a third-party sample with 0, 1 and 2 as values. @jamd-pt's Combo j9+
reported the same object in 20 missions in a row: every category 2,
`curtain`, `liquid` and `unknown` 0. Detections would differ from one
mission to the next; these do not. They look like a per-category level
the robot works with -- a setting or a capability -- whose meaning is
not known yet. So they are kept as they come, under a neutral name, and
nothing is added up.

The images and their review come from other endpoints, read in a later
release once their answers are known.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

__all__ = ["OdoaFeatures"]


@dataclass(frozen=True)
class OdoaFeatures:
    """A mission's `odoaFeats`: a value per category, meaning unknown.

    Seen: 0 and 2, identical across a robot's missions. Not a count of
    what the robot saw -- do not add them up."""

    levels: dict[str, int] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_json(cls, data: Any) -> OdoaFeatures | None:
        """None when the mission carries no `odoaFeats` object. A value
        that is not a whole number is left out of `levels`, kept in
        `raw`."""
        if not isinstance(data, dict):
            return None
        levels = {
            str(key): value
            for key, value in data.items()
            if isinstance(value, int) and not isinstance(value, bool)
        }
        return cls(levels=levels, raw=data)
