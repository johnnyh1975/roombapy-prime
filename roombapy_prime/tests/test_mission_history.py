"""The mission history of Classic robots, read with the same parser as Prime."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from roombapy_prime import models
from hypothesis import given
from hypothesis import strategies as st

from roombapy_prime.models import (
    RoomEvent,
    DoneCode,
    MissionHistoryEntry,
    MissionMap,
    PadWashEvent,
    RoomStatus,
    TravelDestination,
    parse_mission_history,
)

_I3 = Path(__file__).parent / "fixtures" / "classic_missionhistory_i3plus.json"

# SYNTHETIC: keys, nesting and order are those of a mission of a Braava jet m6
# (Roomba+, tests/fixtures/roomba_plus_export_braava_m6.json); ids, rooms and
# times are made up.
_ON_MAP = {"pmapId": "MAP1", "pmapvId": "V1"}
_M6: dict[str, Any] = {
    "nMssn": 7, "startTime": 1000, "timestamp": 1200, "done": "ok", "pauseId": 0,
    "cmd": {
        "command": "start", "initiator": "localApp", "ordered": 1, "pmap_id": "MAP1",
        "user_pmapv_id": "V0", "time": 999,
        "regions": [{"region_id": "10", "type": "rid"}, {"region_id": "16", "type": "rid"}],
    },
    "pmaps_info": [
        {"pmap_id": "MAP1", "pmapv_id": "V2", "umf_layer_deltas": {}},
        {"pmap_id": "MAP2", "pmapv_id": "V9", "umf_layer_deltas": {}},
    ],
    "timeline": {"event": [{"type": "fin", "ts": 1200}], "finEvents": [
        {"type": "travel", "ts": 1180, "ets": 1190, "travel": {"dest": "dock", "reason": 1, "status": 0}},
        {"type": "room", "ts": 1100, "ets": 1180,
         "room": {**_ON_MAP, "rid": "16", "status": 0, "passCount": 1, "area": 151, "passArea": 102}},
        {"type": "reloc", "ts": 1120, "ets": 1125,
         "reloc": {**_ON_MAP, "confPmapId": "MAP1", "confPmapvId": "V1"}},
        {"type": "traversal", "ts": 1090, "ets": 1100,
         "traversal": {**_ON_MAP, "rid": "18", "type": "region"}},
        {"type": "room", "ts": 1030, "ets": 1090,
         "room": {**_ON_MAP, "rid": "10", "status": 0, "passCount": 1, "area": 46, "passArea": 19}},
        {"type": "tentativeLoc", "ts": 1035, "ets": 1035,
         "tentativeLoc": {**_ON_MAP, "confPmapId": "MAP1", "confPmapvId": "V1"}},
        {"type": "travel", "ts": 1010, "ets": 1030,
         "travel": {**_ON_MAP, "dest": "room", "rid": "10", "status": 0}},
        {"type": "plan", "ts": 1010, "plan": {
            **_ON_MAP, "ordered": 1, "type": "drc",
            "upcoming": [{"rid": "10", "type": "rid"}, {"rid": "16", "type": "rid"}]}},
        {"type": "start", "ts": 1001},
    ]},
}


def _entry(**fields: Any) -> MissionHistoryEntry:
    return MissionHistoryEntry.from_json(fields)


def test_the_recorded_i3_missions_fill_the_fields() -> None:
    newest, _, oldest = parse_mission_history(json.loads(_I3.read_text(encoding="utf-8")))
    assert (newest.end_error_code, newest.number_of_recharges, newest.initiator) == (0, 0, "localApp")
    assert (newest.wifi_bars_percent, newest.wifi_channel) == ({4: 0, 3: 0, 2: 75, 1: 25, 0: 0}, 11)
    assert oldest.maps == [MissionMap("Example-Map_Id-000003A", "260824T071948")]


def test_a_classic_mission_with_rooms_has_its_map_on_every_event() -> None:
    entry = MissionHistoryEntry.from_json(_M6)
    details = [
        part for event in entry.timeline
        for part in (event.room, event.traversal, event.relocalizing, event.tentative_location, event.plan)
        if part is not None
    ]
    assert len(details) == 6
    assert {(part.map_id, part.map_version) for part in details} == {("MAP1", "V1")}


def test_a_classic_mission_with_rooms_says_what_was_cleaned() -> None:
    events = sorted(MissionHistoryEntry.from_json(_M6).timeline, key=lambda e: e.start_time or 0)
    visits = [(e.room.region_id, e.start_time, e.end_time, e.room.pass_area) for e in events if e.room]
    assert visits == [("10", 1030, 1090, 19), ("16", 1100, 1180, 102)]
    assert all(e.room.status == RoomStatus.FINISHED for e in events if e.room)
    drives = [e.travel for e in events if e.travel]
    assert [d.destination for d in drives] == [TravelDestination.ROOM, TravelDestination.DOCK]
    assert (drives[0].region_id, drives[0].map_id) == ("10", "MAP1")


def test_a_classic_position_names_the_map_it_settled_on() -> None:
    entry = MissionHistoryEntry.from_json(_M6)
    found = [e.relocalizing or e.tentative_location for e in entry.timeline]
    assert {(f.confirmed_map_id, f.confirmed_map_version) for f in found if f} == {("MAP1", "V1")}


def test_a_classic_command_names_its_map() -> None:
    command = MissionHistoryEntry.from_json(_M6).command
    assert command is not None
    assert (command.map_id, command.map_version_id) == ("MAP1", "V0")


def test_all_maps_of_a_mission_are_kept_in_order() -> None:
    assert MissionHistoryEntry.from_json(_M6).maps == [MissionMap("MAP1", "V2"), MissionMap("MAP2", "V9")]


@pytest.mark.parametrize("answer", [
    {"p2maps": [{"p2map_id": "A", "p2mapv_id": "1"}]},
    {"pmaps_info": [{"pmap_id": "A", "pmapv_id": "1"}], "pmaps": [{"A": "0"}]},
    {"pmaps_info": [{"pmapv_id": "9"}], "pmaps": [{"A": "1"}]},
    {"pmaps": [{"A": "1"}]},
])
def test_each_way_to_name_the_map_is_read(answer: dict[str, Any]) -> None:
    assert _entry(**answer).maps == [MissionMap("A", "1")]


def test_a_map_version_that_is_no_text_is_none() -> None:
    """Callers hand the version on as part of an address."""
    assert _entry(pmaps=[{"A": 5}]).maps == [MissionMap("A", None)]


def test_the_error_code_is_there_only_when_an_error_was_sent() -> None:
    """`pauseId` is 0 on normal missions, and on some that got stuck; a caller that takes
    `error_code` for a found error would store 0 instead of the error of the timeline."""
    assert (_entry(pauseId=42).end_error_code, _entry(pauseId=42).error_code) == (42, 42)
    assert (_entry(pauseId=0).end_error_code, _entry(pauseId=0).error_code) == (0, None)
    assert _entry(pauseId=42, errorCode=7).error_code == 7
    assert _entry(done="ok").error_code is None


def test_what_was_not_sent_is_none_and_not_zero() -> None:
    entry = _entry(done="ok")
    assert (entry.end_error_code, entry.number_of_recharges, entry.initiator) == (None, None, None)
    assert (entry.wifi_bars_percent, entry.wifi_channel, entry.maps) == (None, None, [])


def test_recharges_are_not_the_minutes_of_charging() -> None:
    entry = _entry(chrgs=2, chrgM=55)
    assert (entry.number_of_recharges, entry.minutes_charging) == (2, 55)


def test_what_a_robot_writes_for_not_known_is_none() -> None:
    entry = _entry(initiator="none", wifiChannel=0)
    assert (entry.initiator, entry.wifi_channel) == (None, None)
    assert (entry.raw["initiator"], entry.raw["wifiChannel"]) == ("none", 0)


def test_wifi_bars_of_another_form_are_not_guessed() -> None:
    assert _entry(wlBars=[60, 40]).wifi_bars_percent is None
    assert _entry(wlBars=[1, 2, "3", 4, 5]).wifi_bars_percent is None


def test_an_amount_or_state_of_zero_is_not_missing() -> None:
    wash = PadWashEvent.from_json({"flAmt": 0, "pwState": 0})
    assert (wash.fluid_amount, wash.pad_wash_state) == (0, 0)
    assert PadWashEvent.from_json({"flAmt": None, "fluidAmount": 7}).fluid_amount == 7


@pytest.mark.parametrize(("sent", "code"), [
    ("inc", DoneCode.STOPPED_EARLY), ("bat", DoneCode.BATTERY_EMPTY), ("schErr", DoneCode.SCHEDULE_FAILED),
])
def test_the_endings_robots_send_have_a_name(sent: str, code: DoneCode) -> None:
    assert _entry(done=sent).done_code is code


_ODD = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=3),
    lambda inner: st.lists(inner, max_size=3)
    | st.dictionaries(st.sampled_from(["pmap_id", "pmapv_id", "p2map_id", "p2mapv_id", "x"]), inner, max_size=3),
    max_leaves=6,
)
_FIELDS = ("pauseId", "chrgs", "initiator", "wlBars", "wifiChannel", "pmaps", "pmaps_info", "p2maps")


@given(st.fixed_dictionaries({}, optional=dict.fromkeys(_FIELDS, _ODD)))
def test_the_fields_hold_only_what_they_say(answer: dict[str, Any]) -> None:
    entry = MissionHistoryEntry.from_json(answer)
    for number in (entry.end_error_code, entry.number_of_recharges, entry.wifi_channel, *(entry.wifi_bars_percent or {}).values()):
        assert number is None or type(number) is int
    assert entry.initiator is None or isinstance(entry.initiator, str)
    assert all(isinstance(m.map_id, str) and isinstance(m.map_version, (str, type(None))) for m in entry.maps)


@pytest.mark.parametrize("name", ["PolygonEvent", "SubRoomEvent", "PanoramaEvent"])
@pytest.mark.parametrize(("map_key", "version_key"), [
    ("p2mapId", "p2mapvId"), ("pmapId", "pmapvId"), ("mapId", "mapVersion"),
])
def test_every_event_reads_its_map_under_each_name(name, map_key, version_key) -> None:
    event = getattr(models, name).from_json({map_key: "M", version_key: "V"})
    assert (event.map_id, event.map_version) == ("M", "V")


def test_areas_and_times_are_there_in_the_usual_units() -> None:
    entry = _entry(sqft=320, eDock=1, timeline={"finEvents": [{"ts": 1767225600, "type": "room"}]})

    assert (entry.square_metres_covered, entry.ended_on_dock) == (29.7, True)
    (event,) = entry.timeline
    assert (event.started_at, event.ended_at) == (datetime(2026, 1, 1, tzinfo=UTC), None)
    assert _entry(done="ok").square_metres_covered is None


def test_a_room_of_a_mission_has_the_id_of_the_rooms_of_the_robot() -> None:
    assert RoomEvent.from_json({"rid": "5"}).room_id == "5"
    assert RoomEvent.from_json({}).room_id is None
