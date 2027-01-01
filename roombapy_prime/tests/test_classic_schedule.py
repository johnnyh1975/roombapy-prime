"""The schedules that a Classic robot keeps itself.

SYNTHETIC times in the two forms that Roomba+ reads and writes on robots
(docs/development/schedules.md there): one time for each weekday, as a 980 has it, and the
entries of the i, s and j series. In both 0 is Sunday."""
from __future__ import annotations

import copy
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
    assert (monday.robot_id, monday.household_id) == (classic.blid, "")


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
    assert weekly.stored == _ROOMS


@pytest.mark.asyncio
async def test_a_day_goes_off_and_on_again_at_its_time(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule=_WEEK)
    monday, _ = await classic.list_schedules()

    await classic.set_schedule_enabled(monday, False)

    off = {**_WEEK, "cycle": ["none", "none", "none", "start", "none", "none", "none"]}
    assert _SettingsRobot.written == [{"cleanSchedule": off}]
    # The robot does not say of a day whether it was on before.
    assert [one.weekdays for one in await classic.list_schedules()] == [[2]]

    await classic.set_schedule_enabled(monday, True)
    assert _SettingsRobot.written[1] == {"cleanSchedule": _WEEK}


@pytest.mark.asyncio
async def test_an_entry_is_switched_and_the_others_stay_as_they_are(
    classic: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    odd = {"enabled": True, "brand_new": 1}
    _keeps(monkeypatch, cleanSchedule2=[_ONCE, odd, _ROOMS])
    weekly, once = await classic.list_schedules()

    await classic.set_schedule_enabled(once, True)
    await classic.set_schedule_enabled(weekly, False)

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

    await classic.set_schedule_enabled(one, False)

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

    with pytest.raises(InvalidArgumentError, match=r"'wed-sun' any more.*list_schedules\(\)"):
        await classic.set_schedule_enabled(weekly, False)

    assert _SettingsRobot.written == []


@pytest.mark.asyncio
async def test_a_day_with_another_time_is_another_schedule(
    classic: Any, monkeypatch: pytest.MonkeyPatch, robots: list[_Robot]  # noqa: F811
) -> None:
    _keeps(monkeypatch, cleanSchedule=_WEEK)
    monday, _ = await classic.list_schedules()
    robots[-1].report({"cleanSchedule": {**_WEEK, "h": [9, 10, 9, 17, 9, 9, 9]}})

    with pytest.raises(InvalidArgumentError, match="'mon' any more"):
        await classic.set_schedule_enabled(monday, False)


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
        await classic.set_schedule_enabled(first, False)

    assert caught.value.reason is CloudErrorReason.ROBOT_DID_NOT_REACT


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
