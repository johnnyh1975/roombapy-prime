"""Start, stop, pause and dock a robot while you watch it.

    roombapy-prime-verify-commands --i-understand-this-will-move-my-robot

THIS MOVES THE ROBOT. It asks before every single command and shows the state
before and after. The order: start, a pause until you say that the robot is
cleaning, stop; then, if you like, pause, resume and dock.

At the end there is a report without your password, with a link to open an issue.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md"""

from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import asdict
from typing import Any


from ._cli import (
    add_account_arguments,
    add_report_arguments,
    confirm,
    connected_robot,
    require_blid,
    resolve_credentials,
    run_and_keep,
    save_and_share,
)
from roombapy_prime._redact import mask_id
from roombapy_prime_tools.diagnostics import Report, _report_topic_prefix_status, redact_aws_url_secrets
from roombapy_prime.models import parse_robot_status_v2




async def _show_state(robot: Any, label: str) -> dict[str, Any] | None:
    """Print the reported state and what `parse_robot_status_v2()` reads from it. Returns
    both, or None when the robot does not answer."""
    try:
        state = await robot.get_state()
        reported = state.payload.get("state", {}).get("reported", {}) if isinstance(state.payload, dict) else {}
        print(f"\n  [{label}] get_state().reported = {redact_aws_url_secrets(str(reported))}")
        status_v2 = parse_robot_status_v2(reported)
        if status_v2 is not None:
            print(f"  [{label}] RobotStatusV2 parsed: {status_v2}")
        else:
            print(f"  [{label}] RobotStatusV2: none of the confirmed wire keys found in this dict")
        return {"reported": reported, "robot_status_v2": asdict(status_v2) if status_v2 is not None else None}
    except Exception as exc:  # noqa: BLE001 - the state is only shown beside the command
        print(f"\n  [{label}] get_state() failed: {type(exc).__name__}: {exc}")
        return None


def _diff_reported_keys(
    baseline: dict[str, Any] | None, current: dict[str, Any] | None
) -> None:
    """Print which keys of the state are new, gone or changed since `baseline`."""
    baseline_keys = set((baseline or {}).get("reported") or {})
    current_keys = set((current or {}).get("reported") or {})
    new_keys = current_keys - baseline_keys
    missing_keys = baseline_keys - current_keys
    common_keys = baseline_keys & current_keys
    changed_keys = {
        key
        for key in common_keys
        if (baseline or {})["reported"].get(key) != (current or {})["reported"].get(key)
    }

    print("\n  -- Diff vs. pre-mission baseline --")
    if new_keys:
        print(f"  NEW top-level keys (absent before Start): {sorted(new_keys)}")
    else:
        print("  No new top-level keys appeared -- same shape as pre-mission idle state.")
    if missing_keys:
        print(f"  Keys present before but missing now: {sorted(missing_keys)}")
    if changed_keys:
        print(f"  Existing keys whose VALUE changed: {sorted(changed_keys)}")
    else:
        print("  No existing key's value changed either.")


async def _capture_mid_mission_state(
    robot: Any,
    report: Report,
    raw_capture: dict[str, Any],
    baseline: dict[str, Any] | None,
) -> None:
    """Read the state once the user says that the robot is cleaning. How long that takes
    depends on the robot, so there is no fixed wait."""
    print(f"\n{'=' * 60}")
    print("MID-MISSION CAPTURE")
    print("The robot should now be running. Wait until you can SEE it actually")
    print("cleaning (moving, brush/vacuum sound, an on-robot or app cleaning")
    print("indicator -- whatever your model shows) before confirming below.")
    print("Take your time -- this step waits for you, there is no timeout.")
    if not confirm("Robot is now visibly, actively cleaning -- capture state now?"):
        report.add("Mid-mission capture", "SKIPPED", "not confirmed by user")
        return

    await asyncio.sleep(2.0)  # small buffer so a just-updated shadow has settled
    mid_mission = await _show_state(robot, "Mid-mission (actively cleaning)")
    if raw_capture is not None:
        raw_capture["Mid-mission (actively cleaning)"] = mid_mission
    _diff_reported_keys(baseline, mid_mission)
    report.add(
        "Mid-mission capture", "OK",
        "captured -- see the diff above and 'Mid-mission (actively cleaning)' in --dump-config",
    )


async def _run_command(
    robot: Any,
    report: Report,
    raw_capture: dict[str, Any],
    command: str,
    label: str,
) -> bool:
    """Ask, send one command such as "start", show the state before and after, and ask what
    the robot did. True when the user says that it worked."""
    print(f"\n{'=' * 60}")
    print(f"NEXT COMMAND: {label} ({command})")
    print(f'About to send: {{"command": "{command}", "initiator": "localApp"}} via the cmd topic')
    if not confirm(f'Send "{label}" to the real robot now?'):
        report.add(label, "SKIPPED", "not confirmed by user")
        return False

    before = await _show_state(robot, f"{label}: before")
    try:
        await robot.send_simple_command(command)
        print("  Command published, no error raised (this path is fire-and-forget -- no")
        print("  server acknowledgment is expected, see send_simple_command()'s docstring).")
    except Exception as exc:  # noqa: BLE001 - whatever fails is the result
        report.add(label, "FAILED", f"{type(exc).__name__}: {exc}")
        return False

    await asyncio.sleep(3.0)
    after = await _show_state(robot, f"{label}: after")
    if raw_capture is not None:
        raw_capture[f"{label} (before)"] = before
        raw_capture[f"{label} (after)"] = after

    observed = confirm(f'Did the robot actually react as expected to "{label}"?')
    if observed:
        report.add(label, "OK", "confirmed by user on the real robot")
    else:
        report.add(label, "FAILED", "command published without error, but the robot did NOT react as expected")
    return observed


async def run(username: str, password: str, country_code: str, blid: str) -> tuple[Report, dict[str, Any]]:
    raw_capture: dict[str, Any] = {}

    async with connected_robot(
        username, password, country_code, blid, connect_mqtt=True
    ) as (robot, report):
        await robot.connect()
        report.add("MQTT connection", "OK")

        # Said first: without a topic prefix every command fails.
        _report_topic_prefix_status(report, robot)
        if raw_capture is not None:
            raw_capture["Discovery deployment object (for irbt_topic_prefix)"] = robot.deployment
        if getattr(robot, "_irbt_topic_prefix", None) is None:
            print(
                "\nirbt_topic_prefix is missing for this account -- every mission command "
                "below would fail with the same error. Skipping the rest of this run; see "
                "the report above for the actual discovery-response keys, which is what's "
                "needed to fix this properly."
            )
            for label in ("Start", "Mid-mission capture", "Stop", "Start (for pause test)", "Pause", "Resume", "Stop (after pause test)", "Dock", "Find"):
                report.add(label, "SKIPPED", "irbt_topic_prefix missing -- see report above")
            await robot.disconnect()
            return report, raw_capture

        print("\n== Core test: Start -> Stop ==")
        started = await _run_command(robot, report, raw_capture, "start", "Start")

        if started:
            await _capture_mid_mission_state(
                robot, report, raw_capture, raw_capture.get("Start (before)")
            )
            await _run_command(robot, report, raw_capture, "stop", "Stop")
        else:
            report.add("Stop", "SKIPPED", "Start was not confirmed, Stop doesn't make sense without a running mission")
            report.add("Mid-mission capture", "SKIPPED", "Start was not confirmed")

        print("\n== Optional additional tests ==")
        if confirm("Also test Pause/Resume? (needs a freshly started mission)"):
            if await _run_command(robot, report, raw_capture, "start", "Start (for pause test)"):
                await _run_command(robot, report, raw_capture, "pause", "Pause")
                await _run_command(robot, report, raw_capture, "resume", "Resume")
                await _run_command(robot, report, raw_capture, "stop", "Stop (after pause test)")
        else:
            report.add("Pause/Resume", "SKIPPED", "not chosen by user")

        if confirm("Also test Dock? (sends the robot back to its charging station)"):
            await _run_command(robot, report, raw_capture, "dock", "Dock")
        else:
            report.add("Dock", "SKIPPED", "not chosen by user")

        print("\n== Locate (\"find my robot\") ==")
        print(
            "CONFIRMED WORKING (jayjay, real device test): \"find\" produces a genuine, audible "
            "chime with no robot movement. Two OTHER mechanisms (a REST endpoint, a shadow "
            "write) were tried first and confirmed NOT working -- this is the one that actually "
            "works. Does NOT require an active mission -- works regardless of whether the robot "
            "is currently cleaning, docked, or idle."
        )
        if confirm('Also test "find" (should make the robot chime)?'):
            await _run_command(robot, report, raw_capture, "find", "Find")
            print(
                "\nDid the robot actually chime? Already confirmed working on at least one real "
                "device, but still worth noting the result each time when reporting back, since "
                "device-specific differences (region, firmware, robot model) could still matter."
            )
        else:
            report.add("Find", "SKIPPED", "not chosen by user")

        await robot.disconnect()

    return report, raw_capture


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Starts, stops, pauses and docks a Prime robot while you watch it. MOVES THE ROBOT; "
            "asks before every command."
        )
    )
    add_account_arguments(parser)
    parser.add_argument(
        "--i-understand-this-will-move-my-robot",
        action="store_true",
        dest="confirmed",
        help="Required. Without this flag the script aborts immediately, before any login.",
    )
    add_report_arguments(parser)
    args = parser.parse_args()
    require_blid(args)

    if not args.confirmed:
        print(
            "Aborted: --i-understand-this-will-move-my-robot is missing. This script sends "
            "real commands to a real robot."
        )
        sys.exit(1)

    username, password = resolve_credentials(args)

    print(f"\nTARGET DEVICE: {mask_id(args.blid)}")
    print("This tool is about to send real start/stop commands to this device.")
    if not confirm("Continue?"):
        print("Aborted.")
        sys.exit(0)

    code, result = run_and_keep(run(username, password, args.country_code, args.blid))
    if result is None:
        sys.exit(code)
    report, raw_capture = result
    save_and_share(args, report, raw_capture, username, password)


if __name__ == "__main__":
    main()
