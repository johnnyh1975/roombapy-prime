"""GeoJSON shapes: position, point, line, polygon, several polygons.

Map coordinates are in metres, x to the right and y upwards.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#read-the-floor-plan"""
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


#: (x, y).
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
    """A list of rings. The first is the outline, further ones are holes."""

    coordinates: list[list[Position]]

    def to_geojson(self) -> dict[str, Any]:
        return {
            "type": "Polygon",
            "coordinates": [[_position_to_raw(p) for p in ring] for ring in self.coordinates],
        }


@dataclass(frozen=True)
class MultiPolygon:
    """Several polygons, as in borders and coverage."""

    coordinates: list[Polygon]

    def to_geojson(self) -> dict[str, Any]:
        return {"type": "MultiPolygon", "coordinates": [p.to_geojson()["coordinates"] for p in self.coordinates]}


def _coordinates(data: Any) -> list[Any]:
    """The `coordinates` of a geometry; an empty list for anything else."""
    return _as_list(data.get("coordinates")) if isinstance(data, dict) else []


def _position(value: Any) -> tuple[Any, ...] | None:
    """A list of numbers as a position; None for anything else."""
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
