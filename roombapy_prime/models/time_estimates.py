"""How long rooms take: `PrimeRestClient.get_time_estimates()`.

A room has one estimate for each combination of settings, and there is none
for a whole mission.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md#ask-how-long-a-room-takes"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .favorites import TimeEstimateConfidence

from ._shape import _as_dict, _as_list
__all__ = [
    "TimeEstimate",
    "TimeEstimates",
]

#: Seconds per unit.
_UNIT_SECONDS: dict[str, float] = {
    "second": 1.0, "seconds": 1.0,
    "minute": 60.0, "minutes": 60.0,
    "hour": 3600.0, "hours": 3600.0,
}


@dataclass(frozen=True)
class TimeEstimate:
    """One estimate, for one combination of settings."""

    #: None when the answer holds no number.
    estimate: float | None = None
    unit: str | None = None
    #: Robots have not sent one so far.
    confidence: str | None = None
    #: The settings it is for, as sent.
    params: dict[str, Any] = field(default_factory=dict)
    #: Always 0.0 so far; what it means is not known.
    deviation: float | None = None

    @property
    def seconds(self) -> float | None:
        """The time in seconds, or None without a number or for a unit that is
        not known: hours read as minutes would still look right."""
        factor = _UNIT_SECONDS.get(str(self.unit).lower())
        if factor is None or self.estimate is None:
            return None
        return float(self.estimate) * factor

    @property
    def is_confident(self) -> bool:
        """False when the estimate says something other than good or partial. The
        answers seen so far say nothing about it, which counts as True."""
        if not self.confidence:
            return True
        return str(self.confidence).upper() in (
            TimeEstimateConfidence.GOOD_CONFIDENCE.value.upper(),
            TimeEstimateConfidence.PARTIAL_CONFIDENCE.value.upper(),
            TimeEstimateConfidence.GOOD.value.upper(),
            TimeEstimateConfidence.PARTIAL.value.upper(),
        )

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> TimeEstimate:
        if not isinstance(data, dict):
            return cls()
        # Robots send `value`; `estimate` is from the test data of the app.
        raw = data.get("value")
        if raw is None:
            raw = data.get("estimate")
        return cls(
            estimate=_estimate(raw),
            unit=_text(data.get("unit")),
            confidence=_text(data.get("confidence")),
            params=_as_dict(data.get("params")),
            deviation=data.get("deviation"),
        )


def _text(raw: Any) -> str | None:
    """A text, None for an empty or missing one."""
    return None if raw is None or raw == "" else str(raw)


def _estimate(raw: Any) -> float | None:
    """The estimate as a number, None for one that is none."""
    try:
        return None if raw is None else float(raw)
    except (TypeError, ValueError, OverflowError):
        return None


def _estimates(data: Any) -> list[TimeEstimate]:
    if not isinstance(data, list):
        return []
    return [TimeEstimate.from_json(e) for e in data if isinstance(e, dict)]


@dataclass(frozen=True)
class TimeEstimates:
    """All estimates of a robot, by room and by zone.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md#fields-of-an-estimate"""

    robot_id: str | None = field(default=None, repr=False)
    #: Empty in answers of robots, like `by_map`.
    mission: list[TimeEstimate] = field(default_factory=list)
    by_map: dict[str, list[TimeEstimate]] = field(default_factory=dict)
    #: By room id. Ids repeat between maps: `by_map_region` keeps them apart.
    by_region: dict[str, list[TimeEstimate]] = field(default_factory=dict)
    by_map_region: dict[tuple[str, str], list[TimeEstimate]] = field(
        default_factory=dict
    )
    by_zone: dict[str, list[TimeEstimate]] = field(default_factory=dict)
    #: A number for `deep`, `light` and `standard`. What it measures is not known.
    cleaning_rates: dict[str, float] = field(default_factory=dict)

    @classmethod
    def from_json(cls, data: Any) -> TimeEstimates:
        if not isinstance(data, dict):
            return cls()
        by_map: dict[str, list[TimeEstimate]] = {}
        by_region: dict[str, list[TimeEstimate]] = {}
        by_map_region: dict[tuple[str, str], list[TimeEstimate]] = {}
        by_zone: dict[str, list[TimeEstimate]] = {}
        rates: dict[str, float] = {}

        # What robots send.
        for smart_map in _as_list(data.get("smart_maps")):
            if not isinstance(smart_map, dict):
                continue
            map_id = str(smart_map.get("smart_map_id") or "")
            for key, value in _as_dict(smart_map.get("cleaning_rates")).items():
                if isinstance(value, (int, float)):
                    rates[str(key)] = float(value)
            for area in _as_list(smart_map.get("areas")):
                if not isinstance(area, dict):
                    continue
                area_id = str(area.get("area_id") or "")
                if not area_id:
                    continue
                estimates = _estimates(area.get("estimates"))
                if str(area.get("area_type") or "region") == "zone":
                    by_zone[area_id] = estimates
                else:
                    by_region[area_id] = estimates
                    by_map_region[(map_id, area_id)] = estimates

        # The form of the test data of the app.
        for pmap in _as_list(data.get("pmaps")):
            if not isinstance(pmap, dict):
                continue
            pmap_id = str(pmap.get("pmap_id") or "")
            if pmap_id:
                by_map[pmap_id] = _estimates(pmap.get("time_estimates"))
            for region in _as_list(pmap.get("regions")):
                if not isinstance(region, dict):
                    continue
                rid = str(region.get("region_id") or "")
                if not rid:
                    continue
                estimates = _estimates(region.get("time_estimates"))
                by_region[rid] = estimates
                by_map_region[(pmap_id, rid)] = estimates
            for zone in _as_list(pmap.get("zones")):
                if not isinstance(zone, dict):
                    continue
                zid = str(zone.get("zone_id") or "")
                if zid:
                    by_zone[zid] = _estimates(zone.get("time_estimates"))

        return cls(
            robot_id=data.get("robot_id"),
            mission=_estimates(data.get("time_estimates")),
            by_map=by_map,
            by_region=by_region,
            by_map_region=by_map_region,
            by_zone=by_zone,
            cleaning_rates=rates,
        )

    @staticmethod
    def best(estimates: list[TimeEstimate], **params: Any) -> TimeEstimate | None:
        """The estimate for these settings, by their names on the wire
        (`twoPass=True`), or None.

        Settings you do not name are ignored. If several fit, the one with the
        fewest other settings is taken; without any setting the first
        confident one."""
        if not estimates:
            return None
        if not params:
            confident = [e for e in estimates if e.is_confident]
            return (confident or estimates)[0]
        matches = [
            e for e in estimates
            if all(e.params.get(k) == v for k, v in params.items())
        ]
        if not matches:
            return None
        return min(matches, key=lambda e: len(e.params))
