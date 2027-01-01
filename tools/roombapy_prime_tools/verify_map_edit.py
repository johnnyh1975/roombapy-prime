"""Rename a room, or change its category, and change it back.

    roombapy-prime-verify-map-edit --i-understand-this-will-edit-my-map
    roombapy-prime-verify-map-edit --i-understand-this-will-edit-my-map --test-category

THIS EDITS THE REAL MAP of the robot. It takes the first room that has a name, shows
what it sends and asks before each of the two steps, and asks you to look into the app.
When the way back fails, it says what to set in the app.

Rooms are not split or merged, because that cannot be undone: the old border is gone.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#rename-a-room"""

from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass
from typing import Any, Literal


from ._cli import (
    add_account_arguments,
    add_report_arguments,
    confirm,
    connected_robot,
    field,
    require_blid,
    resolve_credentials,
    run_and_keep,
    save_and_share,
)
from roombapy_prime._redact import mask_id
from roombapy_prime_tools._map_edit import send_edit
from roombapy_prime_tools._stop import leave, let_go, stoppable, yes
from roombapy_prime_tools.diagnostics import Report, _report_topic_prefix_status
from roombapy_prime.models import (
    P2MapVersion,
    RoomCategory,
    RoomFeature,
    SetRoomMetadataV1,
    parse_active_map_versions,
    parse_map_bundle,
)

_TEST_SUFFIX = " [roombapy-prime-test]"


async def _fetch_bundle_rooms(robot: Any, typed_versions: list[P2MapVersion]) -> list[tuple[str, RoomFeature]]:
    """The rooms of every map as `(p2map_id, RoomFeature)`, from the files of the map, where
    the app reads the names too. Coordinates are never printed."""
    rooms: list[tuple[str, RoomFeature]] = []
    for version in typed_versions:
        p2map_id = field(version, "p2map_id", None)
        p2mapv_id = field(version, "active_p2mapv_id", None)
        if not (p2map_id and p2mapv_id):
            continue
        try:
            link = await robot.get_map_geojson_link(p2map_id, p2mapv_id)
            url = link.get("map_url") or next(
                (v for v in link.values() if isinstance(v, str) and v.startswith("http")), None
            )
            if not url:
                continue
            bundle_bytes = await robot.download_map_bundle(url)
            parsed = parse_map_bundle(bundle_bytes)
        except Exception as exc:  # noqa: BLE001 - the next map may work
            print(f"  (map bundle check for {p2map_id!r} failed: {type(exc).__name__}: {exc})")
            continue
        # A collection of features; a bare list is read too.
        rooms_file = parsed.get("rooms")
        if isinstance(rooms_file, dict):
            entries = rooms_file.get("features") or []
        elif isinstance(rooms_file, list):
            entries = rooms_file
        else:
            continue

        for entry in entries:
            if isinstance(entry, dict):
                rooms.append((p2map_id, RoomFeature.from_json(entry)))
    return rooms


def _pick_test_room(rooms: list[tuple[str, RoomFeature]]) -> tuple[str, str, str] | None:
    """`(p2map_id, room_id, name)` of the first room with a name. One without is no
    candidate: no command is known that removes a name again."""
    for p2map_id, feature in rooms:
        name = feature.properties.name
        room_id = feature.feature_id
        if name and room_id:
            return p2map_id, room_id, name
    return None


def _pick_test_room_with_category(rooms: list[tuple[str, RoomFeature]]) -> tuple[str, str, str, RoomCategory] | None:
    """`(p2map_id, room_id, name, category)` of the first room with a name and a category
    that RoomCategory knows. Another value could not be written back."""
    for p2map_id, feature in rooms:
        name = feature.properties.name
        room_id = feature.feature_id
        raw_type = feature.properties.room_type
        if not (name and room_id and raw_type is not None):
            continue
        try:
            category = RoomCategory(raw_type)
        except (ValueError, TypeError):
            continue
        return p2map_id, room_id, name, category
    return None


@dataclass(frozen=True)
class _RoomEdit:
    """One field of one room: what it is, and what it is set to for the test."""

    p2map_id: str
    room_id: str
    what: str  # "name" or "category", as the report calls it
    original: str
    test: str
    #: Sent as this keyword of SetRoomMetadataV1.
    key: str

    def command(self, value: str) -> SetRoomMetadataV1:
        if self.key == "room_type":
            return SetRoomMetadataV1(room_id=self.room_id, room_type=RoomCategory(value))
        return SetRoomMetadataV1(room_id=self.room_id, name=value)


async def _find_edit(robot: Any, report: Report, capture: dict[str, Any], category: bool) -> _RoomEdit | None:
    """The edit to try, on the first room that has a value to go back to."""
    wanted = "a room with a known category" if category else "a named room to test on"
    print(f"\n== Finding {wanted} ==")
    try:
        map_versions = await robot.get_active_map_versions()
    except Exception as exc:  # noqa: BLE001 - whatever fails is the result
        report.add("Fetching active map versions", "FAILED", f"{type(exc).__name__}: {exc}")
        return None
    report.add("Fetching active map versions", "OK", f"{len(map_versions)} map version(s) found")
    capture["Active map versions"] = [
        v if isinstance(v, dict) else getattr(v, "__dict__", str(v)) for v in map_versions
    ]

    rooms = await _fetch_bundle_rooms(robot, parse_active_map_versions(map_versions))
    edit = _category_edit(rooms) if category else _name_edit(rooms)
    if edit is None:
        report.add(
            f"Finding {wanted}", "SKIPPED",
            f"{len(rooms)} room(s) found on all maps, none with a name"
            f"{' and a known category' if category else ''}. The test needs a value to go back "
            "to. Nothing was sent.",
        )
        return None
    report.add(
        f"Finding {wanted}", "OK",
        f"room_id={edit.room_id!r}, current {edit.what}={edit.original!r} (p2map_id={edit.p2map_id!r})",
    )
    return edit


def _name_edit(rooms: list[tuple[str, RoomFeature]]) -> _RoomEdit | None:
    picked = _pick_test_room(rooms)
    if picked is None:
        return None
    p2map_id, room_id, name = picked
    return _RoomEdit(p2map_id, room_id, "name", name, f"{name}{_TEST_SUFFIX}", "name")


def _category_edit(rooms: list[tuple[str, RoomFeature]]) -> _RoomEdit | None:
    picked = _pick_test_room_with_category(rooms)
    if picked is None:
        return None
    p2map_id, room_id, name, category = picked
    print(f"\nRoom {name!r}")
    other = next(c for c in RoomCategory if c != category)
    return _RoomEdit(p2map_id, room_id, "category", category.value, other.value, "room_type")


#: "unknown": no answer came, so the room may have the new value. "interrupted": it has
#: the value, and the user pressed Ctrl+C when asked to look.
_Sent = Literal["unchanged", "changed", "unknown", "interrupted"]


async def _send_and_ask(
    robot: Any, report: Report, capture: dict[str, Any], edit: _RoomEdit, value: str, check: str,
    ask_before: bool = True,
) -> _Sent:
    """Send one value and ask whether the app shows it."""
    if ask_before and not await yes(f"Set the {edit.what} of room {edit.room_id} to {value!r} now?"):
        report.add(check, "SKIPPED", "not confirmed by user")
        return "unchanged"
    outcome = await send_edit(robot, edit.p2map_id, edit.command(value))
    if outcome.error:
        report.add(check, "FAILED", outcome.error)
        return "unchanged" if outcome.refused else "unknown"
    capture[f"edit_map response ({check})"] = outcome.answer
    print(f"  Server response: {outcome.answer}")
    try:
        seen = await yes(f"Please look at the app: is the {edit.what} of the room {value!r} now?")
    except asyncio.CancelledError:
        report.add(check, "SKIPPED", "the server accepted it; interrupted before you looked")
        return "interrupted"
    if seen:
        report.add(check, "OK", f"seen in the app: {value!r}")
    else:
        report.add(check, "FAILED", f"the server accepted it, but the app does not show {value!r}")
    return "changed"


async def _change_and_revert(
    robot: Any, report: Report, capture: dict[str, Any], edit: _RoomEdit
) -> None:
    print(f"\n{'=' * 60}")
    print(f"The {edit.what} of room {edit.room_id} is {edit.original!r}.")
    print(f"The test sets it to {edit.test!r} and then back.")
    sent = await _send_and_ask(robot, report, capture, edit, edit.test, f"Change room {edit.what} (test)")
    if sent == "unchanged":
        return
    print(f"\n{'=' * 60}")
    if sent == "unknown":
        print("The room may have been changed all the same, so it is set back.")
    try:
        reverted = await _send_and_ask(
            robot, report, capture, edit, edit.original, f"Revert room {edit.what}",
            ask_before=sent == "changed",
        )
    except asyncio.CancelledError:  # Stopped at the question before it: put back unasked.
        reverted = await _send_and_ask(
            robot, report, capture, edit, edit.original, f"Revert room {edit.what}",
            ask_before=False,
        )
    if reverted in ("unchanged", "unknown"):
        report.add(
            f"Room {edit.what} left changed", "FAILED",
            f"room_id={edit.room_id} may still have {edit.test!r}. Please set {edit.original!r} "
            "in the app.",
        )


@stoppable
async def run(
    username: str, password: str, country_code: str, blid: str, category: bool = False
) -> tuple[Report, dict[str, Any]]:
    """Change the name of a room, or its category, and change it back."""
    raw_capture: dict[str, Any] = {}
    async with connected_robot(username, password, country_code, blid, connect_mqtt=True) as (robot, report):
        _report_topic_prefix_status(report, robot)
        raw_capture["Discovery deployment object (for irbt_topic_prefix)"] = robot.deployment
        edit = await _find_edit(robot, report, raw_capture, category)
        if edit is not None:
            await _change_and_revert(robot, report, raw_capture, edit)
        await robot.disconnect()
    return report, raw_capture


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Changes the name or the category of one room on the real map of your robot, "
            "and changes it back."
        )
    )
    add_account_arguments(parser)
    parser.add_argument(
        "--i-understand-this-will-edit-my-map",
        action="store_true",
        dest="confirmed",
        help="Required. Without this flag the script aborts immediately, before any login.",
    )
    add_report_arguments(parser)
    parser.add_argument(
        "--test-category", action="store_true",
        help="Change the kind of room, such as kitchen, instead of the name.",
    )
    args = parser.parse_args()
    require_blid(args)

    if not args.confirmed:
        print(
            "Aborted: --i-understand-this-will-edit-my-map is missing. This tool edits the "
            "real map of your robot."
        )
        sys.exit(1)

    username, password = resolve_credentials(args)

    print(f"\nTARGET DEVICE: {mask_id(args.blid)}")
    what = "category" if args.test_category else "name"
    print(f"This tool changes the {what} of one room on this robot's real map, then changes it back.")
    if not confirm("Continue?"):
        print("Aborted.")
        sys.exit(0)

    code, result = run_and_keep(
        run(username, password, args.country_code, args.blid, category=args.test_category)
    )
    if result is None:
        return leave(code)
    report, raw_capture = result
    save_and_share(args, report, raw_capture, username, password)
    let_go()


if __name__ == "__main__":
    main()
