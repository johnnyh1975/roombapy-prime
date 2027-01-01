"""The zone-naming tool.

Renaming a zone is `SetPermanentAreasV1` carrying every zone on the
map, with one name changed -- there is no rename command. APK 3.0.0:
`updateCleanZones` reads `zone, id, name, geometry` per item, keeps
what is in `retainIds` and deletes the rest.

Rooms take a different path entirely (`setRoomMetadata`), which is why
@chairstacker can rename rooms and not zones.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

# Loaded by path: two conftest files exist in this repo, so a plain
# `from conftest import` resolves to whichever pytest imported first,
# and `tools.tests.conftest` only works from the repo root.
import importlib.util as _ilu
from pathlib import Path as _P
_spec = _ilu.spec_from_file_location(
    "_bundle_conftest", _P(__file__).resolve().parent / "conftest.py"
)
_mod = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
_make_bundle = _mod.make_bundle_bytes


class _Zone(SimpleNamespace):
    pass


def _zones():
    return [
        _Zone(zone_id="100", name=None, geometry="G100"),
        _Zone(zone_id="101", name="Study", geometry="G101"),
        _Zone(zone_id="102", name=None, geometry="G102"),
    ]


@pytest.mark.asyncio
async def test_every_zone_is_resent_with_one_name_changed():
    """FULL REPLACE. Anything omitted is deleted, so the untouched
    zones have to go back exactly as they were."""
    from roombapy_prime_tools.name_clean_zone import _send_rename

    robot = SimpleNamespace(edit_map=AsyncMock(return_value={"ok": True}))
    zones = _zones()

    await _send_rename(robot, "MAP-1", zones, zones[0], "Office")

    (_p2map, command), _ = robot.edit_map.call_args
    sent = {a.area_id: a.name for a in command.areas}

    assert sent == {"100": "Office", "101": "Study", "102": ""}


@pytest.mark.asyncio
async def test_geometry_is_carried_unchanged():
    """Only the name differs. A zone resent with different geometry
    would move where the robot cleans."""
    from roombapy_prime_tools.name_clean_zone import _send_rename

    robot = SimpleNamespace(edit_map=AsyncMock(return_value={}))
    zones = _zones()

    await _send_rename(robot, "MAP-1", zones, zones[1], "Den")

    (_p2map, command), _ = robot.edit_map.call_args

    assert [a.geometry for a in command.areas] == ["G100", "G101", "G102"]


@pytest.mark.asyncio
async def test_an_unreadable_bundle_sends_nothing():
    """A partial list deletes the zones it does not carry, so failing
    to read the current set has to stop the operation."""
    from roombapy_prime_tools.name_clean_zone import _read_zones

    robot = SimpleNamespace(
        get_map_geojson_link=AsyncMock(side_effect=RuntimeError("nope"))
    )

    assert await _read_zones(robot, "MAP-1", "VER-1") is None


class TestABundleFileIsAFeatureCollection:
    """@chairstacker: "0 room feature(s) found across all map bundles"
    on a robot with seven named rooms.

    `_fetch_bundle_rooms` read `parsed["rooms"]` expecting a bare list
    and got the GeoJSON wrapper `{"type": ..., "features": [...]}`. The
    isinstance check failed and it moved on — silently, because
    `continue` looks exactly like an empty map.

    `borders` really is a bare feature; `rooms` and `cleanZones` are
    collections. Both shapes are accepted rather than assuming either.
    """

    @staticmethod
    def _rooms(parsed):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        from roombapy_prime_tools import verify_map_edit

        robot = SimpleNamespace(
            get_map_geojson_link=AsyncMock(return_value={"map_url": "http://x"}),
            download_map_bundle=AsyncMock(return_value=b""),
        )
        versions = [SimpleNamespace(p2map_id="MAP-1", active_p2mapv_id="v1")]

        with patch.object(
            verify_map_edit, "parse_map_bundle", return_value=parsed
        ):
            return asyncio.run(
                verify_map_edit._fetch_bundle_rooms(robot, versions)
            )

    def test_a_feature_collection_is_read(self):
        rooms = self._rooms(
            {"rooms": {"type": "FeatureCollection", "features": [
                {"properties": {"id": "15", "name": "Room 1"}},
            ]}}
        )

        assert len(rooms) == 1

    def test_a_bare_list_still_works(self):
        rooms = self._rooms(
            {"rooms": [{"properties": {"id": "15", "name": "Room 1"}}]}
        )

        assert len(rooms) == 1

    def test_a_missing_rooms_file_is_survivable(self):
        assert self._rooms({}) == []


class TestExamplesUseRealNames:
    """A first draft of `error_handling.py` called `factory.login()` and
    `factory.create_robot()`. Neither exists — `PrimeFactory` has one
    method, `create_prime_robot`, and it is static.

    An example that does not run is worse than no example: it is the
    first thing a new user copies, and it fails in a way that looks like
    their mistake.
    """

    @staticmethod
    def _example_files():
        from pathlib import Path

        root = Path(__file__).resolve().parent.parent.parent
        return sorted((root / "examples").glob("*.py"))

    def test_every_example_parses(self):
        import ast

        for path in self._example_files():
            ast.parse(path.read_text(encoding="utf-8"))

    def test_every_imported_name_exists(self):
        import ast

        import roombapy_prime

        missing = []
        for path in self._example_files():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.ImportFrom)
                    and node.module == "roombapy_prime"
                ):
                    missing += [
                        f"{path.name}: {a.name}"
                        for a in node.names
                        if not hasattr(roombapy_prime, a.name)
                    ]

        assert not missing, f"examples import names that do not exist: {missing}"

    def test_every_robot_method_called_exists(self):
        """The wider version of the same check.

        Import names were covered; `robot.get_maps()` was not, and a
        draft of `maps.py` called exactly that. `PrimeRobot` has
        `get_map_metadata` and `get_active_map_versions`.
        """
        import re

        from roombapy_prime import ClassicSmartRobot, PrimeRobot

        missing = []
        for path in self._example_files():
            called = set(
                re.findall(r"robot\.(\w+)\(", path.read_text(encoding="utf-8"))
            )
            missing += [
                f"{path.name}: robot.{m}()"
                for m in sorted(called)
                if not any(hasattr(kind, m) for kind in (PrimeRobot, ClassicSmartRobot))
            ]

        assert not missing, f"examples call methods that do not exist: {missing}"

    def test_every_account_and_classic_client_call_exists(self):
        """The same check for the objects classic_cloud.py works with.
        The robot check above only knows PrimeRobot, so a misspelt
        `classic.get_pmap()` would have passed it."""
        import re

        from roombapy_prime.account import CloudAccount
        from roombapy_prime.rest_client import ClassicRestClient, PrimeRestClient

        missing = []
        for path in self._example_files():
            text = path.read_text(encoding="utf-8")
            for variable, cls in (
                ("account", CloudAccount), ("classic", ClassicRestClient), ("rest", PrimeRestClient),
            ):
                missing += [
                    f"{path.name}: {variable}.{m}()"
                    for m in sorted(set(re.findall(rf"\b{variable}\.(\w+)\(", text)))
                    if not hasattr(cls, m)
                ]

        assert not missing, f"examples call methods that do not exist: {missing}"

    def test_every_model_import_exists(self):
        import ast
        import importlib

        missing = []
        for path in self._example_files():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not (
                    isinstance(node, ast.ImportFrom)
                    and node.module
                    and node.module.startswith("roombapy_prime.")
                ):
                    continue
                mod = importlib.import_module(node.module)
                missing += [
                    f"{path.name}: {node.module}.{a.name}"
                    for a in node.names
                    if not hasattr(mod, a.name)
                ]

        assert not missing, f"examples import names that do not exist: {missing}"

    def test_no_example_or_tool_uses_the_deprecated_factory(self):
        """1.0 deprecates PrimeFactory; CloudAccount is the way in. This tool
        once called `factory.create_robot()`, which never existed."""
        import re
        from pathlib import Path

        root = Path(__file__).resolve().parents[2]
        users = [
            path.name
            for folder in (root / "examples", root / "tools" / "roombapy_prime_tools")
            for path in folder.glob("*.py")
            if re.search(r"PrimeFactory[(.]|import PrimeFactory", path.read_text(encoding="utf-8"))
        ]
        assert not users, users


class TestNoDirectUrlDependencies:
    """PyPI rejects any distribution with a direct-URL dependency, and
    rejects the entire upload with it:

        400 Can't have direct dependency: roombapy-prime-tools @
        git+https://github.com/...

    Both pyprojects carried one. They were correct while this lived only
    on GitHub — a bare name would have looked resolvable and failed —
    and they made the package unpublishable the moment it did not.

    Caught by a failed release run, which is the expensive way. Nothing
    was uploaded, so the version survived; a partial success would have
    burned it.
    """

    @staticmethod
    def _pyprojects():
        from pathlib import Path

        root = Path(__file__).resolve().parent.parent.parent
        return [root / "pyproject.toml", root / "tools" / "pyproject.toml"]

    def test_no_pyproject_declares_a_url_dependency(self):
        import re

        offenders = []
        for path in self._pyprojects():
            for line in path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if stripped.startswith("#") or "=" not in line and "@" not in line:
                    continue
                if re.search(r'"[^"]*@\s*(git\+|https?://)', line):
                    offenders.append(f"{path.name}: {stripped}")

        assert not offenders, (
            f"PyPI rejects direct-URL dependencies: {offenders}"
        )


class TestTheToolsReadmeMatchesTheTools:
    """`tools/README.md` still advertised `v0.3.0b10` — four releases
    behind — and listed twelve of the fourteen console commands.

    Both are the kind of drift nobody reports: the install line works
    (that tag exists), and a missing command is only missing to someone
    who already knows it should be there.
    """

    @staticmethod
    def _readme():
        from pathlib import Path

        return (
            Path(__file__).resolve().parent.parent / "README.md"
        ).read_text(encoding="utf-8")

    def test_every_console_command_is_documented(self):
        import tomllib
        from pathlib import Path

        pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
        with pyproject.open("rb") as handle:
            commands = set(tomllib.load(handle)["project"]["scripts"])

        readme = self._readme()
        # The table abbreviates the shared prefix as `…-`, so match on
        # the distinctive tail rather than the full name.
        missing = sorted(
            c for c in commands
            if c not in readme
            and c.split("roombapy-prime-")[-1] not in readme
        )

        assert not missing, f"undocumented console commands: {missing}"

    def test_the_install_line_does_not_pin_an_old_tag(self):
        """It reads `pip install roombapy-prime-tools` now. A git URL
        here would name a version, and a named version goes stale."""
        assert "git+https" not in self._readme()


class TestTheZonesAreReadFromARealBundle:
    """Before 1.0 `_read_zones` called `robot.parse_map_bundle`, which
    PrimeRobot has never had, so every run stopped before sending. Real
    bytes, read by the real parser."""

    _ZONE = {
        "type": "Feature", "id": "100",
        "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]},
        "properties": {"name": "Sofa"},
    }

    def _robot(self, files, link=None):
        return SimpleNamespace(
            get_map_geojson_link=AsyncMock(return_value=link or {"url": "https://example.com/b"}),
            download_map_bundle=AsyncMock(return_value=_make_bundle(files)),
        )

    @pytest.mark.asyncio
    async def test_clean_zones_come_back_with_id_name_and_geometry(self):
        from roombapy_prime_tools.name_clean_zone import _read_zones

        robot = self._robot({"cleanZones.json": {"type": "FeatureCollection", "features": [self._ZONE]}})

        zones = await _read_zones(robot, "MAP-1", "VER-1")

        assert [(z.zone_id, z.name) for z in zones] == [("100", "Sofa")]
        assert zones[0].geometry is not None
        robot.download_map_bundle.assert_awaited_once_with("https://example.com/b")

    @pytest.mark.asyncio
    async def test_a_map_without_clean_zones_has_none(self):
        from roombapy_prime_tools.name_clean_zone import _read_zones

        robot = self._robot({"policyZones.json": {"type": "FeatureCollection", "features": []}})

        assert await _read_zones(robot, "MAP-1", "VER-1") == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("files, link", [
        ({"cleanZones.json": {"type": "FeatureCollection"}}, None),
        ({"cleanZones.json": {"type": "FeatureCollection", "features": [{"type": "Feature"}]}}, None),
        ({"cleanZones.json": {"type": "FeatureCollection", "features": []}}, {"expires": 1}),
    ])
    async def test_anything_unclear_is_no_answer(self, files, link):
        """None stops the rename: a partial list deletes what it lacks."""
        from roombapy_prime_tools.name_clean_zone import _read_zones

        assert await _read_zones(self._robot(files, link), "MAP-1", "VER-1") is None

    @pytest.mark.asyncio
    async def test_no_version_is_no_answer(self):
        from roombapy_prime_tools.name_clean_zone import _read_zones

        assert await _read_zones(self._robot({}), "MAP-1", None) is None


def test_the_password_is_not_an_argument(monkeypatch):
    """It would land in the shell history and in pasted output."""
    import sys as _sys

    from roombapy_prime_tools import name_clean_zone

    async def _no_run(_args):
        return 0

    monkeypatch.setattr(name_clean_zone, "_run", _no_run)
    monkeypatch.setattr(_sys, "argv", [
        "prog", "--username", "user@example.com", "--blid", "0123456789ABCDEF", "--password", "x",
    ])
    with pytest.raises(SystemExit) as exc:
        name_clean_zone.main()
    assert exc.value.code == 2
