"""Geometry primitives (GeoJSON: Position/Point/LineString/Polygon/MultiPolygon).

Part of roombapy_prime.models. See roombapy_prime/models/__init__.py for the full
picture and docs/internal/PRIME_APP_GAP_ANALYSIS_2026-07-11.md for the
evidence trail behind any individual field."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from ._shape import _as_list

__all__ = [
    "LineString",
    "MultiPolygon",
    "Point",
    "Polygon",
    "Position",
]


Position = tuple[float, float]  # (x, y) -- z isn't used anywhere so far


def _position_to_raw(pos: Position) -> list[float]:
    return [pos[0], pos[1]]


@dataclass(frozen=True)
class Point:
    coordinates: Position

    def to_geojson(self) -> dict[str, Any]:
        return {"type": "Point", "coordinates": _position_to_raw(self.coordinates)}


@dataclass(frozen=True)
class LineString:
    coordinates: list[Position]

    def to_geojson(self) -> dict[str, Any]:
        return {
            "type": "LineString",
            "coordinates": [_position_to_raw(p) for p in self.coordinates],
        }


@dataclass(frozen=True)
class Polygon:
    """coordinates: list of rings, each ring a list of Position.
    First ring = outer boundary, further ones = holes (standard
    GeoJSON, never observed here in the wild with more than one
    ring)."""

    coordinates: list[list[Position]]

    def to_geojson(self) -> dict[str, Any]:
        return {
            "type": "Polygon",
            "coordinates": [[_position_to_raw(p) for p in ring] for ring in self.coordinates],
        }


@dataclass(frozen=True)
class MultiPolygon:
    """coordinates: list of Polygon -- confirmed in
    MultiPolygon.java (extends Geometry, type="MultiPolygon",
    coordinates: List<Polygon>). Only needed for read models
    (BorderInfo, CoverageInfo) -- no edit command uses this so far."""

    coordinates: list[Polygon]

    def to_geojson(self) -> dict[str, Any]:
        return {"type": "MultiPolygon", "coordinates": [p.to_geojson()["coordinates"] for p in self.coordinates]}


def _coordinates(data: Any) -> list[Any]:
    """The `coordinates` of a GeoJSON geometry, or none for a geometry
    that is no object or carries no list there."""
    return _as_list(data.get("coordinates")) if isinstance(data, dict) else []


def _position(value: Any) -> tuple[Any, ...] | None:
    """A GeoJSON position: a list of numbers. Anything else is no
    position -- tuple() of a number raised TypeError, and of text made
    one coordinate per character."""
    if isinstance(value, list) and all(
        isinstance(v, (int, float)) and not isinstance(v, bool) for v in value
    ):
        return tuple(value)
    return None


def _ring(value: Any) -> list[tuple[Any, ...]]:
    return [p for p in map(_position, _as_list(value)) if p is not None]


def _point_from_geojson(data: dict[str, Any]) -> Point:
    coords = _position(_coordinates(data)) or (0.0, 0.0)
    return Point(coordinates=tuple(coords[:2]))


def _linestring_from_geojson(data: dict[str, Any]) -> LineString:
    return LineString(coordinates=_ring(_coordinates(data)))


def _polygon_from_geojson(data: dict[str, Any]) -> Polygon:
    return Polygon(coordinates=[_ring(ring) for ring in _coordinates(data)])


def _multipolygon_from_geojson(data: dict[str, Any]) -> MultiPolygon:
    return MultiPolygon(coordinates=[
        Polygon(coordinates=[_ring(ring) for ring in _as_list(poly)]) for poly in _coordinates(data)
    ])


