"""The outlines of a map's rooms, in one form for the floor plans of Prime and of Classic.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#read-the-floor-plan"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from ._shape import _as_dict, _as_list

__all__ = ["FloorPlan", "Point2D", "RoomOutline"]

#: x to the right and y upwards, in metres.
Point2D = tuple[float, float]


@dataclass(frozen=True)
class RoomOutline:
    """A room with the corners of its outer wall, each once and in order."""

    room_id: str
    #: None when the floor plan does not say it. `robot.get_floor_plan()` then takes the one of
    #: the map.
    name: str | None
    corners: list[Point2D]


@dataclass(frozen=True)
class FloorPlan:
    """The rooms of a map to draw. A shape that cannot be read, or of which one corner is
    missing, is left out. Zones, furniture and doors are in `raw` only.

    `raw` is everything that came: the layers of `parse_map_bundle()` for a Prime robot, the
    answer of `get_pmap_umf()` for a Classic one.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#read-the-floor-plan"""

    rooms: list[RoomOutline] = field(default_factory=list)
    #: The border of the whole map; more than one where its parts do not touch.
    borders: list[list[Point2D]] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_layers(cls, layers: dict[str, Any]) -> FloorPlan:
        """From `parse_map_bundle()`, for a Prime robot."""
        rooms = [
            RoomOutline(str(one["id"]), _text(_as_dict(one.get("properties")).get("name")), corners)
            for one in _features(layers, "rooms")
            if one.get("id") is not None and (corners := _ring(_as_dict(one.get("geometry"))))
        ]
        borders = [ring for one in _features(layers, "borders")
                   for ring in _rings(_as_dict(one.get("geometry")))]
        return cls(rooms=rooms, borders=borders, raw=_as_dict(layers))

    @classmethod
    def from_umf(cls, data: dict[str, Any]) -> FloorPlan:
        """From `get_pmap_umf()`, for a Classic robot. A shape names its corners there, and
        `points2d` says where they are."""
        rooms, borders = [], []
        for part in map(_as_dict, _as_list(_as_dict(data).get("maps"))):
            places = {
                str(one.get("id")): place
                for one in map(_as_dict, _as_list(part.get("points2d")))
                if (place := _place(one.get("coordinates"))) is not None
            }
            for region in map(_as_dict, _as_list(part.get("regions"))):
                corners = _named(region, places)
                if region.get("id") is not None and corners:
                    rooms.append(RoomOutline(str(region["id"]), _text(region.get("name")), corners))
            borders += [corners for border in map(_as_dict, _as_list(part.get("borders")))
                        if (corners := _named(border, places))]
        return cls(rooms=rooms, borders=borders, raw=_as_dict(data))


def _text(value: object) -> str | None:
    """An unnamed room has an empty text on the wire."""
    return value if isinstance(value, str) and value else None


def _place(value: object) -> Point2D | None:
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        return None
    x, y = value[:2]
    if any(type(one) not in (int, float) for one in (x, y)):
        return None
    try:
        place = float(x), float(y)
    except OverflowError:
        return None
    return place if all(map(math.isfinite, place)) else None


def _corners(places: list[Point2D | None]) -> list[Point2D]:
    """Empty when one is missing: a room without it would have another shape."""
    found = [one for one in places if one is not None]
    if len(found) > 1 and found[0] == found[-1]:
        found.pop()
    return found if len(found) >= 3 and None not in places else []


def _named(shape: dict[str, Any], places: Mapping[str, Point2D]) -> list[Point2D]:
    outer = next(iter(_as_list(_as_dict(shape.get("geometry")).get("ids"))), None)
    return _corners([places.get(str(one)) for one in _as_list(outer)])


def _features(layers: object, name: str) -> list[dict[str, Any]]:
    layer = _as_dict(_as_dict(layers).get(name))
    # A Max 705 sends its borders as one feature, without the list around it.
    return [layer] if "geometry" in layer else list(map(_as_dict, _as_list(layer.get("features"))))


def _ring(geometry: dict[str, Any]) -> list[Point2D]:
    """The outer wall of a polygon; the rings after it are holes."""
    if geometry.get("type") != "Polygon":
        return []
    outer = next(iter(_as_list(geometry.get("coordinates"))), None)
    return _corners([_place(one) for one in _as_list(outer)])


def _rings(geometry: dict[str, Any]) -> list[list[Point2D]]:
    polygons = ([{"type": "Polygon", "coordinates": one}
                 for one in _as_list(geometry.get("coordinates"))]
                if geometry.get("type") == "MultiPolygon" else [geometry])
    return [ring for one in polygons if (ring := _ring(one))]
