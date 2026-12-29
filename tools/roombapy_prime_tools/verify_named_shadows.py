"""Print everything a Prime robot reports about itself: its nine shadows.

    roombapy-prime-verify-named-shadows [--dump-config shadows.json]

Reads only. Not every robot has all nine; one that is missing is reported as FAILED
and the run goes on. What the shadows hold:
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md"""
from __future__ import annotations

import sys

import argparse
import asyncio
from typing import Any


from ._cli import (
    add_account_arguments,
    add_report_arguments,
    connected_robot,
    require_blid,
    resolve_credentials,
    run_and_keep,
    save_and_share,
)
from roombapy_prime_tools.diagnostics import Report, redact_aws_url_secrets

#: What can be changed, and what the robot only reports. None is the unnamed shadow.
KNOWN_SHADOWS: list[str | None] = [None, "rw-settings", "rw-constatus", "rw-schedule", "rw-software"]
CANDIDATE_SHADOWS: list[str] = ["ro-currentstate", "ro-stats", "ro-services", "ro-configinfo"]


async def _fetch_and_report(
    robot: Any, name: str | None, report: Report, raw_capture: dict[str, Any],
) -> None:
    label = name or "(classic/unnamed)"
    try:
        response = await robot.get_named_shadow(name) if name is not None else await robot.get_state()
    # One shadow that fails must not hide the others.
    except Exception as exc:  # noqa: BLE001
        report.add(f"Shadow: {label}", "FAILED", f"{type(exc).__name__}: {exc}")
        print(f"\n  [{label}] FAILED: {type(exc).__name__}: {exc}")
        return

    raw_capture[f"shadow: {label}"] = response.payload
    reported = (response.payload or {}).get("state", {}).get("reported", {})
    keys = sorted(reported.keys()) if isinstance(reported, dict) else None
    if keys:
        report.add(f"Shadow: {label}", "OK", f"reported keys: {keys}")
        print(f"\n  [{label}] reported keys: {keys}")
        print(f"  [{label}] full reported payload: {redact_aws_url_secrets(str(reported))}")
    else:
        report.add(f"Shadow: {label}", "OK", "empty or unrecognized shape -- see raw capture")
        print(f"\n  [{label}] empty or unrecognized shape: {redact_aws_url_secrets(repr(response.payload))}")


async def run(
    username: str, password: str, country_code: str, blid: str, delay_seconds: float = 0.0
) -> tuple[Report, dict[str, Any]]:
    """Read every shadow. `delay_seconds` is a pause between two; try a few seconds when
    some of them time out."""
    raw_capture: dict[str, Any] = {}

    async with connected_robot(
        username, password, country_code, blid, connect_mqtt=True
    ) as (robot, report):
        await robot.connect()
        report.add("MQTT connection", "OK")

        print("\n== Shadows with settings ==")
        for name in KNOWN_SHADOWS:
            await _fetch_and_report(robot, name, report, raw_capture)
            if delay_seconds > 0:
                await asyncio.sleep(delay_seconds)

        print("\n== Shadows the robot only reports ==")
        for name in CANDIDATE_SHADOWS:
            await _fetch_and_report(robot, name, report, raw_capture)
            if delay_seconds > 0:
                await asyncio.sleep(delay_seconds)

        await robot.disconnect()

    return report, raw_capture


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Prints everything a Prime robot reports about itself: its nine shadows. "
            "Reads only."
        )
    )
    add_account_arguments(parser)
    add_report_arguments(parser)
    parser.add_argument(
        "--delay-seconds", type=float, default=0.0,
        help="Pause between two shadows (default: none). Try a few seconds when some "
        "of them time out.",
    )
    args = parser.parse_args()
    require_blid(args)

    username, password = resolve_credentials(args)

    print(f"\nTARGET DEVICE: {args.blid}")
    print("This run only reads shadows -- it never sends commands to this device.")

    code, result = run_and_keep(run(username, password, args.country_code, args.blid, args.delay_seconds))
    if result is None:
        sys.exit(code)
    report, raw_capture = result
    save_and_share(args, report, raw_capture, username, password)


if __name__ == "__main__":
    main()
