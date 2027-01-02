"""Schedules and quiet times as `PrimeRestClient` reads and changes them.

SYNTHETIC answers, with the keys of docs/protocol/settings.md.
"""
from __future__ import annotations

import asyncio
import copy
import time as clock
from dataclasses import replace
from datetime import time
from typing import Any

import pytest

from roombapy_prime import CloudAccount, InvalidArgumentError, PrimeRestClient
from roombapy_prime.auth import CloudCredentials, LoginResult
from roombapy_prime.models import DNDStatusResponse, Region, ScheduleFrequency, ScheduleOptions
from roombapy_prime.rest import RestError

BLID = "0123456789ABCDEF"


def _entry(suffix: str, name: str, **options: Any) -> dict[str, Any]:
    return {"schedule_id": f"G1_{suffix}", "options": {
        "robot_id": BLID, "name": name, "enabled": True, "frequency": "WEEKLY",
        "start": {"day": [0, 1, 6], "hour": 9, "min": 5}, **options,
    }}


class _Cloud:
    """Keeps groups of schedules as the server does: a group is replaced whole."""

    def __init__(self, *households: str) -> None:
        self.households = households or ("HOME",)
        self.groups: dict[str, list[Any]] = {
            "G1": [_entry("a", "Hall"), _entry("b", "Bath", end=None, brand_new={"x": 0})],
            "G2": [_entry("c", "Attic")],
        }
        self.quiet: dict[str, Any] = {}
        self.sent: list[tuple[str, str]] = []

    async def answer(self, method: str, url: str, **kwargs: Any) -> Any:
        await asyncio.sleep(0)
        path = url.split("example.invalid")[1]
        if method != "GET":
            self.sent.append((method, path))
        if path == "/v1/user/households":
            return [{"household_id": one} for one in self.households]
        if method == "POST" and path.endswith("/settings/schedule"):
            (new,) = kwargs["body"]["schedules"]
            self.groups["NEW"] = [{"schedule_id": "NEW_a", "options": {
                **new["options"], "created_time": "now", "is_smart_clean_fav": False}}]
            return {"household_schedule_id": "NEW"}
        if method == "DELETE":
            del self.groups[path.rsplit("/", 1)[1]]
            return {}
        if path.endswith("/settings/schedule"):
            return {"household_schedules": [
                {"household_schedule_id": group, "schedules": copy.deepcopy(entries)}
                for group, entries in self.groups.items()
            ]}
        if method == "PUT" and "/settings/schedule/" in path:
            self.groups[path.rsplit("/", 1)[1]] = kwargs["body"]["schedules"]
            return {}
        if path.endswith("/settings/dnd"):
            if method == "PUT":
                self.quiet = kwargs["body"]
            return self.quiet
        raise AssertionError(f"{method} {path}")

    def account(self, monkeypatch: pytest.MonkeyPatch) -> CloudAccount:
        login = LoginResult(
            raw={}, robots={}, mqtt_endpoint="m.example.invalid", irbt_topic_prefix="p",
            credentials=CloudCredentials(access_key_id="A", secret_key="B", session_token="C", cognito_id="D"),
            connection_tokens=[], http_base="https://example.invalid",
            http_base_auth="https://example.invalid",
        )
        monkeypatch.setattr(PrimeRestClient, "_request", staticmethod(self.answer))
        return CloudAccount(
            None, "user@example.com", "pw", "DE", login)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_schedules_come_with_the_weekdays_and_times_of_python(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cloud = _Cloud()
    cloud.groups["G2"] = [
        3, {"options": {"name": "no id"}},
        _entry("c", "Odd", start={"day": ["x", 9, True], "hour": 99}),
        _entry("d", "Bare", start=None, frequency="YEARLY"),
    ]

    found = await cloud.account(monkeypatch).prime_rest().list_schedules()

    hall = found[0]
    assert (hall.schedule_id, hall.household_schedule_id, hall.household_id) == ("G1_a", "G1", "HOME")
    assert (hall.robot_id, hall.name, hall.enabled) == (BLID, "Hall", True)
    # Sunday, Monday and Saturday.
    assert hall.weekdays == [clock.strptime(d, "%a").tm_wday for d in ("Mon", "Sat", "Sun")]
    assert hall.start == time(9, 5)
    assert [(one.name, one.weekdays, one.start) for one in found[2:]] == [
        ("Odd", [], None), ("Bare", [], None)]


@pytest.mark.asyncio
async def test_switching_a_schedule_changes_nothing_else(monkeypatch: pytest.MonkeyPatch) -> None:
    cloud = _Cloud()
    rest = cloud.account(monkeypatch).prime_rest()
    hall = (await rest.list_schedules())[0]
    # Meanwhile somebody renamed the other one in the app.
    cloud.groups["G1"][1]["options"]["name"] = "Bathroom"
    wanted = copy.deepcopy(cloud.groups)
    wanted["G1"][0]["options"]["enabled"] = False

    await rest.set_schedule_enabled(hall, False)

    assert cloud.groups == wanted
    assert cloud.sent == [("PUT", "/v1/households/HOME/settings/schedule/G1")]


@pytest.mark.asyncio
async def test_two_changes_at_once_through_one_account_both_last(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two robots, each with a client of its own, in one group of schedules."""
    cloud = _Cloud()
    account = cloud.account(monkeypatch)
    hall, bath, _ = await account.prime_rest().list_schedules()

    await asyncio.gather(
        account.prime_rest().set_schedule_enabled(hall, False),
        account.prime_rest().set_schedule_enabled(bath, False),
    )

    assert [one["options"]["enabled"] for one in cloud.groups["G1"]] == [False, False]


@pytest.mark.asyncio
async def test_an_edit_sends_only_what_it_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Also of the schedule itself: a start with a key that ScheduleOptions does not know."""
    cloud = _Cloud()
    odd = {"day": [0], "hour": 9, "min": 5, "sunrise": True}
    cloud.groups["G1"][0]["options"] |= {"start": odd, "reminder": None, "created_time": "x"}
    rest = cloud.account(monkeypatch).prime_rest()
    hall = (await rest.list_schedules())[0]
    # Meanwhile somebody renamed it in the app.
    cloud.groups["G1"][0]["options"]["name"] = "Hallway"
    wanted = copy.deepcopy(cloud.groups)
    wanted["G1"][0]["options"]["frequency"] = "MONTHLY"
    del wanted["G1"][0]["options"]["created_time"]

    changed = await rest.edit_schedule(hall, lambda now: replace(
        now, frequency=ScheduleFrequency.MONTHLY, created_time=None))

    assert cloud.groups == wanted
    assert (changed.name, changed.frequency) == ("Hallway", "MONTHLY")


@pytest.mark.asyncio
async def test_a_frequency_from_a_newer_app_survives_an_edit(monkeypatch: pytest.MonkeyPatch) -> None:
    cloud = _Cloud()
    cloud.groups["G1"][0]["options"]["frequency"] = "EVERY_MOON"
    rest = cloud.account(monkeypatch).prime_rest()

    await rest.edit_schedule((await rest.list_schedules())[0], lambda now: replace(now, name="Moon"))

    hall = cloud.groups["G1"][0]["options"]
    assert (hall["name"], hall["frequency"]) == ("Moon", "EVERY_MOON")


@pytest.mark.asyncio
async def test_removing_a_schedule_keeps_the_others_of_its_group(monkeypatch: pytest.MonkeyPatch) -> None:
    cloud = _Cloud()
    rest = cloud.account(monkeypatch).prime_rest()
    hall, _, attic = await rest.list_schedules()
    bath = copy.deepcopy(cloud.groups["G1"][1])

    await rest.remove_schedule(hall)
    await rest.remove_schedule(attic)

    assert cloud.groups == {"G1": [bath]}


def test_what_a_newer_app_wrote_is_sent_back() -> None:
    region = {"region_id": "3", "type": "newid"}
    assert Region.from_json(region).to_json() == region
    assert ScheduleOptions.from_json({"frequency": "EVERY_MOON"}).to_json() == {"frequency": "EVERY_MOON"}


@pytest.mark.asyncio
@pytest.mark.parametrize("edit", [lambda now: None, lambda now: 1 / 0], ids=["none", "raises"])
async def test_an_edit_that_fails_sends_nothing(monkeypatch: pytest.MonkeyPatch, edit: Any) -> None:
    cloud = _Cloud()
    rest = cloud.account(monkeypatch).prime_rest()
    hall = (await rest.list_schedules())[0]

    with pytest.raises((InvalidArgumentError, ZeroDivisionError)):
        await rest.edit_schedule(hall, edit)

    assert cloud.sent == []
    await asyncio.wait_for(rest.set_schedule_enabled(hall, False), 1)


@pytest.mark.asyncio
@pytest.mark.parametrize(("left", "error"), [
    ([_entry("b", "Bath")], InvalidArgumentError),
    ([_entry("a", "Hall"), {"schedule_id": "G1_b"}], RestError),
    ([_entry("a", "Hall"), "odd"], RestError),
], ids=["gone", "without-options", "no-object"])
async def test_nothing_is_sent_that_would_lose_a_schedule(
    monkeypatch: pytest.MonkeyPatch, left: list[Any], error: type[Exception]
) -> None:
    cloud = _Cloud()
    rest = cloud.account(monkeypatch).prime_rest()
    hall = (await rest.list_schedules())[0]
    cloud.groups["G1"] = left

    with pytest.raises(error):
        await rest.set_schedule_enabled(hall, False)

    assert cloud.sent == []


@pytest.mark.asyncio
async def test_with_two_households_the_caller_says_which(monkeypatch: pytest.MonkeyPatch) -> None:
    cloud = _Cloud("HOME", "CABIN")
    rest = cloud.account(monkeypatch).prime_rest()

    with pytest.raises(InvalidArgumentError, match="2 households"):
        await rest.list_schedules()
    with pytest.raises(InvalidArgumentError, match="2 households"):
        await rest.set_quiet_times(time(22), time(7))
    await rest.set_quiet_times(time(22), time(7, 30), "CABIN")

    assert cloud.sent == [("PUT", "/v1/households/CABIN/settings/dnd")]
    assert cloud.quiet == {"dailyStart": 1320, "dailyEnd": 450}
    assert (await rest.list_schedules("CABIN"))[0].household_id == "CABIN"


@pytest.mark.parametrize(("answer", "start", "end"), [
    ({"dailyStart": 1320, "dailyEnd": 0}, time(22), time(0)),
    ({}, None, None),
    ({"dailyStart": 1440, "dailyEnd": "7"}, None, None),
])
def test_quiet_times_as_clock_times(
    answer: dict[str, Any], start: time | None, end: time | None
) -> None:
    quiet = DNDStatusResponse.from_json(answer)

    assert (quiet.start, quiet.end) == (start, end)


@pytest.mark.parametrize("hour", [24, -1, 10**30, "9", None, [9]])
def test_an_hour_that_is_none_reads_as_no_start(hour: Any) -> None:
    from roombapy_prime.models import Schedule
    from roombapy_prime.models.schedules_dnd import HouseholdSchedule

    entry = HouseholdSchedule.from_json(_entry("a", "Hall", start={"day": [1], "hour": hour}))

    assert Schedule.from_entry("HOME", "G1", entry).start is None
