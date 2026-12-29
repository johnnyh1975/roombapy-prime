"""Write a schedule back unchanged, or turn one off.

    roombapy-prime-verify-schedule-write --list-schedules
    roombapy-prime-verify-schedule-write --update-unchanged HOUSEHOLD_SCHEDULE_ID \\
        --i-understand-this-changes-a-real-schedule
    roombapy-prime-verify-schedule-write --disable HOUSEHOLD_SCHEDULE_ID \\
        --schedule-index 0 --i-understand-this-changes-a-real-schedule

`--list-schedules` only reads. The other two show what they send and ask first. Both
were tried on a robot and work. Keep the output of `--list-schedules`: it is what you
need to restore a schedule in the app.

The tool does not create a schedule and does not change a time: a mistake there
would start the robot later, when nobody is watching. The app can take a while to
show a change; `--list-schedules` shows it at once.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#change-a-schedule"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any


from ._cli import add_account_arguments, confirm, connected_robot, require_blid, resolve_credentials, run_script
from roombapy_prime_tools.diagnostics import Report, _extract_first_id, _try_silent




async def _discover_household_id(robot: Any) -> str | None:
    """The first id of a household in the answer, whatever its form."""
    households = await _try_silent(robot.get_user_households())
    return _extract_first_id(households, ["household_id", "householdId", "id"])


async def list_schedules(username: str, password: str, country_code: str, blid: str) -> None:
    """Print the schedules and the ids the other actions need. Sends nothing."""
    async with connected_robot(
        username, password, country_code, blid
    ) as (robot, report):
        household_id = await _discover_household_id(robot)
        if not household_id:
            print("Could not auto-discover household_id (the answer has no id that the tool knows).")
            return
        print(f"household_id={household_id!r}")
        response = await robot.get_schedules(household_id)

    if not response.household_schedules:
        print("No schedules found for this household.")
        return

    for entry in response.household_schedules:
        print(f"\nhousehold_schedule_id={entry.household_schedule_id!r}")
        for i, raw_schedule in enumerate(entry.schedules):
            name = raw_schedule.get("options", {}).get("name") if isinstance(raw_schedule, dict) else None
            enabled = raw_schedule.get("options", {}).get("enabled") if isinstance(raw_schedule, dict) else None
            sched_id = raw_schedule.get("schedule_id") if isinstance(raw_schedule, dict) else None
            print(f"  [{i}] schedule_id={sched_id!r} name={name!r} enabled={enabled!r}")

    print(
        "\nTo resend one household's schedules unchanged: "
        "roombapy-prime-verify-schedule-write --update-unchanged HOUSEHOLD_SCHEDULE_ID "
        "--i-understand-this-changes-a-real-schedule"
    )
    print(
        "To disable one specific schedule: "
        "roombapy-prime-verify-schedule-write --disable HOUSEHOLD_SCHEDULE_ID --schedule-index N "
        "--i-understand-this-changes-a-real-schedule"
    )


async def _confirm_show_send(robot: Any, household_id: str, household_schedule_id: str, schedules, report: Report, description: str) -> None:
    payload = [s.to_json() for s in schedules]
    print(f"\n{description}")
    print(json.dumps(payload, indent=2, ensure_ascii=False))

    if not confirm("\nSend this EXACT payload now? This changes a real schedule."):
        print("Aborted by user -- nothing sent.")
        return

    print("\n== Sending ==")
    result = await robot.update_schedules(household_id, household_schedule_id, schedules)
    report.add("update_schedules()", "OK", f"response: {result!r}")


async def send_update_unchanged(
    username: str, password: str, country_code: str, blid: str, household_schedule_id: str,
) -> None:
    from roombapy_prime.models.schedules_dnd import HouseholdSchedule

    async with connected_robot(
        username, password, country_code, blid
    ) as (robot, report):

        household_id = await _discover_household_id(robot)
        if not household_id:
            print("Could not auto-discover household_id -- aborting.")
            return

        print("\n== Fetching schedules ==")
        response = await robot.get_schedules(household_id)
        entry = next(
            (e for e in response.household_schedules if e.household_schedule_id == household_schedule_id), None
        )
        if entry is None:
            print(f"ERROR: no household_schedule_id={household_schedule_id!r} found.")
            return

        schedules = [HouseholdSchedule.from_json(s) if isinstance(s, dict) else s for s in entry.schedules]

        await _confirm_show_send(
            robot, household_id, household_schedule_id, schedules, report,
            f"household_schedule_id={household_schedule_id!r} -- EXACTLY as stored, nothing modified:",
        )



def _build_disabled_schedules(schedules: list, schedule_index: int):
    """`(schedules with one turned off, whether it was on)`; the list passed in stays as
    it is."""
    import dataclasses

    new_schedules = list(schedules)
    target = new_schedules[schedule_index]
    was_enabled = target.options.enabled
    new_options = dataclasses.replace(target.options, enabled=False)
    new_schedules[schedule_index] = dataclasses.replace(target, options=new_options)
    return new_schedules, was_enabled


async def send_disable(
    username: str, password: str, country_code: str, blid: str, household_schedule_id: str, schedule_index: int,
) -> None:
    from roombapy_prime.models.schedules_dnd import HouseholdSchedule

    async with connected_robot(
        username, password, country_code, blid
    ) as (robot, report):

        household_id = await _discover_household_id(robot)
        if not household_id:
            print("Could not auto-discover household_id -- aborting.")
            return

        print("\n== Fetching schedules ==")
        response = await robot.get_schedules(household_id)
        entry = next(
            (e for e in response.household_schedules if e.household_schedule_id == household_schedule_id), None
        )
        if entry is None:
            print(f"ERROR: no household_schedule_id={household_schedule_id!r} found.")
            return
        if schedule_index >= len(entry.schedules):
            print(f"ERROR: household_schedule_id={household_schedule_id!r} has no schedules[{schedule_index}].")
            return

        schedules = [HouseholdSchedule.from_json(s) if isinstance(s, dict) else s for s in entry.schedules]
        schedules, was_enabled = _build_disabled_schedules(schedules, schedule_index)
        target = schedules[schedule_index]

        await _confirm_show_send(
            robot, household_id, household_schedule_id, schedules, report,
            f"household_schedule_id={household_schedule_id!r} schedules[{schedule_index}] "
            f"(schedule_id={target.schedule_id!r}) enabled: {was_enabled!r} -> False:",
        )



def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Writes a schedule back unchanged, or turns one off. "
            "--list-schedules only reads."
        )
    )
    add_account_arguments(parser)
    parser.add_argument(
        "--list-schedules", action="store_true",
        help="Stage 0: list schedules for this account. Sends nothing.",
    )
    parser.add_argument(
        "--update-unchanged", metavar="HOUSEHOLD_SCHEDULE_ID", default=None,
        help="Stage 1: resend this household's own schedules unchanged.",
    )
    parser.add_argument(
        "--disable", metavar="HOUSEHOLD_SCHEDULE_ID", default=None,
        help="Stage 2: disable one specific schedule (the safest possible modification).",
    )
    parser.add_argument(
        "--schedule-index", type=int, default=0,
        help="Which schedules[N] within --disable's household to target (default: 0).",
    )
    parser.add_argument("--i-understand-this-changes-a-real-schedule", action="store_true")
    args = parser.parse_args()
    require_blid(args)

    if not (args.list_schedules or args.update_unchanged or args.disable):
        print("Nothing to do -- pass --list-schedules (safe, sends nothing), --update-unchanged, or --disable.")
        return

    needs_write_flag = args.update_unchanged or args.disable
    if needs_write_flag and not args.i_understand_this_changes_a_real_schedule:
        print("Aborted: --i-understand-this-changes-a-real-schedule is missing.")
        sys.exit(1)

    username, password = resolve_credentials(args)

    if args.list_schedules:
        sys.exit(run_script(list_schedules(username, password, args.country_code, args.blid)))
        return

    if args.update_unchanged:
        sys.exit(run_script(
            send_update_unchanged(username, password, args.country_code, args.blid, args.update_unchanged)
        ))
        return

    if args.disable:
        sys.exit(run_script(
            send_disable(
                username, password, args.country_code, args.blid, args.disable, args.schedule_index,
            )
        ))
        return


if __name__ == "__main__":
    main()
