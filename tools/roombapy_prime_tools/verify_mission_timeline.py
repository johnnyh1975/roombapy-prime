"""Print what the robot reports about a mission while it runs.

    roombapy-prime-verify-mission-timeline --duration 60
    roombapy-prime-verify-mission-timeline --duration 60 --start-mission \\
        --i-understand-this-will-move-my-robot

Without `--start-mission` it sends nothing: start a cleaning with the button or the app
once it listens. With it, it sends start, and at the end or after Ctrl+C stop and dock.

More to listen to: `--watch-shadow-delta` for changes of the state, `--watch-wildcard`
for every topic of the robot. What the messages mean:
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md#follow-it-live"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable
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
from roombapy_prime._redact import mask_id
from roombapy_prime_tools._stop import finish, leave, let_go, stoppable, yes
from roombapy_prime_tools.diagnostics import Report, _report_topic_prefix_status, redact_aws_url_secrets




async def _watch_one(
    agen_factory: Callable[[], Any],
    label: str,
    raw_capture: dict[str, Any],
    report: Report,
) -> None:
    """Print and keep every message until cancelled, then count them by topic: a wildcard
    brings many."""
    captured: list[dict[str, Any]] = []
    agen = agen_factory()
    try:
        async for response in agen:
            print(f"\n  [{response.topic}] {redact_aws_url_secrets(str(response.payload))}")
            captured.append({"topic": response.topic, "payload": response.payload})
    except asyncio.CancelledError:
        pass
    finally:
        await agen.aclose()
    raw_capture[f"watch: {label}"] = captured
    if captured:
        report.add(f"Watch {label}", "OK", f"{len(captured)} message(s) captured -- see raw capture")
        topic_counts: dict[str, int] = {}
        for item in captured:
            topic_counts[item["topic"]] = topic_counts.get(item["topic"], 0) + 1
        if len(topic_counts) > 1:
            print(f"\n  -- {len(topic_counts)} distinct topic(s) under \"{label}\" --")
            for topic, count in sorted(topic_counts.items(), key=lambda kv: -kv[1]):
                print(f"    {count:>3}x  {topic}")
    else:
        report.add(
            f"Watch {label}", "OK",
            "no messages arrived during the watch window -- worth reporting too",
        )


def _build_watch_specs(
    robot: Any, watch_wildcard: bool, watch_shadow_delta: bool, watch_rrtp_candidate: bool = False,
    watch_rejected: bool = False,
) -> list[tuple[Callable[[], Any], str]]:
    """What to listen to, as `(factory, label)`.

    NEVER a wildcard below `$aws`: AWS reserves these topics, and one run that did it lost
    the connection."""
    watch_specs: list[tuple[Callable[[], Any], str]] = [
        (robot.watch_mission_timeline, "mission/timeline/report"),
    ]
    if watch_rejected:
        watch_specs.append((robot.watch_rejected_commands, "rejected/report"))
    if watch_wildcard:
        wildcard_topic = f"{robot.irbt_topic_prefix}/things/{robot.blid}/#"
        watch_specs.append((lambda: robot.watch_raw_topic(wildcard_topic), wildcard_topic))
    if watch_shadow_delta:
        watch_specs.append((robot.watch_state, "$aws/things/{blid}/shadow/update/delta"))
    if watch_rrtp_candidate:
        rrtp_topic = f"{robot.irbt_topic_prefix}/things/{robot.blid}/mission/rrtp/report/update"
        watch_specs.append((lambda: robot.watch_raw_topic(rrtp_topic), rrtp_topic))
    return watch_specs


async def _ready(start_mission: bool) -> bool:
    if start_mission:
        print(
            "\n--start-mission: this run SENDS 'start' once it listens, and 'stop' and 'dock' "
            "at the end."
        )
        return await yes("Send 'start' and begin watching now?")
    print(
        "Start a cleaning now, with the button on the robot or in the app. "
        "This run sends nothing."
    )
    return await yes("Ready to start watching?")


async def _send(robot: Any, report: Report, command: str, check: str, hint: str = "") -> None:
    try:
        await robot.send_simple_command(command)
        report.add(check, "OK", "sent via send_simple_command()")
    except Exception as exc:  # noqa: BLE001 - whatever fails is the result
        report.add(check, "FAILED", f"{type(exc).__name__}: {exc}{hint}")


async def _request_pose(robot: Any, report: Report, watch_wildcard: bool) -> None:
    check = "Experimental pose request"
    if not watch_wildcard:
        print(
            "\nWARNING: without --watch-wildcard nothing listens for an answer, because its "
            "topic is not known."
        )
    print(
        '\n--try-pose-request sends {"do": "get", "args": ["pose"], "id": 1}, a request of the '
        "local protocol. Nothing is known to answer it over the cloud."
    )
    if not await yes("Send this experimental pose request now?"):
        report.add(check, "SKIPPED", "not confirmed by user")
        return
    try:
        await robot.send_umi_get_request(["pose"])
        report.add(check, "OK", 'sent {"do": "get", "args": ["pose"], "id": 1}')
    except Exception as exc:  # noqa: BLE001 - whatever fails is the result
        report.add(check, "FAILED", f"{type(exc).__name__}: {exc}")


async def _end_mission(robot: Any, report: Report, post_dock_watch: float) -> None:
    # Stop and dock: after a stop alone the robot stays where it is.
    await _send(robot, report, "stop", "Stop mission")
    await _send(robot, report, "dock", "Dock", " -- you may need to send the robot home manually")
    if post_dock_watch > 0:
        print(f"\n== Still watching for {post_dock_watch:.0f}s, for what comes with docking ==")
        await asyncio.sleep(post_dock_watch)


async def _end_watches(tasks: list[asyncio.Task[None]], labels: list[str], report: Report) -> None:
    """Stop listening, and report a watch that failed: it would look like a quiet topic."""
    for task in tasks:
        task.cancel()
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for label, result in zip(labels, results, strict=True):
        if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError):
            print(f"\n** Watch {label!r} FAILED: {type(result).__name__}: {result} **")
            report.add(f"Watch {label}", "FAILED", f"{type(result).__name__}: {result}")


@stoppable
async def run(
    username: str, password: str, country_code: str, blid: str,
    duration: float, watch_wildcard: bool, start_mission: bool, try_pose_request: bool,
    post_dock_watch: float, watch_shadow_delta: bool = False, watch_rrtp_candidate: bool = False,
    watch_rejected: bool = False,
) -> tuple[Report, dict[str, Any]]:
    raw_capture: dict[str, Any] = {}

    async with connected_robot(
        username, password, country_code, blid, connect_mqtt=True
    ) as (robot, report):
        _report_topic_prefix_status(report, robot)
        raw_capture["Discovery deployment object (for irbt_topic_prefix)"] = robot.deployment
        if getattr(robot, "irbt_topic_prefix", None) is None:
            print("\nThe login gave no topic prefix, which these topics need.")
            report.add("Watch mission timeline", "SKIPPED", "irbt_topic_prefix missing -- see report above")
            await robot.disconnect()
            return report, raw_capture

        watch_specs = _build_watch_specs(
            robot, watch_wildcard, watch_shadow_delta, watch_rrtp_candidate, watch_rejected
        )
        labels = [label for _factory, label in watch_specs]
        print(f"\n== Watching for up to {duration:.0f}s ==")
        for label in labels:
            print(f"  Subscribing to: {label}")

        if not await _ready(start_mission):
            for label in labels:
                report.add(f"Watch {label}", "SKIPPED", "not confirmed by user")
            await robot.disconnect()
            return report, raw_capture

        tasks = [
            asyncio.create_task(_watch_one(factory, label, raw_capture, report))
            for factory, label in watch_specs
        ]
        try:
            if start_mission:
                # Time to subscribe, so that the first message is not missed.
                await asyncio.sleep(1.0)
                await _send(robot, report, "start", "Start mission")
            if try_pose_request:
                await _request_pose(robot, report, watch_wildcard)
            await asyncio.sleep(duration)
        except asyncio.CancelledError:
            if not start_mission:
                raise
            print("\nInterrupted. The robot is stopped and sent home first.")
            post_dock_watch = 0
        if start_mission:
            # Still listening: docking has events of its own.
            await finish(
                _end_mission(robot, report, post_dock_watch),
                "The robot is being stopped and sent home; if it goes on, use its button.",
            )
        await _end_watches(tasks, labels, report)
        await robot.disconnect()

    return report, raw_capture


def _add_topic_grouped_views(redacted: dict[str, Any]) -> None:
    """Add the messages of each watch once more, grouped by topic. The list in the order of
    arrival stays."""
    for key in list(redacted.keys()):
        if not key.startswith("watch: "):
            continue
        entries = redacted[key]
        if not (isinstance(entries, list) and entries and isinstance(entries[0], dict)
                and "topic" in entries[0] and "payload" in entries[0]):
            continue
        grouped: dict[str, list[Any]] = {}
        for item in entries:
            grouped.setdefault(item["topic"], []).append(item["payload"])
        redacted[f"{key} (grouped by topic)"] = grouped


def seconds(text: str) -> float:
    """For argparse. "nan" would end no wait in time, with a robot that drives."""
    value = float(text)
    if not 0 <= value < float("inf"):
        raise ValueError(text)
    return value


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Prints what the robot reports about a mission while it runs. Sends nothing "
            "unless --start-mission or --try-pose-request is given."
        )
    )
    add_account_arguments(parser)
    parser.add_argument(
        "--duration", type=seconds, default=90.0,
        help="Seconds to watch (default: 90), counted from your confirmation.",
    )
    parser.add_argument(
        "--watch-wildcard", action="store_true",
        help="Also listen to every topic of the robot.",
    )
    parser.add_argument(
        "--watch-shadow-delta", action="store_true",
        help="Also listen to changes of the robot's state (watch_state()).",
    )
    parser.add_argument(
        "--watch-rejected", action="store_true",
        help="Also listen to rejected/report. No message was ever seen there.",
    )
    parser.add_argument(
        "--watch-rrtp-candidate", action="store_true",
        help="Also listen to mission/rrtp/report/update, a topic guessed from the app's code.",
    )
    parser.add_argument(
        "--start-mission", action="store_true",
        help="MOVES THE ROBOT: send start, and stop and dock at the end. Needs "
        "--i-understand-this-will-move-my-robot.",
    )
    parser.add_argument(
        "--try-pose-request", action="store_true",
        help="Also ask for the position with a request of the local protocol. Nothing is known "
        "to answer it. Asks before it sends; use it with --watch-wildcard.",
    )
    parser.add_argument(
        "--post-dock-watch-seconds", type=seconds, default=30.0,
        help="With --start-mission: how long to listen after stop and dock (default: 30, 0 for "
        "not at all). The mission ends at once; the way to the dock takes longer.",
    )
    parser.add_argument(
        "--i-understand-this-will-move-my-robot",
        action="store_true",
        dest="confirmed_move",
        help="Required if --start-mission is given. Without this flag, --start-mission is refused "
        "and the script aborts immediately, before any login.",
    )
    add_report_arguments(parser)
    args = parser.parse_args()
    require_blid(args)

    if args.start_mission and not args.confirmed_move:
        print(
            "Aborted: --start-mission was given without "
            "--i-understand-this-will-move-my-robot. This would send a REAL 'start' command to a "
            "REAL device -- see --help."
        )
        sys.exit(1)

    username, password = resolve_credentials(args)

    print(f"\nTARGET DEVICE: {mask_id(args.blid)}")
    if args.start_mission:
        print("This run WILL send real start/stop commands to this device (--start-mission).")
    else:
        print("This run only listens -- it never sends commands to this device.")

    code, result = run_and_keep(
        run(
            username, password, args.country_code, args.blid, args.duration,
            args.watch_wildcard, args.start_mission, args.try_pose_request,
            args.post_dock_watch_seconds, args.watch_shadow_delta, args.watch_rrtp_candidate,
            args.watch_rejected,
        )
    )
    if result is None:
        return leave(code)
    report, raw_capture = result
    _add_topic_grouped_views(raw_capture)
    save_and_share(args, report, raw_capture, username, password)
    let_go()


if __name__ == "__main__":
    main()
