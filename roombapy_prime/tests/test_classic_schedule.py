"""The schedules that a Classic robot keeps itself.

SYNTHETIC times in the two forms that Roomba+ reads and writes on robots
(docs/development/schedules.md there): one time for each weekday, as a 980 has it, and the
entries of the i, s and j series. In both 0 is Sunday."""
from __future__ import annotations

import asyncio
import copy
from dataclasses import replace
from datetime import time
from typing import Any

import pytest

from roombapy_prime import (
    CloudErrorReason,
    CommandError,
    InvalidArgumentError,
    NotSupportedError,
    _classic_local,
)
from roombapy_prime.models import ScheduleFrequency
from roombapy_prime.tests.test_classic_local import _Robot, _STATE
from roombapy_prime.tests.test_classic_local import robots as robots  # noqa: F401 - a fixture
from roombapy_prime.tests.test_classic_local import upstairs as upstairs  # noqa: F401
from roombapy_prime.tests.test_classic_settings import _SettingsRobot
from roombapy_prime.tests.test_classic_settings import classic as classic  # noqa: F401
from roombapy_prime.tests.test_home import home as home  # noqa: F401 - a fixture

_WEEK = {
    "cycle": ["none", "start", "none", "start", "none", "none", "none"],
    "h": [9, 8, 9, 17, 9, 9, 9], "m": [0, 30, 0, 5, 0, 0, 0],
}
_ROOMS = {
    "enabled": True, "type": 0, "start": {"day": [0, 3], "hour": 7, "min": 55},
    "cmd": {"command": "start", "pmap_id": "M1", "regions": [{"region_id": "3", "type": "rid"}]},
}
_ONCE = {"enabled": False, "type": 1, "start": {"day": [6], "hour": 12, "min": 0},
         "cmd": {"command": "start"}}


def _keeps(monkeypatch: pytest.MonkeyPatch, **schedules: Any) -> None:
    state = {key: value for key, value in _STATE.items() if not key.startswith("cleanSchedule")}
    monkeypatch.setattr(_Robot, "first", {**state, **copy.deepcopy(schedules)})


@pytest.mark.asyncio
async def test_one_time_for_each_weekday(classic: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    _keeps(monkeypatch, cleanSchedule=_WEEK)

    monday, wednesday = await classic.list_schedules()

    assert (monday.weekdays, monday.start) == ([0], time(8, 30))
    assert (wednesday.weekdays, wednesday.start) == ([2], time(17, 5))
    assert (monday.enabled, monday.frequency) == (True, ScheduleFrequency.WEEKLY)
    assert (monday.robot_id, monday.household_id) == (classic.blid, None)


@pytest.mark.asyncio
async def test_a_list_of_entries(classic: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    unreadable = [7, {"start": None}, {"start": {"day": [9], "hour": 1, "min": 1}},
                  {"start": {"day": [1], "hour": 25, "min": 1}}]
    _keeps(monkeypatch, cleanSchedule2=[_ONCE, *unreadable, _ROOMS])

    weekly, once = await classic.list_schedules()

    # Wednesday and Sunday; Saturday.
    assert (weekly.weekdays, weekly.start, weekly.enabled) == ([2, 6], time(7, 55), True)
    assert (once.weekdays, once.start, once.enabled) == ([5], time(12), False)
    assert (weekly.frequency, once.frequency) == (ScheduleFrequency.WEEKLY, ScheduleFrequency.ONCE)
    assert weekly.raw == _ROOMS


@pytest.mark.asyncio
async def test_a_day_goes_off_and_on_again_at_its_time(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule=_WEEK)
    monday, _ = await classic.list_schedules()

    await classic.change_schedule(monday, enabled=False)

    off = {**_WEEK, "cycle": ["none", "none", "none", "start", "none", "none", "none"]}
    assert _SettingsRobot.written == [{"cleanSchedule": off}]
    # The robot does not say of a day whether it was on before.
    assert [one.weekdays for one in await classic.list_schedules()] == [[2]]

    await classic.change_schedule(monday, enabled=True)
    assert _SettingsRobot.written[1] == {"cleanSchedule": _WEEK}


@pytest.mark.asyncio
async def test_off_and_another_time_go_in_one_write(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule2=[_ROOMS])
    (weekly,) = await classic.list_schedules()

    made = await classic.change_schedule(weekly, start=time(7, 15), enabled=False)

    assert (made.start, made.enabled) == (time(7, 15), False)
    ((entry,),) = [one["cleanSchedule2"] for one in _SettingsRobot.written]
    assert entry == {**_ROOMS, "enabled": False,
                     "start": {**_ROOMS["start"], "hour": 7, "min": 15}}


@pytest.mark.asyncio
async def test_a_day_goes_off_and_gets_another_time(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule=_WEEK)
    monday, _ = await classic.list_schedules()

    await classic.change_schedule(monday, start=time(7, 15), enabled=False)

    (written,) = _SettingsRobot.written
    week = written["cleanSchedule"]
    assert week["cycle"] == ["none", "none", "none", "start", "none", "none", "none"]
    assert (week["h"][1], week["m"][1]) == (7, 15)


@pytest.mark.asyncio
async def test_an_entry_is_switched_and_the_others_stay_as_they_are(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    odd = {"enabled": True, "brand_new": 1}
    _keeps(monkeypatch, cleanSchedule2=[_ONCE, odd, _ROOMS])
    weekly, once = await classic.list_schedules()

    await classic.change_schedule(once, enabled=True)
    await classic.change_schedule(weekly, enabled=False)

    assert _SettingsRobot.written == [
        {"cleanSchedule2": [{**_ONCE, "enabled": True}, odd, _ROOMS]},
        {"cleanSchedule2": [{**_ONCE, "enabled": True}, odd, {**_ROOMS, "enabled": False}]},
    ]


@pytest.mark.asyncio
async def test_of_two_alike_one_is_switched(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule2=[{**_ROOMS, "enabled": False}, _ROOMS])
    one, _ = await classic.list_schedules()

    await classic.change_schedule(one, enabled=False)

    assert _SettingsRobot.written == [{"cleanSchedule2": [{**_ROOMS, "enabled": False}] * 2}]


@pytest.mark.asyncio
@pytest.mark.parametrize("now", [
    {"cleanSchedule2": [_ONCE]},
    {"cleanSchedule2": [_ONCE, {**_ROOMS, "start": {"day": [0, 3], "hour": 8, "min": 0}}]},
])
async def test_one_that_was_changed_meanwhile_is_not_written_back(
    classic: Any, monkeypatch: pytest.MonkeyPatch, robots: list[_Robot], now: dict[str, Any]  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule2=[_ONCE, _ROOMS])
    weekly, _ = await classic.list_schedules()
    robots[-1].report(now)

    with pytest.raises(InvalidArgumentError, match=r"'wed-sun-0755' any more.*list_schedules\(\)"):
        await classic.change_schedule(weekly, enabled=False)

    assert _SettingsRobot.written == []


@pytest.mark.asyncio
async def test_a_day_with_another_time_is_another_schedule(
    classic: Any, monkeypatch: pytest.MonkeyPatch, robots: list[_Robot]  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule=_WEEK)
    monday, _ = await classic.list_schedules()
    robots[-1].report({"cleanSchedule": {**_WEEK, "h": [9, 10, 9, 17, 9, 9, 9]}})

    with pytest.raises(InvalidArgumentError, match="'mon-0830' any more"):
        await classic.change_schedule(monday, enabled=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("schedules", [
    {"cleanSchedule": _WEEK}, {"cleanSchedule2": [_ROOMS, _ONCE]}])
async def test_a_robot_that_keeps_its_old_schedule_is_an_error(
    classic: Any, monkeypatch: pytest.MonkeyPatch, schedules: dict[str, Any]  # noqa: F811
) -> None:
    _keeps(monkeypatch, **schedules)
    monkeypatch.setattr(_SettingsRobot, "deaf", True)
    monkeypatch.setattr(_classic_local, "_SCHEDULE_TIMEOUT", 0.05)
    first, _ = await classic.list_schedules()

    with pytest.raises(CommandError, match="did not report it within 0.05 s") as caught:
        await classic.change_schedule(first, enabled=False)

    assert caught.value.reason is CloudErrorReason.ROBOT_DID_NOT_REACT


@pytest.mark.asyncio
@pytest.mark.parametrize("late", [0.0, 0.05])
async def test_an_entry_added_during_a_lost_connection_stays(
    classic: Any, monkeypatch: pytest.MonkeyPatch, robots: list[_Robot], late: float  # noqa: F811
) -> None:
    """roombapy keeps the old list; written back, it would delete the entry."""
    _keeps(monkeypatch, cleanSchedule2=[_ROOMS])
    (weekly,) = await classic.list_schedules()
    robot = robots[-1]
    robot._connected = False
    await robot._notify_state(connected=False, error="gone")
    robot._connected = True
    await robot._notify_state(connected=True, error=None)
    robot.report({key: _STATE[key] for key in ("batPct", "cleanMissionStatus")})
    asyncio.get_running_loop().call_later(late, robot.report, {"cleanSchedule2": [_ROOMS, _ONCE]})

    await classic.change_schedule(weekly, enabled=False)

    assert _SettingsRobot.written == [{"cleanSchedule2": [{**_ROOMS, "enabled": False}, _ONCE]}]


@pytest.mark.asyncio
async def test_switches_at_the_same_time_all_last(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule2=[_ROOMS, _ONCE])
    monkeypatch.setattr(_SettingsRobot, "echo", 0.05)
    weekly, once = await classic.list_schedules()

    await asyncio.gather(
        classic.change_schedule(weekly, enabled=False), classic.change_schedule(once, enabled=True))

    assert [one.enabled for one in await classic.list_schedules()] == [False, True]


@pytest.mark.asyncio
async def test_a_switch_that_was_cancelled_is_not_undone_by_the_next(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule2=[_ROOMS, _ONCE])
    weekly, once = await classic.list_schedules()
    monkeypatch.setattr(_SettingsRobot, "echo", 0.1)
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05):
            await classic.change_schedule(weekly, enabled=False)

    await classic.change_schedule(once, enabled=True)

    assert [one.enabled for one in await classic.list_schedules()] == [False, True]


@pytest.mark.asyncio
async def test_what_is_no_schedule_of_this_robot_is_refused(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule=_WEEK)
    monday, _ = await classic.list_schedules()

    wrong: list[tuple[Any, Any, str]] = [
        (replace(monday, robot_id="OTHER"), True, r"take it from its list_schedules\(\)"),
        (replace(monday, robot_id=None), True, r"take it from its list_schedules\(\)"),
        ("mon-0830", True, "not a str"), (monday, 1, "enabled is True or False, not 1"),
    ]
    for schedule, enabled, says in wrong:
        with pytest.raises(InvalidArgumentError, match=says):
            await classic.change_schedule(schedule, enabled=enabled)
    assert _SettingsRobot.written == []


@pytest.mark.asyncio
async def test_what_this_library_does_not_know_stays_in_the_schedule(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """Keys, words and days that no recording shows."""
    odd = {**_WEEK, "cycle": ["pause", *_WEEK["cycle"][1:]], "brand_new": 1}
    _keeps(monkeypatch, cleanSchedule=odd)
    monday, _wednesday = await classic.list_schedules()

    await classic.change_schedule(monday, enabled=False)

    ((_key, sent),) = _SettingsRobot.written[0].items()
    assert sent == {**odd, "cycle": ["pause", "none", *_WEEK["cycle"][2:]]}


@pytest.mark.asyncio
async def test_an_entry_says_only_what_it_says(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    entry = {"type": 9, "start": {"day": [0, 7, True], "hour": 7, "min": 0}}
    _keeps(monkeypatch, cleanSchedule2=[entry])

    (one,) = await classic.list_schedules()

    assert (one.enabled, one.weekdays, one.frequency, one.schedule_id) == (
        None, [6], ScheduleFrequency.WEEKLY, "sun-0700")


@pytest.mark.asyncio
@pytest.mark.parametrize("schedules", [{}, {"cleanSchedule": None, "cleanSchedule2": {}}])
async def test_a_robot_that_reports_no_schedule_says_so(
    classic: Any, monkeypatch: pytest.MonkeyPatch, schedules: dict[str, Any]  # noqa: F811
) -> None:
    _keeps(monkeypatch, **schedules)

    with pytest.raises(NotSupportedError, match="reports no schedule"):
        await classic.list_schedules()


@pytest.mark.asyncio
@pytest.mark.parametrize("schedules", [
    {"cleanSchedule": {"cycle": ["start"]}}, {"cleanSchedule2": []},
    {"cleanSchedule": {"cycle": ["start"], "h": [99], "m": ["x"]}}])
async def test_an_empty_or_strange_schedule_is_no_schedules(
    classic: Any, monkeypatch: pytest.MonkeyPatch, schedules: dict[str, Any]  # noqa: F811
) -> None:
    _keeps(monkeypatch, **schedules)

    assert await classic.list_schedules() == []
