"""What a robot with a camera detected during a mission (1.0).

Part of roombapy_prime.models. The mission history carries `odoaFeats`
(ODOA: object detection and obstacle avoidance), a count per category of
what the robot saw and avoided: `cables`, `socks`, `shoes`, `pet_waste`,
`person` and others. The categories are the robot's own words and are
kept as strings: an unknown one is data, not an error.

The images behind these detections, and their review, come from other
endpoints, read in a later release once their answers are known
(roombapy-prime-capture-obstacle-review records their shape).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

__all__ = ["ObstacleCounts"]


@dataclass(frozen=True)
class ObstacleCounts:
    """Detections per category for one mission (`odoaFeats`)."""

    counts: dict[str, int] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def total(self) -> int:
        """Every detection of the mission, all categories together."""
        return sum(self.counts.values())

    @classmethod
    def from_json(cls, data: Any) -> ObstacleCounts | None:
        """None when the mission carries no `odoaFeats` object. A value
        that is not a whole number is left out of `counts`, kept in
        `raw`."""
        if not isinstance(data, dict):
            return None
        counts = {
            str(key): value
            for key, value in data.items()
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0
        }
        return cls(counts=counts, raw=data)
