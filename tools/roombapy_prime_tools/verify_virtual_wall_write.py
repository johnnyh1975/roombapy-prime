"""Send the keep-out zones and virtual walls of a map back, unchanged or with one change.

    roombapy-prime-verify-virtual-wall-write --list-maps
    roombapy-prime-verify-virtual-wall-write --list-walls --p2map-id ID --p2mapv-id VERSION
    roombapy-prime-verify-virtual-wall-write --move-one-wall --p2map-id ID \\
        --p2mapv-id VERSION --i-understand-this-changes-real-map-zones

The two lists send nothing. THE OTHERS CHANGE THE REAL MAP and ask before they do:

- `--update-unchanged` sends the list as it is.
- `--drop-one-wall` leaves one zone out, reads the map again and puts the zone back.
- `--move-one-wall` moves one zone, waits until you have looked into the app and moves it
  back.

Every edit replaces the whole list. So the last two print the message that restores it
before they change anything.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#change-keep-out-zones"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import sys
from collections.abc import Coroutine
from typing import Any

from ._cli import (
    add_account_arguments,
    connected_robot,
    field,
    require_blid,
    resolve_credentials,
    run_script,
)
from roombapy_prime.models import PolicyZoneFeature, parse_map_bundle
from roombapy_prime.models.geometry import LineString, Polygon
from roombapy_prime.models.map_editing import SetVirtualWallsV1, policy_zones_to_virtual_walls
from roombapy_prime_tools._map_edit import EditOutcome, send_edit
from roombapy_prime_tools._stop import is_stopping, leave, stoppable, yes
from roombapy_prime_tools.diagnostics import Report

_GEOMETRY_FIELDS = ("polygon", "geometry", "line")


# =========================================================================
# Read
# =========================================================================


async def _fetch_current_walls(
    robot: Any, p2map_id: str, p2mapv_id: str
) -> tuple[list[PolicyZoneFeature], list[Any]]:
    """The zones of a map version as `(features of the file, objects to send)`."""
    link = await robot.get_map_geojson_link(p2map_id, p2mapv_id)
    url = link.get("map_url") or next(
        (v for v in link.values() if isinstance(v, str) and v.startswith("http")), None
    )
    if not url:
        raise ValueError(f"get_map_geojson_link() response had no usable URL: {sorted(link)!r}")

    layer = parse_map_bundle(await robot.download_map_bundle(url)).get("policyZones")
    raw_features = layer.get("features") if isinstance(layer, dict) else layer
    features = [PolicyZoneFeature.from_json(f) for f in raw_features or []]
    return features, policy_zones_to_virtual_walls(features)


async def _read_walls(robot: Any, report: Report, p2map_id: str, p2mapv_id: str) -> list[Any] | None:
    fresh = await warn_if_map_version_is_stale(robot, p2map_id, p2mapv_id, report)
    if not fresh:
        # The old list would replace the current one: zones drawn since would be deleted.
        print(
            "\nNothing was sent: --p2mapv-id is "
            + ("not the current version of the map" if fresh is False else "perhaps not the current version")
            + ", see above."
        )
        return None
    print("\n== Reading current policy zones ==")
    check = "Reading current policy zones"
    try:
        features, walls = await _fetch_current_walls(robot, p2map_id, p2mapv_id)
    except Exception as exc:  # noqa: BLE001 - whatever fails is the result
        report.add(check, "FAILED", f"{type(exc).__name__}: {exc}")
        return None
    unknown = [f for f in features if _is_unknown(f)]
    if unknown:
        # What is sent replaces the whole list, so a zone that is left out is deleted.
        kinds = ", ".join(sorted({repr(f.properties.zone_type) for f in unknown}))
        report.add(check, "FAILED", f"{len(unknown)} zone(s) of an unknown kind or shape: {kinds}")
        print("\nNothing was sent: it would delete the zones that cannot be read. Please report this.")
        return None
    report.add(check, "OK", f"{len(features)} feature(s), {len(walls)} wall(s)")
    return walls


async def warn_if_map_version_is_stale(
    robot: Any, p2map_id: str, p2mapv_id: str, report: Report
) -> bool | None:
    """False when the robot has a newer version of the map than the one given, None when
    that cannot be found out. The files of an old version may be gone, which looks like a
    map without zones."""
    check = "Map version freshness"
    try:
        maps = await robot.get_active_map_versions()
    except Exception as exc:  # noqa: BLE001 - a check must not end the test
        report.add(check, "SKIPPED", f"{type(exc).__name__}: {exc}")
        return None

    entry = next((m for m in maps or [] if field(m, "p2map_id") == p2map_id), None)
    if entry is None:
        report.add(check, "SKIPPED", f"map {p2map_id!r} not in the active list")
        return None
    active = _current_version(entry)
    if not active:
        report.add(check, "SKIPPED", "robot reported no active version")
        return None
    if active == p2mapv_id:
        report.add(check, "OK", f"--p2mapv-id matches the active {active!r}")
        return True
    report.add(
        check, "FAILED",
        f"you passed --p2mapv-id {p2mapv_id!r}, but the robot's active version is {active!r}. "
        "The robot makes a new version when it maps again or restarts. "
        f"Re-run with --p2mapv-id {active}",
    )
    return False


def _current_version(entry: Any) -> str | None:
    """Robots differ in which of the fields they fill."""
    return (
        field(entry, "active_p2mapv_id") or field(entry, "user_p2mapv_id")
        or field(entry, "p2mapv_id")
    )


async def list_maps(username: str, password: str, country_code: str, blid: str) -> None:
    """Print the maps with the two ids that the other steps need."""
    async with connected_robot(username, password, country_code, blid) as (robot, report):
        maps = await robot.get_active_map_versions()

    if not maps:
        print("\nNo maps found for this robot.")
        report.add("List maps", "OK", "no maps on this account")
        return
    print(f"\n{len(maps)} map(s) found:\n")
    for m in maps:
        print(f"  name={field(m, 'name') or '(unnamed)'!r}")
        print(f"    --p2map-id  {field(m, 'p2map_id')}")
        print(f"    --p2mapv-id {_current_version(m)}")
    report.add("List maps", "OK", f"{len(maps)} map(s)")
    print(
        "\nCopy the two IDs of the map you want into:\n"
        "  roombapy-prime-verify-virtual-wall-write --list-walls "
        "--p2map-id <...> --p2mapv-id <...>"
    )


async def list_walls(
    username: str, password: str, country_code: str, blid: str, p2map_id: str, p2mapv_id: str
) -> None:
    """Print the zones of a map and what each is sent as."""
    async with connected_robot(username, password, country_code, blid) as (robot, report):
        fresh = await warn_if_map_version_is_stale(robot, p2map_id, p2mapv_id, report)
        features, walls = await _fetch_current_walls(robot, p2map_id, p2mapv_id)

    if not features:
        print("No keep-out zones or virtual walls found on this map.")
        if not fresh:
            print(
                "\nThis may be wrong: the version you passed may not be the current one, see above.\n"
                "Run it again with the active version."
            )
        return

    print(f"\n{len(features)} zone(s) in the file, {len(walls)} can be sent:\n")
    for feature in features:
        print(
            f"  id={feature.feature_id!r} zone_type={feature.properties.zone_type!r} "
            f"-> {_sent_as(feature)}"
        )
    print(
        "\nTo resend this exact combined list unchanged: "
        "roombapy-prime-verify-virtual-wall-write --update-unchanged "
        f"--p2map-id {p2map_id} --p2mapv-id {p2mapv_id} "
        "--i-understand-this-changes-real-map-zones"
    )


def _is_unknown(feature: PolicyZoneFeature) -> bool:
    """A zone the library cannot send. A doorway threshold has a command of its own."""
    return feature.properties.zone_type != "Threshold" and not policy_zones_to_virtual_walls([feature])


def _sent_as(feature: PolicyZoneFeature) -> str:
    walls = policy_zones_to_virtual_walls([feature])
    if walls:
        return type(walls[0]).__name__
    if feature.properties.zone_type == "Threshold":
        return "(not sent: a doorway threshold, which has a command of its own)"
    return f"(NOT SENT: zone_type {feature.properties.zone_type!r} is not known; please report)"


# =========================================================================
# Send
# =========================================================================


def _print_message(walls: list[Any]) -> None:
    # The first number of `virwall` is how many walls follow.
    print(json.dumps(SetVirtualWallsV1(walls=walls).to_v1_command_body(), indent=2, ensure_ascii=False))


@stoppable
async def send_update_unchanged(
    username: str, password: str, country_code: str, blid: str, p2map_id: str, p2mapv_id: str,
    only_first_wall: bool = False,
) -> None:
    """Send the list as it is, in up to three forms, until the server takes one.

    With `only_first_wall` only one zone is sent. THIS DELETES THE OTHERS when it works."""
    async with connected_robot(username, password, country_code, blid) as (robot, report):
        walls = await _read_walls(robot, report, p2map_id, p2mapv_id)
        if walls is None:
            return
        if only_first_wall and len(walls) > 1:
            print(f"\n== --only-first-wall: sending 1 of {len(walls)} wall(s) ==")
            walls = walls[:1]
            print("\nThe wall is sent as it was read:")
        else:
            print(f"\nAll {len(walls)} wall(s) are sent as they were read:")
        _print_message(walls)
        if not await yes("\nSend this EXACT payload now? This changes real map zones."):
            print("Aborted by user -- nothing sent.")
            return

        command = SetVirtualWallsV1(walls=walls)
        for response_type in (None, "link", "binary"):
            label = f"response_type={response_type!r}" if response_type else "without response_type"
            print(f"\n-- {label} --")
            outcome = await send_edit(robot, p2map_id, command, response_type=response_type)
            if outcome.error:
                report.add(f"edit_map() -- {label}", "FAILED", outcome.error)
                if is_stopping():
                    return
                continue
            report.add(f"edit_map() -- {label}", "OK", f"response: {outcome.answer!r}")
            print("\nPlease look at the map in the iRobot app and compare the zones.")
            return
        print("\nThe server accepted none of the three forms. Please report this.")


async def _send_change(
    robot: Any, report: Report, p2map_id: str, original: list[Any], changed: list[Any],
    check: str, question: str,
) -> EditOutcome | None:
    """Send a changed list. None when the map is as before; after a timeout it may be
    changed, and the caller has to put it back."""
    print("\nThis message puts the map back, should anything go wrong:")
    _print_message(original)
    print("\nAbout to send:")
    _print_message(changed)
    if not await yes(f"\n{question}"):
        print("Aborted by user -- nothing sent.")
        return None
    outcome = await send_edit(robot, p2map_id, SetVirtualWallsV1(walls=changed))
    if outcome.error is None:
        report.add(check, "OK", f"response: {outcome.answer!r}")
        return outcome
    report.add(check, "FAILED", outcome.error)
    if outcome.refused:
        print("\nNothing was changed: a refused edit leaves the map alone.")
        return None
    print("\nThe map may have been changed all the same, so it is put back.")
    return outcome


async def _restore(
    robot: Any, report: Report, p2map_id: str, original: list[Any], damage: str
) -> EditOutcome:
    """Send the list as it was read at the start.

    Nobody is asked: the user agreed to a change that is undone. The map is not read again
    for this either, because that could fail."""
    print("\n== Restoring the original list ==")
    outcome = await send_edit(robot, p2map_id, SetVirtualWallsV1(walls=original))
    if outcome.error:
        report.add("Restore", "FAILED", outcome.error)
        print(
            f"\n*** {damage} ***\n"
            "\nThe message that puts it back is printed above. You can also correct the zone in "
            "the iRobot app; nothing else is damaged. Please report this."
        )
        return outcome
    report.add("Restore", "OK", f"response: {outcome.answer!r}")
    return outcome


async def _count_walls(
    robot: Any, report: Report, p2map_id: str, version: str | None, check: str, expected: int
) -> None:
    """Whether the map holds as many walls as expected. An accepted edit is not always a
    stored one."""
    if not version:
        report.add(check, "SKIPPED", "no p2mapv_id in response, so there is no version to read")
        return
    print(f"\n== Reading map version {version} ==")
    try:
        _, walls = await _fetch_current_walls(robot, p2map_id, version)
    except Exception as exc:  # noqa: BLE001 - whatever fails is the result
        report.add(check, "FAILED", f"{type(exc).__name__}: {exc}")
        return
    status = "OK" if len(walls) == expected else "UNEXPECTED"
    report.add(check, status, f"{len(walls)} wall(s), expected {expected}")


def _is_index(index: int, walls: list[Any]) -> bool:
    if 0 <= index < len(walls):
        return True
    print(f"\n--index {index} is out of range: this map has {len(walls)} wall(s), 0-{len(walls) - 1}.")
    return False


@stoppable
async def send_drop_one_wall(
    username: str, password: str, country_code: str, blid: str,
    p2map_id: str, p2mapv_id: str, index: int,
) -> None:
    """Send the list without one zone, count the zones, and send the whole list again."""
    async with connected_robot(username, password, country_code, blid) as (robot, report):
        walls = await _read_walls(robot, report, p2map_id, p2mapv_id)
        if walls is None:
            return
        if len(walls) < 2:
            print(
                f"\nThis map has {len(walls)} wall(s), and this step needs two: without the only "
                "one the list would be empty, which is another test. Draw a second zone in the "
                "iRobot app and run this again."
            )
            report.add("Stage 2", "SKIPPED", f"needs >=2 walls, found {len(walls)}")
            return
        if not _is_index(index, walls):
            return

        print(f"\n== Dropping wall {index} of {len(walls)} ==\nRemoving:  {walls[index]!r}")
        changed = await _send_change(
            robot, report, p2map_id, walls, [w for i, w in enumerate(walls) if i != index],
            "Drop one wall",
            f"Send the list WITHOUT wall {index}? This really removes a zone from your map. It is "
            "put back immediately afterwards.",
        )
        if changed is None:
            return
        try:
            await _count_walls(
                robot, report, p2map_id, changed.new_version, "Verify removal", len(walls) - 1
            )
        except asyncio.CancelledError:
            print("\nInterrupted. The zone is put back first.")
        restored = await _restore(robot, report, p2map_id, walls, "YOUR MAP IS MISSING ONE ZONE.")
        if restored.error:
            return
        await _count_walls(
            robot, report, p2map_id, restored.new_version, "Verify restore", len(walls)
        )
        print("\nPlease look into the iRobot app: is the zone back in the right place?")


def shift_wall(wall: Any, dx: float, dy: float) -> Any:
    """A copy of the wall, moved. The unit is the one of the map's files, which is also the
    one that is sent."""
    for name in _GEOMETRY_FIELDS:
        if hasattr(wall, name):
            return dataclasses.replace(wall, **{name: _shift(getattr(wall, name), dx, dy)})
    # Unchanged, it would look like a robot that ignores the edit.
    raise TypeError(f"{type(wall).__name__} has no known geometry, so it cannot be moved")


def _shift(geometry: Any, dx: float, dy: float) -> Polygon | LineString:
    if isinstance(geometry, Polygon):
        return Polygon(
            coordinates=[[(x + dx, y + dy) for x, y in ring] for ring in geometry.coordinates]
        )
    if isinstance(geometry, LineString):
        return LineString(coordinates=[(x + dx, y + dy) for x, y in geometry.coordinates])
    raise TypeError(f"cannot shift {type(geometry).__name__}")


def wall_extent(wall: Any) -> float:
    """The longer side of the box around the wall."""
    for name in _GEOMETRY_FIELDS:
        geometry = getattr(wall, name, None)
        if geometry is None:
            continue
        coordinates = getattr(geometry, "coordinates", None) or []
        points = coordinates[0] if coordinates and isinstance(coordinates[0], list) else coordinates
        if not points:
            return 0.0
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        return max(max(xs) - min(xs), max(ys) - min(ys))
    return 0.0


@stoppable
async def send_move_one_wall(
    username: str, password: str, country_code: str, blid: str,
    p2map_id: str, p2mapv_id: str, index: int, delta: float | None,
) -> None:
    """Move one zone, let the user look into the app, and move it back.

    Without `delta` by a quarter of its longer side: that can be seen, and the zone stays
    on the map."""
    async with connected_robot(username, password, country_code, blid) as (robot, report):
        walls = await _read_walls(robot, report, p2map_id, p2mapv_id)
        if walls is None:
            return
        if not walls:
            print("\nThis map has no zones to move. Draw one in the iRobot app first.")
            return
        if not _is_index(index, walls):
            return

        extent = wall_extent(walls[index])
        delta = extent / 4 if delta is None else delta
        if not delta:
            print("\nThe zone has no size to take a distance from. Use --delta.")
            return
        print(f"\n== Moving wall {index} of {len(walls)} ==")
        print(f"Its longer side is {extent}. It moves by {delta} on both axes, in the map's own unit.")
        try:
            moved = shift_wall(walls[index], delta, delta)
        except TypeError as exc:
            report.add("Move one wall", "FAILED", f"not sent: {exc}")
            return

        changed = await _send_change(
            robot, report, p2map_id, walls, [moved if i == index else w for i, w in enumerate(walls)],
            "Move one wall",
            f"Move zone {index} by ({delta}, {delta})? It is moved back immediately afterwards.",
        )
        if changed is None:
            return
        print(
            "\n*** LOOK AT THE MAP IN THE IROBOT APP NOW, BEFORE CONTINUING. ***\n"
            "\nDid the zone move, how far compared with its own width, and in which direction?"
        )
        try:
            await yes("\nSeen it? Press Enter to restore the original position.")
        except asyncio.CancelledError:
            print("\nInterrupted. The zone is moved back first.")
        restored = await _restore(robot, report, p2map_id, walls, "ONE ZONE IS IN THE WRONG PLACE.")
        if not restored.error:
            print("\nPlease look into the iRobot app: is the zone back where it was?")


# =========================================================================
# Command line
# =========================================================================


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Sends the keep-out zones and virtual walls of a map back, unchanged or with one "
            "change. The two --list options send nothing. THE OTHERS CHANGE THE REAL MAP."
        )
    )
    add_account_arguments(parser)
    parser.add_argument("--p2map-id", default=None, help="The map, from --list-maps.")
    parser.add_argument("--p2mapv-id", default=None, help="Its current version, from --list-maps.")
    parser.add_argument(
        "--list-maps", action="store_true",
        help="List the maps with their two ids. Sends nothing.",
    )
    parser.add_argument(
        "--list-walls", action="store_true", help="List the zones of the map. Sends nothing.",
    )
    parser.add_argument(
        "--update-unchanged", action="store_true", help="Send the whole list as it is.",
    )
    parser.add_argument(
        "--only-first-wall", action="store_true",
        help="With --update-unchanged: send only the first zone. When the server takes it, THE "
        "OTHER ZONES ARE DELETED.",
    )
    parser.add_argument(
        "--drop-one-wall", action="store_true",
        help="Leave the zone --index out, count the zones and put it back. Needs two zones.",
    )
    parser.add_argument(
        "--move-one-wall", action="store_true",
        help="Move the zone --index, wait until you have looked into the app and move it back.",
    )
    parser.add_argument(
        "--index", type=int, default=0,
        help="Which zone to drop or move, as in --list-walls (default: 0, the first).",
    )
    parser.add_argument(
        "--delta", type=float, default=None,
        help="How far --move-one-wall moves, in the unit of the map (default: a quarter of the "
        "zone's longer side).",
    )
    parser.add_argument("--i-understand-this-changes-real-map-zones", action="store_true")
    return parser


def _action(args: argparse.Namespace, username: str, password: str) -> Coroutine[Any, Any, None]:
    account = (username, password, args.country_code, args.blid)
    if args.list_maps:
        return list_maps(*account)
    selected = (*account, args.p2map_id, args.p2mapv_id)
    if args.list_walls:
        return list_walls(*selected)
    if args.move_one_wall:
        return send_move_one_wall(*selected, args.index, args.delta)
    if args.drop_one_wall:
        return send_drop_one_wall(*selected, args.index)
    return send_update_unchanged(*selected, args.only_first_wall)


def main() -> None:
    args = _build_parser().parse_args()
    require_blid(args)
    changes = args.update_unchanged or args.drop_one_wall or args.move_one_wall
    if not (args.list_maps or args.list_walls or changes):
        print("Nothing to do. Start with --list-maps, which sends nothing.")
        return
    if (args.list_walls or changes) and not (args.p2map_id and args.p2mapv_id):
        print("Aborted: this step needs --p2map-id and --p2mapv-id. Run --list-maps to get them.")
        sys.exit(1)
    if changes and not args.i_understand_this_changes_real_map_zones:
        print("Aborted: --i-understand-this-changes-real-map-zones is missing.")
        sys.exit(1)
    username, password = resolve_credentials(args)
    leave(run_script(_action(args, username, password)))


if __name__ == "__main__":
    main()
