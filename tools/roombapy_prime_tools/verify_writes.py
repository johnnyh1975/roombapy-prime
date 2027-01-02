"""Try one call that changes something, or one answer that few accounts have shown.

    roombapy-prime-verify-writes --list
    roombapy-prime-verify-writes schedules
    roombapy-prime-verify-writes set_map_name --new-name "Test" \\
        --i-understand-this-writes-to-my-robot

`--list` says what each check does and what to look at afterwards. A check marked `read`
changes nothing. The others need the flag.

Most of them send back what is there already. A made-up value would only show how the
server takes nonsense: a schedule without days and commands gives HTTP 500, and that says
nothing about schedules. Without anything to send back a check is skipped.

Deleting a map, resetting the robot and resetting its parts are left out: nobody should
lose a map to find out that deleting works."""

from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _dist_version
from typing import Any

from roombapy_prime import __version__ as CORE_VERSION
from roombapy_prime.ids import id_problem
from roombapy_prime.models import CleanScoreResponse, parse_automations
from roombapy_prime.models.mission_history import parse_mission_history
from roombapy_prime.models.schedules_dnd import (
    DNDDailySchedule,
    DNDEndsAt,
    DNDStatusResponse,
    HouseholdSchedule,
    ScheduleOptions,
    SchedulesResponse,
)

from ._cli import (
    add_account_arguments,
    confirm,
    connected_robot,
    require_blid,
    resolve_credentials,
    run_script,
)
from .diagnostics import Report

#: The library and the tools are two packages, and `pip install --upgrade` of one leaves
#: the other as it was.
try:
    TOOLS_VERSION = _dist_version("roombapy-prime-tools")
except PackageNotFoundError:
    TOOLS_VERSION = "unknown"


@dataclass(frozen=True)
class NoResult:
    """The check ran and did not answer its question. That is no pass and no failure."""

    detail: str


@dataclass(frozen=True)
class WriteCheck:
    """One thing a tester can try."""

    name: str
    #: A key of `_RISK_NOTE`.
    risk: str
    summary: str
    #: What to look at afterwards: an accepted call is not always one that did something.
    verify_by: str
    runner: Callable[[Any, argparse.Namespace], Awaitable[Any]]
    extra_args: tuple[str, ...] = ()


_RISK_NOTE = {
    "read": "reads only, changes nothing",
    "safe": "reversible, and resends what is already there",
    "changes": "changes something; to undo it, set it back yourself",
    "risky": "creates something you may have to remove by hand",
}


# =========================================================================
# Helpers
# =========================================================================


def _failure_detail(exc: BaseException) -> str:
    """The error with what the server said, which its message leaves out."""
    detail = f"{type(exc).__name__}: {exc}"
    body = getattr(exc, "raw_response", None)
    if body:
        detail += f"\n      server said: {str(body)[:800]}"
    return detail


def _indent_json(data: Any, indent: int = 3) -> str:
    try:
        text = json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        text = repr(data)
    return "\n".join(" " * indent + line for line in text.splitlines())


def _unread(raw_count: int, parsed_count: int, indent: int = 3) -> bool:
    """Say so when the library read less than the server sent. Otherwise an answer it
    cannot read would look like an empty account."""
    if raw_count == parsed_count:
        return False
    pad = " " * indent
    print(
        f"{pad}DISAGREEMENT: the server sent {raw_count}, and this library read {parsed_count}.\n"
        f"{pad}The library is wrong, not your account. Please report this."
    )
    return True


async def _pick_map(robot: Any, args: argparse.Namespace) -> tuple[str, dict[str, Any]]:
    """The map from `--p2map-id`, else the first one: `(id, its entry)`."""
    maps = await robot.get_active_map_versions()
    if not maps:
        raise RuntimeError("this robot has no saved maps")
    p2map_id = args.p2map_id or maps[0].get("p2map_id")
    entry = next((m for m in maps if isinstance(m, dict) and m.get("p2map_id") == p2map_id), None)
    if entry is None:
        raise RuntimeError("--p2map-id is none of this robot's maps")
    return p2map_id, entry


async def _household_id(robot: Any, args: argparse.Namespace) -> str:
    """The household to ask, and say which one: the wrong one answers with nothing, just
    like an empty one."""
    if args.household_id:
        print(f"   household {args.household_id} (from --household-id)")
        return str(args.household_id)
    household_id = await robot.get_household_id()
    if not household_id:
        raise RuntimeError("could not determine a household id for this account")
    print(f"   household {household_id} (the one with this robot; override with --household-id)")
    return str(household_id)


# =========================================================================
# Schedules
# =========================================================================

#: Not printed, because the output is meant for a public issue.
_HOUSEHOLD_MASK_KEYS = frozenset({"owner_cognito_id", "household_users"})


def _masked(data: Any) -> Any:
    if isinstance(data, dict):
        return {
            k: "[MASKED]" if k.lower() in _HOUSEHOLD_MASK_KEYS else _masked(v)
            for k, v in data.items()
        }
    if isinstance(data, list):
        return [_masked(item) for item in data]
    return data


def _household_entries(raw: Any) -> list[dict[str, Any]]:
    """The households of an answer: a list, or one household alone."""
    if isinstance(raw, list):
        return [entry for entry in raw if isinstance(entry, dict)]
    if isinstance(raw, dict) and ("household_id" in raw or "household_robots" in raw):
        return [raw]
    return []


def _raw_containers(raw: Any) -> list[Any]:
    containers = raw.get("household_schedules") if isinstance(raw, dict) else None
    return containers if isinstance(containers, list) else []


def _raw_schedule_count(raw: Any) -> int:
    """How many schedules the server sent, counted without the library's parser."""
    return sum(len(c.get("schedules") or []) for c in _raw_containers(raw) if isinstance(c, dict))


def _parse_schedules(raw: Any) -> list[HouseholdSchedule]:
    if not isinstance(raw, dict):
        return []
    return [
        HouseholdSchedule.from_json(entry)
        for container in SchedulesResponse.from_json(raw).household_schedules
        for entry in container.schedules
        if isinstance(entry, dict)
    ]


async def _list_schedules(robot: Any, _args: argparse.Namespace) -> Any:
    """Every household and its schedules: what the server sent, then what was read."""
    raw_households = await robot.get_user_households()
    print("   raw get_user_households() response:")
    print(_indent_json(_masked(raw_households)))
    entries = _household_entries(raw_households)
    print(f"   {len(entries)} household(s) recognised in that response")
    if raw_households and not entries:
        print(
            "   The answer above is not empty, but no household could be read from it. That is a\n"
            "   parsing gap in this tool, not an empty account. Please report the answer."
        )

    summary = [await _household_schedules(robot, household) for household in entries]
    if not summary:
        return NoResult(
            "no household could be read from this account, see the answer above; this is not the "
            "same as having no schedules"
        )
    if all(entry.get("raw_schedule_count") == 0 for entry in summary):
        return NoResult(
            f"{len(summary)} household(s) asked, none has a schedule. If the app shows one, "
            "please report it"
        )
    return summary


async def _household_schedules(robot: Any, household: dict[str, Any]) -> dict[str, Any]:
    household_id = household.get("household_id") or household.get("id")
    if not household_id:
        print("     (a household without household_id, see above)")
        return {"household_id": None, "error": "no household_id in entry"}
    household_id = str(household_id)
    print(f"\n     household {household_id}:")
    try:
        raw = await robot.get_schedules_raw(household_id)
    except Exception as exc:  # noqa: BLE001 - the next household may answer
        print(f"       {_failure_detail(exc)}")
        return {"household_id": household_id, "error": str(exc)}

    print("       raw get_schedules() response:")
    print(_indent_json(raw, indent=7))
    parsed = _parse_schedules(raw)
    print(f"       parsed: {len(parsed)} schedule(s)")
    for i, schedule in enumerate(parsed):
        options, start = schedule.options, schedule.options.start
        print(
            f"       [{i}] schedule_id={schedule.schedule_id!r} enabled={options.enabled} "
            f"frequency={options.frequency} "
            f"start={None if start is None else (start.day, start.hour, start.min)}"
        )
    raw_count = _raw_schedule_count(raw)
    _unread(raw_count, len(parsed), indent=7)
    return {
        "household_id": household_id,
        "raw_schedule_count": raw_count,
        "parsed_schedule_count": len(parsed),
    }


async def _create_and_delete_schedule(robot: Any, args: argparse.Namespace) -> Any:
    """Copy a schedule under another name, switched off, and offer to delete the copy."""
    household_id = await _household_id(robot, args)
    raw = await robot.get_schedules_raw(household_id)
    parsed = _parse_schedules(raw)
    if not parsed:
        _explain_no_schedule(household_id, raw)
        return None

    options = _copy_of(parsed[0].options, args.schedule_name)
    print("   request body (as sent):")
    print(_indent_json({"schedules": [{"options": options.to_json()}]}, indent=5))
    if not confirm("Create this schedule now? It is switched off."):
        return None
    created = await robot.create_schedules(household_id, [options])
    print(f"   created: {created}")

    if confirm("Delete the schedule that was just created?"):
        schedule_id = (created or {}).get("household_schedule_id")
        if schedule_id:
            await robot.delete_schedule(household_id, str(schedule_id))
            print("   deleted again")
        else:
            print("   the answer has no household_schedule_id; please delete the schedule in the app")
    return created


def _copy_of(template: ScheduleOptions, name: str) -> ScheduleOptions:
    print(f"   copying an existing schedule as {name!r}, DISABLED")
    if template.created_time is None:
        print("   (it has no server-assigned fields to drop)")
    else:
        print("   deliberately NOT sent, because the server sets it:")
        print(f"     created_time = {template.created_time!r}")
    return dataclasses.replace(template, name=name, enabled=False, created_time=None)


def _explain_no_schedule(household_id: str, raw: Any) -> None:
    count = _raw_schedule_count(raw)
    if count:
        print(
            f"   The server sent {count} schedule(s) and none could be read. That is a\n"
            "   bug here, not something wrong with your account. Please report this output."
        )
        return
    print(
        f"   Household {household_id} has no schedule to copy. If the app shows one for this\n"
        "   robot, it may belong to another household: try --household-id, and please report it."
    )


# =========================================================================
# Quiet hours
# =========================================================================


async def _set_dnd(robot: Any, args: argparse.Namespace) -> Any:
    """Send the quiet hours of the account back."""
    household_id = await _household_id(robot, args)
    current = await robot.get_dnd_settings(household_id)
    print(f"   current do-not-disturb settings: {current}")
    # Either the daily times or the one end, never both.
    if current.daily_start is not None and current.daily_end is not None:
        variant, body = "daily", DNDDailySchedule(current.daily_start, current.daily_end).to_json()
    elif current.ends_at is not None:
        variant, body = "ends-at", DNDEndsAt(current.ends_at).to_json()
    else:
        return NoResult(
            "no quiet hours set on this account, so there is nothing to send back. Set some in "
            "the app and run `dnd_read` first"
        )
    print(f"   variant: {variant}")
    print("   request body (as sent):")
    print(_indent_json(body, indent=5))
    if not confirm("Send the SAME settings back unchanged?"):
        return None
    return await robot.set_dnd_settings(household_id, body)


async def _dnd_read(robot: Any, args: argparse.Namespace) -> Any:
    """Read the quiet hours."""
    household_id = await _household_id(robot, args)
    print("   GET .../settings/dnd  (read only, nothing is sent)")
    try:
        raw = await robot.get_dnd_settings_raw(household_id)
    except Exception as exc:  # noqa: BLE001 - whatever fails is the result
        print(f"       {_failure_detail(exc)}")
        return NoResult(f"the endpoint did not answer: {type(exc).__name__}")
    print("   raw response:")
    print(_indent_json(raw))
    if not isinstance(raw, dict):
        return NoResult("the answer is not an object, see above")

    parsed = DNDStatusResponse.from_json(raw)
    print("   parsed:", parsed)
    for label, value in (("dailyStart", parsed.daily_start), ("dailyEnd", parsed.daily_end)):
        _print_clock(label, value)

    def filled(values: Any) -> int:
        return sum(1 for value in values if value not in (None, {}, [], ""))

    fields = filled((parsed.daily_start, parsed.daily_end, parsed.ends_at, parsed.status))
    if _unread(filled(raw.values()), fields):
        return NoResult("the answer has fields that this library does not know, see above")
    if not fields:
        return NoResult(
            "no quiet hours are configured on this account. This check helps with an account "
            "that has set them in the app"
        )
    return [{"populated_fields": fields}]


def _print_clock(label: str, value: Any) -> None:
    """The value as a time of day, for the tester to compare with the app."""
    if isinstance(value, int) and 0 <= value <= 1439:
        print(f"     {label} = {value}  -> {value // 60:02d}:{value % 60:02d} if minutes since midnight")
    elif value is not None:
        print(f"     {label} = {value!r}  -> NOT a minutes-since-midnight value. Please report it")


# =========================================================================
# Maps and favorites
# =========================================================================


async def _set_map_name(robot: Any, args: argparse.Namespace) -> Any:
    if not args.new_name:
        return NoResult("it needs the new name: --new-name")
    p2map_id, entry = await _pick_map(robot, args)
    print(f"   renaming map {p2map_id}")
    print(f"   from {entry.get('name')!r} to {args.new_name!r}")
    if not confirm("Rename the map now? To undo it, run this again with the old name."):
        return None
    return await robot.set_map_name(p2map_id, args.new_name)


async def _set_map_orientation(robot: Any, args: argparse.Namespace) -> Any:
    """Turn a map to `--orientation` in radians, or send back what it has."""
    p2map_id, entry = await _pick_map(robot, args)
    orientation = args.orientation
    if orientation is None:
        current = entry.get("user_orientation_rad")
        orientation = current if isinstance(current, (int, float)) else 0.0
        print(f"   resending the map's current orientation ({orientation} rad)")
    else:
        print(f"   setting orientation {orientation} rad on map {p2map_id}")
        print(f"   it is {entry.get('user_orientation_rad')} now; note it down to undo this")
    if not confirm("Send this orientation now?"):
        return None
    return await robot.set_map_orientation(p2map_id, float(orientation))


async def _clean_score(robot: Any, _args: argparse.Namespace) -> Any:
    """Read how dirty each room is."""
    maps = await robot.get_active_map_versions()
    ids = [m["p2map_id"] for m in maps or [] if isinstance(m, dict) and m.get("p2map_id")]
    if not ids:
        return NoResult("no maps on this robot, so there is nothing to score")
    summary = [await _map_clean_score(robot, str(p2map_id)) for p2map_id in ids]
    if all("error" in entry for entry in summary):
        return NoResult("the server refused every map, see above")
    return summary


async def _map_clean_score(robot: Any, p2map_id: str) -> dict[str, Any]:
    print(f"\n   map {p2map_id}")
    print(f"   GET /v1/p2maps/clean-score?p2map_id={p2map_id}")
    try:
        raw = await robot.get_clean_score_raw(p2map_id)
    except Exception as exc:  # noqa: BLE001 - the next map may answer
        print(f"       {_failure_detail(exc)}")
        return {"p2map_id": p2map_id, "error": str(exc)}
    print("       raw response:")
    print(_indent_json(raw, indent=7))

    rooms = [r for entry in CleanScoreResponse.from_json(raw).clean_scores for r in entry.regions]
    print(f"       parsed: {len(rooms)} room score(s)")
    for room in rooms:
        print(f"         region {room.region_id}: {room.clean_score}  (updated {room.updated_ts})")
    entries = raw.get("clean_scores") if isinstance(raw, dict) else None
    raw_count = sum(len(e.get("regions") or []) for e in entries or [] if isinstance(e, dict))
    _unread(raw_count, len(rooms), indent=7)
    return {"p2map_id": p2map_id, "raw_room_count": raw_count, "parsed_room_count": len(rooms)}


async def _order_favorite(robot: Any, _args: argparse.Namespace) -> Any:
    """Move the first favorite to the first place, where it is already."""
    favorites = await robot.get_favorites()
    if not favorites:
        raise RuntimeError("this account has no favorites to reorder")
    favorite_id = favorites[0].favorite_id
    if not favorite_id:
        raise RuntimeError(f"could not read a favorite id from {favorites[0]!r}")
    print(f"   moving favorite {favorite_id} to position 0 -- where it already is")
    if not confirm("Send this now?"):
        return None
    return await robot.order_favorite(str(favorite_id), insert_at=0)


async def _time_estimates(robot: Any, _args: argparse.Namespace) -> Any:
    result = await robot.get_time_estimates()
    print(f"   response:\n   {result}")
    return result


# =========================================================================
# Settings
# =========================================================================

#: `(key, what it is, what its values mean)`. The keys are the ones the app writes
#: (`RobotServiceHandler.settingFromKey`, app 3.0.0), and six more that every robot seen so
#: far has. A dotted key is an address to write to; it is read inside its parent.
#: https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#settings
_SETTING_PROBES: tuple[tuple[str, str, str], ...] = (
    ("chrgLrPtrn", "charge light ring pattern", "0, 1, 2"),
    ("audio.volume", "audio volume", "percent"),
    ("padDryDur", "mop dry duration", "hours; which ones are valid is not known"),
    ("pwAreaInterval", "pad wash area interval", "number; its unit is not known"),
    (
        "autoevacFreq", "auto-evacuation frequency",
        "0/1/2 = every / every 2nd / every 3rd routine; 4 = on dock return; 10-50 = by area",
    ),
    ("padWashAllowed", "pad washing allowed", "a number, not yes or no"),
    ("pwHeat", "pad wash heated water", "0, 1, 2"),
    (
        "pwReturn", "mop wash frequency",
        "TWO RANGES: 0/1/2 = by room / by time / by area; 100/101/102 = before and after "
        "routines / also during refills / also between rooms",
    ),
    ("pwTimeInterval", "pad wash time interval", "number"),
    ("padWetness.padPlate", "pad plate wetness", "a level"),
    ("carpetBoost", "carpet boost", "yes or no"),
    ("twoPass", "two-pass cleaning", "yes or no"),
    ("noAutoPasses", "disable automatic passes", "yes or no"),
    ("ecoCharge", "eco charge", "yes or no"),
    ("audio", "audio settings", 'an object: {"volume": n}'),
    ("padWetness", "pad wetness", "an object with three levels"),
)

_ABSENT = object()


def _find_setting(settings: dict[str, Any], key: str) -> Any:
    """The value of a setting, or `_ABSENT`. A dotted key is looked up in its parent."""
    if key in settings:
        return settings[key]
    parent, dot, child = key.partition(".")
    container = settings.get(parent)
    if dot and isinstance(container, dict):
        return container.get(child, _ABSENT)
    return _ABSENT


def _resolve_probes(
    current: dict[str, Any],
) -> tuple[list[tuple[str, str, str, Any]], list[str]]:
    """The settings to try, with their values, and the keys this robot does not have."""
    present: list[tuple[str, str, str, Any]] = []
    missing: list[str] = []
    for key, label, note in _SETTING_PROBES:
        value = _find_setting(current, key)
        if value is _ABSENT:
            missing.append(key)
        else:
            present.append((key, label, note, value))
    return present, missing


def _reported_settings(raw: Any) -> dict[str, Any] | None:
    """The settings in an answer of the shadow, or None when there are none."""
    state = getattr(raw, "payload", None)
    if state is None:
        state = getattr(raw, "state", None)
    if state is None:
        state = raw
    if isinstance(state, dict) and "state" in state:
        state = state["state"]
    if hasattr(state, "reported"):
        state = state.reported
    elif isinstance(state, dict) and "reported" in state:
        state = state["reported"]
    return state if isinstance(state, dict) else None


async def _settings_roundtrip(robot: Any, _args: argparse.Namespace) -> Any:
    """Send each setting back with the value it has, and read it again."""
    current = _reported_settings(await robot.get_named_shadow("rw-settings"))
    if current is None:
        return NoResult("the settings (rw-settings) of this robot could not be read")
    print("   rw-settings keys on this robot:")
    print(_indent_json(sorted(current), indent=5))

    present, missing = _resolve_probes(current)
    if missing:
        print(f"   not on this robot: {', '.join(missing)}")
    if not present:
        return NoResult("this robot has none of the settings this check knows. Please report the keys above")

    results = []
    for key, label, note, value in present:
        print(f"\n   {key} = {value!r}   ({label}; {note})")
        if not confirm(f"Resend {key} at its current value {value!r}?"):
            print("      skipped")
            continue
        results.append(await _resend_setting(robot, key, value))
    return results or NoResult("every field was skipped")


async def _resend_setting(robot: Any, key: str, value: Any) -> dict[str, Any]:
    try:
        await robot.set_setting(key, value)
    except Exception as exc:  # noqa: BLE001 - the next setting may work
        print(f"      write FAILED: {_failure_detail(exc)}")
        return {"key": key, "write": "failed"}
    after = _find_setting(_reported_settings(await robot.get_named_shadow("rw-settings")) or {}, key)
    agreed = after == value
    print(
        f"      write accepted; read back {'nothing' if after is _ABSENT else repr(after)} "
        f"({'unchanged, as intended' if agreed else 'CHANGED -- unexpected'})"
    )
    return {"key": key, "write": "ok", "read_back_matches": agreed}


# =========================================================================
# Other answers
# =========================================================================


async def _firmware_catalogue(robot: Any, _args: argparse.Namespace) -> Any:
    raw = await robot.get_firmware_raw()
    print(f"   response type: {type(raw).__name__}")
    if isinstance(raw, dict):
        print(f"   top-level keys: {sorted(raw)}")
    elif isinstance(raw, list):
        print(f"   {len(raw)} entries")
        if raw and isinstance(raw[0], dict):
            print(f"   first entry keys: {sorted(raw[0])}")
    return raw


async def _timeline_request(robot: Any, _args: argparse.Namespace) -> Any:
    """Ask for the timeline. The answer comes on a topic that this check does not watch."""
    request_id = await robot.request_mission_timeline()
    print(f"   requested timeline with timelineRequestId={request_id}")
    print(
        "   to see the answer, run roombapy-prime-verify-mission-timeline at the same time"
    )
    return request_id


def _raw_automation_count(raw: Any) -> int:
    """How many entries the server sent, readable or not. Which key holds them is not
    known, so the first list counts."""
    if isinstance(raw, list):
        return len(raw)
    if isinstance(raw, dict):
        return next((len(value) for value in raw.values() if isinstance(value, list)), 0)
    return 0


async def _automations(robot: Any, _args: argparse.Namespace) -> Any:
    """Read the automations: a favorite that starts when another service says so."""
    print("   GET /v1/user/automations")
    try:
        raw = await robot.get_automations_raw()
    except Exception as exc:  # noqa: BLE001 - whatever fails is the result
        print(f"       {_failure_detail(exc)}")
        return NoResult(f"the server refused: {type(exc).__name__}. That is worth reporting too")
    print("   raw response:")
    print(_indent_json(raw))

    parsed = parse_automations(raw)
    print(f"   parsed: {len(parsed)} automation(s)")
    for entry in parsed:
        print(
            f"     {entry.automation_id}: type={entry.automation_type} "
            f"enabled={entry.enabled} favorite={entry.favorite_id}"
        )
    if _unread(_raw_automation_count(raw), len(parsed)):
        return NoResult("the server sent automations that this library cannot read, see above")
    if not parsed:
        return NoResult("the server answered without an automation, see above")
    return [{"automations": len(parsed)}]


_HISTORY_FIELDS = (
    "mission_id", "robot_id", "start_time", "timestamp", "duration_m", "square_feet_covered",
    "error_code", "done_raw", "number_of_evacuations", "minutes_running",
)


async def _mission_history(robot: Any, _args: argparse.Namespace) -> Any:
    """Read the mission history and say what the answer looks like."""
    raw = await robot.get_mission_history(robot.blid)
    lists = [raw] if isinstance(raw, list) else []
    print("   raw response, outermost level:")
    if isinstance(raw, dict):
        print(f"     dict with keys {sorted(raw)}")
        for key, value in raw.items():
            if isinstance(value, list):
                lists.append(value)
            kind = f"list[{len(value)}]" if isinstance(value, list) else type(value).__name__
            print(f"       {key}: {kind}")
    else:
        print(f"     {type(raw).__name__}" + (f" with {len(raw)} entries" if lists else ""))

    parsed = parse_mission_history(raw)
    entries = max(lists, key=len, default=[])
    print(f"\n   parser produced {len(parsed)} entries")
    if entries and not parsed:
        print(
            f"   ** the answer holds {len(entries)} entries and the parser saw none -- the "
            "envelope key is wrong, not the history **"
        )
    if parsed:
        _print_mission(parsed[0])
        if isinstance(entries[0], dict):
            print("\n   raw keys on the first entry:")
            print(_indent_json(sorted(entries[0]), indent=5))
    if not parsed and not entries:
        return NoResult("this robot reports no missions")
    return {"raw_count": len(entries), "parsed_count": len(parsed)}


def _print_mission(mission: Any) -> None:
    print("\n   first entry, field by field:")
    for name in _HISTORY_FIELDS:
        print(f"     {name:24} {getattr(mission, name)!r}")
    problem = id_problem(mission.mission_id)
    if problem is not None:
        print(
            f"\n   ** mission_id is not a well-formed ULID: {problem} **\n"
            "      Please report this. The robot is right about its own ids, so the library "
            "may expect the wrong form."
        )


async def _command_as(robot: Any, args: argparse.Namespace, command: str, note: str) -> Any:
    initiator = args.initiator or "homeassistant"
    question = (
        "Start cleaning the WHOLE HOME now? Only the button on the robot or the app stops it."
        if command == "start" else "Make the robot chirp now?"
    )
    if not confirm(question):
        return None
    accepted = await robot.send_simple_command(command, initiator=initiator)
    return {"initiator_sent": initiator, "publish_acknowledged": accepted, "note": note}


async def _initiator_probe(robot: Any, args: argparse.Namespace) -> Any:
    """Make the robot chirp under another initiator."""
    return await _command_as(
        robot, args, "find", "acknowledged by the server, not by the robot: listen for the chirp"
    )


async def _initiator_mission(robot: Any, args: argparse.Namespace) -> Any:
    """Start a mission under another initiator: only a mission is listed in the app."""
    return await _command_as(
        robot, args, "start", "a clean should start now: read its entry in the app's timeline"
    )


# =========================================================================
# The list
# =========================================================================

_PASTE = "paste the whole output into an issue; there is nothing to look at in the app"

CHECKS: tuple[WriteCheck, ...] = (
    WriteCheck(
        name="schedules",
        risk="read",
        summary="lists every household and its schedules",
        verify_by="compare the list with the app, and report a schedule that is missing here",
        runner=_list_schedules,
    ),
    WriteCheck(
        name="dnd_read",
        risk="read",
        summary="reads the quiet hours",
        verify_by=(
            "compare the times with the app and paste the whole output into an issue. This helps "
            "only with quiet hours set in the app: nobody has seen such an answer yet"
        ),
        runner=_dnd_read,
    ),
    WriteCheck(
        name="firmware_catalogue",
        risk="read",
        summary="reads the list of firmware releases",
        verify_by=(
            f"{_PASTE}. HTTP 403 is not a failure of your account: the server refused another "
            "account too"
        ),
        runner=_firmware_catalogue,
    ),
    WriteCheck(
        name="custom_initiator",
        risk="safe",
        summary="makes the robot chirp with a command from `homeassistant` instead of `localApp`",
        verify_by=(
            "listen: a chirp means that the server takes any initiator, as it did on one robot. "
            "If there is none, try --initiator openHAB, which the app knows. The app lists no "
            "mission for it"
        ),
        runner=_initiator_probe,
        extra_args=("--initiator",),
    ),
    WriteCheck(
        name="timeline_request",
        risk="read",
        summary="asks the robot to report its mission timeline now",
        verify_by=(
            "watch for the answer with roombapy-prime-verify-mission-timeline while the robot "
            "cleans. An idle robot does not answer, and that is not a failure. The app shows "
            "nothing"
        ),
        runner=_timeline_request,
    ),
    WriteCheck(
        name="settings_roundtrip",
        risk="safe",
        summary="sends each setting back with the value it has",
        verify_by=(
            "open the settings in the iRobot app: they should be as before. Paste the whole "
            "output into an issue. A stored value need not have an effect; `schedHold` has none"
        ),
        runner=_settings_roundtrip,
    ),
    WriteCheck(
        name="automations",
        risk="read",
        summary="reads automations with other services, which are not schedules",
        verify_by=(
            "paste the whole output into an issue, also when the server refuses. It helps most "
            "with an automation set up in the app"
        ),
        runner=_automations,
    ),
    WriteCheck(
        name="mission_history",
        risk="read",
        summary="reads the mission history and says what the answer looks like",
        verify_by=_PASTE,
        runner=_mission_history,
    ),
    WriteCheck(
        name="clean_score",
        risk="read",
        summary="reads how dirty each room is",
        verify_by=_PASTE,
        runner=_clean_score,
    ),
    WriteCheck(
        name="time_estimates",
        risk="read",
        summary="reads how long each room takes",
        verify_by=_PASTE,
        runner=_time_estimates,
    ),
    WriteCheck(
        name="set_map_name",
        risk="changes",
        summary="renames a map to --new-name",
        verify_by="open the iRobot app and look at the map's name",
        runner=_set_map_name,
        extra_args=("--new-name", "--p2map-id"),
    ),
    WriteCheck(
        name="set_map_orientation",
        risk="safe",
        summary=(
            "sends the orientation of a map back, or turns it with --orientation. In RADIANS: "
            "1.5708 is a quarter turn"
        ),
        verify_by="open the iRobot app: the map should be as before, or turned as you asked",
        runner=_set_map_orientation,
        extra_args=("--orientation", "--p2map-id"),
    ),
    WriteCheck(
        name="set_dnd_settings",
        risk="safe",
        summary="sends your quiet hours back",
        verify_by="check quiet hours in the app -- they should be unchanged",
        runner=_set_dnd,
        extra_args=("--household-id",),
    ),
    WriteCheck(
        name="order_favorite",
        risk="safe",
        summary="moves the first favorite to the first place, where it is",
        verify_by="check the favorites in the app -- same order",
        runner=_order_favorite,
    ),
    WriteCheck(
        name="initiator_mission",
        risk="risky",
        summary=(
            "STARTS A REAL CLEAN of the whole house, from `homeassistant`. Nobody needs to run "
            "this"
        ),
        verify_by=(
            "open the timeline in the app, which names who started a mission. `LocalApp` or "
            "nothing means that the server replaced the name; if no mission appears, it refused "
            "the command"
        ),
        runner=_initiator_mission,
        extra_args=("--initiator",),
    ),
    WriteCheck(
        name="schedule_create_delete",
        risk="risky",
        summary="copies a schedule, switched off, and offers to delete the copy",
        verify_by=(
            "watch the app: the copy appears and disappears. If it stays, delete it in the app"
        ),
        runner=_create_and_delete_schedule,
        extra_args=("--schedule-name", "--household-id"),
    ),
)


# =========================================================================
# Command line
# =========================================================================


def _print_list() -> None:
    print("\nWhat can be tried. `read` changes nothing.\n")
    for check in CHECKS:
        print(f"  [{check.risk:7}] {check.name}")
        print(f"           {check.summary}")
        print(f"           afterwards: {check.verify_by}")
        if check.extra_args:
            print(f"           options: {' '.join(check.extra_args)}")
        print()
    print("Run one with:")
    print("  roombapy-prime-verify-writes <name> [options]\n")
    print(
        "Not offered: delete_map, reset_robot and reset_robot_parts. They cannot be undone,\n"
        "and a deleted map takes its rooms and zones with it.\n"
    )


def _survive_a_narrow_console() -> None:
    """Keep a Windows console that cannot print a check mark from ending the run."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(errors="replace")
        except (ValueError, OSError):  # pragma: no cover - platform specific
            pass


def _warn_on_version_skew() -> None:
    if CORE_VERSION == TOOLS_VERSION:
        return
    print(
        f"  NOTE: roombapy-prime-tools {TOOLS_VERSION} runs with roombapy-prime {CORE_VERSION}.\n"
        "  They are two packages. What this tool says may be out of date. To update it:\n"
        '    pip install --upgrade "roombapy-prime-tools@'
        f"git+https://github.com/johnnyh1975/roombapy-prime.git"
        f'@v{CORE_VERSION}#subdirectory=tools"\n'
    )


def _log_everything() -> None:
    logging.basicConfig(
        level=logging.DEBUG, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s"
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Tries one call that changes something, or one answer that few accounts have shown. "
            "Start with --list."
        )
    )
    add_account_arguments(parser)
    parser.add_argument("check", nargs="?", help="What to run, a name from --list.")
    parser.add_argument("--list", action="store_true", help="Show what can be run.")
    parser.add_argument("--debug", action="store_true", help="Print a debug log.")
    parser.add_argument("--new-name", default=None, help="For set_map_name, which needs it.")
    parser.add_argument("--p2map-id", default=None, help="The map (default: the first).")
    parser.add_argument(
        "--orientation", type=float, default=None,
        help="For set_map_orientation, in RADIANS (default: as it is).",
    )
    parser.add_argument(
        "--schedule-name", default="Roomba+ test schedule", help="For schedule_create_delete.",
    )
    parser.add_argument(
        "--household-id", default=None, help="The household (default: the one with this robot).",
    )
    parser.add_argument(
        "--initiator", default="homeassistant",
        help="Who the command is from, for custom_initiator and initiator_mission.",
    )
    parser.add_argument("--i-understand-this-writes-to-my-robot", action="store_true")
    parser.add_argument(
        "--i-understand-this-will-move-my-robot", action="store_true",
        help="Needed as well for initiator_mission, which cleans the whole home.",
    )
    return parser


async def _run_check(check: WriteCheck, robot: Any, args: argparse.Namespace, report: Report) -> None:
    print(f"\n== {check.name} ==\n   {check.summary}")
    try:
        result = await check.runner(robot, args)
    except Exception as exc:  # noqa: BLE001 - whatever fails is the result
        report.add(check.name, "FAILED", _failure_detail(exc))
        return
    if result is None:
        report.add(check.name, "SKIPPED", "nothing was sent")
    elif isinstance(result, NoResult):
        report.add(check.name, "SKIPPED", result.detail)
        print(f"\nThis check did not answer its question. What helps now: {check.verify_by}.")
    else:
        report.add(check.name, "OK", f"response: {result}")
        print(f"\nAccepted. Now please {check.verify_by}.")


def main() -> None:
    _survive_a_narrow_console()
    _warn_on_version_skew()
    args = _build_parser().parse_args()
    if args.debug:
        _log_everything()
    if args.list or not args.check:
        _print_list()
        return

    check = next((c for c in CHECKS if c.name == args.check), None)
    if check is None:
        print(f"Unknown check {args.check!r}. Run with --list to see the options.")
        sys.exit(1)
    if check.risk != "read" and not args.i_understand_this_writes_to_my_robot:
        print(
            f"Aborted: {check.name} writes to your real robot ({_RISK_NOTE[check.risk]}).\n"
            "Re-run with --i-understand-this-writes-to-my-robot once you have read what it does."
        )
        sys.exit(1)

    if check.name == "initiator_mission" and not args.i_understand_this_will_move_my_robot:
        print(
            "Aborted: initiator_mission starts a clean of the whole home.\n"
            "Re-run with --i-understand-this-will-move-my-robot as well."
        )
        sys.exit(1)

    require_blid(args)
    username, password = resolve_credentials(args)

    async def _run() -> None:
        # Settings and commands go over MQTT.
        async with connected_robot(
            username, password, args.country_code, args.blid, connect_mqtt=True
        ) as (robot, report):
            await _run_check(check, robot, args, report)

    sys.exit(run_script(_run()))


if __name__ == "__main__":
    main()
