"""Change one setting of the robot and check that it was stored.

    roombapy-prime-verify-settings-write --list-settings
    roombapy-prime-verify-settings-write --toggle child_lock \\
        --i-understand-this-changes-a-real-setting

`--list-settings` only reads. `--toggle` shows what it sends, asks, writes the
opposite value and reads it back; run it again to undo it.

A stored value does not mean that the robot obeys it: watch the robot and report
what it does. `sched_hold` is known to be stored without effect.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#settings"""

from __future__ import annotations

import argparse
import json
import sys


from ._cli import add_account_arguments, confirm, connected_robot, require_blid, resolve_credentials, run_script

#: Attribute of RobotSettings and its key on the wire.
_TARGET_SETTINGS: dict[str, str] = {
    "child_lock": "childLock",
    "eco_charge": "ecoCharge",
    "sched_hold": "schedHold",
    "no_auto_passes": "noAutoPasses",
    "vac_high": "vacHigh",
}


async def list_settings(username: str, password: str, country_code: str, blid: str) -> None:
    """Print the settings. Sends nothing."""
    from roombapy_prime.models import ClassicShadowState, RobotSettings

    async with connected_robot(
        username, password, country_code, blid, connect_mqtt=True
    ) as (robot, report):

        print("\n== rw-settings (the five target settings) ==")
        settings_response = await robot.get_settings()
        settings = RobotSettings.from_json(settings_response.payload["state"]["reported"])
        for attr_name, wire_key in _TARGET_SETTINGS.items():
            print(f"  {attr_name} ({wire_key}): {getattr(settings, attr_name)!r}")

        print("\n== classic/unnamed shadow's OWN schedHold (cross-check) ==")
        # Not every robot has the unnamed shadow (a 505 timed out), and the
        # settings above are the result.
        try:
            state_response = await robot.get_state()
        except Exception as exc:  # noqa: BLE001 - an extra check, see above
            print(f"  not available on this robot ({type(exc).__name__}: {exc})")
            print(
                "  This is a cross-check only -- the five values above are the actual "
                "result and are unaffected."
            )
            report.add(
                "Cross-check against unnamed shadow", "SKIPPED",
                f"{type(exc).__name__}: {exc}",
            )
        else:
            classic_state = ClassicShadowState.from_json(
                state_response.payload["state"]["reported"]
            )
            print(f"  classic/unnamed.sched_hold: {classic_state.sched_hold!r}")
            report.add(
                "Cross-check against unnamed shadow", "OK",
                f"sched_hold={classic_state.sched_hold!r}",
            )
            if classic_state.sched_hold != settings.sched_hold:
                print(
                    "  NOTE: these two values DIFFER right now -- confirmed possible "
                    "(real capture): the two sources update independently."
                )

    print(
        "\nTo test a toggle: roombapy-prime-verify-settings-write --toggle KEY "
        "--i-understand-this-changes-a-real-setting"
    )
    print(f"Valid KEYs: {', '.join(_TARGET_SETTINGS)}")


#: Stored and read back, and the robot does not obey: with `schedHold` on, the
#: schedule stayed active in the app (a 505).
_WRITES_ACCEPTED_BUT_INEFFECTIVE: frozenset[str] = frozenset({"sched_hold"})


async def send_toggle(username: str, password: str, country_code: str, blid: str, key: str) -> None:
    """Set one setting to its opposite and read it back."""
    from roombapy_prime.models import ClassicShadowState, RobotSettings

    if key not in _TARGET_SETTINGS:
        print(f"ERROR: unknown key {key!r}. Valid keys: {', '.join(_TARGET_SETTINGS)}")
        return
    wire_key = _TARGET_SETTINGS[key]

    if key in _WRITES_ACCEPTED_BUT_INEFFECTIVE:
        print(
            f"\nNOTE: {key} is known to be accepted and read back correctly while having NO\n"
            "real effect -- a field test confirmed the schedule stays active in the app\n"
            "afterwards. Writing it here is evidently not the mechanism the app uses.\n"
            "Still worth running if you want to check whether that holds on your robot too;\n"
            "the point is that a green result below does NOT mean it worked."
        )

    async with connected_robot(username, password, country_code, blid, connect_mqtt=True) as (robot, report):

        print("\n== Fetching current value ==")
        settings_response = await robot.get_settings()
        settings = RobotSettings.from_json(settings_response.payload["state"]["reported"])
        current = getattr(settings, key)
        if current is None:
            print(f"ERROR: {key} is currently None (unexpected) -- aborting, no safe toggle direction.")
            return
        new_value = not current

        print(f"\n{key} ({wire_key}): {current!r} -> {new_value!r}")
        print(json.dumps({"key": wire_key, "value": new_value}, indent=2))

        if not confirm("\nSend this EXACT change now? This changes a real robot setting."):
            print("Aborted by user -- nothing sent.")
            return

        print("\n== Sending ==")
        await robot.set_setting(wire_key, new_value)
        report.add("set_setting()", "OK", f"{wire_key} -> {new_value!r}")

        print("\n== Reading back rw-settings ==")
        settings_response2 = await robot.get_settings()
        settings2 = RobotSettings.from_json(settings_response2.payload["state"]["reported"])
        readback = getattr(settings2, key)
        if readback == new_value:
            report.add(f"Read-back: {key}", "OK", f"confirmed {readback!r}")
        else:
            report.add(
                f"Read-back: {key}", "FAILED",
                f"expected {new_value!r}, got {readback!r}",
            )

        if key == "sched_hold":
            print("\n== Cross-checking classic/unnamed shadow's OWN schedHold ==")
            state_response = await robot.get_state()
            classic_state = ClassicShadowState.from_json(state_response.payload["state"]["reported"])
            if classic_state.sched_hold == new_value:
                report.add(
                    "classic/unnamed.schedHold cross-check", "OK",
                    f"moved in sync: {classic_state.sched_hold!r}",
                )
            else:
                report.add(
                    "classic/unnamed.schedHold cross-check", "FAILED",
                    f"rw-settings now {new_value!r}, but classic/unnamed still shows "
                    f"{classic_state.sched_hold!r} -- these two sources do NOT necessarily "
                    "stay in sync (confirmed in a real capture)",
                )

    print(
        "\nIMPORTANT: this confirms the write was accepted and, per the read-back above, "
        "whether it stuck in rw-settings -- it does NOT confirm the robot's actual physical "
        "behavior changed. Please observe the robot directly (does the child lock actually "
        "engage? does the schedule actually pause?) and report back separately. Run "
        f"--toggle {key} again to revert."
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Changes one setting of the robot and checks that it was stored. "
            "Whether the robot obeys it, only you can see."
        )
    )
    add_account_arguments(parser)
    parser.add_argument(
        "--list-settings", action="store_true",
        help="Stage 0: show current values of all five target settings, plus the sched_hold "
        "cross-check against the classic/unnamed shadow. Sends nothing.",
    )
    parser.add_argument(
        "--toggle", metavar="KEY", default=None,
        help=f"Stage 1: flip one setting to its opposite value. Valid KEYs: {', '.join(_TARGET_SETTINGS)}. "
        "Running this again with the same KEY reverts it.",
    )
    parser.add_argument("--i-understand-this-changes-a-real-setting", action="store_true")
    args = parser.parse_args()
    require_blid(args)

    if not (args.list_settings or args.toggle):
        print("Nothing to do -- pass --list-settings (safe, sends nothing) or --toggle KEY.")
        return

    if args.toggle and not args.i_understand_this_changes_a_real_setting:
        print("Aborted: --i-understand-this-changes-a-real-setting is missing.")
        sys.exit(1)

    username, password = resolve_credentials(args)

    if args.list_settings:
        sys.exit(run_script(list_settings(username, password, args.country_code, args.blid)))
        return

    if args.toggle:
        sys.exit(run_script(send_toggle(username, password, args.country_code, args.blid, args.toggle)))
        return


if __name__ == "__main__":
    main()
