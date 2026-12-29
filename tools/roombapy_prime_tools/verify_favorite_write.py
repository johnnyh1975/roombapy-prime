"""Write a favorite back unchanged, change its color, or create and delete one.

    roombapy-prime-verify-favorite-write --list-favorites
    roombapy-prime-verify-favorite-write --update-unchanged FAVORITE_ID \\
        --i-understand-this-changes-a-real-favorite

`--list-favorites` only reads. The others show what they send and ask first. All were
tried on a robot's account and work:

- `--update-unchanged ID` sends a favorite back as it is.
- `--update-color ID --color '#FF0000'` changes how the app shows it, nothing else.
- `--create-and-delete-test` creates a favorite without rooms and deletes it again.
  The app does not show a favorite without rooms, so do not look for it there.
- `--delete ID` deletes a favorite, also one that the app does not show.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys


from ._cli import add_account_arguments, confirm, connected_robot, require_blid, resolve_credentials, run_script
from roombapy_prime_tools.diagnostics import Report




async def list_favorites(username: str, password: str, country_code: str, blid: str) -> None:
    """Print the favorites. Sends nothing."""
    async with connected_robot(
        username, password, country_code, blid
    ) as (robot, report):
        favorites = await robot.get_favorites()

    if not favorites:
        print("No favorites found on this account.")
        return

    print(f"\n{len(favorites)} favorite(s) found:\n")
    for favorite in favorites:
        print(
            f"favorite_id={favorite.favorite_id!r}  name={favorite.name!r}  "
            f"color={favorite.color!r}  icon={favorite.icon!r}  "
            f"command_defs={len(favorite.command_defs)}"
        )
    print(
        "\nTo resend one unchanged: roombapy-prime-verify-favorite-write "
        "--update-unchanged FAVORITE_ID --i-understand-this-changes-a-real-favorite"
    )
    print(
        "To change only its color: roombapy-prime-verify-favorite-write "
        "--update-color FAVORITE_ID --color '#FF0000' --i-understand-this-changes-a-real-favorite"
    )


async def _confirm_show_send(robot, favorite_id: str, favorite, report: Report, description: str) -> None:
    payload = favorite.to_json()
    print(f"\n{description}")
    print(json.dumps(payload, indent=2, ensure_ascii=False))

    if not confirm("\nSend this EXACT payload now? This changes a real favorite."):
        print("Aborted by user -- nothing sent.")
        return

    print("\n== Sending ==")
    result = await robot.update_favorite(favorite_id, favorite)
    report.add("update_favorite()", "OK", f"response: {result!r}")


async def send_update_unchanged(
    username: str, password: str, country_code: str, blid: str, favorite_id: str,
) -> None:
    async with connected_robot(
        username, password, country_code, blid
    ) as (robot, report):

        print("\n== Fetching favorites ==")
        favorites = await robot.get_favorites()
        favorite = next((f for f in favorites if f.favorite_id == favorite_id), None)
        if favorite is None:
            print(f"ERROR: no favorite with favorite_id={favorite_id!r} found.")
            return

        await _confirm_show_send(
            robot, favorite_id, favorite, report,
            f"favorite_id={favorite_id!r} -- EXACTLY as stored, nothing modified:",
        )



def _build_recolored_favorite(favorite, new_color: str):
    """`(favorite with the new color, old color)`."""
    original_color = favorite.color
    modified = dataclasses.replace(favorite, color=new_color)
    return modified, original_color


async def send_update_color(
    username: str, password: str, country_code: str, blid: str, favorite_id: str, new_color: str,
) -> None:
    async with connected_robot(
        username, password, country_code, blid
    ) as (robot, report):

        print("\n== Fetching favorites ==")
        favorites = await robot.get_favorites()
        favorite = next((f for f in favorites if f.favorite_id == favorite_id), None)
        if favorite is None:
            print(f"ERROR: no favorite with favorite_id={favorite_id!r} found.")
            return

        modified, original_color = _build_recolored_favorite(favorite, new_color)

        await _confirm_show_send(
            robot, favorite_id, modified, report,
            f"favorite_id={favorite_id!r} color: {original_color!r} -> {new_color!r}, "
            "everything else (including command_defs) unchanged:",
        )



async def delete_by_id(username: str, password: str, country_code: str, blid: str, favorite_id: str) -> None:
    """Delete a favorite by its id. The app may not show it, for one without rooms."""
    async with connected_robot(
        username, password, country_code, blid
    ) as (robot, report):

        if not confirm(f"Delete favorite_id={favorite_id!r} now? This cannot be undone."):
            print("Aborted by user -- nothing deleted.")
            return

        print("\n== Deleting ==")
        try:
            result = await robot.delete_favorite(favorite_id)
            report.add("delete_favorite()", "OK", f"response: {result!r}")
        except Exception as exc:  # noqa: BLE001 - whatever fails is the result
            report.add("delete_favorite()", "FAILED", f"{type(exc).__name__}: {exc}")



async def create_and_delete_test(username: str, password: str, country_code: str, blid: str) -> None:
    """Create a favorite without rooms, then delete it."""
    from roombapy_prime.models.favorites import FavoriteV1

    # The server refuses a name that exists (HTTP 409), and an earlier run may have
    # left its favorite behind.
    import datetime

    test_name = f"[roombapy-prime-test {datetime.datetime.now(datetime.UTC):%Y-%m-%d %H:%M:%S}]"

    async with connected_robot(
        username, password, country_code, blid
    ) as (robot, report):

        test_favorite = FavoriteV1(name=test_name, command_defs=[])
        payload = test_favorite.to_json()
        print(f"\nAbout to create a minimal test favorite (empty command_defs, name={test_name!r}):")
        print(json.dumps(payload, indent=2, ensure_ascii=False))

        if not confirm("\nCreate this test favorite now?"):
            print("Aborted by user -- nothing created.")
            return

        print("\n== Creating ==")
        create_result = await robot.create_favorite(test_favorite)
        report.add("create_favorite()", "OK", f"response: {create_result!r}")
        created_id = create_result.get("favorite_id") if isinstance(create_result, dict) else None
        if not created_id:
            print(
                f"WARNING: create_favorite()'s response didn't contain a recognizable "
                f"favorite_id (response: {create_result!r}) -- cannot proceed to delete "
                f"automatically. Check the real app and delete '{test_name}' manually if it "
                "was actually created."
            )
            return

        print(f"\nCreated with favorite_id={created_id!r}.")
        if not confirm(f"Did '{test_name}' appear as a new favorite in the real app? Confirm to proceed to delete it"):
            print(
                f"Not confirmed -- leaving '{test_name}' (favorite_id={created_id!r}) in place. "
                "Delete it manually via the real app, or re-run this script's delete step "
                "separately if one gets added later."
            )
            report.add("delete_favorite()", "SKIPPED", "not confirmed by user")
        else:
            print("\n== Deleting ==")
            delete_result = await robot.delete_favorite(created_id)
            report.add("delete_favorite()", "OK", f"response: {delete_result!r}")



def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Staged test package for favorite writes (create_favorite()/update_favorite()/"
            "delete_favorite()). See this module's own docstring for the full staged-risk "
            "explanation before using --update-unchanged/--update-color/--create-and-delete-test."
        )
    )
    add_account_arguments(parser)
    parser.add_argument(
        "--list-favorites", action="store_true",
        help="Stage 0: list favorites. Sends nothing.",
    )
    parser.add_argument(
        "--update-unchanged", metavar="FAVORITE_ID", default=None,
        help="Stage 1: resend this favorite's own data unchanged.",
    )
    parser.add_argument(
        "--update-color", metavar="FAVORITE_ID", default=None,
        help="Stage 2: resend this favorite with only its color changed.",
    )
    parser.add_argument("--color", default=None, help="New color value for --update-color (required with it).")
    parser.add_argument(
        "--create-and-delete-test", action="store_true",
        help="Stage 3: create a minimal test favorite, confirm it, then delete it again.",
    )
    parser.add_argument(
        "--delete", metavar="FAVORITE_ID", default=None,
        help="Delete a favorite directly by its favorite_id -- does NOT require it to be "
        "visible in the real app first. Use this to clean up a stage-3 test favorite the "
        "app didn't show, or any other favorite you have the ID for.",
    )
    parser.add_argument("--i-understand-this-changes-a-real-favorite", action="store_true")
    args = parser.parse_args()
    require_blid(args)

    # Before asking for a password.
    if not (
        args.list_favorites or args.update_unchanged or args.update_color
        or args.create_and_delete_test or args.delete
    ):
        print(
            "Nothing to do -- pass --list-favorites (safe, sends nothing), --update-unchanged, "
            "--update-color, --create-and-delete-test, or --delete."
        )
        return

    needs_write_flag = args.update_unchanged or args.update_color or args.create_and_delete_test or args.delete
    if needs_write_flag and not args.i_understand_this_changes_a_real_favorite:
        print("Aborted: --i-understand-this-changes-a-real-favorite is missing.")
        sys.exit(1)
    if args.update_color and not args.color:
        print("Aborted: --update-color needs --color.")
        sys.exit(1)

    username, password = resolve_credentials(args)

    if args.list_favorites:
        sys.exit(run_script(list_favorites(username, password, args.country_code, args.blid)))
        return

    if args.update_unchanged:
        sys.exit(run_script(
            send_update_unchanged(username, password, args.country_code, args.blid, args.update_unchanged)
        ))
        return

    if args.update_color:
        sys.exit(run_script(
            send_update_color(username, password, args.country_code, args.blid, args.update_color, args.color)
        ))
        return

    if args.create_and_delete_test:
        sys.exit(run_script(create_and_delete_test(username, password, args.country_code, args.blid)))
        return

    if args.delete:
        sys.exit(run_script(delete_by_id(username, password, args.country_code, args.blid, args.delete)))
        return


if __name__ == "__main__":
    main()
