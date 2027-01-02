"""Planning a cleaning at the robot, with the same calls for both kinds.

The entry of a Prime robot is the one the cloud took in three rounds of create, read and
delete for a Y351020 (Roomba+, `schedule_create_confirmed.json`). Those of a Classic robot are
SYNTHETIC in the two forms that Roomba+ writes on robots."""
from __future__ import annotations

import json
from copy import deepcopy
from datetime import UTC, time
from enum import IntEnum
from typing import Any

import pytest

from roombapy_prime import (
    ErrorReason,
    CommandError,
    Home,
    InvalidArgumentError,
    NotSupportedError,
    PrimeRestClient,
    _classic_local,
)
from roombapy_prime.models import CleaningOptions, Schedule
from roombapy_prime.rest import CloudRestClient, RestError, RestServerError
from roombapy_prime.tests.test_classic_local import _Robot
from roombapy_prime.tests.test_classic_local import robots as robots  # noqa: F401 - a fixture
from roombapy_prime.tests.test_classic_local import upstairs as upstairs  # noqa: F401
from roombapy_prime.tests.test_classic_schedule import _ONCE, _ROOMS, _WEEK, _keeps
from roombapy_prime.tests.test_classic_settings import _SettingsRobot
from roombapy_prime.tests.test_classic_settings import classic as classic  # noqa: F401
from roombapy_prime.tests.test_home import _ANSWERS, PRIME
from roombapy_prime.tests.test_home import home as home  # noqa: F401 - a fixture
from roombapy_prime.tests.test_schedules import _Cloud


def _written() -> Any:
    (sent,) = _SettingsRobot.written[-1].values()
    return sent


@pytest.fixture
def cloud(home: Home, monkeypatch: pytest.MonkeyPatch) -> _Cloud:  # noqa: F811
    """The account of `home`, which keeps schedules too."""
    cloud = _Cloud()
    for entry in (one for group in cloud.groups.values() for one in group):
        entry["options"]["robot_id"] = PRIME

    async def answer(method: str, url: str, **kwargs: Any) -> Any:
        path = url.split("example.invalid")[1]
        if path == "/v1/user/households":
            return [{"household_id": "HOME", "household_robots": [{"robot_id": PRIME}]}]
        if path == "/v1/p2maps/M1":
            return {**_ANSWERS[path], "user_p2mapv_id": "251124T123047.672"}
        if path.startswith("/v1/p2maps/M1/versions/"):
            return {}
        return _ANSWERS[path] if path in _ANSWERS else await cloud.answer(method, url, **kwargs)

    monkeypatch.setattr(CloudRestClient, "_request", staticmethod(answer))
    monkeypatch.setattr(PrimeRestClient, "_request", staticmethod(answer))
    return cloud


@pytest.fixture
def prime(home: Home, cloud: _Cloud) -> Any:  # noqa: F811
    return home.robot("Downstairs")


async def _named(robot: Any, name: str) -> Schedule:
    (found,) = [one for one in await robot.list_schedules() if one.name == name]
    return found


# -- Prime ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_prime_robot_gets_the_form_that_the_cloud_took(prime: Any, cloud: _Cloud) -> None:
    how = CleaningOptions(mode="vacuum", passes="one")
    (room, _rug) = await prime.list_rooms()

    made = await prime.add_schedule(
        [5, 1, 3, 1], time(7, 30), name="Hall", enabled=False, rooms=[room], ordered=True,
        options=how)

    (stored,) = cloud.groups["NEW"]
    assert stored["options"] == {
        "robot_id": PRIME, "name": "Hall", "frequency": "WEEKLY", "enabled": False,
        "start": {"day": [2, 4, 6], "hour": 7, "min": 30},
        "commands": [{"command": {
            "command": "start", "robot_id": PRIME, "p2map_id": "M1",
            "user_p2mapv_id": "251124T123047.672", "select_all": False, "ordered": 1,
            "params": {"routine_modified": True},
            "regions": [{"region_id": "5", "type": "rid",
                         "params": {"operatingMode": 2, "twoPass": False}}],
        }}],
        "created_time": "now", "is_smart_clean_fav": False,
    }
    assert (made.schedule_id, made.weekdays, made.start, made.enabled) == (
        "NEW_a", [1, 3, 5], time(7, 30), False)
    await prime.remove_schedule(made)
    assert "NEW" not in cloud.groups


@pytest.mark.asyncio
async def test_a_schedule_without_a_name_gets_that_of_the_app(prime: Any) -> None:
    made = await prime.add_schedule([0], time(8), rooms=await prime.list_rooms())

    assert made.name == "Regular Schedule"


@pytest.mark.asyncio
async def test_a_change_leaves_the_rest_and_the_others_of_the_group(
    prime: Any, cloud: _Cloud
) -> None:
    hall, bath = cloud.groups["G1"]
    bath["options"]["start"]["brand_new"] = 1

    made = await prime.change_schedule(await _named(prime, "Bath"), start=time(10, 30))

    assert cloud.groups["G1"] == [hall, {**bath, "options": {
        **bath["options"], "start": {"day": [0, 1, 6], "hour": 10, "min": 30, "brand_new": 1}}}]
    assert (made.start, made.weekdays, made.name) == (time(10, 30), [0, 5, 6], "Bath")

    made = await prime.change_schedule(made, weekdays=[2], name="Tub")
    again = await _named(prime, "Tub")
    assert made == again
    assert (again.start, again.weekdays) == (time(10, 30), [2])

    await prime.change_schedule(made, weekdays=[5, 6])
    assert cloud.groups["G1"][1]["options"]["start"]["day"] == [0, 6]  # Sunday is the first.


@pytest.mark.asyncio
async def test_a_schedule_goes_off_and_moves_in_one_request(prime: Any, cloud: _Cloud) -> None:
    made = await prime.change_schedule(
        await _named(prime, "Bath"), start=time(10, 30), enabled=False)

    assert (made.start, made.enabled) == (time(10, 30), False)
    assert len(cloud.sent) == 1
    with pytest.raises(InvalidArgumentError, match="enabled is True or False"):
        await prime.change_schedule(made, enabled="off")


@pytest.mark.asyncio
async def test_other_rooms_replace_the_command(prime: Any, cloud: _Cloud) -> None:
    _hall, rug = await prime.list_rooms()

    await prime.change_schedule(await _named(prime, "Attic"), rooms=[rug])

    ((stored,),) = [cloud.groups["G2"]]
    (command,) = stored["options"]["commands"]
    assert command["command"]["regions"] == [{"region_id": "5", "type": "zid"}]
    assert stored["options"]["start"] == {"day": [0, 1, 6], "hour": 9, "min": 5}


@pytest.mark.asyncio
async def test_a_room_that_stays_is_cleaned_as_before(prime: Any, cloud: _Cloud) -> None:
    hall, rug = await prime.list_rooms()
    strange = {"region_id": "9", "type": ["new"], "params": {"twoPass": True}}
    mop = CleaningOptions(mode="mop")
    made = await prime.add_schedule([0], time(8), rooms=[hall], options=mop)
    cloud.groups["NEW"][0]["options"]["commands"][0]["command"]["regions"].append(strange)

    made = await prime.change_schedule(made, rooms=[rug, hall])

    def regions() -> Any:
        return cloud.groups["NEW"][0]["options"]["commands"][0]["command"]["regions"]

    kept = {"region_id": "5", "type": "rid", "params": {"operatingMode": 4}}
    assert regions() == [{"region_id": "5", "type": "zid"}, kept]
    # Said anew, also as "the robot's own", it counts.
    await prime.change_schedule(made, rooms=[hall], options=[None])
    assert regions() == [{"region_id": "5", "type": "rid"}]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["prime", "classic"])
async def test_a_room_of_another_map_is_not_the_same_room(
    kind: str, prime: Any, classic: Any, monkeypatch: pytest.MonkeyPatch, cloud: _Cloud,  # noqa: F811
) -> None:
    """Its id counts for its own map: the way of that room would go to a strange one."""
    robot = prime if kind == "prime" else classic
    if kind == "classic":
        _keeps(monkeypatch, cleanSchedule2=[{**_ROOMS, "cmd": {**_ROOMS["cmd"], "pmap_id": "OLD", "regions": [
            {"region_id": "4", "type": "rid", "params": {"operatingMode": 4}}]}}])
        (made,) = await classic.list_schedules()
    else:
        made = await prime.add_schedule(
            [0], time(8), rooms=["Hall"], options=CleaningOptions(mode="mop"))
        cloud.groups["NEW"][0]["options"]["commands"][0]["command"]["p2map_id"] = "OLD"

    made = await robot.change_schedule(made, rooms=["Hall" if kind == "prime" else "Kuchnia"])

    assert [how.mode if how else None for how in made.options] == [None]


@pytest.mark.asyncio
async def test_removing_deletes_one_and_keeps_the_others(prime: Any, cloud: _Cloud) -> None:
    _hall, bath = cloud.groups["G1"]

    await prime.remove_schedule(await _named(prime, "Hall"))
    assert cloud.groups["G1"] == [bath]

    await prime.remove_schedule(await _named(prime, "Attic"))
    assert list(cloud.groups) == ["G1"]


@pytest.mark.asyncio
async def test_removing_does_not_delete_what_cannot_be_read(prime: Any, cloud: _Cloud) -> None:
    hall = await _named(prime, "Hall")
    cloud.groups["G1"].append("strange")

    with pytest.raises(RestError, match="Nothing was sent"):
        await prime.remove_schedule(hall)
    assert cloud.sent == []


@pytest.mark.asyncio
async def test_what_a_prime_robot_cannot_keep_sends_nothing(prime: Any, cloud: _Cloud) -> None:
    cloud.groups["G2"][0]["options"]["frequency"] = "ONCE"
    once, hall = await _named(prime, "Attic"), await _named(prime, "Hall")

    with pytest.raises(NotSupportedError, match=r"Pass the rooms to clean.*list_rooms\(\)"):
        await prime.add_schedule([0], time(8))
    with pytest.raises(NotSupportedError, match="cleans once, on its date"):
        await prime.change_schedule(once, start=time(8))
    with pytest.raises(InvalidArgumentError, match="Say what to change"):
        await prime.change_schedule(hall)
    with pytest.raises(InvalidArgumentError, match="ordered and options say how"):
        await prime.change_schedule(hall, start=time(8), options=CleaningOptions(passes="two"))
    cloud.groups["G1"][0]["options"]["deleted"] = True
    with pytest.raises(InvalidArgumentError, match="'Hall' is no longer there") as caught:
        await prime.change_schedule(hall, name="Entry")
    assert caught.value.reason is ErrorReason.SCHEDULE_UNKNOWN
    cloud.groups.pop("G1")
    with pytest.raises(InvalidArgumentError, match="'Hall' is no longer there"):
        await prime.change_schedule(hall, name="Entry")
    assert cloud.sent == []


@pytest.mark.asyncio
async def test_a_schedule_without_a_household_is_refused_by_prime(prime: Any, cloud: _Cloud) -> None:
    other = Schedule("mon-0830", robot_id=prime.blid, start=time(9), name="Morning")
    before = deepcopy(cloud.groups)
    for call in (prime.remove_schedule(other), prime.change_schedule(other, start=time(8)),
                 prime.change_schedule(other, enabled=False)):
        with pytest.raises(InvalidArgumentError, match="'Morning' is not one of the cloud"):
            await call
    assert cloud.groups == before
    assert prime.blid not in repr(other)


@pytest.mark.asyncio
async def test_one_that_the_cloud_does_not_list_is_an_error(
    prime: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def nothing(*_args: Any) -> dict[str, Any]:
        return {"household_schedule_id": "ELSEWHERE"}

    monkeypatch.setattr(PrimeRestClient, "create_schedules", nothing)

    with pytest.raises(RestError, match="does not list it yet"):
        await prime.add_schedule([0], time(8), rooms=["Hall"])


@pytest.mark.asyncio
async def test_one_that_was_taken_and_cannot_be_read_says_so(
    prime: Any, cloud: _Cloud, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def down(*_args: Any) -> Any:
        raise RestServerError("HTTP 503", 503)

    monkeypatch.setattr(PrimeRestClient, "list_schedules", down)

    with pytest.raises(RestError, match=r"took the schedule.*HTTP 503.*list_schedules\(\) before"):
        await prime.add_schedule([0], time(8), rooms=["Hall"])
    assert "NEW" in cloud.groups


@pytest.mark.asyncio
async def test_a_day_of_the_calendar_and_a_time_with_seconds(
    prime: Any, classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule={"cycle": [], "h": [], "m": []})

    class Day(IntEnum):  # as calendar.Day, which Python 3.11 does not have
        MONDAY = 0

    for robot, rooms in ((prime, {"rooms": ["Hall"]}), (classic, {})):
        made = await robot.add_schedule([Day.MONDAY], time(8, 15, 30), **rooms)

        assert (made.weekdays, made.start) == ([0], time(8, 15))
        await robot.remove_schedule(made)


@pytest.mark.asyncio
@pytest.mark.parametrize(("weekdays", "start", "says"), [
    (None, time(8), "needs weekdays and a start"), ([0], None, "needs weekdays and a start"),
    ([], time(8), r"weekdays is a list.*not \[\]"), ([7], time(8), r"not \[7\]"),
    ([True], time(8), r"not \[True\]"), (3, time(8), "not 3"), ("mon", time(8), "not 'mon'"),
    ([0], "08:00", "start is a datetime.time.*not '08:00'"),
    ([0], time(8, tzinfo=UTC), "without a time zone"),
])
async def test_days_and_times_are_checked_for_both_kinds(
    prime: Any, classic: Any, cloud: _Cloud, weekdays: Any, start: Any, says: str  # noqa: F811
) -> None:
    for robot in (prime, classic):
        with pytest.raises(InvalidArgumentError, match=says):
            await robot.add_schedule(weekdays, start, rooms=["Hall"])
    assert (cloud.sent, _SettingsRobot.written) == ([], [])


# -- Classic, one time for each weekday ------------------------------------------------------


@pytest.mark.asyncio
async def test_days_are_added_moved_and_removed(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule={**_WEEK, "brand_new": 1})

    made = await classic.add_schedule([3, 4], time(6, 15))

    # Monday 8:30 and Wednesday 17:05 stay; Thursday and Friday are new.
    cycle = ["none", "start", "none", "start", "start", "start", "none"]
    assert _written() == {"brand_new": 1, "cycle": cycle,
                          "h": [9, 8, 9, 17, 6, 6, 9], "m": [0, 30, 0, 5, 15, 15, 0]}
    assert (made.weekdays, made.start, made.schedule_id) == ([3, 4], time(6, 15), "thu-fri-0615")
    assert [one.weekdays for one in await classic.list_schedules()] == [[0], [2], [3], [4]]

    made = await classic.change_schedule(made, weekdays=[4, 5], start=time(7))
    assert made.weekdays == [4, 5]
    assert [(one.weekdays, one.start) for one in await classic.list_schedules()] == [
        ([0], time(8, 30)), ([2], time(17, 5)), ([4], time(7)), ([5], time(7))]

    await classic.remove_schedule(made)
    assert [one.weekdays for one in await classic.list_schedules()] == [[0], [2]]


@pytest.mark.asyncio
@pytest.mark.parametrize("day", [1, 2])
async def test_a_day_that_was_turned_off_meanwhile_is_not_taken_along(
    classic: Any, monkeypatch: pytest.MonkeyPatch, day: int  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule={"cycle": [], "h": [], "m": []})
    made = await classic.add_schedule([0, 1], time(9))
    (one,) = [one for one in await classic.list_schedules() if one.stored["days"] == [day]]
    await classic.change_schedule(one, enabled=False)
    _SettingsRobot.written.clear()

    with pytest.raises(InvalidArgumentError, match="Only some days.*still on"):
        await classic.change_schedule(made, start=time(10))
    assert _SettingsRobot.written == []

    await classic.remove_schedule(made)
    assert await classic.list_schedules() == []


@pytest.mark.asyncio
async def test_a_robot_without_a_schedule_may_send_empty_lists(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule={"cycle": [], "h": [], "m": []})

    await classic.add_schedule([6], time(9))

    assert _written() == {
        "cycle": ["start"] + ["none"] * 6, "h": [9] + [0] * 6, "m": [0] * 7}


@pytest.mark.asyncio
async def test_what_one_time_a_day_cannot_hold_sends_nothing(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule=_WEEK)
    monday, _wednesday = await classic.list_schedules()

    with pytest.raises(InvalidArgumentError, match="has a schedule on mon already"):
        await classic.add_schedule([0, 1], time(6))
    with pytest.raises(InvalidArgumentError, match="has a schedule on wed already"):
        await classic.change_schedule(monday, weekdays=[0, 2])
    with pytest.raises(NotSupportedError, match="forgets a day that is off"):
        await classic.add_schedule([1], time(6), enabled=False)
    with pytest.raises(NotSupportedError, match="and no rooms"):
        await classic.add_schedule([1], time(6), rooms=["Salon"])
    with pytest.raises(NotSupportedError, match="keeps no names"):
        await classic.change_schedule(monday, name="Early")
    await classic.change_schedule(monday, enabled=False)
    _SettingsRobot.written.clear()
    with pytest.raises(InvalidArgumentError, match="'mon-0830' any more") as caught:
        await classic.remove_schedule(Schedule(
            "mon-0830", robot_id=classic.blid, start=time(9), stored={"days": [1]}))
    assert caught.value.reason is ErrorReason.SCHEDULE_UNKNOWN
    assert _SettingsRobot.written == []


# -- Classic, a list of entries --------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_entry_is_added_with_its_rooms(
    classic: Any, monkeypatch: pytest.MonkeyPatch, robots: list[_Robot]  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule2=[_ONCE], noAutoPasses=True, twoPass=True)

    made = await classic.add_schedule([6, 0], time(9, 30), rooms=["Salon"], ordered=True)
    await classic.clean_rooms(["Salon"], ordered=True)

    first, second = _written()
    assert first == _ONCE
    command = second.pop("cmd")
    assert second == {"enabled": True, "type": 0, "start": {"day": [0, 1], "hour": 9, "min": 30}}
    # The rooms go out as in a cleaning that starts now.
    sent = robots[-1].sent[-1]
    assert command["command"] == "start"
    assert command["regions"][0]["params"] == {"noAutoPasses": True, "twoPass": True}
    assert {key: sent[key] for key in command} == command
    assert (made.weekdays, made.start, made.enabled) == ([0, 6], time(9, 30), True)
    assert made in await classic.list_schedules()


@pytest.mark.asyncio
async def test_without_rooms_an_entry_is_for_the_whole_house(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule2=[])

    made = await classic.add_schedule([2], time(9), enabled=False)

    assert _written() == [{"enabled": False, "type": 0, "cmd": {"command": "start"},
                           "start": {"day": [3], "hour": 9, "min": 0}}]
    assert made.enabled is False


@pytest.mark.asyncio
async def test_an_entry_is_changed_and_removed_and_the_others_stay(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    odd = [7, {"enabled": True, "brand_new": 1}, {"cmdStr": "start"}]
    _keeps(monkeypatch, cleanSchedule2=[_ONCE, *odd, {**_ROOMS, "brand_new": 2}])
    weekly, _once = await classic.list_schedules()

    made = await classic.change_schedule(weekly, weekdays=[1])

    assert _written() == [_ONCE, *odd, {
        **_ROOMS, "brand_new": 2, "start": {"day": [2], "hour": 7, "min": 55}}]
    assert (made.weekdays, made.start) == ([1], time(7, 55))

    await classic.remove_schedule(made)
    assert _written() == [_ONCE, *odd]


@pytest.mark.asyncio
async def test_other_rooms_replace_a_command_that_is_stored_as_text(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    text = json.dumps(_ROOMS["cmd"]).replace('"', "'")
    _keeps(monkeypatch, cleanSchedule2=[
        {**{key: value for key, value in _ROOMS.items() if key != "cmd"}, "cmdStr": text}])
    (weekly,) = await classic.list_schedules()

    await classic.change_schedule(weekly, rooms=["Kuchnia", "Salon"])

    (entry,) = _written()
    assert "cmdStr" not in entry
    assert len(entry["cmd"]["regions"]) == 2
    assert entry["start"] == _ROOMS["start"]


@pytest.mark.asyncio
async def test_other_options_replace_a_command_that_is_stored_as_text(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """Two commands in one entry, and the robot may take the old one."""
    text = json.dumps(_ROOMS["cmd"]).replace('"', "'")
    _keeps(monkeypatch, cleanSchedule2=[
        {**{key: value for key, value in _ROOMS.items() if key != "cmd"}, "cmdStr": text}])
    (weekly,) = await classic.list_schedules()

    await classic.change_schedule(weekly, options=CleaningOptions(passes="two"))

    (entry,) = _written()
    assert "cmdStr" not in entry
    assert entry["cmd"]["regions"][0]["params"]["twoPass"] is True


@pytest.mark.asyncio
async def test_a_robot_that_stores_the_command_as_text_has_it_too(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """j7, j9, m6 and S9+ answer so; the new key in a room is SYNTHETIC."""
    plain = _SettingsRobot.report

    def as_text(self: Any, state: dict[str, Any]) -> None:
        entries = [
            {**{key: value for key, value in one.items() if key != "cmd"},
             "cmdStr": json.dumps({**one["cmd"], "regions": [
                 {**region, "brand_new": 1} for region in one["cmd"]["regions"]]}).replace('"', "'")}
            if "cmd" in one else one for one in state.get("cleanSchedule2", [])]
        plain(self, {**state, **({"cleanSchedule2": entries} if entries else {})})

    _keeps(monkeypatch, cleanSchedule2=[])
    monkeypatch.setattr(_SettingsRobot, "report", as_text)

    made = await classic.add_schedule([2], time(9), rooms=["Salon"])

    assert ("cmdStr" in made.stored, [made]) == (True, await classic.list_schedules())
    made = await classic.change_schedule(made, start=time(10))
    await classic.change_schedule(made, enabled=False)
    await classic.remove_schedule(made)
    assert await classic.list_schedules() == []


@pytest.mark.asyncio
async def test_a_schedule_is_found_when_the_robot_wrote_it_in_another_way_since(
    classic: Any, monkeypatch: pytest.MonkeyPatch, robots: list[_Robot]  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule2=[])
    made = await classic.add_schedule([2, 4], time(9), rooms=["Salon"])
    (entry,) = _written()
    robots[-1].report({"cleanSchedule2": [{
        "enabled": False, "type": 0, "start": {**entry["start"], "day": [5, 3], "brand_new": 1},
        "cmdStr": json.dumps(entry["cmd"]).replace('"', "'")}]})

    await classic.remove_schedule(made)

    assert await classic.list_schedules() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("command", [
    {"command": "start", "favorite_id": "F1", "regions": None, "params": None},
    {"command": "start", "params": {"operatingMode": 4}}, {"command": "dock"},
])
async def test_one_that_cleans_something_else_by_now_is_not_the_same(
    classic: Any, monkeypatch: pytest.MonkeyPatch, command: dict[str, Any], robots: list[_Robot]  # noqa: F811
) -> None:
    """SYNTHETIC: what the app can have made of an entry for the whole house."""
    _keeps(monkeypatch, cleanSchedule2=[])
    made = await classic.add_schedule([0], time(9))
    (entry,) = _written()
    robots[-1].report({"cleanSchedule2": [{**entry, "cmd": command}]})
    _SettingsRobot.written.clear()

    with pytest.raises(InvalidArgumentError, match="any more"):
        await classic.remove_schedule(made)
    assert _SettingsRobot.written == []


@pytest.mark.asyncio
async def test_a_room_that_stays_keeps_its_way_on_a_classic_robot(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule2=[], noAutoPasses=False, twoPass=False)
    made = await classic.add_schedule(
        [2], time(9), rooms=["Salon"], options=CleaningOptions(passes="two"))
    (before,) = made.stored["cmd"]["regions"]

    made = await classic.change_schedule(made, rooms=["Kuchnia", "Salon"])

    kitchen, salon = made.stored["cmd"]["regions"]
    assert (salon, kitchen["params"]) == (before, {"noAutoPasses": False, "twoPass": False})


@pytest.mark.asyncio
async def test_only_another_order_is_confirmed_by_the_robot_too(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule2=[])
    made = await classic.add_schedule([2], time(9), rooms=["Salon", "Kuchnia"])
    monkeypatch.setattr(_classic_local, "_SCHEDULE_TIMEOUT", 0.05)
    monkeypatch.setattr(_SettingsRobot, "report", lambda *_args: None)

    with pytest.raises(CommandError, match=r"list_schedules\(\) before you send it again"):
        await classic.change_schedule(made, rooms=["Salon", "Kuchnia"], ordered=True)


@pytest.mark.asyncio
async def test_two_cleanings_of_a_day_are_three_hours_apart(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    near = {**_ROOMS, "start": {"day": [3], "hour": 9, "min": 0}}
    _keeps(monkeypatch, cleanSchedule2=[_ROOMS, near])
    _, wednesday = sorted(
        await classic.list_schedules(), key=lambda one: len(one.weekdays), reverse=True)

    with pytest.raises(InvalidArgumentError, match="planned for 07:55.*needs 3 hours"):
        await classic.add_schedule([6], time(10, 54))
    with pytest.raises(InvalidArgumentError, match="planned for 07:55"):
        await classic.change_schedule(wednesday, start=time(10))
    assert _SettingsRobot.written == []

    # What is that near already may stay so, and other days are free.
    await classic.change_schedule(wednesday, start=time(9), rooms=["Salon"])
    (wednesday,) = [one for one in await classic.list_schedules() if one.weekdays == [2]]
    await classic.change_schedule(wednesday, weekdays=[2, 3])
    await classic.add_schedule([6], time(10, 55))
    await classic.add_schedule([0], time(8))


@pytest.mark.asyncio
async def test_a_full_robot_takes_no_more(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule2=[_ONCE] * 21)

    with pytest.raises(InvalidArgumentError, match="holds 21 schedules and no more"):
        await classic.add_schedule([0], time(8))
    assert _SettingsRobot.written == []


# -- Quiet times ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_quiet_times_are_those_of_the_household_of_the_robot(
    prime: Any, cloud: _Cloud
) -> None:
    """The form of the app; no account was seen to take it."""
    await prime._rest.set_quiet_times(time(22), time(7, 30), await prime.get_household_id())

    assert cloud.sent == [("PUT", "/v1/households/HOME/settings/dnd")]
    quiet = await prime.get_quiet_times()
    assert (quiet.start, quiet.end, quiet.stored.daily_start) == (time(22), time(7, 30), 22 * 60)


@pytest.mark.asyncio
@pytest.mark.parametrize(("times", "says"), [
    ((time(22), None), "^end is a datetime.time.*not None"), (("22:00", time(7)), "^start is"),
    ((time(22, tzinfo=UTC), time(7)), "^start is.*without a time zone"),
])
async def test_quiet_times_need_two_times_of_day(
    prime: Any, cloud: _Cloud, times: Any, says: str
) -> None:
    with pytest.raises(InvalidArgumentError, match=says):
        await prime._rest.set_quiet_times(*times, "HOME")
    assert cloud.sent == []


# -- What a schedule cleans ----------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["prime", "classic"])
async def test_a_schedule_says_which_rooms_it_cleans_and_how(
    kind: str, prime: Any, classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    robot = prime if kind == "prime" else classic
    if kind == "classic":
        _keeps(monkeypatch, cleanSchedule2=[], noAutoPasses=False, twoPass=False)
    rooms = (await robot.list_rooms())[:2]
    how = [CleaningOptions(mode="mop", passes="two"), CleaningOptions(mode="vacuum", passes="one")]

    made = await robot.add_schedule([0], time(9), rooms=rooms, options=how, ordered=True)

    (listed,) = [one for one in await robot.list_schedules() if one.start == time(9)]
    for one in (made, listed):
        assert (one.rooms, one.options, one.cleans_all) == (rooms, how, False)
    # What was read can be given back.
    again = await robot.change_schedule(listed, rooms=listed.rooms, options=listed.options)
    assert (again.rooms, again.options) == (rooms, how)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["prime", "classic"])
async def test_the_rooms_of_a_schedule_get_other_options_alone(
    kind: str, prime: Any, classic: Any, monkeypatch: pytest.MonkeyPatch, cloud: _Cloud,  # noqa: F811
) -> None:
    robot = prime if kind == "prime" else classic
    if kind == "classic":
        _keeps(monkeypatch, cleanSchedule2=[], noAutoPasses=False, twoPass=False)

    def stored() -> Any:
        if kind == "classic":
            return _written()[0]["cmd"]
        return cloud.groups["NEW"][0]["options"]["commands"][0]["command"]

    rooms = (await robot.list_rooms())[:2]
    made = await robot.add_schedule(
        [0], time(9), rooms=rooms, ordered=True, options=CleaningOptions(mode="mop", passes="two"))
    before = deepcopy(stored())

    made = await robot.change_schedule(
        made, options=[CleaningOptions(passes="one"), CleaningOptions(mode="vacuum", passes="two")],
        start=time(10))

    assert made.options == [
        CleaningOptions(passes="one"), CleaningOptions(mode="vacuum", passes="two")]
    assert (made.rooms, made.start) == (rooms, time(10))
    # The order, the map and its version are the ones from before.
    for one in (before, now := deepcopy(stored())):
        for region in one["regions"]:
            del region["params"]
    assert now == before
    assert now["ordered"] == 1

    with pytest.raises(InvalidArgumentError, match="options has 1 entries for 2 rooms"):
        await robot.change_schedule(made, options=[CleaningOptions()])

    # The robot's own way again: what was said before is gone.
    made = await robot.change_schedule(made, options=[None, None])
    assert [how.mode if how else None for how in made.options] == [None, None]


@pytest.mark.asyncio
async def test_options_alone_need_the_rooms_that_were_read(prime: Any, cloud: _Cloud) -> None:
    rooms = await prime.list_rooms()
    made = await prime.add_schedule([0], time(9), rooms=rooms)
    command = cloud.groups["NEW"][0]["options"]["commands"][0]["command"]
    command["regions"].reverse()
    sent = len(cloud.sent)

    with pytest.raises(InvalidArgumentError, match="other rooms by now") as caught:
        await prime.change_schedule(made, options=CleaningOptions(passes="two"))

    assert caught.value.reason is ErrorReason.SCHEDULE_UNKNOWN
    assert len(cloud.sent) == sent


@pytest.mark.asyncio
async def test_a_schedule_for_the_whole_house_has_no_options_to_change(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule2=[_ONCE])
    (once,) = await classic.list_schedules()

    assert (once.rooms, once.options, once.cleans_all) == (None, [], True)
    with pytest.raises(InvalidArgumentError, match="pass rooms too"):
        await classic.change_schedule(once, options=CleaningOptions(passes="two"))
    assert _SettingsRobot.written == []


@pytest.mark.asyncio
async def test_a_day_of_an_older_robot_is_for_the_whole_house(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule=_WEEK)

    assert [(one.rooms, one.cleans_all) for one in await classic.list_schedules()] == [(None, True)] * 2


@pytest.mark.asyncio
async def test_a_classic_robot_has_its_schedules_while_the_cloud_is_down(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """Only the names of the rooms come from the cloud."""
    _keeps(monkeypatch, cleanSchedule2=[_ROOMS])

    async def down(*_args: Any, **_kwargs: Any) -> Any:
        raise RestServerError("down", status=503)

    monkeypatch.setattr(CloudRestClient, "_request", staticmethod(down))

    (weekly,) = await classic.list_schedules()
    assert [(room.room_id, room.name) for room in weekly.rooms] == [("3", None)]

    changed = await classic.change_schedule(weekly, enabled=False)
    assert changed.rooms == weekly.rooms


@pytest.mark.asyncio
async def test_a_robot_without_an_account_has_the_ids_of_its_rooms(
    monkeypatch: pytest.MonkeyPatch, robots: list[_Robot]  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule2=[_ROOMS])
    async with Home() as home:
        robot = await home.add_local("192.0.2.9", blid="0123456789ABCDEF", password="x", sku="i755840")
        (weekly,) = await robot.list_schedules()

    assert [(room.room_id, room.name) for room in weekly.rooms] == [("3", None)]
