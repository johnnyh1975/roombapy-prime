"""Send a room command to a Prime robot in small steps and watch what it does.

    roombapy-prime-verify-region-commands --list-favorites
    roombapy-prime-verify-region-commands --list-rooms --p2map-id MAP_ID
    roombapy-prime-verify-region-commands --send FAVORITE_ID \\
        --i-understand-this-will-move-my-robot \\
        --i-understand-this-is-experimental-and-unconfirmed

The two lists send nothing. EVERYTHING ELSE MOVES THE ROBOT: it needs both flags, shows
the message and asks before it sends. Use the steps in this order, each only when the one
before worked:

1. `--send`: a stored favorite as the library reads it, which gives a command without an
   initiator "localApp". So `--send-with-initiator` has nothing to add any more.
2. `--send-modified`: the same favorite with another suction level.
3. `--send-region`: one room from `--list-rooms`, without a favorite.
4. `--send-adhoc`: a zone drawn by hand. Nobody has seen this work; it needs a third flag.

To stop the robot at any time, use its button, the app, or
`roombapy-prime-verify-commands` in a second terminal.
What the commands mean:
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import logging
import sys
import time
from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Any

from ._cli import (
    add_account_arguments,
    confirm,
    connected_robot,
    field,
    require_blid,
    resolve_credentials,
    run_script,
)
from roombapy_prime.models import (
    CurrentStateShadow,
    OperatingModeBitmask,
    RobotReadinessState,
    parse_map_bundle,
)
from roombapy_prime.models.mission_control import (
    CommandParams,
    CommandPolygon,
    CommandPolygonMetadata,
    MissionCommandType,
    Region,
    RegionType,
    RoutineCommand,
)
from roombapy_prime.vendor_errors import vendor_error
from roombapy_prime_tools.diagnostics import Report

_LOGGER = logging.getLogger(__name__)

#: Nothing tells when a subscription is in place, so the tool waits before it sends.
SUBSCRIBE_SETTLE_SECONDS = 1.0
#: A robot that refuses does so at once. Its answer may be gone when the watch ends.
STATUS_SNAPSHOT_DELAY_SECONDS = 3.0

#: The value a real robot reported for a command from the app.
_INITIATOR = "rmtApp"

#: The app numbers drawn zones from 160 to 199.
_ADHOC_ID = "161"

_STOP_HINT = (
    "\nIf the robot does something you did not expect: send 'stop' now, in the app or with "
    "roombapy-prime-verify-commands in a second terminal."
)

#: What a mission status says that a refused command could change.
_STATUS_FIELDS = (
    "phase", "cycle", "error", "not_ready", "cond_not_ready", "mission_id", "initiator",
)


# =========================================================================
# What a stored command holds
# =========================================================================


def _region_types(regions: Any) -> list[str]:
    """The type of each region. A stored favorite holds plain dicts."""
    types: list[str] = []
    for region in regions or []:
        if isinstance(region, Region):
            types.append(str(region.region_type))
        elif isinstance(region, dict):
            types.append(str(region.get("type", "?")))
        else:
            types.append("?")
    return types


def _is_safe_command_def(command: Any) -> bool:
    """Whether every region is a room or a zone of the map, and none is drawn by hand."""
    return all(
        region_type.lower() != str(RegionType.TID).lower()
        for region_type in _region_types(field(command, "regions", None))
    )


class _EnvelopedCommand:
    """The same command inside a field `cmd` or `cmdJson`.

    The app uses this form in schedules, not for a command that runs now. It stays here
    for whoever wants to see that a robot does not react to it."""

    def __init__(self, inner: Any, style: str) -> None:
        if style not in ("cmd", "cmdJson"):
            raise ValueError(f"envelope style must be 'cmd' or 'cmdJson', got {style!r}")
        self._inner = inner
        self._style = style

    def to_json(self) -> dict[str, Any]:
        body = self._inner.to_json()
        if self._style == "cmd":
            return {"cmd": json.dumps(body, ensure_ascii=False)}
        return {"cmdJson": body}

    def __getattr__(self, name: str) -> Any:
        # The checks before sending read the regions and the map version.
        return getattr(self._inner, name)


def build_stage_one_command(original: Any, favorite_id: str) -> Any:
    """The stored command with the id of its favorite, which the app sends along."""
    return _add_favorite_id_if_missing(original, favorite_id) or original


def build_stage_one_b_command(original: Any, favorite_id: str) -> Any:
    """Stage 1 with an initiator. None when the favorite has one: it would be the same
    message again."""
    with_initiator = _add_initiator_if_missing(original)
    if with_initiator is None:
        return None
    return build_stage_one_command(with_initiator, favorite_id)


def build_stage_two_command(
    original: Any, favorite_id: str, suction_level: int
) -> tuple[Any, Any]:
    """Stage 1b with another suction level: `(command, level before)`."""
    modified, original_level = _build_modified_command(original, suction_level)
    command = _add_initiator_if_missing(modified) or modified
    return build_stage_one_command(command, favorite_id), original_level


def _add_favorite_id_if_missing(original: Any, favorite_id: str) -> Any:
    """The command with the id of its favorite, or None when it has one."""
    if original.favorite_id is not None:
        return None
    return dataclasses.replace(original, favorite_id=favorite_id)


def _add_initiator_if_missing(original: Any) -> Any:
    """The command with an initiator, or None when it has one."""
    if original.initiator is not None:
        return None
    return dataclasses.replace(original, initiator=_INITIATOR)


def _build_modified_command(original: Any, suction_level: int) -> tuple[Any, Any]:
    """The command with another suction level: `(command, level before)`.

    Set for the whole mission and in each region: the app keeps it in the regions."""
    original_level = None
    params = field(original, "params", None)
    new_params: CommandParams | dict[str, Any]
    if isinstance(params, dict):
        original_level = params.get("suctionLevel")
        new_params = {**params, "suctionLevel": suction_level, "routineModified": True}
    else:
        params = params or CommandParams()
        original_level = params.suction_level
        new_params = dataclasses.replace(
            params, suction_level=suction_level, routine_modified=True
        )
    regions = _with_region_suction_level(field(original, "regions", None), suction_level)
    return dataclasses.replace(original, params=new_params, regions=regions), original_level


def _with_region_suction_level(regions: Any, suction_level: int) -> Any:
    """The regions with another suction level. One without parameters stays as it is."""
    if not regions:
        return regions
    return [
        {**region, "params": {**region["params"], "suctionLevel": suction_level}}
        if isinstance(region, dict) and isinstance(region.get("params"), dict)
        else region
        for region in regions
    ]


# =========================================================================
# Checks before sending
# =========================================================================


async def run_session_preflight_checks(
    robot: Any, command: Any, favorite_id: str, command_index: int, report: Report,
) -> bool:
    """The checks that need to run only once for a favorite. False means: do not send,
    the favorite belongs to another robot."""
    targets_right_robot = preflight_target_robot_check(
        command, getattr(robot, "blid", "") or "", report
    )
    await _preflight_map_version_check(robot, command, report)
    await _preflight_roundtrip_fidelity_check(
        robot, command, favorite_id, command_index, report
    )
    return targets_right_robot


def preflight_target_robot_check(command: Any, blid: str, report: Report) -> bool:
    """Whether the favorite belongs to the robot the command goes to.

    An account can hold several robots, and another one does not know the rooms. It would
    do nothing, which looks like a command that does not work."""
    check = "Pre-flight: target robot"
    robot_id = field(command, "asset_id", None)
    if not robot_id:
        report.add(check, "SKIPPED", "command carries no robot_id")
        return True
    if robot_id == blid:
        report.add(check, "OK", f"favorite's robot_id matches the BLID being published to ({blid})")
        return True
    report.add(
        check, "FAILED",
        f"the favorite belongs to robot {robot_id!r}, but the command would go to {blid!r}. "
        "That robot does not know these rooms, so nothing would happen.\n\n"
        f"Re-run with:  --blid {robot_id}\n"
        "(or set ROOMBAPY_PRIME_BLID to that value)\n\n"
        "If you genuinely want to send it anyway, pass --i-know-the-robot-id-differs.",
    )
    return False


async def _preflight_map_version_check(robot: Any, command: Any, report: Report) -> None:
    """Whether the favorite names the current version of the map.

    An older one is normal, because a robot makes new versions while it cleans, and rooms
    were cleaned with one. So this is a note and no failure."""
    check = "Pre-flight: map version"
    stored_version = field(command, "pmap_version_id", None)
    if not stored_version:
        report.add(check, "SKIPPED", "command carries no user_p2mapv_id")
        return
    try:
        versions = await robot.get_active_map_versions()
    except Exception as exc:  # noqa: BLE001 - a check must not end the test
        report.add(check, "SKIPPED", f"could not fetch active versions: {exc}")
        return

    active = {version for v in versions or [] if (version := field(v, "active_p2mapv_id"))}
    if not active:
        report.add(check, "SKIPPED", "no active_p2mapv_id reported")
    elif stored_version in active:
        report.add(
            check, "OK",
            f"favorite's user_p2mapv_id {stored_version!r} matches a currently active version",
        )
    else:
        report.add(
            check, "SKIPPED",
            f"the favorite was saved with map version {stored_version!r}, and the active one is "
            f"{sorted(active)!r}. This is normal and has never blocked anything.",
        )


async def _preflight_roundtrip_fidelity_check(
    robot: Any, command: Any, favorite_id: str, command_index: int, report: Report,
) -> None:
    """Whether the library sends every field the stored favorite has. One it does not know
    would be lost without a word."""
    check = "Pre-flight: round-trip fidelity"
    try:
        raw_favorites = await robot.get_favorites_raw()
    except Exception as exc:  # noqa: BLE001 - a check must not end the test
        report.add(check, "SKIPPED", f"raw favorites unavailable: {exc}")
        return

    favorite = next(
        (f for f in raw_favorites if favorite_id in (f.get("favorite_id"), f.get("id"))), None
    )
    if favorite is None:
        report.add(check, "SKIPPED", "favorite not found in raw response")
        return
    commands = favorite.get("commanddefs") or []
    if command_index >= len(commands):
        report.add(check, "SKIPPED", "raw command_def not found")
        return

    stored, ours = commands[command_index], command.to_json()
    dropped = sorted(set(stored) - set(ours))
    dropped_in_regions = {
        key
        for theirs, sent in zip(stored.get("regions") or [], ours.get("regions") or [], strict=False)
        if isinstance(theirs, dict) and isinstance(sent, dict)
        for key in set(theirs) - set(sent)
    }
    if dropped or dropped_in_regions:
        report.add(
            check, "FAILED",
            "the command leaves out fields that the stored favorite has: "
            f"{dropped or 'none'} at the top, {sorted(dropped_in_regions) or 'none'} in the "
            "regions. The library does not know them. Please report this.",
        )
    else:
        report.add(check, "OK", "re-serialized command preserves every field the stored favorite carries")


def preflight_pad_vs_mode_check(command: Any, reported: dict | None, report: Report) -> None:
    """Whether the command asks to mop while no pad is fitted.

    Only this one case is called a failure. The robot decides itself what fits together,
    and its rule is not known."""
    check = "Pre-flight: pad vs. operating mode"
    modes = _operating_modes(command)
    if not modes:
        report.add(check, "SKIPPED", "no operatingMode in regions")
        return
    if reported is None:
        report.add(check, "SKIPPED", "ro-currentstate not readable")
        return

    detected_pad = reported.get("detectedPad")
    decoded = {mode: str(OperatingModeBitmask(mode)) for mode in sorted(modes)}
    mopping = (
        OperatingModeBitmask.MOP_ONLY | OperatingModeBitmask.VAC_MOP_COMBO_ONLY
        | OperatingModeBitmask.SCRUBBING | OperatingModeBitmask.MOPPING
        | OperatingModeBitmask.VAC_THEN_MOP
    )
    no_pad = str(detected_pad or "").lower() in ("nopad", "none", "invalid", "")
    if no_pad and any(OperatingModeBitmask(mode) & mopping for mode in modes):
        report.add(
            check, "FAILED",
            f"the regions ask to mop ({decoded}), but detectedPad={detected_pad!r} says that no "
            "pad is fitted. The robot may refuse (NO_MOP_WITHOUT_PAD). Fit a pad and try again.",
        )
    else:
        report.add(
            check, "OK",
            f"requested mode(s) {decoded}, detectedPad={detected_pad!r}. Whether they fit "
            "together is for the robot to decide.",
        )


def _operating_modes(command: Any) -> set[int]:
    modes: set[int] = set()
    for region in field(command, "regions", None) or []:
        params = field(region, "params", None)
        if isinstance(params, dict):
            mode = params.get("operatingMode")
        else:
            mode = getattr(params, "operating_mode", None)
        if mode:
            modes.add(int(mode))
    return modes


# =========================================================================
# The robot's state before and after
# =========================================================================


async def fetch_current_state(robot: Any) -> dict | None:
    """What the robot reports in `ro-currentstate`, or None.

    Read once for everyone who needs it: a server was seen to answer only some of many
    requests in a row."""
    try:
        response = await robot.get_named_shadow("ro-currentstate")
        return (response.payload or {}).get("state", {}).get("reported", {})
    except Exception as exc:  # noqa: BLE001 - this only adds to the test
        _LOGGER.warning("Could not read the robot's state: %s", exc)
        return None


def mission_status_from(reported: dict | None) -> dict | None:
    """What to compare before and after a command. A robot that refuses says so in its
    mission status (`not_ready`, `cond_not_ready`)."""
    if reported is None:
        return None
    status = CurrentStateShadow.from_json(reported).clean_mission_status
    if status is None:
        return None
    return {
        "regions_left": (reported.get("cleanMissionStatus") or {}).get("regions_left"),
        **{name: getattr(status, name) for name in _STATUS_FIELDS},
    }


def _report_mission_status(report: Report, before: dict | None, after: dict | None) -> None:
    if before is None and after is None:
        report.add("Mission status", "SKIPPED", "ro-currentstate not readable this run")
        return

    print("\n== Mission status around the send ==")
    print(f"  before: {before}")
    print(f"   after: {after}")

    check = "Mission status after send"
    after = after or {}
    not_ready = after.get("not_ready")
    conditions = after.get("cond_not_ready") or []
    if not_ready or conditions:
        named = [RobotReadinessState.name_for(c) if isinstance(c, int) else c for c in conditions]
        report.add(
            check, "FAILED",
            f"not_ready={not_ready!r} ({RobotReadinessState.name_for(not_ready)}), "
            f"cond_not_ready={named!r}: the robot seems to refuse to start. Please report this.",
        )
    elif before != after:
        report.add(check, "OK", f"changed: {before!r} -> {after!r}. The robot reacted.")
    else:
        report.add(check, "OK", "unchanged, and the robot gives no reason why it would not start")


# =========================================================================
# Send and watch
# =========================================================================


async def _confirm_show_send_watch(
    robot: Any, command: Any, report: Report, watch_seconds: int, description: str,
    disconnect_after: bool = True, watch_rejected: bool = False,
) -> tuple[list, list]:
    """Show the message, ask, send it and watch: `(timeline events, rejections)`.

    Listens before it sends, because a rejection can come back within milliseconds.
    `watch_rejected` is off because nothing was ever seen on that topic."""
    if not _show_and_confirm(command, description):
        print("Aborted by user -- nothing sent.")
        return [], []

    events: list = []
    rejected: list = []
    watches: list[asyncio.Task[None]] = []
    if watch_seconds > 0:
        print("\n== Listening for what the robot reports ==")
        watches.append(asyncio.create_task(
            _collect(robot.watch_mission_timeline, events, "  [timeline]")
        ))
        if watch_rejected:
            watches.append(asyncio.create_task(
                _collect(robot.watch_rejected_commands, rejected, "  ** REJECTED **")
            ))
        await asyncio.sleep(SUBSCRIBE_SETTLE_SECONDS)

    delivered = await _send(robot, command, report)
    if watches:
        await _watch(watches, watch_seconds)
        print(_summarize_events(events))
        print(_rejection_summary(rejected, delivered))

    if disconnect_after:
        await robot.disconnect()
    return events, rejected


def _show_and_confirm(command: Any, description: str) -> bool:
    # The time is added when the message goes out. Without it here, the message shown
    # would not be the message sent.
    message = {**command.to_json()}
    message.setdefault("time", int(time.time()))
    print(f"\n{description}")
    print(json.dumps(message, indent=2, ensure_ascii=False))
    print('  ("time" is set again when the message is sent)')
    return confirm("\nSend this EXACT payload now? This will move the robot.")


async def _collect(watch: Callable[[], AsyncIterator[Any]], into: list, label: str) -> None:
    async for message in watch():
        print(f"{label} {message}")
        into.append(message)


async def _send(robot: Any, command: Any, report: Report) -> bool:
    """Send, and compare the state before and after. True when the server has the message."""
    reported = await fetch_current_state(robot)
    preflight_pad_vs_mode_check(command, reported, report)
    before = mission_status_from(reported)

    print("\n== Sending ==")
    check = "send_routine_command_via_cmd_topic()"
    delivered = await robot.send_routine_command_via_cmd_topic(command)
    if delivered:
        report.add(check, "OK", "the server confirmed that it has the message (PUBACK)")
    else:
        report.add(
            check, "FAILED",
            "the server did not confirm the message (no PUBACK in time). If the connection "
            "dropped above, try again; otherwise the account may not be allowed to send it.",
        )

    await asyncio.sleep(STATUS_SNAPSHOT_DELAY_SECONDS)
    after = mission_status_from(await fetch_current_state(robot))
    _report_mission_status(report, before, after)
    return bool(delivered)


async def _watch(watches: list[asyncio.Task[None]], seconds: int) -> None:
    print(f"\n== Watching for {seconds}s ==")
    print("(Ctrl+C ends the watch; the command has been sent either way)")
    try:
        # Not gather(): there one watch that fails ends the others.
        done, _ = await asyncio.wait(watches, timeout=seconds)
        for task in done:
            if error := task.exception():
                _LOGGER.error("A watch ended early", exc_info=error)
    except KeyboardInterrupt:
        pass
    finally:
        for task in watches:
            task.cancel()


def _rejection_summary(rejected: list, delivered: bool) -> str:
    if rejected:
        return f"\n== {len(rejected)} REJECTION(S) received, see above. Please report them. =="
    if delivered:
        return (
            "\nNo rejection received. The server had the message, so a robot that did nothing "
            "got it and ignored it."
        )
    return (
        "\nNo rejection received. The server did not confirm the message either, so the robot "
        "may never have got it."
    )


def _summarize_events(events: list) -> str:
    """What the robot reported, in words. Whether it cleaned the right room is for the
    person beside it to say."""
    if not events:
        return (
            "\n== Summary: NO events observed during the watch window ==\n"
            "Most likely nothing happened. An event can also arrive after the watch has ended."
        )
    lines = [f"\n== Summary: {len(events)} event(s) observed =="]
    for event in events:
        lines.extend(_describe_event(event))
    return "\n".join(lines)


def _describe_event(event: Any) -> list[str]:
    """One message of the timeline. `watch_mission_timeline()` gives the answer of the
    robot as it came; an event the library has read is described too."""
    payload = field(event, "payload", None)
    if not isinstance(payload, dict):
        return [_describe_typed_event(event)]

    header = "  mission"
    if payload.get("mission_id"):
        header += f" {payload['mission_id']}"
    if payload.get("nMssn") is not None:
        header += f"  (#{payload['nMssn']} on this robot)"
    out = [header]
    for label, key in (("event", "event"), ("finished", "finEvents")):
        for entry in payload.get(key) or []:
            if isinstance(entry, dict):
                out.append(f"    [{label}] type={entry.get('type')!r} ts={entry.get('ts')!r}")
            else:
                out.append(f"    [{label}] {entry!r}")

    # The robot repeats the command, with the regions it accepted.
    command = payload.get("cmd")
    if isinstance(command, dict):
        region_ids = [r.get("region_id") for r in command.get("regions") or [] if isinstance(r, dict)]
        out.append(
            f"    [echoed back] command={command.get('command')!r} "
            f"initiator={command.get('initiator')!r} regions={region_ids or '(none)'}"
        )
    return out


def _describe_typed_event(event: Any) -> str:
    def values(part: Any, *names: str) -> str:
        return " ".join(f"{name}={field(part, name, None)!r}" for name in names)

    parts = [f"  [{field(event, 'event_type', None)}]"]
    for attribute, names in (
        ("command", ("command", "initiator")),
        ("room", ("region_id", "area", "total_area")),
        ("zone", ("zone_id",)),
    ):
        part = field(event, attribute, None)
        if part is not None:
            parts.append(values(part, *names))
    error = field(event, "error", None)
    if error is not None:
        code = field(error, "value", None)
        text = vendor_error(code)
        parts.append(
            f"** ERROR {code}: {text['title']} **" if text
            else f"** ERROR value={code!r} (not in iRobot's catalogue) **"
        )
    return " ".join(parts)


# =========================================================================
# Lists: nothing is sent
# =========================================================================


async def list_favorites(username: str, password: str, country_code: str, blid: str) -> None:
    """Print the favorites and which of their commands `--send` takes."""
    async with connected_robot(
        username, password, country_code, blid, connect_mqtt=True
    ) as (robot, _report):
        favorites = await robot.get_favorites()

    if not favorites:
        print("No favorites found on this account for this robot.")
        return

    print(f"\n{len(favorites)} favorite(s) found:\n")
    for favorite in favorites:
        print(f"favorite_id={favorite.favorite_id!r}  name={favorite.name!r}")
        if not favorite.command_defs:
            print("  (no command_defs)")
        for i, command in enumerate(favorite.command_defs or []):
            eligible = _is_safe_command_def(command)
            print(
                f"  [{i}] command_type={field(command, 'command_type', '?')!r} "
                f"regions={_region_types(field(command, 'regions', None)) or '(none)'} -- "
                f"{'can be sent' if eligible else 'has a drawn zone, cannot be sent with --send'}"
            )
    print(
        "\nTo test one: roombapy-prime-verify-region-commands --send FAVORITE_ID "
        "--command-index N --i-understand-this-will-move-my-robot "
        "--i-understand-this-is-experimental-and-unconfirmed"
    )


def _is_zone(region_type: Any) -> bool:
    return str(region_type or "").lower().endswith("zid")


def _regions_not_in_snapshot(
    version_ids: Any, zone_names: dict[str, str], known_ids: set[str]
) -> list[str]:
    """The regions that only the map version or the files of the map have."""
    listed = {str(r) for r in version_ids}
    candidates = [*version_ids, *(r for r in zone_names if r not in listed)]
    return [rid for rid in candidates if rid not in known_ids]


async def _zone_names_from_bundle(
    robot: Any, p2map_id: str, map_version: str | None
) -> dict[str, str] | None:
    """`{zone id: name}` from the files of the map, which hold the names of zones.

    None when they could not be read: that is not the same as no names."""
    if not map_version:
        return {}
    try:
        link = await robot.get_map_geojson_link(p2map_id, map_version)
        url = link
        if isinstance(link, dict):
            url = next(
                (v for v in link.values() if isinstance(v, str) and v.startswith("http")), None
            )
        if not url:
            print("  (no download URL in the map bundle response)")
            return {}
        layers = parse_map_bundle(await robot.download_map_bundle(url))
    except Exception as exc:  # noqa: BLE001 - the list of rooms is useful without zone names
        print(f"  (map bundle unreadable: {type(exc).__name__}: {exc})")
        return None

    # Which files a map has differs, so say it: it explains an empty answer.
    print(f"\n  (bundle contains: {', '.join(sorted(layers)) or 'nothing'})")
    names: dict[str, str] = {}
    for layer_name in ("cleanZones", "adHocCleanZones", "policyZones"):
        for feature in (layers.get(layer_name) or {}).get("features") or []:
            if not isinstance(feature, dict):
                continue
            properties = feature.get("properties") or {}
            zone_id = properties.get("id") or feature.get("id")
            name = properties.get("name")
            if not zone_id or not name:
                continue
            if layer_name == "policyZones":
                # Nobody should send the robot into a keep-out zone.
                kind = properties.get("zone_type") or properties.get("type") or "policy"
                name = f"{name} [{kind}]"
            names[str(zone_id)] = str(name)
    return names


async def list_rooms(username: str, password: str, country_code: str, blid: str, p2map_id: str) -> None:
    """Print the rooms and zones of a map with their ids.

    From three places, because none is complete: the map's own list can be older than the
    last edit, the map version has only rooms, and names of zones are in the files."""
    version_names: dict[str, str] = {}
    version_ids: list[str] = []
    async with connected_robot(
        username, password, country_code, blid, connect_mqtt=True
    ) as (robot, _report):
        map_data = await robot.get_map_metadata(p2map_id)
        if not map_data.rooms_metadata:
            print(f"No rooms_metadata found for p2map_id={p2map_id!r}.")
            return
        print(f"\n{len(map_data.rooms_metadata)} room(s) found on map {p2map_id!r}:\n")

        active = map_data.current_map_version
        version = str(active) if active else None
        zone_names = await _zone_names_from_bundle(robot, p2map_id, version)
        if version:
            try:
                version_names = await robot.get_map_region_names(p2map_id, version)
                version_ids = await robot.get_map_region_ids(p2map_id, version)
            except Exception as exc:  # noqa: BLE001 - the other two places still answer
                print(f"  (map version read failed: {exc})")

    for line in _region_lines(map_data.rooms_metadata, zone_names, version_names, version_ids):
        print(line)
    if zone_names:
        print(f"\n  ({len(zone_names)} zone name(s) read from the map bundle)")
    elif zone_names is None:
        print("\n  (the files of the map could not be read, so names of zones may be missing)")
    else:
        print(
            "\n  (no zone names in the files of the map: cleanZones, adHocCleanZones, "
            "policyZones. If the app shows names for these zones, please report it)"
        )
    print(
        "\nTo test one: roombapy-prime-verify-region-commands --send-region "
        "--p2map-id P2MAP_ID --room-id ROOM_ID --region-type rid_or_zid "
        "--i-understand-this-will-move-my-robot "
        "--i-understand-this-is-experimental-and-unconfirmed"
    )


def _region_lines(
    rooms: list[Any], zone_names: dict[str, str] | None,
    version_names: dict[str, str], version_ids: list[str],
) -> list[str]:
    def named(region_id: str, own_name: str | None, *sources: tuple[str, Any]) -> str:
        for source, name in (("map", own_name), *sources):
            if name is not None:
                return f"name={name!r}  [{source}]"
        return "name=None"

    lines: list[str] = []
    known_ids: set[str] = set()
    listed = {str(r) for r in version_ids}
    zone_names = zone_names or {}
    for room in rooms:
        rid = str(room.room_id)
        known_ids.add(rid)
        name = named(rid, room.name, ("bundle", zone_names.get(rid)), ("version", version_names.get(rid)))
        line = f"  room_id={room.room_id!r}  region_type={room.region_type!r}  {name}"
        # The version lists no zones, so a missing zone says nothing.
        if listed and not _is_zone(room.region_type) and rid not in listed:
            line += "   <- NOT in the current map version (deleted?)"
        lines.append(line)

    extra = _regions_not_in_snapshot(version_ids, zone_names, known_ids)
    for rid in extra:
        name = named(rid, None, ("version", version_names.get(rid)), ("bundle", zone_names.get(rid)))
        region_type = "zid (from bundle)" if rid in zone_names else None
        lines.append(f"  room_id={rid!r}  region_type={region_type!r}  {name}   <- not in map metadata")
    if extra:
        lines.append(
            f"\n  ({len(extra)} region(s) that the map's own list does not have yet: it is older "
            "than the last edit)"
        )
    return lines


# =========================================================================
# The stages
# =========================================================================


def _find_command(favorites: list, favorite_id: str, command_index: int) -> tuple[Any, Any] | None:
    """`(favorite, command)`, or None with the reason printed."""
    favorite = next((f for f in favorites if f.favorite_id == favorite_id), None)
    if favorite is None:
        print(f"ERROR: no favorite with favorite_id={favorite_id!r} found on this account.")
        return None
    if not favorite.command_defs or command_index >= len(favorite.command_defs):
        print(f"ERROR: favorite {favorite_id!r} has no command_defs[{command_index}].")
        return None
    return favorite, favorite.command_defs[command_index]


def _refuse_drawn_zone(command: Any) -> bool:
    if _is_safe_command_def(command):
        return False
    print("ABORTED: this command has a zone drawn by hand (TID). Only rooms and zones of the map are sent.")
    return True


async def _send_favorite(
    username: str, password: str, country_code: str, blid: str,
    favorite_id: str, command_index: int, watch_seconds: int,
    build: Callable[[Any], tuple[Any, str]], any_robot: bool = False,
) -> None:
    """Send a stored command in the form that `build` gives it.

    `build` returns the command and what was changed, or None and why there is nothing
    to send. `any_robot` also sends a favorite that belongs to another robot."""
    async with connected_robot(
        username, password, country_code, blid, connect_mqtt=True
    ) as (robot, report):
        print("\n== Fetching favorites ==")
        found = _find_command(await robot.get_favorites(), favorite_id, command_index)
        if found is None:
            return
        favorite, original = found
        if _refuse_drawn_zone(original):
            return
        right_robot = await run_session_preflight_checks(
            robot, original, favorite_id, command_index, report
        )
        if not right_robot and not any_robot:
            print("\nAborted: the favorite belongs to another robot, see above. Nothing was sent.")
            return

        command, change = build(original)
        if command is None:
            print(change)
            return
        await _confirm_show_send_watch(
            robot, command, report, watch_seconds,
            f"Favorite: {favorite.name!r} (favorite_id={favorite_id!r})\n"
            f"command_defs[{command_index}], {change}:",
        )
    print(_STOP_HINT)


async def send_stage_one(
    username: str, password: str, country_code: str, blid: str,
    favorite_id: str, command_index: int, watch_seconds: int,
    any_robot: bool = False,
) -> None:
    """Stage 1: a stored favorite as the library reads it, with its own id."""
    await _send_favorite(
        username, password, country_code, blid, favorite_id, command_index, watch_seconds,
        lambda original: (build_stage_one_command(original, favorite_id), "as the library reads it, with its favorite_id"),
        any_robot,
    )


async def send_stage_one_with_initiator(
    username: str, password: str, country_code: str, blid: str,
    favorite_id: str, command_index: int, watch_seconds: int,
    any_robot: bool = False,
) -> None:
    """Stage 1b: stage 1 with an initiator, and nothing else changed. The library fills in
    "localApp" when it reads a favorite, so `--send` has one already."""
    def build(original: Any) -> tuple[Any, str]:
        command = build_stage_one_b_command(original, favorite_id)
        if command is None:
            return None, (
                f"This favorite has initiator={original.initiator!r} already, so this would send "
                "the same as --send. Use that instead."
            )
        return command, f'with initiator="{_INITIATOR}" and its favorite_id'

    await _send_favorite(
        username, password, country_code, blid, favorite_id, command_index, watch_seconds,
        build, any_robot,
    )


async def send_stage_one_c(
    username: str, password: str, country_code: str, blid: str,
    favorite_id: str, command_index: int, envelope_style: str, watch_seconds: int,
    any_robot: bool = False,
) -> None:
    """Stage 1c: stage 1b inside an envelope, which robots do not react to."""
    def build(original: Any) -> tuple[Any, str]:
        command = _add_initiator_if_missing(original) or original
        command = build_stage_one_command(command, favorite_id)
        return (
            _EnvelopedCommand(command, envelope_style),
            f"with initiator and favorite_id, inside a field {envelope_style!r}",
        )

    await _send_favorite(
        username, password, country_code, blid, favorite_id, command_index, watch_seconds, build,
        any_robot,
    )


async def send_stage_two(
    username: str, password: str, country_code: str, blid: str,
    favorite_id: str, command_index: int, suction_level: int, watch_seconds: int,
    any_robot: bool = False,
) -> None:
    """Stage 2: stage 1b with another suction level."""
    def build(original: Any) -> tuple[Any, str]:
        command, before = build_stage_two_command(original, favorite_id, suction_level)
        return command, (
            f"with suction_level changed ({before!r} -> {suction_level!r}), routine_modified, "
            "initiator and favorite_id"
        )

    await _send_favorite(
        username, password, country_code, blid, favorite_id, command_index, watch_seconds, build,
        any_robot,
    )


async def _send_new_command(
    username: str, password: str, country_code: str, blid: str,
    command: RoutineCommand, watch_seconds: int, description: str,
) -> None:
    async with connected_robot(
        username, password, country_code, blid, connect_mqtt=True
    ) as (robot, report):
        await _confirm_show_send_watch(robot, command, report, watch_seconds, description)
    print(_STOP_HINT)


async def send_stage_three(
    username: str, password: str, country_code: str, blid: str,
    p2map_id: str, room_id: str, region_type: str, watch_seconds: int,
) -> None:
    """Stage 3: one room or zone of the map, without a favorite."""
    if region_type.lower() not in (str(RegionType.RID).lower(), str(RegionType.ZID).lower()):
        print(f"ERROR: --region-type must be 'rid' or 'zid', got {region_type!r}. Use --send-adhoc for 'tid'.")
        return
    command = RoutineCommand(
        # "start": with "clean" the robot did nothing.
        command_type=MissionCommandType.START,
        asset_id=blid,
        map_id=p2map_id,
        regions=[Region(region_id=room_id, region_type=RegionType(region_type.lower()))],
        initiator=_INITIATOR,
    )
    await _send_new_command(
        username, password, country_code, blid, command, watch_seconds,
        f"New command without a favorite: clean room_id={room_id!r} ({region_type}) on map {p2map_id!r}:",
    )


async def send_stage_four(
    username: str, password: str, country_code: str, blid: str,
    p2map_id: str, furniture_id: int, polygon_points: list[tuple[float, float]],
    watch_seconds: int,
) -> None:
    """Stage 4: a zone drawn by hand (TID), which nobody has seen work.

    The tool can check neither value. `furniture_id` has to be a piece of furniture on the
    map. The unit of `polygon_points` is not known; they are sent like other positions."""
    print(
        "\n*** STAGE 4: nobody has seen this work. ***\n"
        "The tool does not check furniture_id and polygon_points. Use values you know are real."
    )
    command = RoutineCommand(
        command_type=MissionCommandType.START,
        asset_id=blid,
        map_id=p2map_id,
        # The region and its polygon belong together by the same id.
        regions=[Region(region_id=_ADHOC_ID, region_type=RegionType.TID)],
        id_multipolys=[CommandPolygon(
            polygon_id=_ADHOC_ID,
            poly=list(polygon_points),
            metadata=CommandPolygonMetadata(furniture_id=furniture_id),
        )],
    )
    await _send_new_command(
        username, password, country_code, blid, command, watch_seconds,
        f"Drawn zone (TID) id={_ADHOC_ID!r}, furniture_id={furniture_id!r}, "
        f"{len(polygon_points)} polygon point(s), on map {p2map_id!r}:",
    )


# =========================================================================
# Command line
# =========================================================================


def _parse_polygon_points(raw: str) -> list[tuple[float, float]] | None:
    """`"x1,y1 x2,y2"` as a list of points, or None when it does not look like that."""
    try:
        return [tuple(float(v) for v in pair.split(",")) for pair in raw.split()]
    except ValueError:
        return None


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Sends a room command to a Prime robot in small steps and watches what it does. "
            "The two --list options send nothing. Every --send option MOVES THE ROBOT."
        )
    )
    add_account_arguments(parser)

    parser.add_argument(
        "--list-favorites", action="store_true",
        help="List the favorites and which of them can be sent. Sends nothing.",
    )
    parser.add_argument(
        "--list-rooms", action="store_true",
        help="List the rooms and zones of --p2map-id with their ids. Sends nothing.",
    )
    parser.add_argument(
        "--send", metavar="FAVORITE_ID", default=None,
        help="Stage 1: send this favorite as the library reads it.",
    )
    parser.add_argument(
        "--send-with-initiator", metavar="FAVORITE_ID", default=None,
        help=f'Stage 1b: the same with initiator="{_INITIATOR}". Not needed: --send has one already.',
    )
    parser.add_argument(
        "--send-enveloped", metavar="FAVORITE_ID", default=None,
        help="Stage 1c: the same inside an envelope. Robots do not react to this form.",
    )
    parser.add_argument(
        "--envelope-style", choices=("cmd", "cmdJson"), default="cmd",
        help="With --send-enveloped: the field that holds the command (default: cmd).",
    )
    parser.add_argument(
        "--send-modified", metavar="FAVORITE_ID", default=None,
        help="Stage 2: send this favorite with the suction level of --suction-level.",
    )
    parser.add_argument(
        "--suction-level", type=int, default=None, help="Required for --send-modified.",
    )
    parser.add_argument(
        "--command-index", type=int, default=0,
        help="Which command of the favorite to send (default: 0, the first).",
    )
    parser.add_argument(
        "--send-region", action="store_true",
        help="Stage 3: clean --room-id on --p2map-id, without a favorite.",
    )
    parser.add_argument(
        "--p2map-id", default=None,
        help="Required for --list-rooms, --send-region and --send-adhoc.",
    )
    parser.add_argument("--room-id", default=None, help="An id from --list-rooms. Required for --send-region.")
    parser.add_argument("--region-type", default=None, help="'rid' for a room, 'zid' for a zone. Required for --send-region.")
    parser.add_argument(
        "--send-adhoc", action="store_true",
        help="Stage 4: clean a zone drawn by hand. Nobody has seen this work. Needs --p2map-id, "
        "--furniture-id, --polygon-points and --i-acknowledge-this-is-the-highest-risk-tier.",
    )
    parser.add_argument(
        "--furniture-id", type=int, default=None,
        help="A piece of furniture that is on the map. Required for --send-adhoc.",
    )
    parser.add_argument(
        "--polygon-points", default=None,
        help='The zone as "x1,y1 x2,y2 x3,y3 ...", in an unknown unit. Required for --send-adhoc.',
    )
    parser.add_argument(
        "--watch-seconds", type=int, default=60,
        help="How long to watch after sending (default: 60, 0 for not at all).",
    )
    parser.add_argument(
        "--i-know-the-robot-id-differs", action="store_true",
        help="Send a favorite although it belongs to another robot of the account.",
    )
    parser.add_argument("--i-understand-this-will-move-my-robot", action="store_true")
    parser.add_argument("--i-understand-this-is-experimental-and-unconfirmed", action="store_true")
    parser.add_argument("--i-acknowledge-this-is-the-highest-risk-tier", action="store_true")
    return parser


def _what_is_missing(args: argparse.Namespace) -> str | None:
    """Why this call cannot run. Checked before anyone types a password."""
    if args.list_favorites:
        return None
    if args.list_rooms:
        return None if args.p2map_id else "--list-rooms needs --p2map-id."
    if not args.i_understand_this_will_move_my_robot:
        return "--i-understand-this-will-move-my-robot is missing. This sends a real command that moves the robot."
    if not args.i_understand_this_is_experimental_and_unconfirmed:
        return "--i-understand-this-is-experimental-and-unconfirmed is missing. Read --help first."
    if args.send_modified and args.suction_level is None:
        return "--send-modified needs --suction-level."
    if args.send_region and not (args.p2map_id and args.room_id and args.region_type):
        return "--send-region needs --p2map-id, --room-id, and --region-type."
    if args.send_adhoc:
        if not args.i_acknowledge_this_is_the_highest_risk_tier:
            return "--i-acknowledge-this-is-the-highest-risk-tier is missing. Nobody has seen this work."
        if not (args.p2map_id and args.furniture_id is not None and args.polygon_points):
            return "--send-adhoc needs --p2map-id, --furniture-id, and --polygon-points."
        if _parse_polygon_points(args.polygon_points) is None:
            return '--polygon-points must look like "x1,y1 x2,y2 x3,y3 ...".'
    return None


def _action(args: argparse.Namespace, username: str, password: str) -> Coroutine[Any, Any, None]:
    """What the user asked for. When there are several, the first in this order."""
    account = (username, password, args.country_code, args.blid)
    index, watch = args.command_index, args.watch_seconds
    any_robot = args.i_know_the_robot_id_differs
    if args.list_favorites:
        return list_favorites(*account)
    if args.list_rooms:
        return list_rooms(*account, args.p2map_id)
    if args.send:
        return send_stage_one(*account, args.send, index, watch, any_robot)
    if args.send_with_initiator:
        return send_stage_one_with_initiator(*account, args.send_with_initiator, index, watch, any_robot)
    if args.send_enveloped:
        return send_stage_one_c(*account, args.send_enveloped, index, args.envelope_style, watch, any_robot)
    if args.send_modified:
        return send_stage_two(*account, args.send_modified, index, args.suction_level, watch, any_robot)
    if args.send_region:
        return send_stage_three(*account, args.p2map_id, args.room_id, args.region_type, watch)
    points = _parse_polygon_points(args.polygon_points) or []
    return send_stage_four(*account, args.p2map_id, args.furniture_id, points, watch)


def main() -> None:
    args = _build_parser().parse_args()
    require_blid(args)
    if not (
        args.list_favorites or args.list_rooms or args.send or args.send_with_initiator
        or args.send_enveloped or args.send_modified or args.send_region or args.send_adhoc
    ):
        print(
            "Nothing to do. Use --list-favorites or --list-rooms, which send nothing, or one of "
            "--send, --send-with-initiator, --send-modified, --send-region, --send-adhoc."
        )
        return
    missing = _what_is_missing(args)
    if missing:
        print(f"Aborted: {missing}")
        sys.exit(1)
    username, password = resolve_credentials(args)
    sys.exit(run_script(_action(args, username, password)))


if __name__ == "__main__":
    main()
