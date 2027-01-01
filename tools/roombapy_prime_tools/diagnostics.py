"""Check what this library can read from your account and robot.

    roombapy-prime-validate
    roombapy-prime-validate --dump-config answers.json

Reads only: the login, the state, favorites, history, schedules and maps. At the end it
prints a report and a link that opens an issue with it. Your user name and password are
taken out of the report.

- `--list-robots` prints the ids of your robots for `--blid`. Do not share that output.
- `--blid` names the robot. Without it the tool asks when the account has several.
- `--allow-writes` also creates a favorite without rooms and deletes it again.
- `--output report.md` saves the report.
- `--dump-config answers.json` saves what the cloud and the robot answered. Passwords,
  tokens, addresses, positions and the ids of the robot are taken out; everything else
  stays, so read the file before you share it. It is never part of the link. Of a map it
  has only the names of the files and their structure.

It never sends a command to the robot and never edits a map; the other tools do that
while you watch."""

from __future__ import annotations

import argparse
import asyncio
import functools
import getpass
import os
import re
import sys
import webbrowser
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import datetime, UTC
from typing import Any
from urllib.parse import quote

import aiohttp

from roombapy_prime._redact import mask_id
from roombapy_prime.auth import login
from roombapy_prime.prime_factory import build_prime_robot

#: Where the link at the end opens an issue.
ISSUE_TRACKER_REPO = "johnnyh1975/roombapy-prime"


#: For the issue. "FAIL" and "SKIP" are accepted beside FAILED and SKIPPED.
_ISSUE_MARKERS: dict[str, str] = {
    "OK": "\u2705",
    "FAILED": "\u274c",
    "FAIL": "\u274c",
    "SKIPPED": "\u23ed\ufe0f",
    "SKIP": "\u23ed\ufe0f",
}
#: For the terminal.
_STATUS_MARKERS: dict[str, str] = {
    "OK": "\u2713",
    "FAILED": "\u2717",
    "FAIL": "\u2717",
    "SKIPPED": "\u2013",
    "SKIP": "\u2013",
}


_STATUS_ALIASES: dict[str, str] = {"FAIL": "FAILED", "SKIP": "SKIPPED"}


@dataclass
class CheckResult:
    name: str
    status: str  # "OK", "FAILED", "SKIPPED"
    detail: str = ""


@dataclass
class Report:
    results: list[CheckResult] = field(default_factory=list)
    #: The ids of the account's robots. The report shows their last four characters.
    robot_ids: set[str] = field(default_factory=set)

    def know_robots(self, login_result: Any) -> None:
        """Remember the ids to mask: a report is meant for a public issue."""
        from roombapy_prime_tools._cli import field as read  # noqa: PLC0415 - _cli imports this module

        for blid, entry in login_result.robots.items():
            self.robot_ids.update(str(i) for i in (blid, read(entry, "robot_id")) if i)

    def add(self, name: str, status: str, detail: str = "") -> None:
        detail = mask_robots(detail, self.robot_ids)
        self.results.append(CheckResult(name, status, detail))
        # An unknown status must not end the run.
        marker = _STATUS_MARKERS.get(status, "?")
        line = f"  [{marker}] {name}"
        if detail:
            line += f" — {detail}"
        print(line)

    def summary(self) -> tuple[int, int, int]:
        """`(ok, failed, skipped)`. "FAIL" and "SKIP" count too."""
        statuses = [_STATUS_ALIASES.get(r.status, r.status) for r in self.results]
        return statuses.count("OK"), statuses.count("FAILED"), statuses.count("SKIPPED")

    def redact(self, *secrets: str) -> None:
        """Take these texts out of every line of the report. Nothing here writes a password,
        but an error from below could contain one."""
        cleaned = [s for s in secrets if s]
        if not cleaned:
            return
        for result in self.results:
            for secret in cleaned:
                if secret in result.detail:
                    result.detail = result.detail.replace(secret, "[REDACTED]")

    def print_final_summary(self) -> None:
        """Print all results again as one block: during a long run they are scattered between
        other output."""
        ok, failed, skipped = self.summary()
        print("\n" + "=" * 60)
        print("FINAL REPORT -- everything this run checked")
        print("=" * 60)
        for r in self.results:
            marker = _STATUS_MARKERS.get(r.status, "?")
            line = f"  [{marker}] {r.name}"
            if r.detail:
                line += f" — {r.detail}"
            print(line)
        print("-" * 60)
        print(f"  {ok} OK, {failed} failed, {skipped} skipped")
        print("=" * 60)

    def to_markdown(self) -> str:
        import platform

        from roombapy_prime import __version__ as lib_version

        lines = [
            f"# roombapy-prime Live Validation — {datetime.now(UTC).isoformat()}",
            "",
            *(["**Simulated robots, no real ones.**", ""] if _simulated() else []),
            f"roombapy-prime {lib_version}, Python {platform.python_version()}, {platform.system()}",
            "",
        ]
        for r in self.results:
            marker = _ISSUE_MARKERS.get(r.status, "\u2753")
            entry = f"- {marker} **{r.name}**"
            if r.detail:
                entry += f": {r.detail}"
            lines.append(entry)
        ok, failed, skipped = self.summary()
        lines += ["", f"**Summary:** {ok} OK, {failed} failed, {skipped} skipped."]
        return "\n".join(lines)


def _simulated() -> bool:
    """Whether this runs in a simulated home, which sets it."""
    return "ROOMBAPY_PRIME_SIMULATED" in os.environ


def mask_robots(text: str, robot_ids: Iterable[str]) -> str:
    """The text with each of these robot ids cut to its last four characters."""
    for robot_id in sorted(robot_ids, key=len, reverse=True):
        text = text.replace(robot_id, mask_id(robot_id))
    return text


async def _try(report: Report, name: str, coro: Any, capture: dict[str, Any] | None = None) -> Any:
    """Run one check and note the result. `capture` also gets the answer, for
    `--dump-config`."""
    try:
        result = await coro
        report.add(name, "OK")
        if capture is not None:
            capture[name] = result
        return result
    except Exception as exc:  # noqa: BLE001 - whatever fails is the result
        report.add(name, "FAILED", f"{type(exc).__name__}: {exc}")
        return None


def _skip(report: Report, name: str, reason: str) -> None:
    report.add(name, "SKIPPED", reason)


def _report_device_info(report: Report, state: Any) -> None:
    """What `get_state()` says about the robot. The keys are always listed as well, since
    they differ between robots; most do not report their firmware here.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md"""
    if state is None or not isinstance(getattr(state, "payload", None), dict):
        return
    payload = state.payload
    reported = payload.get("state", {}).get("reported", {}) if isinstance(payload.get("state"), dict) else {}
    candidates = {
        "sku": ["sku", "soldAsSku", "mdl"],
        "firmware": ["softwareVer", "ver", "firmwareVersion"],
        "name": ["name", "robotName"],
        "capabilities": ["cap"],
    }
    found = {}
    for label, keys in candidates.items():
        for key in keys:
            if key in reported:
                found[label] = reported[key]
                break
            if key in payload:
                found[label] = payload[key]
                break
    top_level_keys = sorted(payload.keys())
    reported_keys = sorted(reported.keys()) if reported else []
    detail = f"found: {found}" if found else "none of the suspected candidate fields were found"
    detail += f" -- top-level keys: {top_level_keys}"
    if reported_keys:
        detail += f" -- state.reported keys: {reported_keys}"

    # What the robot can do; it names nobody.
    digi = reported.get("digiCap") if reported else None
    if isinstance(digi, dict):
        detail += f" -- digiCap: {digi}"
    report.add("Device info extracted from get_state()", "OK", detail)


def _report_robot_deployment(report: Report, prefix: str, robot_depl: Any) -> None:
    """Whether the topic prefix is that of the robot's own deployment. With another one,
    commands are acknowledged and ignored. Neither names an account or a robot, so both are
    shown in full.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md"""
    if not isinstance(robot_depl, str) or not robot_depl:
        report.add("robot deployment (svcDeplId)", "SKIPPED", "not in the login answer")
        return
    if prefix.startswith(f"{robot_depl}-"):
        report.add("robot deployment (svcDeplId)", "OK", f"{robot_depl!r}, matches the prefix")
        return
    report.add(
        "robot deployment (svcDeplId)",
        "FAILED",
        f"{robot_depl!r}, but the topic prefix is {prefix!r}: commands may be "
        "acknowledged and ignored. Please report this with the discovery response's "
        "deployment ids.",
    )


def _report_topic_prefix_status(report: Report, robot: Any) -> None:
    """Whether the login gave a topic prefix, and if not, which keys it has instead. Keys
    only: the values can hold addresses."""
    prefix = getattr(robot, "irbt_topic_prefix", None)
    if prefix is not None:
        report.add("irbt_topic_prefix (from discovery response)", "OK", f"found: {prefix!r}")
        _report_robot_deployment(report, prefix, getattr(robot, "svc_deployment_id", None))
        return
    deployment = getattr(robot, "deployment", None) or {}
    if not deployment:
        report.add(
            "irbt_topic_prefix (from discovery response)",
            "FAILED",
            "not found, AND robot.deployment itself is empty -- can't report candidate keys",
        )
        return
    report.add(
        "irbt_topic_prefix (from discovery response)",
        "FAILED",
        "guessed keys \"irbtTopicPrefix\"/\"iotTopicPrefix\" not present -- "
        f"actual deployment object structure: {_shallow_summary(deployment)}",
    )


def _report_tier_inference(report: Report, settings_result: Any) -> None:
    """A guess at the kind of robot from `rw-settings`. One robot answered in one run and
    timed out in the next, so it is no more than a guess."""
    if settings_result is not None:
        report.add(
            "Tier guess (from get_settings() result)",
            "OK",
            "rw-settings responded -> suggests SMART tier. NOTE: the same device also showed a "
            "timeout in a different run -- this signal is not reliably stable, see "
            "get_settings()'s docstring.",
        )
    else:
        report.add(
            "Tier guess (from get_settings() result)",
            "OK",
            "rw-settings did NOT respond (timeout) -> could mean EPHEMERAL tier, but could also "
            "be a temporary state (e.g. robot currently not actively connected to AWS IoT) -- the "
            "same device also showed a success in a different run. Not reliable proof of tier on "
            "its own.",
        )


async def _check_candidate_shadows(
    report: Report, robot: Any, raw_capture: dict[str, Any] | None
) -> None:
    """Read the shadows that the checks before did not, and `na-irbtfeatures`, which nobody
    has seen yet.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md"""
    for candidate_shadow in (
        "rw-constatus", "rw-schedule", "rw-software",
        "ro-currentstate", "ro-stats", "ro-services", "ro-configinfo",
        "na-irbtfeatures",
    ):
        await _try(
            report,
            f'Fetching named shadow "{candidate_shadow}" (get_named_shadow)',
            robot.get_named_shadow(candidate_shadow),
            capture=raw_capture,
        )


async def run(
    username: str,
    password: str,
    country_code: str,
    blid: str | None,
    allow_writes: bool,
    raw_capture: dict[str, Any] | None = None,
) -> Report:
    report = Report()

    async with aiohttp.ClientSession() as session:
        print("\n== Login ==")
        try:
            # Here, because _cli imports this module.
            from roombapy_prime_tools._cli import pick_robot_interactively, with_rest  # noqa: PLC0415

            login_result = await login(session, username, password, country_code)
            report.know_robots(login_result)
            blid = pick_robot_interactively(login_result, blid)
            if blid is None and len(login_result.robots) > 1:
                raise RuntimeError("no robot chosen")
            robot = with_rest(await build_prime_robot(
                session, username, password, country_code, blid, login_result=login_result,
            ))
            report.add("Login (Discovery + Gigya + iRobot auth chain)", "OK", f"BLID={robot.blid}")
        except Exception as exc:  # noqa: BLE001 - whatever fails is the result
            report.add("Login", "FAILED", f"{type(exc).__name__}: {exc}")
            print("\nLogin failed -- all further checks will be skipped.")
            return report

        _report_topic_prefix_status(report, robot)
        if raw_capture is not None:
            # With its values, which the report leaves out.
            raw_capture["Discovery deployment object (for irbt_topic_prefix)"] = robot.deployment

        await _check_state(report, robot, raw_capture)
        await _check_account_reads(report, robot, raw_capture)
        await _check_maps(report, robot, raw_capture)

        if allow_writes:
            print("\n== Reversible write round-trip test (--allow-writes) ==")
            await _round_trip_favorite_test(robot, report)
        else:
            _skip(
                report,
                "Favorite write round-trip test (create/update/delete)",
                "--allow-writes not set",
            )
        _skip(report, "Mission commands (send_mission_command)", "never run by this tool")
        _skip(report, "Map editing (edit_map)", "never run by this tool")

        await robot.disconnect()

    return report


async def _check_state(report: Report, robot: Any, capture: dict[str, Any] | None) -> None:
    print("\n== MQTT / shadow state ==")
    try:
        await robot.connect()
        report.add("MQTT connection (AWS IoT custom authorizer)", "OK")
    except Exception as exc:  # noqa: BLE001 - whatever fails is the result
        report.add("MQTT connection", "FAILED", f"{type(exc).__name__}: {exc}")

    state = await _try(report, "Fetching shadow state (get_state)", robot.get_state(), capture=capture)
    _report_device_info(report, state)
    settings_result = await _try(
        report, "Fetching shadow settings (get_settings)", robot.get_settings(), capture=capture
    )
    _report_tier_inference(report, settings_result)
    await _check_candidate_shadows(report, robot, capture)
    await _try(
        report, "Requesting live map stream (get_live_map_stream)", robot.get_live_map_stream(), capture=capture
    )
    await _try_watch_state_briefly(report, robot)


async def _check_account_reads(report: Report, robot: Any, capture: dict[str, Any] | None) -> None:
    print("\n== REST reads (favorites/mission history/schedules/...) ==")
    for name, call in (
        ("Fetching favorites (get_favorites)", robot.get_favorites),
        ("Fetching mission history (get_mission_history)",
         functools.partial(robot.get_mission_history, robot.blid, max_reports=5)),
        ("Fetching household list (get_user_households)", robot.get_user_households),
        ("Fetching consumable parts (get_robot_parts)", robot.get_robot_parts),
        ("Fetching serial number/device data (get_serial_number_data)", robot.get_serial_number_data),
        ("Fetching notifications (get_notifications)", robot.get_notifications),
    ):
        await _try(report, name, call(), capture=capture)


async def _check_maps(report: Report, robot: Any, capture: dict[str, Any] | None) -> None:
    """The maps, and what needs the id of one."""
    map_versions = await _try(
        report,
        "Fetching active map versions (get_active_map_versions)",
        robot.get_active_map_versions(),
        capture=capture,
    )
    p2map_id, version_id = _first_map(report, map_versions)
    if not p2map_id:
        _skip(
            report,
            "Map metadata/bundle/cleaning profiles/default routines",
            f"no active map version found -- get_active_map_versions()'s response: "
            f"{_shallow_summary(map_versions)} (if this shows an empty list even though "
            f"the robot has learned a map, that's the actual bug, not the robot's age)",
        )
        return

    await _try(
        report, "Fetching map metadata (get_map_metadata)", robot.get_map_metadata(p2map_id), capture=capture
    )
    link_check = "Fetching presigned map bundle URL (get_map_geojson_link)"
    if version_id:
        link = await _try(report, link_check, robot.get_map_geojson_link(p2map_id, version_id))
        await _check_bundle(report, robot, link, capture)
    else:
        _skip(report, link_check, "no active_p2mapv_id found in get_active_map_versions()'s response")
    await _check_schedules(report, robot, capture)
    await _try(
        report,
        "Fetching cleaning profiles (get_cleaning_profiles)",
        robot.get_cleaning_profiles(robot.blid, p2map_id),
        capture=capture,
    )
    await _try(
        report,
        "Fetching default routines (get_default_routines)",
        robot.get_default_routines(p2map_id),
        capture=capture,
    )


def _first_map(report: Report, map_versions: Any) -> tuple[str | None, str | None]:
    """The id and the version of the first map; reports an answer without an id."""
    if not map_versions:
        return None, None
    map_id = version_id = None
    try:
        first = map_versions[0]
        map_id = (
            first.get("p2map_id")
            or first.get("mapId")
            or first.get("p2mapId")
            or first.get("id")
            or first.get("map_id")
        )
        version_id = first.get("active_p2mapv_id")
    except (AttributeError, IndexError, KeyError, TypeError):
        map_id = None
    if map_id is None:
        report.add(
            "Map ID extraction",
            "FAILED",
            f"get_active_map_versions() returned data, but no known ID field was found. "
            f"Response structure: {_shallow_summary(map_versions)}",
        )
    return map_id, version_id


async def _check_bundle(report: Report, robot: Any, link: Any, capture: dict[str, Any] | None) -> None:
    if not isinstance(link, dict):
        return
    url = link.get("map_url") or next(
        (v for v in link.values() if isinstance(v, str) and v.startswith("http")), None
    )
    if not url:
        _skip(report, "Downloading map bundle", "no address in the answer")
        return
    bundle = await _try(report, "Downloading map bundle (download_map_bundle)", _fetch_bundle(robot, url))
    if bundle is None:
        return
    from roombapy_prime.models import parse_map_bundle

    try:
        parsed = parse_map_bundle(bundle)
        report.add("Unpacking map bundle (parse_map_bundle)", "OK", f"{len(parsed)} files found")
        if capture is not None:
            # Never the content: a floor plan is personal.
            capture["Map bundle (filenames only)"] = sorted(parsed.keys())
            capture["Map bundle structure (types only, never values)"] = {
                filename: _shallow_summary(content) for filename, content in parsed.items()
            }
    except Exception as exc:  # noqa: BLE001 - whatever fails is the result
        report.add("Unpacking map bundle", "FAILED", f"{type(exc).__name__}: {exc}")


async def _check_schedules(report: Report, robot: Any, capture: dict[str, Any] | None) -> None:
    """Schedules and quiet times, which need the id of the household."""
    households = await _try_silent(robot.get_user_households())
    household_id = _extract_first_id(households, ["household_id", "householdId", "id"])
    if household_id:
        await _try(
            report, "Fetching schedules (get_schedules)", robot.get_schedules(household_id), capture=capture
        )
        await _try(
            report,
            "Fetching DND settings (get_dnd_settings)",
            robot.get_dnd_settings(household_id),
            capture=capture,
        )
    elif households:
        report.add(
            "household_id extraction",
            "FAILED",
            f"get_user_households() returned data, but neither 'householdId' nor 'id' "
            f"was found. Response structure: {_shallow_summary(households)}",
        )
        _skip(report, "Fetching schedules/DND", "household_id extraction failed, see above")
    else:
        _skip(
            report,
            "Fetching schedules/DND",
            "get_user_households() returned no data (empty response or error)",
        )


async def _fetch_bundle(robot: Any, url: str) -> bytes:
    bundle: bytes = await robot.download_map_bundle(url)
    return bundle


async def _try_watch_state_briefly(report: Report, robot: Any, timeout_seconds: float = 3.0) -> None:
    """Listen for changes for a moment. None in that time is normal."""
    try:
        count = 0
        async with asyncio.timeout(timeout_seconds):
            async for _delta in robot.watch_state():
                count += 1
        report.add("Watching continuously (watch_state, brief)", "OK", f"{count} delta(s) in {timeout_seconds}s")
    except TimeoutError:
        report.add(
            "Watching continuously (watch_state, brief)",
            "OK",
            f"no delta in {timeout_seconds}s -- normal if the state doesn't change",
        )
    except Exception as exc:  # noqa: BLE001 - whatever fails is the result
        report.add("Watching continuously (watch_state, brief)", "FAILED", f"{type(exc).__name__}: {exc}")


async def _try_silent(coro: Any) -> Any:
    """The result, or None after any error; for steps that are no check of their own."""
    try:
        return await coro
    except Exception:  # noqa: BLE001 - see the docstring
        return None


def _shallow_summary(data: Any, _depth: int = 0) -> Any:
    """The structure of an answer: keys, types and lengths, never a value. Two levels."""
    if _depth >= 2:
        return "..."
    if isinstance(data, dict):
        return {k: _shallow_summary(v, _depth + 1) for k, v in data.items()}
    if isinstance(data, list):
        if not data:
            return "[] (empty list)"
        return f"list[{len(data)}] first element: {_shallow_summary(data[0], _depth + 1)}"
    return type(data).__name__


def _extract_first_id(data: Any, keys: list[str]) -> str | None:
    """The first text under one of `keys`, at any depth."""
    if isinstance(data, dict):
        for key in keys:
            value = data.get(key)
            if isinstance(value, str):
                return value
        for value in data.values():
            found = _extract_first_id(value, keys)
            if found:
                return found
    elif isinstance(data, list):
        for item in data:
            found = _extract_first_id(item, keys)
            if found:
                return found
    return None


#: Seconds.
_BEFORE_DELETING_AGAIN = 3.0


async def _round_trip_favorite_test(robot: Any, report: Report) -> None:
    """Create a favorite without rooms, look for it in the list and delete it."""
    from roombapy_prime.models import FavoriteV1

    test_favorite = FavoriteV1(
        name="roombapy-prime-diagnostics-test-favorite (please delete if visible)",
        command_defs=[],
    )

    created = await _try(report, "Creating test favorite (create_favorite)", robot.create_favorite(test_favorite))
    if created is None:
        _skip(report, "Checking/deleting test favorite", "Creation failed, see above")
        return

    created_id = None
    if isinstance(created, dict):
        created_id = created.get("favorite_id") or created.get("favoriteId") or created.get("id")

    if not created_id:
        _skip(
            report,
            "Finding + deleting test favorite in list",
            "no favorite_id recognizable in the create response (response shape unconfirmed) -- "
            "PLEASE CHECK MANUALLY AND DELETE THE TEST FAVORITE BY HAND",
        )
        return

    favorites = await _try(report, "Fetching favorites list again (test favorite should be there)", robot.get_favorites())
    if favorites is not None:
        found = any(getattr(f, "favorite_id", None) == created_id for f in favorites) if isinstance(favorites, list) else False
        report.add("Test favorite found in list", "OK" if found else "FAILED", f"id={created_id}")

    await _delete_test_favorite(robot, report, created_id)


async def _delete_test_favorite(robot: Any, report: Report, favorite_id: str) -> None:
    """Twice, if need be; what is left then is in the account for good."""
    name = "Deleting test favorite again (delete_favorite)"
    for pause in (_BEFORE_DELETING_AGAIN, None):
        try:
            await robot.delete_favorite(favorite_id)
        except Exception as exc:  # noqa: BLE001 - whatever fails is the result
            error = f"{type(exc).__name__}: {exc}"
            if pause is not None:
                await asyncio.sleep(pause)
        else:
            report.add(name, "OK")
            return
    report.add(name, "FAILED", f"{error}; please delete it in the iRobot app. Its id is {favorite_id}")


def build_issue_url(report: Report, repo: str = ISSUE_TRACKER_REPO) -> str:
    """The link that opens a new issue with the report. Nothing is sent before the user
    does it."""
    ok, failed, skipped = report.summary()
    title = f"Live validation: {ok} OK, {failed} failed, {skipped} skipped"
    if _simulated():
        title = f"Simulated, no real robot: {title}"
    body = report.to_markdown()
    return f"https://github.com/{repo}/issues/new?title={quote(title)}&body={quote(body)}"


_AWS_PRESIGNED_URL_SECRETS_RE = re.compile(
    r"([?&](?:X-Amz-Signature|X-Amz-Security-Token|X-Amz-Credential)=)[^&\s'\"]+",
    re.IGNORECASE,
)


def redact_aws_url_secrets(text: str) -> str:
    """Take the signature out of signed addresses; with it, anyone could open the file for
    about an hour. The rest of the address stays. Tools call it before they print an answer,
    because people paste what they see."""
    return _AWS_PRESIGNED_URL_SECRETS_RE.sub(r"\1[REDACTED]", text)


#: A key of _SENSITIVE_KEYS with its value inside a text.
_SECRET_IN_TEXT = re.compile(
    r"([\"']?(?:passwordHash|password|iot_token|iot_signature|user_cert|"
    r"cognitoId|secretKey|sessionToken|accessKeyId)[\"']?\s*[:=]\s*[\"'])"
    r"[^\"']*"
    r"([\"'])",
    re.IGNORECASE,
)


#: Keys whose values --dump-config leaves out: credentials, places, and what names
#: the robot. `household_id` stays; it is needed to follow the requests.
_SENSITIVE_KEYS = frozenset({
    "password", "passwordhash", "email", "username",
    "accesskeyid", "secretkey", "sessiontoken", "cognitoid",
    "iot_token", "iot_signature", "user_cert",
    "ssid", "wifipassword", "wifi_password",
    "address", "street", "latitude", "longitude", "lat", "lon", "gps",
    "serial_number", "serialnumber", "robot_id", "robotid", "asset_id", "blid",
    "owner_cognito_id", "household_users",
})


def _redact_raw_capture(data: Any, secrets: list[str], robot_ids: Iterable[str] = ()) -> Any:
    """The answers for --dump-config without what is private: the values of
    `_SENSITIVE_KEYS`, every occurrence of `secrets`, and the signatures of addresses.
    `robot_ids` are cut to four characters, also inside a topic or the id of a map.
    What is left can still be private; the user reads it before sharing."""
    # Objects first: as a text, their keys could not be found.
    if is_dataclass(data) and not isinstance(data, type):
        return _redact_raw_capture(asdict(data), secrets, robot_ids)
    if hasattr(data, "__dict__") and not isinstance(data, type):
        return _redact_raw_capture(vars(data), secrets, robot_ids)

    if isinstance(data, dict):
        return {
            mask_robots(str(k), robot_ids): (
                "[REDACTED]" if str(k).lower() in _SENSITIVE_KEYS
                else _redact_raw_capture(v, secrets, robot_ids)
            )
            for k, v in data.items()
        }
    if isinstance(data, list):
        return [_redact_raw_capture(item, secrets, robot_ids) for item in data]
    if isinstance(data, str):
        redacted = mask_robots(data, robot_ids)
        for secret in secrets:
            if secret:
                redacted = redacted.replace(secret, "[REDACTED]")
        # For a key that came inside a text.
        redacted = _SECRET_IN_TEXT.sub(r"\1[REDACTED]\2", redacted)
        return redact_aws_url_secrets(redacted)
    return data


async def list_robots(username: str, password: str, country_code: str) -> None:
    """Print the full ids. The only place that does: other output is pasted into issues."""
    async with aiohttp.ClientSession() as session:
        login_result = await login(session, username, password, country_code)
    for blid, entry in login_result.robots.items():
        print(f"  {entry.name or '(unnamed)'!r}  sku={entry.sku or '?'}\n    --blid {blid}")
    if not login_result.robots:
        print("The login worked, but this account has no robot.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Checks what this library can read from your account and robot. "
        "Reads only, unless --allow-writes is given."
    )
    parser.add_argument("--username", default=os.environ.get("ROOMBAPY_PRIME_USERNAME"))
    parser.add_argument("--country-code", default=os.environ.get("ROOMBAPY_PRIME_COUNTRY", "US"))
    parser.add_argument("--blid", default=os.environ.get("ROOMBAPY_PRIME_BLID"), help="The robot to check. Without it the tool asks when the account has several")
    parser.add_argument(
        "--list-robots", action="store_true",
        help="Print the robots of the account with their full ids, for --blid, and do nothing else.",
    )
    parser.add_argument(
        "--allow-writes",
        action="store_true",
        help="Allows the reversible favorite round-trip test (create+verify+delete). "
        "Mission commands/map editing are unaffected by this -- they're never run.",
    )
    parser.add_argument("--output", default=None, help="Additionally save the report as a markdown file")
    parser.add_argument(
        "--no-issue-link",
        action="store_true",
        help="Don't print/open a GitHub issue link at the end (if you don't want to share).",
    )
    parser.add_argument(
        "--open-browser",
        action="store_true",
        help="Automatically open the issue link in the default browser at the end, instead of just printing it.",
    )
    parser.add_argument(
        "--dump-config",
        default=None,
        metavar="PATH",
        help="Saves the actual (redacted) raw responses from every read endpoint as JSON under "
        "PATH. Credentials, addresses, positions and the ids of the robot are taken out; ALL OTHER "
        "values stay. It is never part of the issue link. Read it before you share it.",
    )
    args = parser.parse_args()

    username = args.username or input("iRobot account email: ")
    password = os.environ.get("ROOMBAPY_PRIME_PASSWORD") or getpass.getpass("Password: ")

    if args.list_robots:
        asyncio.run(list_robots(username, password, args.country_code))
        return

    print(f"\nroombapy-prime live validation against account for country '{args.country_code}'...")
    if args.allow_writes:
        print("--allow-writes set: a test favorite will be created and deleted again immediately.")
    else:
        print("Read-only mode (default). Use --allow-writes for the additional favorite round-trip test.")
    if args.dump_config:
        print(f"--dump-config set: redacted raw responses will additionally be saved under {args.dump_config}.")

    raw_capture: dict[str, Any] | None = {} if args.dump_config else None
    report = asyncio.run(run(username, password, args.country_code, args.blid, args.allow_writes, raw_capture))
    report.redact(username, password)

    report.print_final_summary()
    _ok, failed, _skipped = report.summary()

    if failed > 0 and not args.dump_config:
        print(
            "\nTip: after a failure, an additional run with --dump-config diagnose.json often "
            "helps -- it saves the actual raw responses (not just pass/fail), which helps with "
            "debugging. Never shared automatically, reviewing it yourself before attaching it is "
            "recommended (see --help)."
        )

    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(report.to_markdown())
        print(f"Report saved to {args.output}")

    if args.dump_config and raw_capture is not None:
        import json

        redacted = _redact_raw_capture(raw_capture, [username, password], report.robot_ids)
        with open(args.dump_config, "w", encoding="utf-8") as f:
            json.dump(redacted, f, indent=2, default=str, ensure_ascii=False)
        print(f"Redacted raw responses saved to {args.dump_config}")
        print(
            "  Please review this yourself before sharing -- the redaction catches known cases, "
            "but can't guarantee every possible surprise in unfamiliar response shapes."
        )

    if not args.no_issue_link:
        issue_url = build_issue_url(report)
        print("\n== Feedback for the maintainers ==")
        print("If you'd like to share this report (helps the library enormously):")
        print(f"  {issue_url}")
        if args.open_browser:
            webbrowser.open(issue_url)

    sys.exit(1 if failed > 0 else 0)


if __name__ == "__main__":
    main()
