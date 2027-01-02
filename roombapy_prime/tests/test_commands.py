"""The commands of PrimeRobot: what they send, and when they end.

The real MQTT client runs against the fake broker of test_watch_reconnect.py. The
states and maps are SYNTHETIC; their keys are those of recorded answers.
"""
from __future__ import annotations

import asyncio
import contextlib
import functools
import json
from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import replace
from datetime import timedelta
from typing import Any, get_type_hints
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio

from roombapy_prime import (
    ErrorReason,
    CommandError,
    InvalidArgumentError,
    NotSupportedError,
    Room,
    ShadowError,
    _commands,
)
from roombapy_prime.models.robot_settings import SETTING_CHOICES
from roombapy_prime.models import (
    CleaningOptions,
    RobotState,
    FavoriteV1,
    MissionCommandType,
    P2MapVersion,
    MopWetness,
    PadWetnessParam,
    RegionType,
    RobotActivity,
    RobotSettings,
    RoomMetadataEntry,
    RoutineCommand,
    PrimeSettingsChanges,
)
from roombapy_prime.prime_robot import PrimeRobot
from roombapy_prime.rest import PrimeRestClient

from roombapy_prime.tests.test_watch_reconnect import BLID, _Broker, _Conn, _setup

_DOCKED = {"phase": "charge", "cycle": "none", "nMssn": 7}
_CLEANING = {"phase": "run", "cycle": "clean", "nMssn": 8}


class _Robot:
    """A robot behind the broker: remembers what it was told and answers with states."""

    def __init__(self, robot: PrimeRobot, broker: _Broker) -> None:
        self.robot = robot
        self.commands: list[dict[str, Any]] = []
        self.written: list[dict[str, Any]] = []
        self.written_to: set[str] = set()
        self.status: dict[str, Any] = dict(_DOCKED)
        self.settings: dict[str, Any] = {"childLock": False}
        #: The states it reports after a command, and the settings after a write.
        self.reacts: list[dict[str, Any]] = []
        self.keeps_settings = True
        self._version = 1
        broker.on_publish = self._on_publish

    def _document(self, reported: dict[str, Any]) -> bytes:
        self._version += 1
        return json.dumps({"state": {"reported": reported}, "version": self._version}).encode()

    def _on_publish(self, conn: _Conn, topic: str, payload: Any) -> None:
        settings = "rw-settings" in topic
        if topic.endswith("/get"):
            answer = self.settings if settings else {"cleanMissionStatus": self.status}
            conn.deliver(f"{topic}/accepted", self._document(answer))
        elif topic.endswith("/update"):
            desired = json.loads(payload)["state"]["desired"]
            self.written.append(desired)
            self.written_to.add(topic)
            conn.deliver(f"{topic}/accepted", json.dumps({"state": {"desired": desired}}).encode())
            if self.keeps_settings:
                for key, value in desired.items():
                    conn.deliver(f"{topic}/accepted", self._document({key: value}))
        else:
            self.commands.append(json.loads(payload))
            for status in self.reacts:
                conn.deliver(
                    f"$aws/things/{BLID}/shadow/name/ro-currentstate/update/accepted",
                    self._document({"cleanMissionStatus": status}),
                )


@pytest_asyncio.fixture
async def fake() -> AsyncIterator[_Robot]:
    robot, _, broker = await _setup()
    yield _Robot(robot, broker)
    await robot.disconnect()


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["start", "pause", "resume", "stop", "dock", "find"])
async def test_a_command_is_sent_by_its_name(fake: _Robot, command: str) -> None:
    assert await getattr(fake.robot, command)() is None
    assert [sent["command"] for sent in fake.commands] == [command]


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_commands, "_SETTLE", 0.05)


@pytest.mark.asyncio
@pytest.mark.parametrize(("command", "before", "reacts", "activity"), [
    ("start", _DOCKED, [{"phase": "padWash"}, _CLEANING], RobotActivity.WASHING_PAD),
    ("start", _DOCKED, [_CLEANING], RobotActivity.CLEANING),
    ("start", _CLEANING, [{**_CLEANING, "nMssn": 9}], RobotActivity.CLEANING),
    ("pause", _CLEANING, [{"phase": "stop"}], RobotActivity.PAUSED),
    ("pause", {"phase": "run", "cycle": "quick"}, [{"phase": "stop"}], RobotActivity.PAUSED),
    ("resume", {"phase": "stop", "cycle": "clean"}, [{"phase": "run"}], RobotActivity.CLEANING),
    ("stop", _CLEANING, [{"phase": "stop"}, {"cycle": "none"}], RobotActivity.STOPPED),
    ("dock", _CLEANING, [{"phase": "hmUsrDock"}, _DOCKED], RobotActivity.RETURNING),
    ("dock", _DOCKED, [], RobotActivity.DOCKED),
], ids=["prepares", "starts", "starts-again", "pauses", "pauses-980", "resumes", "stops", "docks", "is-docked"])
async def test_with_wait_a_command_ends_when_the_robot_does_it(
    fake: _Robot, command: str, before: dict[str, Any], reacts: list[dict[str, Any]],
    activity: RobotActivity,
) -> None:
    fake.status = before
    # A robot that starts counts its mission first.
    fake.reacts = [{**one, "nMssn": 8, "cycle": "clean"} if one == {"phase": "padWash"} else one
                   for one in reacts]

    state = await getattr(fake.robot, command)(wait=2)

    assert state.activity is activity
    assert len(fake.commands) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("command", "before"), [
    ("start", _DOCKED), ("pause", _CLEANING), ("stop", _CLEANING),
    ("dock", _CLEANING), ("resume", _DOCKED),
])
async def test_a_robot_that_does_not_react_is_an_error(
    fake: _Robot, command: str, before: dict[str, Any]
) -> None:
    fake.status = {**before, "notReady": 15, "error": 0}

    with pytest.raises(CommandError, match="not ready: 15") as caught:
        await getattr(fake.robot, command)(wait=0.05)

    assert "error" not in str(caught.value)  # 0 is none
    assert caught.value.reason is ErrorReason.ROBOT_DID_NOT_REACT
    assert len(fake.commands) == 1


@pytest.mark.asyncio
async def test_a_robot_that_does_not_count_its_missions_has_started_when_it_cleans(
    fake: _Robot
) -> None:
    fake.status = {"phase": "charge", "cycle": "none"}
    fake.reacts = [{"phase": "run", "cycle": "clean"}]
    assert (await fake.robot.start(wait=2)).activity is RobotActivity.CLEANING


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [_CLEANING, {"phase": "run", "cycle": "clean"}])
async def test_start_is_done_at_once_by_a_robot_that_cleans_already(
    fake: _Robot, status: dict[str, Any]
) -> None:
    fake.status = status

    async with asyncio.timeout(5):
        state = await fake.robot.start(wait=60)

    assert state.activity is RobotActivity.CLEANING


@pytest.mark.asyncio
async def test_rooms_need_a_mission_of_their_own(fake: _Robot) -> None:
    """A robot that cleans already may be in other rooms."""
    _account_has(fake, _home())
    fake.status = _CLEANING

    with pytest.raises(CommandError, match="still busy with the mission from before.*stop()") as caught:
        await fake.robot.clean_rooms(["Kitchen"], wait=0.1)

    assert caught.value.reason is ErrorReason.ROBOT_DID_NOT_REACT


@pytest.mark.asyncio
async def test_a_robot_that_is_back_at_its_dock_has_stopped(fake: _Robot) -> None:
    fake.status = _CLEANING
    fake.reacts = [{**_CLEANING, "phase": "hmUsrDock", "cycle": "none"}, _DOCKED]

    assert (await fake.robot.stop(wait=2)).activity is RobotActivity.DOCKED


@pytest.mark.asyncio
async def test_a_robot_that_is_docked_already_is_not_waited_for(fake: _Robot) -> None:
    async with asyncio.timeout(5):
        await fake.robot.dock(wait=60)


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["evac", "padWash", "padDry", "refill"])
async def test_stop_is_not_confirmed_by_a_robot_that_is_at_its_dock_between_two_rooms(
    fake: _Robot, phase: str
) -> None:
    fake.status = _CLEANING
    fake.reacts = [{**_CLEANING, "phase": phase}]

    with pytest.raises(CommandError):
        await fake.robot.stop(wait=0.05)


@pytest.mark.asyncio
async def test_an_older_mission_that_goes_on_is_no_start(fake: _Robot) -> None:
    fake.status = {**_CLEANING, "phase": "stop"}
    fake.reacts = [_CLEANING]

    with pytest.raises(CommandError, match="cleaning"):
        await fake.robot.start(wait=0.05)


@pytest.mark.asyncio
async def test_a_robot_that_was_just_told_to_start_has_not_stopped_yet(fake: _Robot) -> None:
    """Its state is still the one from before the start."""
    fake.reacts = [_CLEANING, {"phase": "stop"}, {"cycle": "none"}]

    state = await fake.robot.stop(wait=2)

    assert state is not None and state.activity is RobotActivity.STOPPED


@pytest.mark.asyncio
@pytest.mark.parametrize(("online", "confirmed"), [(True, True), (None, True), (False, False)])
async def test_the_last_state_of_a_robot_that_is_offline_confirms_nothing(
    fake: _Robot, monkeypatch: pytest.MonkeyPatch, online: bool | None, confirmed: bool
) -> None:
    monkeypatch.setattr(fake.robot, "is_online", AsyncMock(return_value=online))

    with contextlib.nullcontext() if confirmed else pytest.raises(
            CommandError, match="offline") as caught:
        await fake.robot.dock(wait=0.05)

    assert caught is None or caught.value.reason is ErrorReason.ROBOT_OFFLINE


@pytest.mark.asyncio
async def test_a_command_to_a_robot_that_is_offline_says_so(
    fake: _Robot, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fake.robot, "is_online", AsyncMock(return_value=False))

    with pytest.raises(CommandError, match="the robot is offline") as caught:
        await fake.robot.start(wait=0.05)

    assert caught.value.state is not None
    assert caught.value.state.activity is RobotActivity.DOCKED


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["evac", "padWash", "charge", "hmMidMsn"])
async def test_dock_is_not_confirmed_by_a_mission_that_has_the_robot_at_its_dock(
    fake: _Robot, phase: str
) -> None:
    """It goes on cleaning afterwards, so the command has not arrived yet."""
    fake.status = {**_CLEANING, "phase": phase}

    with pytest.raises(CommandError):
        await fake.robot.dock(wait=0.1)


@pytest.mark.asyncio
@pytest.mark.parametrize("reacts", [
    {**_CLEANING, "phase": "hmUsrDock"}, {**_CLEANING, "phase": "charge", "cycle": "none"},
], ids=["sent-home", "mission-ended"])
async def test_dock_is_confirmed_when_that_mission_ends(
    fake: _Robot, reacts: dict[str, Any]
) -> None:
    fake.status = {**_CLEANING, "phase": "hmMidMsn"}
    fake.reacts = [reacts]

    assert await fake.robot.dock(wait=2) is not None


@pytest.mark.asyncio
@pytest.mark.parametrize(("phase", "goes_on"), [("hmUsrDock", False), ("hmMidMsn", True)])
async def test_a_robot_on_its_way_home_has_resumed_only_within_its_mission(
    fake: _Robot, phase: str, goes_on: bool
) -> None:
    fake.status = {**_CLEANING, "phase": phase}

    with contextlib.nullcontext() if goes_on else pytest.raises(CommandError):
        await fake.robot.resume(wait=0.1)


@pytest.mark.asyncio
async def test_a_new_number_without_an_open_mission_is_no_start(fake: _Robot) -> None:
    """A robot that gives up at once has counted the mission and closed it."""
    fake.reacts = [{**_DOCKED, "nMssn": 8}]

    with pytest.raises(CommandError, match="docked"):
        await fake.robot.start(wait=0.05)


@pytest.mark.asyncio
@pytest.mark.parametrize("wait", [None, 1])
async def test_a_command_the_cloud_did_not_take_is_an_error(
    fake: _Robot, wait: float | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fake.robot, "send_simple_command", AsyncMock(return_value=False))

    with pytest.raises(CommandError, match="dock") as caught:
        await fake.robot.dock(wait=wait)

    assert caught.value.reason is ErrorReason.PUBLISH_NOT_DELIVERED


@pytest.mark.asyncio
async def test_nothing_is_sent_when_the_state_to_wait_for_cannot_be_read(
    fake: _Robot, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        fake.robot, "get_named_shadow", AsyncMock(side_effect=ShadowError("no answer")))

    with pytest.raises(ShadowError):
        await fake.robot.start(wait=1)

    assert fake.commands == []


# --- rooms ----------------------------------------------------------------


def _home(**changes: Any) -> P2MapVersion:
    return P2MapVersion.from_json({"p2map_id": "MAP1", "name": "Home", "rooms_metadata": [
        {"room_id": "11", "room_metadata": {"name": "Kitchen", "region_type": "rid"}},
        {"room_id": "12", "room_metadata": {"region_type": "rid"}},
        {"room_id": "100", "room_metadata": {"name": "Sofa", "region_type": "zid"}},
        {"room_id": "13", "room_metadata": {"name": "Bath", "region_type": "rid"}},
        {"room_id": "14", "room_metadata": {"name": "Bath", "region_type": "rid"}},
        {"room_id": "15", "room_metadata": {"name": "Odd", "region_type": "xid"}},
        {"room_id": "", "room_metadata": {"name": "No id", "region_type": "rid"}},
    ], **changes})


def _upstairs(room: str = "Kitchen") -> P2MapVersion:
    return P2MapVersion.from_json({"p2map_id": "MAP2", "name": "Upstairs", "rooms_metadata": [
        {"room_id": "11", "room_metadata": {"name": room, "region_type": "rid"}},
    ]})


def _account_has(fake: _Robot, *maps: P2MapVersion) -> AsyncMock:
    """The maps in the cloud, each with the rooms it was made with."""
    rooms = {one.p2map_id: one.rooms_metadata for one in maps}
    listed = AsyncMock(return_value=[replace(one, rooms_metadata=[]) for one in maps])
    fake.robot._rest = MagicMock(
        spec=PrimeRestClient, list_maps=listed, _rooms_to_clean=AsyncMock(side_effect=rooms.get))
    return listed


@pytest.mark.asyncio
async def test_a_room_whose_id_came_as_a_number_is_cleaned(fake: _Robot) -> None:
    """list_rooms() has every id as a text."""
    _account_has(fake, P2MapVersion.from_json({"p2map_id": "MAP1", "rooms_metadata": [
        {"room_id": 11, "room_metadata": {"name": None, "region_type": "rid"}}]}))

    await fake.robot.clean_rooms([Room("11", None, False, "MAP1", None)])

    assert fake.commands[0]["regions"] == [{"region_id": "11", "type": "rid"}]


@pytest.mark.asyncio
async def test_clean_rooms_sends_names_entries_and_zones_as_regions_of_the_map(
    fake: _Robot,
) -> None:
    _account_has(fake, _home())
    fake.reacts = [_CLEANING]

    state = await fake.robot.clean_rooms(
        ["Sofa", Room("12", None, False, "MAP1", None), Room("14", None, False, "MAP1", None)],
        ordered=True, options=CleaningOptions(mode="vacuum"), wait=2,
    )

    assert state is not None and state.activity is RobotActivity.CLEANING
    how = {"params": {"operatingMode": 2}}
    (sent,) = fake.commands
    del sent["time"]
    assert sent == {
        "command": "start", "robot_id": BLID, "p2map_id": "MAP1", "ordered": 1,
        "select_all": False, "initiator": "localApp",
        "regions": [
            {"region_id": "100", "type": "zid", **how},
            {"region_id": "12", "type": "rid", **how},
            {"region_id": "14", "type": "rid", **how},
        ],
    }


@pytest.mark.asyncio
async def test_clean_rooms_finds_the_map_that_has_the_room(fake: _Robot) -> None:
    listed = _account_has(fake, _home(), _upstairs("Office"))

    await fake.robot.clean_rooms(["Office"])

    listed.assert_awaited_once_with(BLID)
    (sent,) = fake.commands
    assert (sent["p2map_id"], sent["ordered"]) == ("MAP2", 0)
    assert sent["regions"] == [{"region_id": "11", "type": "rid"}]


@pytest.mark.asyncio
@pytest.mark.parametrize(("typed", "room_id"), [
    ("kitchen", "11"), (" KITCHEN ", "11"), ("ku\u0308che", "21"),
    # Written just like that, it is this one.
    ("bad", "22"), ("Bad", "23"),
], ids=["small", "capitals-and-spaces", "umlaut-of-two-signs", "exact-small", "exact-capital"])
async def test_a_room_is_found_as_people_type_it(
    fake: _Robot, typed: str, room_id: str
) -> None:
    _account_has(fake, P2MapVersion.from_json({"p2map_id": "MAP1", "rooms_metadata": [
        {"room_id": number, "room_metadata": {"name": name, "region_type": "rid"}}
        for number, name in (("11", "Kitchen"), ("21", "K\u00fcche"), ("22", "bad"), ("23", "Bad"))
    ]}))

    await fake.robot.clean_rooms([typed])

    (sent,) = fake.commands
    assert [region["region_id"] for region in sent["regions"]] == [room_id]


@pytest.mark.asyncio
async def test_a_room_that_two_names_fit_is_in_doubt(fake: _Robot) -> None:
    _account_has(fake, P2MapVersion.from_json({"p2map_id": "MAP1", "rooms_metadata": [
        {"room_id": "22", "room_metadata": {"name": "bad", "region_type": "rid"}},
        {"room_id": "23", "room_metadata": {"name": "Bad", "region_type": "rid"}},
    ]}))

    with pytest.raises(InvalidArgumentError, match="'BAD' is on this map 2 times"):
        await fake.robot.clean_rooms(["BAD"])

    assert fake.commands == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("maps", "rooms", "says"), [
    ([_home(), _upstairs()], ["Kitchen"], "'Home', 'Upstairs'. Pass the entries of list_rooms\\("),
    ([_home(), _upstairs("Office")], ["Kitchen", "Office"], "on different maps.*'Office'"),
    ([_home(), _upstairs("Office")], ["Kitchen", "Attic"], "No map of this robot has 'Attic'\\."),
    ([_home()], [Room("11", "Attic", False, "MAP1", None)], "No map"),
    ([], ["Kitchen"], "names it knows: none"),
], ids=["on-two-maps", "on-different-maps", "one-unknown", "entry-of-another-robot", "no-maps"])
async def test_clean_rooms_sends_nothing_without_one_map_for_all(
    fake: _Robot, maps: list[P2MapVersion], rooms: Any, says: str
) -> None:
    _account_has(fake, *maps)

    with pytest.raises(InvalidArgumentError, match=says) as caught:
        await fake.robot.clean_rooms(rooms)

    assert (caught.value.reason is ErrorReason.ROOM_UNKNOWN) is (
        caught.value.args[0].startswith("No map"))
    assert fake.commands == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("home", "rooms", "says"), [
    (_home(), [], "whole house"),
    (_home(), "Kitchen", "not one text"),
    (_home(), None, "rooms is a list of rooms, not None"),
    (_home(), ["Kitchen", "Attic"], "No map of this robot has 'Attic'"),
    (_home(), ["11"], "No map of this robot has '11'"),
    (_home(), [Room("99", None, False, "MAP1", None)], "No map.* the id '99'"),
    (_home(), [Room("11", "Attic", False, "MAP1", None)], "No map.* the id '11'"),
    (_home(), [Room("11", "Kitchen", False, "MAP9", "Attic")],
     "This robot has no map 'Attic'"),
    (_home(), [Room("11", None, False, "MAP1", None), Room("11", None, False, "MAP9", None)],
     "different maps"),
    (_home(), [RoomMetadataEntry(room_id="11")], "not a RoomMetadataEntry"),
    (_home(), ["Bath"], "2 times"),
    (_home(), ["Odd"], "'Odd' has no id, or"),
    (_home(), ["No id"], "'No id' has no id, or"),
    (_home(p2map_id=""), ["Kitchen"], "No map of this robot"),
], ids=["none", "text", "no-list", "one-unknown", "an-id", "unknown-id", "another-name",
        "other-map", "two-maps", "no-room", "twice",
        "kind", "no-id", "no-map"])
async def test_clean_rooms_sends_nothing_when_a_room_is_in_doubt(
    fake: _Robot, home: P2MapVersion, rooms: Any, says: str
) -> None:
    _account_has(fake, home)

    with pytest.raises(InvalidArgumentError, match=says):
        await fake.robot.clean_rooms(rooms)

    assert fake.commands == []


@pytest.mark.asyncio
async def test_clean_rooms_keeps_room_5_and_zone_5_apart(fake: _Robot) -> None:
    room, zone = (RoomMetadataEntry(room_id="5", region_type=kind) for kind in RegionType
                  if kind is not RegionType.TID)
    _account_has(fake, P2MapVersion(p2map_id="MAP1", rooms_metadata=[room, zone]))

    await fake.robot.clean_rooms([Room("5", None, True, "MAP1", None)])

    assert fake.commands[0]["regions"] == [{"region_id": "5", "type": "zid"}]


@pytest.mark.asyncio
async def test_a_caller_who_gives_up_right_after_the_time_gets_no_other_error() -> None:
    """The generator it read from still ends then, and cannot be closed yet."""
    left = []

    async def states() -> AsyncGenerator[RobotState, None]:
        try:
            yield RobotState()
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0.02)
            left.append(1)

    call = asyncio.ensure_future(_commands.send_and_wait(
        "start", AsyncMock(return_value=True), states, 0.01, lambda _before, _now: False))
    await asyncio.sleep(0.02)
    call.cancel()

    with pytest.raises(asyncio.CancelledError):
        await call
    assert left == [1]


# --- favorites ------------------------------------------------------------

_STORED = RoutineCommand(
    command_type=MissionCommandType.START, asset_id=BLID, map_id="MAP1",
    regions=[{"region_id": "11", "type": "rid"}],
)
_FAVORITE = FavoriteV1(name="Evening", favorite_id="FAV1", command_defs=[_STORED])


@pytest.mark.asyncio
async def test_run_favorite_sends_its_stored_command(fake: _Robot) -> None:
    fake.reacts = [_CLEANING]

    await fake.robot.run_favorite(_FAVORITE, wait=2)

    (sent,) = fake.commands
    assert (sent["favorite_id"], sent["p2map_id"], sent["robot_id"]) == ("FAV1", "MAP1", BLID)
    assert sent["regions"] == [{"region_id": "11", "type": "rid"}]


@pytest.mark.asyncio
@pytest.mark.parametrize(("commands", "says"), [
    ([], "holds 0 commands"),
    ([_STORED, _STORED], "holds 2 commands"),
    ([replace(_STORED, asset_id="OTHER")], "another robot"),
    ([replace(_STORED, asset_id="")], "which robot"),
    # As a Classic favorite, whose map is under the older key.
    ([replace(_STORED, map_id=None)], "not their map"),
    ([replace(_STORED, regions=None, id_multipolys=[{}])], "names a place"),
    ([replace(_STORED, regions=None, spot_geometry={"type": "Point"})], "names a place"),
    ([replace(_STORED, regions=[None])], "form that cannot be sent"),
    ([replace(_STORED, regions={"region_id": "11"})], "form that cannot be sent"),
    ([replace(_STORED, regions=[])], "form that cannot be sent"),
])
async def test_run_favorite_sends_nothing_it_is_not_sure_of(
    fake: _Robot, commands: list[RoutineCommand], says: str
) -> None:
    with pytest.raises(InvalidArgumentError, match=says):
        await fake.robot.run_favorite(replace(_FAVORITE, command_defs=commands))

    assert fake.commands == []


@pytest.mark.asyncio
async def test_a_deleted_favorite_is_not_sent(fake: _Robot) -> None:
    with pytest.raises(InvalidArgumentError, match="is deleted"):
        await fake.robot.run_favorite(replace(_FAVORITE, is_deleted=True))

    assert fake.commands == []


@pytest.mark.asyncio
@pytest.mark.parametrize("regions", [None, []])
async def test_a_favorite_for_the_whole_house_is_sent(
    fake: _Robot, regions: list[Any] | None
) -> None:
    everything = replace(_STORED, regions=regions, map_id=None, clean_all=True)

    await fake.robot.run_favorite(replace(_FAVORITE, command_defs=[everything]))

    assert [one["select_all"] for one in fake.commands] == [True]


@pytest.mark.asyncio
async def test_half_a_favorite_is_not_sent(fake: _Robot) -> None:
    favorite = PrimeRestClient._favorite_from_json({
        "name": "Evening", "commanddefs": [_STORED.to_json(), "{not json"]})

    assert (len(favorite.command_defs), favorite.unreadable_commands) == (1, 1)
    with pytest.raises(InvalidArgumentError, match="could not be read"):
        await fake.robot.run_favorite(favorite)


@pytest.mark.asyncio
async def test_what_is_no_room_of_a_map_is_an_error(fake: _Robot) -> None:
    _account_has(fake, _home())

    with pytest.raises(InvalidArgumentError, match="not a int"):
        await fake.robot.clean_rooms([11])  # type: ignore[list-item]


@pytest.mark.asyncio
async def test_an_error_of_a_command_names_the_call(fake: _Robot) -> None:
    _account_has(fake, _home())

    with pytest.raises(CommandError, match=r"^clean_rooms\(\) was sent"):
        await fake.robot.clean_rooms(["Kitchen"], wait=0.02)
    with pytest.raises(CommandError, match=r"^run_favorite\(\) was sent"):
        await fake.robot.run_favorite(_FAVORITE, wait=0.02)


# --- settings -------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("wait", ["30", True, -1, float("nan"), timedelta(seconds=30)])
async def test_a_wait_that_is_no_time_sends_nothing(fake: _Robot, wait: Any) -> None:
    """The command went out, and the error came after it."""
    for call in (
        fake.robot.start, functools.partial(fake.robot.run_favorite, _FAVORITE),
        functools.partial(fake.robot.change_settings, child_lock=True),
    ):
        with pytest.raises(InvalidArgumentError, match="wait takes seconds, such as wait=30"):
            await call(wait=wait)

    assert (fake.commands, fake.written) == ([], [])


@pytest.mark.asyncio
async def test_change_settings_sends_the_keys_of_the_wire_together(fake: _Robot) -> None:
    answer = await fake.robot.change_settings(
        child_lock=True, pad_drying_hours=3, mop_wetness="moderate", suction_power="low", scrub=True,
        pad_washing="by_area", pad_washing_square_feet=80, bin_emptying="by_area",
        bin_emptying_square_feet=150)

    assert answer is None
    assert fake.written == [{
        "childLock": True, "padDryDur": 3, "padWetness.padPlate": 2, "suctionLevel": 1, "swScrub": 1,
        "pwReturn": 2, "pwAreaInterval": 8, "autoevacFreq": 15}]
    assert fake.written_to == {f"$aws/things/{BLID}/shadow/name/rw-settings/update"}


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "value", "key"), [
    ("audio_volume", 0, "audio.volume"),
    ("audio_volume", 100, "audio.volume"),
    ("pad_drying_hours", 12, "padDryDur"),  # recorded; the app offers 6 at most
    ("timezone", "America/Argentina/Buenos_Aires", "timezone"),
    ("timezone", "Etc/GMT+3", "timezone"),
])
async def test_a_value_at_the_edge_goes_out(
    fake: _Robot, name: str, value: Any, key: str
) -> None:
    await fake.robot.change_settings(**{name: value})

    assert fake.written == [{key: value}]


@pytest.mark.asyncio
async def test_passes_and_suction_go_out_as_two_keys_each(fake: _Robot) -> None:
    settings = await fake.robot.change_settings(passes="two", suction_mode="high", wait=2)

    assert fake.written == [
        {"noAutoPasses": True, "twoPass": True, "carpetBoost": False, "vacHigh": True}]
    assert settings is not None
    assert (settings.passes, settings.suction_mode) == ("two", "high")


@pytest.mark.asyncio
async def test_with_wait_change_settings_ends_when_the_robot_reports_all(fake: _Robot) -> None:
    settings = await fake.robot.change_settings(child_lock=True, eco_charge=False, wait=2)

    assert settings is not None
    assert (settings.child_lock, settings.eco_charge) == (True, False)
    assert fake.written_to == {f"$aws/things/{BLID}/shadow/name/rw-settings/update"}


@pytest.mark.asyncio
async def test_with_wait_a_new_pad_wetness_is_seen_in_what_the_robot_reports(
    fake: _Robot
) -> None:
    """A robot reports it as one object; the write names the part that changes."""
    fake.settings = {"padWetness": {"padPlate": 2}}
    settings = await fake.robot.change_settings(
        pad_wetness=PadWetnessParam(pad_plate=2), wait=0.05)

    assert settings is not None and settings.pad_wetness is not None
    assert settings.pad_wetness.pad_plate == 2


@pytest.mark.asyncio
async def test_a_setting_the_robot_does_not_report_is_an_error(fake: _Robot) -> None:
    fake.keeps_settings = False

    with pytest.raises(CommandError, match="within 0.05 s: child_lock, pad_wetness") as caught:
        await fake.robot.change_settings(
            child_lock=True, pad_wetness=PadWetnessParam(pad_plate=2), wait=0.05)

    assert caught.value.reason is ErrorReason.ROBOT_DID_NOT_REACT


@pytest.mark.asyncio
@pytest.mark.parametrize(("changes", "says"), [
    ({}, "No setting"),
    ({"childLock": True}, "'childLock' cannot be changed. These can: .*child_lock"),
    ({"child_lock": None}, "child_lock=None is no value"),
    ({"passes": "both"}, "passes takes 'auto', 'one' or 'two', not 'both'"),
    ({"mop_wetness": 2}, "takes 'damp', 'moderate' or 'wet', not 2"),
    ({"child_lock": "yes"}, "child_lock takes True or False, not 'yes'"),
    ({"child_lock": 1}, "takes True or False"),
    ({"suction_level": 3}, "'suction_level' cannot be changed; that is suction_power here"),
    ({"carpet_boost": True}, "'carpet_boost' cannot be changed; that is suction_mode here"),
    ({"audio_volume": 101}, "audio_volume takes 0 to 100, not 101"),
    ({"audio_volume": -1}, "audio_volume takes 0 to 100, not -1"),
    ({"pad_drying_hours": 0}, "pad_drying_hours takes 1 to 24, not 0"),
    ({"pad_washing_minutes": 61}, "pad_washing_minutes takes 1 to 60, not 61"),
    ({"timezone": "Berlin"}, "timezone takes a name such as 'Europe/Berlin', not 'Berlin'"),
    ({"suction_power": 3}, "suction_power takes 'low', 'medium', 'high' or 'turbo', not 3"),
    ({"scrub": 1}, "scrub takes True or False, not 1"),
    ({"pad_drying_hours": "3"}, "pad_drying_hours takes a whole number"),
    ({"pad_drying_hours": True}, "pad_drying_hours takes a whole number"),
    # 4 on the wire is every return to the dock, not 40 square feet.
    ({"bin_emptying_square_feet": 40}, "steps of 10, from 100 on; not 40"),
    ({"bin_emptying_square_feet": 155}, "steps of 10"),
    ({"pad_washing_square_feet": 8}, "steps of 10, from 10 on; not 8"),
    ({"bin_emptying": "by_area"}, "needs bin_emptying_square_feet"),
    ({"bin_emptying": "every_mission", "bin_emptying_square_feet": 150}, "replace each other"),
    ({"name": 5}, "name takes a text"),
    ({"pad_wetness": PadWetnessParam(disposable=1, pad_plate=1)}, "pad_plate"),
])
async def test_change_settings_sends_nothing_it_does_not_know(
    fake: _Robot, changes: dict[str, Any], says: str
) -> None:
    with pytest.raises(InvalidArgumentError, match=says):
        await fake.robot.change_settings(**changes)

    assert fake.written == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("changes", "says"), [
    ({"child_lock": True, "schedules_on_hold": True}, "ignores schedules_on_hold"),
    ({"stop_when_bin_full": True}, "stop_when_bin_full is a setting of Classic robots"),
])
async def test_a_setting_of_the_other_kind_is_not_supported(
    fake: _Robot, changes: dict[str, Any], says: str
) -> None:
    with pytest.raises(NotSupportedError, match=says):
        await fake.robot.change_settings(**changes)

    assert fake.written == []


_SAMPLES: dict[str, list[Any]] = {
    "name": ["x"], "timezone": ["Europe/Berlin"], "mop_wetness": [*MopWetness], "pad_wetness": [PadWetnessParam(pad_plate=3)],
    "bin_emptying_square_feet": [100, 150], "pad_washing_square_feet": [60, 200],
}


@pytest.mark.parametrize("name", sorted(PrimeSettingsChanges.__annotations__))
def test_each_setting_is_read_where_it_is_written(name: str) -> None:
    """Two tables that have to agree: with another key the change would never be seen."""
    samples = _SAMPLES.get(name) or [*SETTING_CHOICES.get(name, {})] or (
        [1] if get_type_hints(PrimeSettingsChanges)[name] is int else [True, False])
    for sample in samples:
        reported: dict[str, Any] = {}
        for key, value in _commands.settings_to_wire({name: sample}).items():
            outer, _, inner = key.partition(".")
            reported[outer] = {inner: value} if inner else value

        assert getattr(RobotSettings.from_json(reported), name) == sample


@pytest.mark.parametrize(("sent", "name", "read"), [
    ({"autoevacFreq": 15}, "bin_emptying", "by_area"),
    ({"autoevacFreq": 4}, "bin_emptying_square_feet", None),
    ({"autoevacFreq": 3}, "bin_emptying", 3),
    ({"pwReturn": 103}, "pad_washing", 103),
    ({"suctionLevel": 0}, "suction_power", 0),
    ({}, "suction_power", None), ({}, "pad_washing_square_feet", None),
    ({}, "pad_washing_allowed", None), ({"padDryAllowed": 0}, "pad_drying_allowed", False),
    ({"swScrub": 2}, "scrub", 2), ({}, "scrub", None),
    # Reported: an m6, an Essential. SYNTHETIC: two pads that differ, one pad alone, a strange
    # number, and the Braava that reports a plate beside its pads.
    ({"padWetness": {"disposable": 2, "reusable": 2}}, "mop_wetness", "moderate"),
    ({"padWetness": {"padPlate": 3}}, "mop_wetness", "wet"),
    ({"padWetness": {"disposable": 1, "reusable": 2}}, "mop_wetness", None),
    ({"padWetness": {"disposable": 1}}, "mop_wetness", "damp"),
    ({"padWetness": {"reusable": 1, "disposable": 1, "padPlate": 3}}, "mop_wetness", "damp"),
    ({"padWetness": {"padPlate": 0}}, "mop_wetness", 0), ({}, "mop_wetness", None),
])
def test_what_is_no_choice_stays_as_it_was_sent(
    sent: dict[str, Any], name: str, read: object
) -> None:
    assert getattr(RobotSettings.from_json(sent), name) == read


@pytest.mark.parametrize(("phase", "cycle", "activity"), [
    ("run", "clean", "cleaning"), ("room", "clean", "cleaning"), ("zone", "clean", "cleaning"),
    ("pause", "clean", "paused"), ("stop", "clean", "paused"), ("stop", "none", "stopped"),
    ("hmUsrDock", "clean", "returning"), ("hmUsrDock", "none", "docked"),
    ("hmPostMsn", "clean", "returning"),
    ("hmMidMsn", "clean", "returning"), ("charge", "none", "docked"),
    ("charge", "clean", "recharging"), ("evac", "clean", "emptying_bin"),
    ("padWash", "clean", "washing_pad"), ("padDry", "none", "drying_pad"),
    ("refill", "clean", "refilling_tank"), ("stuck", "clean", "stuck"), ("new", "clean", None),
])
def test_what_each_phase_means(phase: str, cycle: str, activity: str | None) -> None:
    """The phases seen on robots, in docs/protocol/missions.md."""
    state = RobotState.from_json({"cleanMissionStatus": {"phase": phase, "cycle": cycle}})

    assert state.activity == activity
