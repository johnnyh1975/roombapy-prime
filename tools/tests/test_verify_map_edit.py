"""Tests for the testable parts of verify_map_edit.py -- _pick_test_room()'s
logic, completely mocked (no real robot, no real network). The actual
purpose of the script (editing a real room name on a real device) is by
nature not automatable to test, see the module docstring.

SOURCE SWITCH (this session): room data now comes exclusively from the
downloaded map bundle (RoomFeature), not from get_active_map_versions().
A full APK decompilation confirmed the app itself never reads room
names from that endpoint at any level of richness -- see
_fetch_bundle_rooms()'s docstring in verify_map_edit.py for the full
evidence trail. These tests replace the old get_active_map_versions()
-shaped SimpleNamespace helpers with RoomFeature/RoomFeatureProperties
directly."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from roombapy_prime.models import Polygon, RoomCategory, RoomFeature, RoomFeatureProperties
from roombapy_prime.rest_client import RestClientError
from roombapy_prime_tools.verify_map_edit import (
    _TEST_SUFFIX,
    _fetch_bundle_rooms,
    _pick_test_room,
    _pick_test_room_with_category,
)


def _room(room_id: str, name: str | None, room_type: object = None) -> RoomFeature:
    return RoomFeature(
        feature_id=room_id,
        geometry=Polygon(coordinates=[]),
        properties=RoomFeatureProperties(name=name, room_type=room_type),
    )


# =========================================================================
# _pick_test_room()
# =========================================================================


def test_pick_test_room_returns_first_named_room() -> None:
    rooms = [("map1", _room("r1", None)), ("map1", _room("r2", "Kitchen")), ("map1", _room("r3", "Bedroom"))]

    assert _pick_test_room(rooms) == ("map1", "r2", "Kitchen")


def test_pick_test_room_returns_none_when_no_room_has_a_name() -> None:
    """Deliberate safety property (see the module docstring): a room
    without a name is never picked, since there'd be no confirmed way
    to revert it back to "no name" afterward."""
    rooms = [("map1", _room("r1", None)), ("map1", _room("r2", None))]

    assert _pick_test_room(rooms) is None


def test_pick_test_room_returns_none_for_empty_input() -> None:
    assert _pick_test_room([]) is None


def test_pick_test_room_searches_across_multiple_map_ids() -> None:
    rooms = [("map1", _room("r1", None)), ("map2", _room("r2", None)), ("map2", _room("r3", "Living Room"))]

    assert _pick_test_room(rooms) == ("map2", "r3", "Living Room")


def test_pick_test_room_ignores_room_with_name_but_missing_id() -> None:
    """Defensive: a malformed/empty feature_id (RoomFeature.from_json()
    defaults to "" when GeoJSON "id" is absent) must not be picked --
    an id is needed to actually send the rename command."""
    rooms = [("map1", _room("", "Kitchen")), ("map1", _room("r2", "Bedroom"))]

    assert _pick_test_room(rooms) == ("map1", "r2", "Bedroom")


def test_test_suffix_is_clearly_identifiable() -> None:
    assert "roombapy-prime-test" in _TEST_SUFFIX


# =========================================================================
# _pick_test_room_with_category()
# =========================================================================


def test_pick_test_room_with_category_finds_matching_room() -> None:
    rooms = [("MAP1", _room("10", "Kitchen", room_type="kitchen"))]

    assert _pick_test_room_with_category(rooms) == ("MAP1", "10", "Kitchen", RoomCategory.KITCHEN)


def test_pick_test_room_with_category_skips_room_with_no_category() -> None:
    """A room with a name but no category at all must be skipped --
    this test needs a known-good original value to revert to."""
    rooms = [("MAP1", _room("11", "No Category Yet", room_type=None))]

    assert _pick_test_room_with_category(rooms) is None


def test_pick_test_room_with_category_skips_unparseable_room_type() -> None:
    """THE core new safety property (this session): RoomFeatureProperties
    .room_type is only confirmed BY NAME, not by value space -- a raw
    value that doesn't parse as a RoomCategory must be skipped, not
    guessed at, since a wrong guess would write back the wrong category
    on revert. See _pick_test_room_with_category()'s own docstring."""
    rooms = [
        ("MAP1", _room("12", "Mystery Room", room_type="some_unmapped_value")),
        ("MAP1", _room("13", "Bathroom", room_type="bathroom")),
    ]

    assert _pick_test_room_with_category(rooms) == ("MAP1", "13", "Bathroom", RoomCategory.BATHROOM)


# =========================================================================
# _fetch_bundle_rooms()
# =========================================================================


def _map_version(p2map_id: str, p2mapv_id: str) -> object:
    from types import SimpleNamespace

    return SimpleNamespace(p2map_id=p2map_id, active_p2mapv_id=p2mapv_id)


@pytest.mark.asyncio
async def test_fetch_bundle_rooms_parses_real_shaped_geojson(monkeypatch) -> None:
    """Core happy-path test: a realistic bundle "rooms" file (bare list
    of GeoJSON Features, per the confirmed RoomFeature wire shape) is
    downloaded, parsed, and converted into typed RoomFeature objects."""
    robot = AsyncMock()
    robot.get_map_geojson_link.return_value = {"map_url": "https://example.com/bundle.tgz"}
    robot.download_map_bundle.return_value = b"fake-bundle-bytes"

    import roombapy_prime_tools.verify_map_edit as vme

    monkeypatch.setattr(vme, "parse_map_bundle", lambda _bytes: {
        "rooms": [
            {"type": "Feature", "id": "10", "geometry": {}, "properties": {"name": "Living Room", "type": "living_room"}},
            {"type": "Feature", "id": "11", "geometry": {}, "properties": {"name": "Kitchen"}},
        ]
    })

    result = await _fetch_bundle_rooms(robot, [_map_version("MAP1", "v1")])

    assert len(result) == 2
    assert result[0][0] == "MAP1"
    assert result[0][1].properties.name == "Living Room"
    assert result[0][1].feature_id == "10"
    assert result[1][1].properties.name == "Kitchen"


@pytest.mark.asyncio
async def test_fetch_bundle_rooms_skips_map_version_without_ids() -> None:
    robot = AsyncMock()

    result = await _fetch_bundle_rooms(robot, [_map_version(None, None)])

    assert result == []
    robot.get_map_geojson_link.assert_not_called()


@pytest.mark.asyncio
async def test_fetch_bundle_rooms_survives_a_failed_download() -> None:
    """One map version's bundle failing to download must not abort the
    whole investigation -- same defensive pattern as the rest of this
    project's diagnostic scripts."""
    robot = AsyncMock()
    robot.get_map_geojson_link.side_effect = RuntimeError("network blip")

    result = await _fetch_bundle_rooms(robot, [_map_version("MAP1", "v1")])

    assert result == []


# =========================================================================
# The two steps of an edit
# =========================================================================


async def _edit(monkeypatch, answers: list[bool], responses=None, category: bool = False):
    from roombapy_prime_tools import verify_map_edit as tool
    from roombapy_prime_tools.diagnostics import Report

    rooms = [("MAP1", _room("10", "Kitchen", room_type="kitchen"))]
    edit = tool._category_edit(rooms) if category else tool._name_edit(rooms)
    robot, report = AsyncMock(), Report()
    robot.edit_map.side_effect = responses or [{"status": "success"}] * 2
    given = iter(answers)

    async def yes(_prompt):
        answer = next(given)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr(tool, "yes", yes)
    await tool._change_and_revert(robot, report, {}, edit)
    sent = [call.args[1] for call in robot.edit_map.await_args_list]
    return sent, {r.name: r.status for r in report.results}


@pytest.mark.asyncio
async def test_the_name_is_changed_and_set_back(monkeypatch) -> None:
    sent, report = await _edit(monkeypatch, [True] * 4)
    assert [command.name for command in sent] == [f"Kitchen{_TEST_SUFFIX}", "Kitchen"]
    assert report == {"Change room name (test)": "OK", "Revert room name": "OK"}


@pytest.mark.asyncio
async def test_the_category_is_changed_and_set_back(monkeypatch) -> None:
    sent, _ = await _edit(monkeypatch, [True] * 4, category=True)
    assert sent[0].room_type not in (None, RoomCategory.KITCHEN)
    assert sent[1].room_type is RoomCategory.KITCHEN
    assert [command.name for command in sent] == [None, None]


@pytest.mark.asyncio
async def test_a_no_sends_nothing(monkeypatch) -> None:
    sent, report = await _edit(monkeypatch, [False])
    assert sent == [] and report == {"Change room name (test)": "SKIPPED"}


@pytest.mark.asyncio
async def test_after_a_refused_change_nothing_is_set_back(monkeypatch) -> None:
    sent, report = await _edit(monkeypatch, [True], responses=[RestClientError("HTTP 400", 400)])
    assert len(sent) == 1 and report == {"Change room name (test)": "FAILED"}


@pytest.mark.asyncio
async def test_without_an_answer_the_name_is_set_back(monkeypatch) -> None:
    """The server may have made the change all the same."""
    sent, report = await _edit(monkeypatch, [True, True], responses=[TimeoutError(), {}])
    assert [command.name for command in sent] == [f"Kitchen{_TEST_SUFFIX}", "Kitchen"]
    assert report == {"Change room name (test)": "FAILED", "Revert room name": "OK"}


@pytest.mark.asyncio
async def test_ctrl_c_while_looking_sets_the_name_back_first(monkeypatch) -> None:
    sent, report = await _edit(monkeypatch, [True, asyncio.CancelledError(), True])
    assert [command.name for command in sent] == [f"Kitchen{_TEST_SUFFIX}", "Kitchen"]
    assert report["Revert room name"] == "OK"


@pytest.mark.asyncio
async def test_ctrl_c_before_the_way_back_sets_the_name_back_unasked(monkeypatch) -> None:
    sent, report = await _edit(
        monkeypatch, [True, True, asyncio.CancelledError(), asyncio.CancelledError()])
    assert [command.name for command in sent] == [f"Kitchen{_TEST_SUFFIX}", "Kitchen"]
    assert "Room name left changed" not in report


@pytest.mark.asyncio
@pytest.mark.parametrize(("answers", "responses"), [
    ([True, True, False], None),
    ([True, True, True], [{}, RuntimeError("HTTP 500")]),
], ids=["declined", "failed"])
async def test_a_room_that_stays_changed_is_named(monkeypatch, answers, responses) -> None:
    _, report = await _edit(monkeypatch, answers, responses)
    assert report["Room name left changed"] == "FAILED"
