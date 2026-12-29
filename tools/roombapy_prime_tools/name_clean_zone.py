"""List the clean zones of a map, or give one a name.

    roombapy-prime-name-clean-zone
    roombapy-prime-name-clean-zone --zone-id 100 --name "Couch"

The command replaces the whole list of zones: one that is left out is deleted. So the
tool reads the list first, sends every zone back unchanged but for the one name, and
stops when it cannot read the list. Without
`--i-understand-this-rewrites-my-zone-list` it only shows what it would send.

Nobody has reported yet whether the name appears in the app.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#edit-commands"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from types import SimpleNamespace
from typing import Any

from roombapy_prime_tools._cli import add_account_arguments


def _fmt_zone(zone: Any) -> str:
    zid = getattr(zone, "zone_id", None) or getattr(zone, "area_id", None)
    name = getattr(zone, "name", None)
    return f"  id={zid!s:<6} name={name!r}"


async def _run(args: argparse.Namespace) -> int:
    import aiohttp

    from roombapy_prime import CloudAccount
    from roombapy_prime_tools._cli import resolve_credentials, with_rest

    username, password = resolve_credentials(args)
    async with aiohttp.ClientSession() as session, await CloudAccount.login(
        session, username, password, args.country_code
    ) as account:
        robot = with_rest(await account.prime_robot(args.blid))
        return await _rename(args, robot)


async def _rename(args: argparse.Namespace, robot: Any) -> int:
    try:
        await robot.connect()

        p2map_id = args.map_id or await _active_map_id(robot)
        if not p2map_id:
            print("No active map id -- pass --map-id explicitly.")
            return 2

        map_version = await _active_map_version(robot, p2map_id)
        zones = await _read_zones(robot, p2map_id, map_version)
        if zones is None:
            print(
                "Could not read the current zone list. Refusing to send: "
                "this command replaces the whole list, so a partial "
                "write would delete the zones it does not carry."
            )
            return 2

        print(f"Map {p2map_id}: {len(zones)} zone(s)")
        for zone in zones:
            print(_fmt_zone(zone))

        if not args.zone_id:
            print("\nNothing to do -- pass --zone-id and --name to rename one.")
            return 0

        target = next(
            (
                z for z in zones
                if str(getattr(z, "zone_id", None)
                       or getattr(z, "area_id", "")) == str(args.zone_id)
            ),
            None,
        )
        if target is None:
            print(f"\nNo zone with id {args.zone_id} on this map.")
            return 2

        print(
            f"\nWould rename {args.zone_id} from "
            f"{getattr(target, 'name', None)!r} to {args.name!r}, "
            f"resending all {len(zones)} zone(s) unchanged."
        )

        if not args.i_understand_this_rewrites_my_zone_list:
            print(
                "\nDry run. Nothing sent. Add "
                "--i-understand-this-rewrites-my-zone-list to proceed."
            )
            return 0

        result = await _send_rename(robot, p2map_id, zones, target, args.name)
        print(f"\nSent. Response: {json.dumps(result)[:400]}")
        print(
            "\nRe-read the zone list to see whether the name stuck -- "
            "the server accepting a command and storing it are two "
            "different things, and this path has never been confirmed "
            "on real hardware."
        )
        return 0
    finally:
        await robot.disconnect()


async def _active_map_id(robot: Any) -> str | None:
    from roombapy_prime.models.map_bundle import parse_active_map_versions

    raw = await robot.get_active_map_versions()
    versions = parse_active_map_versions(raw)
    for version in versions or []:
        if version.p2map_id:
            return str(version.p2map_id)
    return None


async def _active_map_version(robot: Any, p2map_id: str) -> str | None:
    """The version of this map that is in use, or None."""
    from roombapy_prime.models.map_bundle import parse_active_map_versions

    raw = await robot.get_active_map_versions()
    versions = parse_active_map_versions(raw)
    for version in versions or []:
        if str(version.p2map_id) == str(p2map_id) and version.active_p2mapv_id:
            return str(version.active_p2mapv_id)
    return None


async def _read_zones(
    robot: Any, p2map_id: str, map_version: str | None
) -> list[Any] | None:
    """The clean zones of a map version, None when they cannot be read. A map without
    the layer `cleanZones` has none, which is an empty list."""
    from roombapy_prime.models.map_bundle import (  # noqa: PLC0415
        CleanZoneFeature,
        parse_map_bundle,
    )

    if not map_version:
        print("Map bundle read failed: no active version for this map.")
        return None
    try:
        link = await robot.get_map_geojson_link(p2map_id, map_version)
        url = next(
            (v for v in link.values() if isinstance(v, str) and v.startswith("http")),
            None,
        ) if isinstance(link, dict) else link
        if not url:
            print("Map bundle read failed: no download URL in the answer.")
            return None
        bundle = parse_map_bundle(await robot.download_map_bundle(url))
    # Without the list nothing is sent, whatever the reason.
    except Exception as exc:  # noqa: BLE001
        print(f"Map bundle read failed: {type(exc).__name__}: {exc}")
        return None

    layer = bundle.get("cleanZones")
    if layer is None:
        return []
    features = layer.get("features") if isinstance(layer, dict) else None
    if not isinstance(features, list):
        print("Map bundle read failed: the cleanZones layer has no feature list.")
        return None
    zones = []
    for raw in features:
        feature = CleanZoneFeature.from_json(raw)
        if not feature.feature_id:
            print("Map bundle read failed: a clean zone without an id.")
            return None
        zones.append(SimpleNamespace(
            zone_id=feature.feature_id,
            name=feature.properties.name,
            geometry=feature.geometry,
        ))
    return zones


async def _send_rename(
    robot: Any, p2map_id: str, zones: list[Any], target: Any, new_name: str
) -> Any:
    from roombapy_prime.models.map_editing import (
        PermanentAreaV1,
        SetPermanentAreasV1,
    )

    areas = [
        PermanentAreaV1(
            area_id=str(
                getattr(z, "zone_id", None) or getattr(z, "area_id", "")
            ),
            name=new_name if z is target else (getattr(z, "name", "") or ""),
            geometry=z.geometry,
        )
        for z in zones
    ]
    return await robot.edit_map(p2map_id, SetPermanentAreasV1(areas=areas))


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "List the clean zones of a map, or give one a name. The whole list "
            "is written again, so a zone that is left out would be deleted."
        )
    )
    add_account_arguments(parser)
    parser.add_argument("--map-id", default=None)
    parser.add_argument("--zone-id", default=None)
    parser.add_argument("--name", default=None)
    parser.add_argument(
        "--i-understand-this-rewrites-my-zone-list",
        action="store_true",
        help=(
            "Send the command. Without it, nothing is sent and the "
            "current zones are printed."
        ),
    )
    args = parser.parse_args()

    if not args.blid:
        parser.error("--blid (or ROOMBAPY_PRIME_BLID) is required")
    if args.zone_id and not args.name:
        parser.error("--zone-id needs --name")

    sys.exit(asyncio.run(_run(args)))


if __name__ == "__main__":
    main()
