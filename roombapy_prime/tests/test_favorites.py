"""Favorites and the schedules of the account, called on the robot.

SYNTHETIC values; the keys are those of a favorite and its mission recorded on an i7, and
of docs/protocol/favorites.md."""
from __future__ import annotations

from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from roombapy_prime import ErrorReason, Home, InvalidArgumentError, NotSupportedError
from roombapy_prime.models import ClassicFavorite, CleaningOptions, FavoriteV1, Room
from roombapy_prime.rest import PrimeRestClient
from roombapy_prime.robots import Favorite
from roombapy_prime.tests.test_classic_local import ADDRESS
from roombapy_prime.tests.test_classic_local import robots as robots  # noqa: F401 - a fixture
from roombapy_prime.tests.test_classic_local import upstairs as upstairs  # noqa: F401
from roombapy_prime.tests.test_commands import _CLEANING, _Robot as _Prime, fake as fake  # noqa: F401
from roombapy_prime.tests.test_home import CLASSIC, _ANSWERS, home as home  # noqa: F401
from roombapy_prime.tests.test_schedules import BLID, _Cloud, _entry
from roombapy_prime.tests.test_watch_reconnect import BLID as PRIME

_KITCHEN = {
    "command": "start", "robot_id": CLASSIC, "pmap_id": "M1", "user_pmapv_id": "250101T000000",
    "ordered": 1, "initiator": "rmtApp", "time": 5, "params": {"twoPass": True},
    "regions": [{"region_id": "3", "type": "rid"}],
}
_HOUSE = {"command": "start", "robot_id": CLASSIC, "regions": None}
#: The map that the kitchen is on.
_KNOWN = {"pmap_id": "M1", "active_pmapv_details": {
    "map_header": {"name": "Ground floor"},
    "regions": [{"id": "3", "name": "Kitchen", "region_type": "kitchen"}]}}


def _favorite(name: str | None, *commands: Any, **more: Any) -> dict[str, Any]:
    return {"favorite_id": f"id of {name}", "name": name, "commanddefs": list(commands), **more}


def _account(monkeypatch: pytest.MonkeyPatch, *favorites: Any, version: str = "260101T000000") -> None:
    monkeypatch.setitem(_ANSWERS, "/v1/user/favorites", list(favorites))
    monkeypatch.setitem(_ANSWERS, f"/v1/{CLASSIC}/pmaps", [
        {"pmap_id": "M1", "active_pmapv_id": version}, {"pmap_id": "M2", "active_pmapv_id": "9"}])


# --- which ones -----------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("robot", ["Upstairs", "Downstairs"])
async def test_a_robot_has_its_favorites_and_not_those_of_others(
    home: Home, monkeypatch: pytest.MonkeyPatch, robot: str  # noqa: F811
) -> None:
    mine = home.robot(robot)
    _account(
        monkeypatch,
        _favorite("Mine", {"command": "start", "robot_id": mine.blid}, hidden=True),
        _favorite("Another's", {"command": "start", "robot_id": "OTHER"}),
        _favorite("Nobody's", {"command": "start"}),
        _favorite("Gone", {"command": "start", "robot_id": mine.blid}, deleted=True),
        {"name": "No id"},
    )

    (first,) = await mine.list_favorites()

    assert (first.favorite_id, first.name, first.is_hidden) == ("id of Mine", "Mine", True)
    assert isinstance(first.stored, FavoriteV1 if robot == "Downstairs" else ClassicFavorite)
    assert mine.blid not in repr(first)


# --- Classic --------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_favorite_of_a_classic_robot_goes_out_as_the_app_sends_it(
    home: Home, upstairs: Any, robots: list[Any], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _account(monkeypatch, _favorite("Kitchen", _KITCHEN))
    await upstairs.use_local(ADDRESS)

    state = await upstairs.run_favorite(" kitchen", wait=5)

    (sent,) = robots[0].sent
    started = {key: sent.pop(key) for key in ("command", "time", "initiator")}
    assert started["command"] == "start" and started["time"] > 5
    assert started["initiator"] == "localApp"
    assert sent == {
        "robot_id": CLASSIC, "pmap_id": "M1", "ordered": 1, "params": {"twoPass": True},
        "regions": [{"region_id": "3", "type": "rid"}], "favorite_id": "id of Kitchen",
        # The map was saved again since; a robot refuses the version of the favorite.
        "user_pmapv_id": "260101T000000",
    }
    assert state.clean_mission_status is not None


@pytest.mark.asyncio
@pytest.mark.parametrize(("command", "cloud", "expected"), [
    (_KITCHEN, "240101T000000", {"user_pmapv_id": "250101T000000"}),
    ({**_KITCHEN, "pmap_id": "M3"}, "260101T000000", {"user_pmapv_id": "250101T000000"}),
    ({**_KITCHEN, "user_pmapv_id": None, "regions": [{"region_id": "1", "type": "zid"}]},
     "260101T000000", {}),
    (_HOUSE, "260101T000000", {}),
], ids=["the-favorite-is-newer", "map-not-in-the-cloud", "zones-go-without", "whole-house"])
async def test_the_version_of_the_map_in_a_favorite(
    upstairs: Any, robots: list[Any], monkeypatch: pytest.MonkeyPatch,  # noqa: F811
    command: dict[str, Any], cloud: str, expected: dict[str, Any],
) -> None:
    _account(monkeypatch, _favorite("One", command), version=cloud)
    await upstairs.use_local(ADDRESS)
    (one,) = await upstairs.list_favorites()

    await upstairs.run_favorite(one)

    (sent,) = robots[0].sent
    assert {k: v for k, v in sent.items() if k == "user_pmapv_id"} == expected
    assert ("regions" in sent) is (command is not _HOUSE)


@pytest.mark.asyncio
@pytest.mark.parametrize(("known", "expected"), [
    ({"user_pmapv_id": "251231T000000"}, "251231T000000"), ({}, "250101T000000")])
async def test_a_version_that_the_robot_made_is_not_sent(
    upstairs: Any, robots: list[Any], monkeypatch: pytest.MonkeyPatch,  # noqa: F811
    known: dict[str, Any], expected: str,
) -> None:
    """A robot refuses its own with error 224."""
    _account(monkeypatch, _favorite("One", _KITCHEN))
    monkeypatch.setitem(_ANSWERS, f"/v1/{CLASSIC}/pmaps", [{
        "pmap_id": "M1", "active_pmapv_id": "260101T000000", **known,
        "active_pmapv_details": {"active_pmapv": {
            "pmapv_id": "260101T000000", "creator": "robot"}}}])
    await upstairs.use_local(ADDRESS)

    await upstairs.run_favorite("One")

    assert robots[0].sent[0]["user_pmapv_id"] == expected


@pytest.mark.asyncio
async def test_rooms_and_zones_together_go_with_the_version(
    upstairs: Any, robots: list[Any], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    both = [{"region_id": "1", "type": "zid"}, {"region_id": "3"}]
    _account(monkeypatch, _favorite("One", {**_KITCHEN, "regions": both}))
    await upstairs.use_local(ADDRESS)

    await upstairs.run_favorite("One")

    assert robots[0].sent[0]["user_pmapv_id"] == "260101T000000"
    assert robots[0].sent[0]["regions"] == both


@pytest.mark.asyncio
@pytest.mark.parametrize(("commands", "says"), [
    ([], "holds 0 commands"),
    ([_KITCHEN, _KITCHEN], "holds 2 commands"),
    ([_KITCHEN, "{not json"], "could not be read"),
    ([{**_KITCHEN, "robot_id": "OTHER"}], "another robot"),
    ([{**_KITCHEN, "robot_id": None}], "does not say for which robot"),
    ([{}], "does not say for which robot"),
    ([{key: value for key, value in _KITCHEN.items() if key != "command"}],
     "does not hold a cleaning"),
    ([{**_KITCHEN, "command": "dock"}], "does not hold a cleaning"),
    ([{**_KITCHEN, "pmap_id": None}], "not their map"),
    ([{**_KITCHEN, "regions": []}], "form that cannot be sent"),
    ([{**_KITCHEN, "regions": [{"region_id": "3", "type": "rid"}, 7]}], "form that cannot be sent"),
    ([{**_KITCHEN, "regions": {"region_id": "3"}}], "form that cannot be sent"),
])
async def test_a_classic_favorite_in_doubt_sends_nothing(
    upstairs: Any, robots: list[Any], commands: list[Any], says: str  # noqa: F811
) -> None:
    await upstairs.use_local(ADDRESS)
    stored = ClassicFavorite.from_json(_favorite("Odd", *commands))

    with pytest.raises(InvalidArgumentError, match=says):
        await upstairs.run_favorite(Favorite("F1", "Odd", None, stored))
    gone = ClassicFavorite.from_json(_favorite("Gone", _HOUSE, deleted=True))
    with pytest.raises(InvalidArgumentError, match="'Gone' is deleted"):
        await upstairs.run_favorite(Favorite("F2", "Gone", None, gone))

    assert [one for robot in robots for one in robot.sent] == []


@pytest.mark.asyncio
async def test_a_favorite_by_its_name(
    upstairs: Any, robots: list[Any], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _account(monkeypatch, _favorite("Twice", _HOUSE), {**_favorite("Twice", _HOUSE), "favorite_id": "2"},
             _favorite("Kitchen", _KITCHEN), _favorite(None, _HOUSE), _favorite("KITCHEN ", _KITCHEN))
    await upstairs.use_local(ADDRESS)

    with pytest.raises(InvalidArgumentError, match="2 favorites of 'Upstairs' are called 'twice'"):
        await upstairs.run_favorite("twice")
    with pytest.raises(
        InvalidArgumentError, match="has no favorite 'Attic'. It has: 'KITCHEN ', 'Kitchen', 'Twice', 'Twice'",
    ) as caught:
        await upstairs.run_favorite("Attic")
    assert caught.value.reason is ErrorReason.FAVORITE_UNKNOWN
    with pytest.raises(InvalidArgumentError, match="A favorite is a name"):
        await upstairs.run_favorite(7)
    assert [one for robot in robots for one in robot.sent] == []

    # As it is written comes before how it is written.
    await upstairs.run_favorite("Kitchen")
    assert robots[0].sent[0]["favorite_id"] == "id of Kitchen"
    await upstairs.run_favorite("2")
    assert robots[0].sent[1]["favorite_id"] == "2"


@pytest.mark.asyncio
async def test_without_an_address_a_classic_robot_lists_and_does_not_run(
    home: Home, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _account(monkeypatch, _favorite("House", _HOUSE))
    robot = home.robot("Upstairs")

    (house,) = await robot.list_favorites()
    for call in (robot.run_favorite(house), robot.list_schedules()):
        with pytest.raises(NotSupportedError, match=r"use_local\(\)"):
            await call


@pytest.mark.asyncio
async def test_a_robot_of_unknown_kind_refuses(home: Home) -> None:  # noqa: F811
    robot = home.robots[2]
    for call in (
        robot.run_favorite("x"), robot.list_schedules(),
        robot.change_schedule(MagicMock(), enabled=True),
    ):
        with pytest.raises(NotSupportedError):
            await call


@pytest.mark.asyncio
async def test_a_favorite_says_what_it_cleans(
    home: Home, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _account(monkeypatch, _favorite("House", _HOUSE), _favorite("Kitchen", _KITCHEN),
             _favorite("Broken", _KITCHEN, "{"))
    monkeypatch.setitem(_ANSWERS, f"/v1/{CLASSIC}/pmaps", [_KNOWN])
    robot = home.robot("Upstairs")

    house, kitchen, broken = await robot.list_favorites()

    assert (house.rooms, house.options, house.cleans_all) == (None, [], True)
    assert kitchen.rooms == [Room("3", "Kitchen", False, "M1", "Ground floor")]
    assert kitchen.rooms == await robot.list_rooms()
    assert kitchen.options == [CleaningOptions(passes="two")]
    assert (broken.rooms, broken.cleans_all) == (None, None)


# --- Prime ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_prime_robot_runs_a_favorite_by_its_name(fake: _Prime) -> None:  # noqa: F811
    stored = PrimeRestClient._favorite_from_json(
        _favorite("Evening", {"command": "start", "robot_id": PRIME, "select_all": True}))
    fake.robot._rest = MagicMock(
        spec=PrimeRestClient, list_favorites=AsyncMock(return_value=[stored]))
    fake.reacts = [_CLEANING]

    await fake.robot.run_favorite("evening", wait=2)
    await fake.robot.run_favorite((await fake.robot.list_favorites())[0])

    assert [one["favorite_id"] for one in fake.commands] == ["id of Evening"] * 2
    with pytest.raises(InvalidArgumentError, match="A favorite is a name"):
        await fake.robot.run_favorite(Favorite("F", "x", None, ClassicFavorite()))


@pytest.mark.asyncio
async def test_a_prime_robot_has_its_schedules_of_the_household(
    fake: _Prime, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    cloud = _Cloud()
    cloud.groups["G2"] = [
        _entry("c", "Everybody's", robot_id=None), _entry("d", "Another's", robot_id="OTHER"),
        _entry("e", "Gone", deleted=True),
        _entry("f", "Quiet", end={"day": [0], "hour": 7, "min": 0}),
        _entry("g", "Quiet too", end_commands=[{"command": "stop"}]),
        _entry("h", "By its blid", robot_id=fake.robot.blid),
    ]
    monkeypatch.setattr(fake.robot, "robot_id", BLID)
    monkeypatch.setattr(fake.robot, "get_household_id", AsyncMock(return_value="HOME"))
    fake.robot._rest = cloud.account(monkeypatch).prime_rest()

    found = await fake.robot.list_schedules()
    assert [one.name for one in found] == ["Hall", "Bath", "Everybody's", "By its blid"]

    await fake.robot.change_schedule(found[0], enabled=False)
    assert [one.enabled for one in await fake.robot.list_schedules()] == [False, True, True, True]

    wrong: list[tuple[Any, Any, str]] = [
        (replace(found[0], robot_id="OTHER"), True, r"take it from its list_schedules\(\)"),
        (replace(found[0], household_id=""), True, "names no household"),
        (replace(found[0], stored=replace(found[0].stored, end_commands=[{"command": "stop"}])),
         True, "quiet time"),
        (found[0], "no", "enabled is True or False, not 'no'"),
        ("Hall", True, "not a str"),
    ]
    for schedule, enabled, says in wrong:
        with pytest.raises(InvalidArgumentError, match=says):
            await fake.robot.change_schedule(schedule, enabled=enabled)
    assert len(cloud.sent) == 1


@pytest.mark.asyncio
async def test_without_a_household_the_schedules_are_not_known(
    fake: _Prime, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """Not an empty list: that would say that nothing is planned."""
    monkeypatch.setattr(fake.robot, "get_household_id", AsyncMock(return_value=None))
    fake.robot._rest = MagicMock(spec=PrimeRestClient)

    with pytest.raises(NotSupportedError, match="No household"):
        await fake.robot.list_schedules()
    fake.robot._rest.list_schedules.assert_not_called()
