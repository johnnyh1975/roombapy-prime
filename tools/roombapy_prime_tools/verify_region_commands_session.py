"""The first three stages of `verify-region-commands` in one session.

    roombapy-prime-verify-region-commands-session \\
        --i-understand-this-will-move-my-robot \\
        --i-understand-this-is-experimental-and-unconfirmed

THIS MOVES THE ROBOT. It lists the favorites that can be used, you pick one, and it
sends that favorite in three forms. Before each it shows what it sends and asks; between
two it asks whether to go on. The tool cannot see whether the right room is cleaned, so
watch the robot and note what it does.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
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
from .verify_region_commands import (
    run_session_preflight_checks,
    build_stage_one_b_command,
    build_stage_one_command,
    build_stage_two_command,
    _confirm_show_send_watch,
    _find_command,
    _is_safe_command_def,
    _refuse_drawn_zone,
    _region_types,
    _summarize_events,
)


@dataclass(frozen=True)
class _Stage:
    label: str
    #: What is different from the stored command, for the person who confirms it.
    change: str
    #: None when the stage would send the same as the one before.
    command: Any


def _pick_favorite_interactively(favorites: list) -> tuple[object, int] | None:
    """List the favorites that can be used and let the user pick one. Leaves out those with
    a region that is neither a room nor a zone."""
    eligible: list[tuple[object, int]] = []
    if not favorites:
        print("No favorites found on this account for this robot.")
        return None

    print(f"\n{len(favorites)} favorite(s) found:\n")
    for favorite in favorites:
        print(f"favorite_id={favorite.favorite_id!r}  name={favorite.name!r}")
        if not favorite.command_defs:
            print("  (no command_defs)")
            continue
        for i, command in enumerate(favorite.command_defs):
            region_types = _region_types(field(command, "regions", None))
            if _is_safe_command_def(command):
                eligible.append((favorite, i))
                print(f"  [{len(eligible)}] {favorite.name!r} command_defs[{i}] regions={region_types or '(none)'}")
            else:
                print(f"  (command_defs[{i}] contains a TID region -- not offered here)")

    if not eligible:
        print("\nNone of them can be sent here. Nothing to run.")
        return None

    choice = input(f"\nPick one [1-{len(eligible)}], or anything else to abort: ").strip()
    if not choice.isdigit() or not (1 <= int(choice) <= len(eligible)):
        print("Aborted -- nothing sent.")
        return None
    return eligible[int(choice) - 1]


def _choose(favorites: list, favorite_id: str | None, command_index: int | None) -> tuple[Any, int] | None:
    if favorite_id is None:
        return _pick_favorite_interactively(favorites)
    found = _find_command(favorites, favorite_id, command_index or 0)
    return (found[0], command_index or 0) if found else None


def _stages(original: Any, favorite_id: str, suction_level: int) -> list[_Stage]:
    with_level, level_before = build_stage_two_command(original, favorite_id, suction_level)
    return [
        _Stage(
            "Stage 1 (unchanged)", "as stored, with its favorite_id",
            build_stage_one_command(original, favorite_id),
        ),
        _Stage(
            "Stage 1b (+initiator)", "with an initiator and its favorite_id",
            build_stage_one_b_command(original, favorite_id),
        ),
        _Stage(
            f"Stage 2 (suction_level -> {suction_level})",
            f"with suction_level changed ({level_before!r} -> {suction_level!r}), initiator and "
            "favorite_id",
            with_level,
        ),
    ]


async def run_session(
    username: str, password: str, country_code: str, blid: str,
    favorite_id: str | None, command_index: int | None, suction_level: int, watch_seconds: int,
    allow_robot_id_mismatch: bool = False,
) -> None:
    """Send the three forms of one favorite, one after the other. A "no" between two of
    them ends the session."""
    results: list[tuple[str, list, list]] = []
    async with connected_robot(
        username, password, country_code, blid, connect_mqtt=True
    ) as (robot, report):
        print("\n== Fetching favorites (once for this whole session) ==")
        chosen = _choose(await robot.get_favorites(), favorite_id, command_index)
        if chosen is None:
            return
        favorite, index = chosen
        original = favorite.command_defs[index]
        ok_target = await run_session_preflight_checks(
            robot, original, favorite.favorite_id, index, report
        )
        if not ok_target and not allow_robot_id_mismatch:
            print("\nAborted: the favorite belongs to another robot, see above. Nothing was sent.")
            return
        if _refuse_drawn_zone(original):
            return

        for stage in _stages(original, favorite.favorite_id, suction_level):
            if results and not confirm(f"\nContinue with {stage.label}?"):
                break
            print(f"\n{'=' * 60}\n{stage.label}\n{'=' * 60}")
            events: list = []
            rejected: list = []
            if stage.command is None:
                print("This favorite has an initiator already, so this would be stage 1 again. Skipped.")
            else:
                events, rejected = await _confirm_show_send_watch(
                    robot, stage.command, report, watch_seconds,
                    f"Favorite: {favorite.name!r} (favorite_id={favorite.favorite_id!r})\n"
                    f"command_defs[{index}], {stage.change}:",
                    disconnect_after=False,
                )
            results.append((stage.label, events, rejected))
        await robot.disconnect()

    _print_final_summary(results)
    print(
        "\nNext is one room without a favorite:\n"
        "  roombapy-prime-verify-region-commands --list-rooms --p2map-id MAP_ID --blid ROBOT_ID\n"
        "It prints how to go on."
    )


def _print_final_summary(results: list[tuple[str, list, list]]) -> None:
    print("\n" + "#" * 60)
    print("# SESSION SUMMARY -- every stage attempted this run")
    print("#" * 60)
    any_rejected = False
    for label, events, rejected in results:
        print(f"\n--- {label} ---")
        print(_summarize_events(events))
        if rejected:
            any_rejected = True
            print(f"  ** {len(rejected)} REJECTION(S) on rejected/report for this stage **")
    if any_rejected:
        print(
            "\nThe robot rejected at least one command. Nobody has seen this yet, so please "
            "report what is shown above."
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Sends one favorite in three forms, one after the other, and watches what the "
            "robot does. MOVES THE ROBOT; shows and asks before every message."
        )
    )
    add_account_arguments(parser)
    parser.add_argument(
        "--favorite-id", default=None, metavar="FAVORITE_ID",
        help="The favorite to send. Without it the tool lists them and lets you pick one.",
    )
    parser.add_argument("--command-index", type=int, default=None)
    parser.add_argument("--suction-level", type=int, default=2, help="For the third form (default: 2).")
    parser.add_argument("--watch-seconds", type=int, default=60)
    parser.add_argument(
        "--i-know-the-robot-id-differs", action="store_true",
        help="Send a favorite although it belongs to another robot of the account.",
    )
    parser.add_argument(
        "--i-understand-this-will-move-my-robot", action="store_true", dest="confirmed_move",
    )
    parser.add_argument(
        "--i-understand-this-is-experimental-and-unconfirmed", action="store_true", dest="confirmed_experimental",
    )
    args = parser.parse_args()

    require_blid(args)
    if not (args.confirmed_move and args.confirmed_experimental):
        print(
            "Aborted: both --i-understand-this-will-move-my-robot and "
            "--i-understand-this-is-experimental-and-unconfirmed are required. This sends up to "
            "three commands that move the robot."
        )
        sys.exit(1)

    username, password = resolve_credentials(args)

    sys.exit(run_script(
        run_session(
            username, password, args.country_code, args.blid,
            args.favorite_id, args.command_index, args.suction_level, args.watch_seconds,
            args.i_know_the_robot_id_differs,
        )
    ))


if __name__ == "__main__":
    main()
