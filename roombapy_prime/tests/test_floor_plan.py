"""The outlines of the rooms, in one form for both kinds of robots.

The shapes of a Classic robot are a recording of an i3+ (`classic_umf_i3plus.json`). Those of a
Prime robot are SYNTHETIC, with the keys of the layers in docs/protocol/maps.md; that the borders
are one feature without a list was seen on a Max 705."""
from __future__ import annotations

import copy
import io
import json
import tarfile
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from roombapy_prime import Home, InvalidArgumentError, SmartRobot
from roombapy_prime.models import FloorPlan, RoomOutline
from roombapy_prime.rest import CloudRestClient, RestError
from roombapy_prime.tests.test_home import _ANSWERS, CLASSIC
from roombapy_prime.tests.test_home import home as home  # noqa: F401 - a fixture

_UMF = json.loads(
    (Path(__file__).parent / "fixtures" / "classic_umf_i3plus.json").read_text(encoding="utf-8"))
_SQUARE = [[0, 0], [2, 0], [2, 1.5], [0, 1.5], [0, 0]]
_CORNERS = [(0.0, 0.0), (2.0, 0.0), (2.0, 1.5), (0.0, 1.5)]


def _feature(shape: str, coordinates: Any, **more: Any) -> dict[str, Any]:
    return {"type": "Feature", "geometry": {"type": shape, "coordinates": coordinates}, **more}


_LAYERS = {
    "rooms": {"features": [
        _feature("Polygon", [_SQUARE, [[1, 1], [1.1, 1], [1, 1.1]]], id="5",
                 properties={"name": "Hall"}),
        _feature("Polygon", [_SQUARE], id="6", properties={"name": ""}),
    ]},
    "borders": _feature("MultiPolygon", [[_SQUARE], [_SQUARE]]),
}


def _archive(layers: dict[str, Any]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, layer in layers.items():
            content = json.dumps(layer).encode()
            member = tarfile.TarInfo(f"{name}.geojson")
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
    return buffer.getvalue()


def test_the_outline_of_a_recorded_room_has_the_area_that_the_robot_says() -> None:
    plan = FloorPlan.from_umf(_UMF)

    (room,), (border,) = plan.rooms, plan.borders
    assert (room.room_id, room.name, len(room.corners)) == ("1", None, 14)
    around = zip(room.corners, [*room.corners[1:], room.corners[0]], strict=True)
    area = abs(sum(x * next_y - next_x * y for (x, y), (next_x, next_y) in around)) / 2
    assert area == pytest.approx(_UMF["maps"][0]["map_header"]["area"], rel=0.05)
    assert set(border) == set(room.corners)
    assert plan.raw == _UMF


def test_the_layers_of_a_prime_robot_read_as_the_same_form() -> None:
    plan = FloorPlan.from_layers(_LAYERS)

    assert plan.rooms == [RoomOutline("5", "Hall", _CORNERS), RoomOutline("6", None, _CORNERS)]
    assert plan.borders == [_CORNERS, _CORNERS]


def test_each_layer_is_read_with_and_without_the_list_around_it() -> None:
    hall = _LAYERS["rooms"]["features"][0]
    plan = FloorPlan.from_layers({"rooms": hall, "borders": {"features": [_LAYERS["borders"]]}})

    assert [one.room_id for one in plan.rooms] == ["5"]
    assert plan.borders == [_CORNERS, _CORNERS]


@pytest.mark.parametrize("geometry", [
    None, 7, {"type": "Point", "coordinates": [1, 1]}, {"type": "Polygon"},
    {"type": "Polygon", "coordinates": [[[0, 0], [1, 1]]]},
    {"type": "Polygon", "coordinates": [[[0, 0], [1, "x"], [1, 1], [0, 1]]]},
    {"type": "Polygon", "coordinates": [[[0, 0], [1, float("nan")], [1, 1], [0, 1]]]},
    {"type": "Polygon", "coordinates": [[[0, 0], [1], [1, 1], [0, 1]]]},
    {"type": "Polygon", "coordinates": [[[0, 0], [1, 10**400], [1, 1], [0, 1]]]},
])
def test_a_shape_that_cannot_be_read_is_left_out(geometry: Any) -> None:
    layers = copy.deepcopy(_LAYERS)
    layers["rooms"]["features"][0]["geometry"] = geometry
    layers["borders"]["geometry"] = geometry

    plan = FloorPlan.from_layers(layers)

    assert ([one.room_id for one in plan.rooms], plan.borders) == (["6"], [])


def test_a_room_with_a_corner_that_is_nowhere_is_left_out() -> None:
    umf = copy.deepcopy(_UMF)
    umf["maps"][0]["points2d"].pop()

    assert FloorPlan.from_umf(umf).rooms == []


@pytest.mark.parametrize("strange", [None, [], 7, {"maps": 7}, {"maps": [7, {"regions": [7]}]},
                                     {"rooms": 7, "borders": {"features": [7]}}])
def test_a_strange_answer_has_no_rooms(strange: Any) -> None:
    for plan in (FloorPlan.from_umf(strange), FloorPlan.from_layers(strange)):
        assert (plan.rooms, plan.borders) == ([], [])


@pytest.mark.asyncio
async def test_every_robot_with_maps_gives_its_floor_plan(
    home: Home, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    (pmap,) = _ANSWERS[f"/v1/{CLASSIC}/pmaps"]
    bundle = _archive(_LAYERS)

    async def answer(_method: str, url: str, **_: Any) -> Any:
        path = url.split("example.invalid")[1]
        if path.endswith("/versions/V1/geojson"):
            return {"map_url": "https://example.invalid/plan"}
        if path.startswith(f"/v1/{CLASSIC}/pmaps/{pmap['pmap_id']}/versions/"):
            return _UMF
        if path == "/v1/p2maps/M1":
            return {**_ANSWERS[path], "active_p2mapv_id": "V1"}
        return {} if path.endswith("/versions/V1") else _ANSWERS[path]

    async def download(*_args: Any) -> bytes:
        return bundle

    monkeypatch.setattr(CloudRestClient, "_request", staticmethod(answer))
    monkeypatch.setattr(CloudRestClient, "_download_unsigned", download)
    downstairs, upstairs = (home.robot(one, SmartRobot) for one in ("Downstairs", "Upstairs"))
    (prime,), (classic,) = await downstairs.list_maps(), await upstairs.list_maps()

    assert (await downstairs.get_floor_plan(prime)).rooms[0] == RoomOutline("5", "Hall", _CORNERS)
    # The recorded plan has no name for its room, and the recorded map has.
    (room,) = (await upstairs.get_floor_plan(classic)).rooms
    assert (room.room_id, room.name) == ("1", "Salon")

    with pytest.raises(InvalidArgumentError, match=r"entry of list_maps\(\), not a str"):
        await downstairs.get_floor_plan("Home")  # type: ignore[arg-type]
    with pytest.raises(InvalidArgumentError, match="has no version yet"):
        await upstairs.get_floor_plan(replace(classic, version=None))
    bundle = b"no archive"
    with pytest.raises(RestError, match="cannot be read"):
        await downstairs.get_floor_plan(prime)


@pytest.mark.asyncio
async def test_a_map_without_a_floor_plan_says_so(
    home: Home, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    async def nothing(*_args: Any, **_: Any) -> Any:
        return {}

    monkeypatch.setattr(CloudRestClient, "_request", nothing)

    with pytest.raises(RestError, match="has no floor plan for map …"):
        await home.account.prime_rest().get_floor_plan("MAP1MAP1", "V1")
