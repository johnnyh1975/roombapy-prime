"""Flow-control tests for the remaining scripts.

Same principle throughout: these do not check that a payload is built
correctly -- the builders have their own tests -- they check the points
where a script decides NOT to act. Those are the decisions that protect
someone's real robot and real map, and they were the least-covered lines
in the package.

Signatures here were read from the source rather than assumed. Twice in
this project a test was written against an imagined interface and failed
for that reason alone; looking is cheaper than guessing.
"""

from __future__ import annotations

import asyncio
import contextlib
from unittest.mock import AsyncMock, patch

from roombapy_prime_tools.diagnostics import Report


@contextlib.asynccontextmanager
async def _connection(robot, report):
    yield robot, report


def _run(module, func_name, robot, *args, confirm_answer=True, **kwargs):
    report = Report()
    with patch.object(module, "connected_robot", lambda *a, **k: _connection(robot, report)), \
         patch.object(module, "yes", AsyncMock(return_value=confirm_answer)):
        asyncio.run(getattr(module, func_name)("u", "p", "US", "BLID", *args, **kwargs))
    return report


class TestVirtualWallWriteRefusals:
    """Keep-out zones and virtual walls exist to stop a robot entering
    somewhere. Corrupting that list has physical consequences."""

    def _robot(self, features=None):
        robot = AsyncMock()
        robot.get_map_geojson_link.return_value = "https://example.invalid/bundle"
        robot.get_active_map_versions.return_value = []
        return robot

    def test_listing_maps_never_writes(self):
        from roombapy_prime_tools import verify_virtual_wall_write as mod

        robot = self._robot()

        _run(mod, "list_maps", robot)

        robot.edit_map.assert_not_awaited()

    def test_declined_confirmation_writes_nothing(self):
        from roombapy_prime_tools import verify_virtual_wall_write as mod

        robot = self._robot()

        with contextlib.suppress(Exception):
            _run(mod, "send_update_unchanged", robot, "MAP", "VER", confirm_answer=False)

        robot.edit_map.assert_not_awaited()


