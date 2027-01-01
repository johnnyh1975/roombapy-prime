"""Tests for verify_virtual_wall_write.py: what it sends, and that the map ends as it began."""

from __future__ import annotations

import asyncio

import io
import json
import os
import signal
import tarfile
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from roombapy_prime.rest_client import RestClientError, RestServerError
from roombapy_prime_tools import _stop
from roombapy_prime_tools.verify_virtual_wall_write import _fetch_current_walls


def _make_bundle_bytes(policy_zones: dict) -> bytes:
    """Builds a real, valid tar.gz bundle containing just a
    policyZones.json entry -- matching parse_map_bundle()'s own
    real extraction logic, not a mock of it."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        data = json.dumps(policy_zones).encode("utf-8")
        info = tarfile.TarInfo(name="policyZones.json")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.mark.asyncio
async def test_fetch_current_walls_full_pipeline_with_mocked_bundle_download():
    """Exercises the REAL parse_map_bundle() + PolicyZoneFeature +
    policy_zones_to_virtual_walls() pipeline end to end, only mocking
    the network-facing robot calls -- not the parsing/categorization
    logic itself, which is the actual thing this script depends on
    being correct."""
    policy_zones = {
        "features": [
            {
                "id": "kz1",
                "geometry": {"type": "Polygon", "coordinates": [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]]},
                "properties": {"type": "KeepOutZone"},
            },
            {
                "id": "vw1",
                "geometry": {"type": "LineString", "coordinates": [[2.0, 2.0], [3.0, 3.0]]},
                "properties": {"type": "KeepOutZone"},
            },
        ]
    }
    robot = MagicMock()
    robot.get_map_geojson_link = AsyncMock(return_value={"map_url": "https://example.invalid/bundle.tar.gz"})
    robot.download_map_bundle = AsyncMock(return_value=_make_bundle_bytes(policy_zones))

    features, walls = await _fetch_current_walls(robot, "MAP1", "V1")

    assert len(features) == 2
    assert len(walls) == 2
    robot.get_map_geojson_link.assert_awaited_once_with("MAP1", "V1")
    robot.download_map_bundle.assert_awaited_once_with("https://example.invalid/bundle.tar.gz")


@pytest.mark.asyncio
async def test_fetch_current_walls_returns_empty_when_no_policy_zones_in_bundle():
    """A map with no policyZones file at all (never configured any
    zones/walls) must return empty lists, not raise."""
    robot = MagicMock()
    robot.get_map_geojson_link = AsyncMock(return_value={"map_url": "https://example.invalid/bundle.tar.gz"})

    # A genuinely empty/invalid archive -- parse_map_bundle() itself
    # is expected to handle this gracefully (returns {}), not this
    # function's own responsibility to special-case.
    empty_buf = io.BytesIO()
    with tarfile.open(fileobj=empty_buf, mode="w:gz"):
        pass
    robot.download_map_bundle = AsyncMock(return_value=empty_buf.getvalue())

    features, walls = await _fetch_current_walls(robot, "MAP1", "V1")

    assert features == []
    assert walls == []


class TestStaleMapVersionIsDetected:
    """FIELD CASE (DaRealGuGu). He restarted his robot between tests,
    which re-versioned the map, then ran with the older version id and
    got "No policyZones.geojson data found".

    That result is ambiguous in the worst way: it reads as "you have no
    keep-out zones" when it might equally mean "we looked in a version
    that no longer exists". Neither he nor we could tell which, and the
    script said nothing about the difference.

    Map re-versioning on restart is confirmed behaviour now, not a
    theory -- his observation is what confirmed it."""

    def _robot(self, active_version):
        robot = AsyncMock()
        robot.get_active_map_versions.return_value = [{
            "p2map_id": "MAP1",
            "active_p2mapv_id": active_version,
        }]
        return robot

    def _check(self, robot, passed_version):
        from roombapy_prime_tools.diagnostics import Report
        from roombapy_prime_tools.verify_virtual_wall_write import warn_if_map_version_is_stale

        report = Report()
        fresh = asyncio.run(warn_if_map_version_is_stale(robot, "MAP1", passed_version, report))
        return fresh, report.results[-1]

    def test_a_current_version_passes(self):
        fresh, entry = self._check(self._robot("260725T140000.000"), "260725T140000.000")

        assert fresh is True
        assert entry.status == "OK"

    def test_a_stale_version_is_flagged_with_the_correct_one(self):
        """His real values: the id he passed, and a newer one after the
        restart."""
        fresh, entry = self._check(self._robot("260725T180000.000"), "260725T101729.167")

        assert fresh is False
        assert entry.status == "FAILED"
        assert "260725T180000.000" in entry.detail, "must name the version to use instead"

    def test_an_unreadable_map_list_does_not_block_the_run(self):
        """The answer is "unknown": a list that is only read goes on, one that is sent does not."""
        robot = AsyncMock()
        robot.get_active_map_versions.side_effect = RuntimeError("network")

        fresh, entry = self._check(robot, "anything")

        assert fresh is None
        assert entry.status == "SKIPPED"

    def test_a_map_the_robot_does_not_list_is_skipped_rather_than_failed(self):
        fresh, entry = self._check(self._robot("V1"), "V1")
        assert fresh is True

        robot = AsyncMock()
        robot.get_active_map_versions.return_value = [{"p2map_id": "OTHER", "active_p2mapv_id": "V9"}]
        fresh, entry = self._check(robot, "V1")

        assert fresh is None
        assert entry.status == "SKIPPED"


def _walls_and_robot(count: int, shrink_after_first_read: bool = False):
    """A robot whose map holds `count` walls, recording every edit.

    `shrink_after_first_read` makes the SECOND and later reads return
    one wall fewer -- what a real robot does once the drop has landed.
    Without it a re-read and the captured original look identical and a
    test claiming to tell them apart proves nothing.
    """
    policy_zones = {
        "features": [
            {
                "id": f"kz{i}",
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[float(i), 0.0], [float(i) + 1, 0.0],
                                     [float(i) + 1, 1.0], [float(i), 1.0]]],
                },
                "properties": {"type": "KeepOutZone"},
            }
            for i in range(count)
        ]
    }
    robot = MagicMock()
    robot.get_map_geojson_link = AsyncMock(
        return_value={"map_url": "https://example.invalid/bundle.tar.gz"}
    )
    shrunk = {"features": policy_zones["features"][1:]}
    reads = {"n": 0}

    async def _download(*_a, **_k):
        reads["n"] += 1
        if shrink_after_first_read and reads["n"] > 1:
            return _make_bundle_bytes(shrunk)
        return _make_bundle_bytes(policy_zones)

    robot.download_map_bundle = AsyncMock(side_effect=_download)
    robot.edit_map = AsyncMock(return_value={"status": "success"})
    robot.get_active_map_versions = AsyncMock(
        return_value=[{"p2map_id": "MAP1", "active_p2mapv_id": "V1"}]
    )
    return robot


def _run(step, robot, *arguments, answer=True, yes=None):
    """Runs one step and gives the report. The robot and the user are the only fakes."""
    from unittest.mock import patch

    from roombapy_prime_tools import verify_virtual_wall_write as mod
    from roombapy_prime_tools.diagnostics import Report

    report = Report()

    class _Ctx:
        async def __aenter__(self):
            return robot, report

        async def __aexit__(self, *exc):
            return False

    with patch.object(mod, "connected_robot", lambda *a, **k: _Ctx()), \
         patch.object(mod, "yes", yes or AsyncMock(return_value=answer)):
        asyncio.run(getattr(mod, step)("u", "p", "DE", "BLID", "MAP1", "V1", *arguments))
    return {r.name: r.status for r in report.results}


def _sent(robot):
    return [c.args[1].walls for c in robot.edit_map.await_args_list]


def _run_drop(robot, index=0):
    return _run("send_drop_one_wall", robot, index)


class TestSendUnchanged:
    def test_the_whole_list_is_sent_as_it_was_read(self):
        robot = _walls_and_robot(3)
        _run("send_update_unchanged", robot)
        (walls,) = _sent(robot)
        assert [w.wall_id for w in walls] == ["kz0", "kz1", "kz2"]

    def test_only_first_wall_sends_one(self):
        """The message shown and sent, not only a list in between."""
        robot = _walls_and_robot(3)
        _run("send_update_unchanged", robot, True)
        (walls,) = _sent(robot)
        assert [w.wall_id for w in walls] == ["kz0"]

    def test_a_refused_form_is_followed_by_the_next(self):
        robot = _walls_and_robot(1)
        robot.edit_map.side_effect = [RuntimeError("HTTP 500"), {"status": "success"}]
        report = _run("send_update_unchanged", robot)
        assert [c.kwargs["response_type"] for c in robot.edit_map.await_args_list] == [None, "link"]
        assert list(report.values())[-2:] == ["FAILED", "OK"]


@pytest.mark.parametrize(("step", "arguments"), [
    ("send_update_unchanged", ()), ("send_drop_one_wall", (0,)), ("send_move_one_wall", (0, None)),
])
def test_a_no_sends_nothing(step, arguments):
    robot = _walls_and_robot(3)
    _run(step, robot, *arguments, answer=False)
    assert _sent(robot) == []


@pytest.mark.parametrize(("step", "arguments"), [
    ("send_update_unchanged", ()), ("send_drop_one_wall", (0,)), ("send_move_one_wall", (0, None)),
])
def test_an_old_map_version_is_not_sent_back(step, arguments):
    """Its list replaces the current one, so a zone drawn since would be deleted."""
    robot = _walls_and_robot(3)
    robot.get_active_map_versions.return_value = [{"p2map_id": "MAP1", "active_p2mapv_id": "V2"}]
    report = _run(step, robot, *arguments)
    assert _sent(robot) == []
    assert report["Map version freshness"] == "FAILED"


@pytest.mark.parametrize(("step", "arguments"), [
    ("send_drop_one_wall", (0,)), ("send_move_one_wall", (0, None)),
])
class TestTheMapIsPutBack:
    @pytest.mark.parametrize("answer", [
        RestClientError("HTTP 400", 400), {"code": 3, "message": "overlap"},
    ], ids=["HTTP 400", "HTTP 200 with an error"])
    def test_a_refused_change_needs_no_restore(self, step, arguments, answer):
        robot = _walls_and_robot(3)
        robot.edit_map.side_effect = [answer]
        report = _run(step, robot, *arguments)
        assert len(_sent(robot)) == 1 and "FAILED" in report.values()

    @pytest.mark.parametrize("error", [TimeoutError(), RestServerError("HTTP 504", 504)], ids=repr)
    def test_without_an_answer_the_map_is_put_back(self, step, arguments, error):
        """The server may have made the change all the same."""
        robot = _walls_and_robot(3)
        robot.edit_map.side_effect = [error, {"status": "success"}]
        assert _run(step, robot, *arguments)["Restore"] == "OK"
        assert len(_sent(robot)[1]) == 3

    def test_an_empty_answer_still_means_changed(self, step, arguments):
        robot = _walls_and_robot(3)
        robot.edit_map.return_value = None
        _run(step, robot, *arguments)
        assert len(_sent(robot)) == 2

    def test_a_failed_restore_is_said_loudly(self, step, arguments, capsys):
        robot = _walls_and_robot(3)
        robot.edit_map.side_effect = [{"status": "success"}, RuntimeError("HTTP 500")]
        assert _run(step, robot, *arguments)["Restore"] == "FAILED"
        assert "***" in capsys.readouterr().out.split("Restoring")[1]


@pytest.mark.parametrize("change", ["unknown zone", "map not listed", "list fails"])
@pytest.mark.parametrize(("step", "arguments"), [
    ("send_update_unchanged", ()), ("send_drop_one_wall", (0,)), ("send_move_one_wall", (0, None)),
])
def test_what_could_delete_a_zone_is_not_sent(step, arguments, change):
    robot = _walls_and_robot(3)
    if change == "map not listed":
        robot.get_active_map_versions.return_value = []
    elif change == "list fails":
        robot.get_active_map_versions.side_effect = RuntimeError("HTTP 500")
    else:
        zone = {"type": "Polygon", "coordinates": [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0]]]}
        robot.download_map_bundle = AsyncMock(return_value=_make_bundle_bytes({"features": [
            {"id": str(n), "geometry": zone, "properties": {"type": kind}}
            for n, kind in enumerate(["KeepOutZone", "KeepOutZone", "BrandNewZone"])
        ]}))
    _run(step, robot, *arguments)
    assert _sent(robot) == []


def test_ctrl_c_while_looking_moves_the_zone_back_first():
    robot = _walls_and_robot(2)
    yes = AsyncMock(side_effect=[True, asyncio.CancelledError()])

    assert _run("send_move_one_wall", robot, 0, None, yes=yes)["Restore"] == "OK"
    assert len(_sent(robot)) == 2


@pytest.fixture
def _ctrl_c():
    # A run in the background of a shell starts with Ctrl+C ignored, and so it stays then.
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    yield
    signal.signal(signal.SIGINT, before)


@pytest.mark.usefixtures("_ctrl_c")
@pytest.mark.parametrize(("number", "times"), [(signal.SIGINT, 3), (signal.SIGTERM, 1)])
def test_signals_do_not_leave_a_zone_moved(number, times):
    """Real ones, while the first change is on its way and while it is put back."""
    robot = _walls_and_robot(2)

    async def edit_map(*_args, **_options):
        if robot.edit_map.call_count == 1:
            for nth in range(1, times + 1):
                asyncio.get_running_loop().call_later(0.1 * nth, os.kill, os.getpid(), number)
        await asyncio.sleep(0.2)
        return {"status": "success", "p2mapv_id": "V2"}

    robot.edit_map.side_effect = edit_map
    with patch("builtins.input", return_value="y"):
        report = _run("send_move_one_wall", robot, 0, None, yes=_stop.yes)

    assert report["Restore"] == "OK"
    moved, back = _sent(robot)
    assert moved[0] != back[0] and moved[1] == back[1]


@pytest.mark.usefixtures("_ctrl_c")
def test_after_ctrl_c_no_other_form_is_sent():
    robot = _walls_and_robot(1)

    async def edit_map(*_args, **_options):
        os.kill(os.getpid(), signal.SIGINT)
        await asyncio.sleep(0.1)
        raise RuntimeError("HTTP 500")

    robot.edit_map.side_effect = edit_map
    _run("send_update_unchanged", robot)

    assert len(_sent(robot)) == 1


@pytest.mark.asyncio
async def test_ctrl_c_while_sending_waits_for_the_answer():
    from roombapy_prime_tools._map_edit import send_edit

    answered = asyncio.Event()

    async def edit_map(*_args, **_options):
        await answered.wait()
        return {"status": "success", "p2mapv_id": "V2"}

    task = asyncio.create_task(send_edit(MagicMock(edit_map=edit_map), "MAP1", None))
    await asyncio.sleep(0)
    task.cancel()
    await asyncio.sleep(0)
    answered.set()
    assert (await task).new_version == "V2"


def test_the_moved_zone_goes_back_to_where_it_was():
    robot = _walls_and_robot(2)
    _run("send_move_one_wall", robot, 1, None)
    moved, restored = _sent(robot)
    assert moved[0] == restored[0], "the other zone stays where it is"
    assert moved[1].polygon.coordinates[0][0] == (1.25, 0.25)
    assert restored[1].polygon.coordinates[0][0] == (1.0, 0.0)


def test_a_single_wall_map_is_refused_rather_than_emptied():
    """Dropping the only entry sends an empty list -- a different
    question, and one whose answer would be indistinguishable from
    this one's."""
    robot = _walls_and_robot(1)
    _run_drop(robot)
    assert robot.edit_map.await_count == 0, (
        "a one-wall map must send nothing at all"
    )


def test_the_original_list_is_restored_after_the_drop():
    robot = _walls_and_robot(3)
    _run_drop(robot, index=1)

    assert robot.edit_map.await_count == 2, "expected a drop and a restore"
    dropped, restored = (c.args[1] for c in robot.edit_map.await_args_list)
    assert len(dropped.walls) == 2, "the drop must send one wall fewer"
    assert len(restored.walls) == 3, "the restore must send the original list"


def test_the_restore_carries_the_original_entries_not_a_re_read():
    """The restore is built from the list captured BEFORE the change.

    The robot here shrinks after the first read, exactly as a real one
    does once the drop lands -- so a restore built from a re-read would
    send two walls and put nothing back. The first version of this test
    used a robot that returned the same three walls on every read, which
    made both implementations look identical: it passed against the bug
    it was written to catch."""
    robot = _walls_and_robot(3, shrink_after_first_read=True)
    _run_drop(robot, index=0)

    _, restored = (c.args[1] for c in robot.edit_map.await_args_list)
    assert len(restored.walls) == 3, (
        "the restore must send all three original walls, not what the map "
        "reported after the drop"
    )


def test_an_out_of_range_index_sends_nothing():
    robot = _walls_and_robot(2)
    _run_drop(robot, index=9)
    assert robot.edit_map.await_count == 0


# ---------------------------------------------------------------------
# Stage 2b -- --move-one-wall
#
# shift_wall() is pure arithmetic and therefore the one part of this
# script that CAN be fully tested. It is also the part where a mistake
# is invisible in the field: a zone that moves the wrong way, or by the
# wrong amount, still looks like "it moved", and the run would report a
# confirmed coordinate system that is wrong.
# ---------------------------------------------------------------------

def test_a_polygon_moves_by_exactly_the_delta():
    from roombapy_prime.models.geometry import Polygon
    from roombapy_prime.models.map_editing import VirtualWallRectangleV1
    from roombapy_prime_tools.verify_virtual_wall_write import shift_wall

    wall = VirtualWallRectangleV1(
        wall_id="kz1",
        polygon=Polygon(coordinates=[[(0.0, 0.0), (2.0, 0.0), (2.0, 1.0), (0.0, 1.0)]]),
    )
    moved = shift_wall(wall, 0.5, -0.25)

    assert moved.polygon.coordinates == [
        [(0.5, -0.25), (2.5, -0.25), (2.5, 0.75), (0.5, 0.75)]
    ]
    assert moved.wall_id == "kz1", "moving must not change identity"


def test_the_original_wall_is_not_mutated():
    """The restore resends the originals. If shift_wall() edited them in
    place, the restore would put back the MOVED zone and the map would
    never return to where it started -- while every count check still
    passed."""
    from roombapy_prime.models.geometry import Polygon
    from roombapy_prime.models.map_editing import VirtualWallRectangleV1
    from roombapy_prime_tools.verify_virtual_wall_write import shift_wall

    wall = VirtualWallRectangleV1(
        wall_id="kz1",
        polygon=Polygon(coordinates=[[(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]]),
    )
    before = list(wall.polygon.coordinates[0])
    shift_wall(wall, 10.0, 10.0)

    assert wall.polygon.coordinates[0] == before


def test_a_wall_with_no_recognised_geometry_field_raises():
    """Returning the wall unchanged would send a "move" that moves
    nothing -- indistinguishable from a robot that ignored the edit, and
    it would be recorded as a confirmed negative.

    The first version of this test used a class carrying `polygon =
    object()`, which reaches the INNER type check and raises there. It
    passed while the fallback below was replaced with `return wall`:
    right assertion, wrong code path. A wall with no geometry attribute
    at all is what actually exercises it."""
    from roombapy_prime_tools.verify_virtual_wall_write import shift_wall

    class _NoGeometry:
        wall_id = "x"

    with pytest.raises(TypeError):
        shift_wall(_NoGeometry(), 1.0, 1.0)


def test_an_unmovable_geometry_type_also_raises():
    """The inner check, kept separately now that the two are known to be
    different paths."""
    from roombapy_prime_tools.verify_virtual_wall_write import shift_wall

    class _Odd:
        polygon = object()

    with pytest.raises(TypeError):
        shift_wall(_Odd(), 1.0, 1.0)


def test_the_default_delta_is_a_quarter_of_the_zone():
    from roombapy_prime.models.geometry import Polygon
    from roombapy_prime.models.map_editing import VirtualWallRectangleV1
    from roombapy_prime_tools.verify_virtual_wall_write import wall_extent

    wall = VirtualWallRectangleV1(
        wall_id="kz1",
        polygon=Polygon(coordinates=[[(0.0, 0.0), (4.0, 0.0), (4.0, 1.0), (0.0, 1.0)]]),
    )
    assert wall_extent(wall) == 4.0


# ---------------------------------------------------------------------
# Verification must read the version the edit PRODUCED.
#
# Every accepted edit mints a new p2mapv_id and returns it. The id from
# the command line still points at the map as it was before, so
# re-reading that one reports "unchanged" whatever happened -- a check
# that cannot fail and cannot pass.
#
# It fired on the first real run (@chairstacker, issue #89): the script
# printed "ACCEPTED BUT NOT STORED" while he watched the zone vanish
# from the app and come back. The removal had worked.
# ---------------------------------------------------------------------

def test_the_verify_read_uses_the_returned_version():
    robot = _walls_and_robot(3)
    robot.edit_map = AsyncMock(return_value={"status": "success", "p2mapv_id": "NEW-VERSION"})
    _run_drop(robot)
    versions = [c.args[1] for c in robot.get_map_geojson_link.await_args_list]
    assert versions[:2] == ["V1", "NEW-VERSION"]


def test_without_a_new_version_the_restore_is_not_called_verified():
    """The version from the command line holds all zones, whatever the restore did."""
    robot = _walls_and_robot(3)
    assert _run_drop(robot)["Verify restore"] == "SKIPPED"


def test_a_doorway_threshold_does_not_shift_the_kinds_in_the_list(capsys):
    """It is not sent, so the zones after it must not get the kind of their neighbour."""
    robot = _walls_and_robot(1)
    zone = {"type": "Polygon", "coordinates": [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0]]]}
    robot.download_map_bundle = AsyncMock(return_value=_make_bundle_bytes({"features": [
        {"id": "door", "geometry": zone, "properties": {"type": "Threshold"}},
        {"id": "mop", "geometry": zone, "properties": {"type": "NoMopZone"}},
    ]}))
    robot.get_active_map_versions = AsyncMock(return_value=[])
    _run("list_walls", robot)
    door, mop = [line for line in capsys.readouterr().out.splitlines() if "zone_type=" in line]
    assert "threshold" in door and mop.endswith("VirtualWallNoMopZoneV1")
