"""Capture the shape of iRobot's obstacle image review for one robot.

READ ONLY, AND SHAPE ONLY. A robot with a camera (j7 and later)
photographs what it avoided, and the Classic iRobot app offers a review
of those photos (for 7 days after the upload, by the app's own clock).
Before the library reads the review for real, this records what the
cloud answers:

- the mission history's `odoaFeats` (a value per category; NOT a count
  of detections -- @jamd-pt's j9+ reported the same values in 20
  missions in a row) and the mission number for each recent mission;
- for the newest missions, or the ones given with --mission, the answer
  of the two GET endpoints the Classic app 7.18.0 asks,
  `/v1/robots/{blid}/imageupload/{metadata,imagesurl}?association_id=
  {app id}&mission_num={nMssn}`, where the app id is the one the tool
  logged in with. For an answer, its structure and a summary (file
  types, categories, review state, age); a 404 is "no images", as in
  the app; for a refusal, the server's own message, ids and URLs
  masked, and a second metadata request with an app id the account
  never used, which tells whether the server checks it.

The images themselves are encrypted for each phone the app registered,
so this tool could not read one if it tried. It does not try.

WHAT IT NEVER DOES: download anything from the image URL, call the
approval endpoint, or print a URL, a query string, an id, the BLID, a
phone's app id or a name. Answers are reduced to their structure --
keys, types, list lengths -- and a string is shown only when it looks
like a category or a status (a token) under a key that does not name
something. Positions, boxes and times are never shown. URLs become
their host and the names of their query parameters. Read the output
before you post it anyway.

Usage:

    roombapy-prime-capture-obstacle-review --blid <your robot's BLID>
    roombapy-prime-capture-obstacle-review --blid ... --mission 1234
    roombapy-prime-capture-obstacle-review --blid ... --output review.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import aiohttp

from roombapy_prime._redact import mask_id
from roombapy_prime.account import CloudAccount
from roombapy_prime.errors import CloudError
from roombapy_prime.rest_client import ClassicRestClient, RestHTTPError

from ._cli import add_account_arguments, require_blid, resolve_credentials, run_and_keep

#: Recent missions looked at when no --mission is given.
RECENT = 10
#: At most this many missions are asked about per run.
MAX_MISSIONS = 3

#: (label, path template). {base} and {blid} are filled in. The query is
#: association_id, then mission_num, as the Classic app 7.18.0 builds it
#: (`/v1/robots/%s/imageupload/metadata?association_id=%s&mission_num=%s`).
ENDPOINTS: tuple[tuple[str, str], ...] = (
    ("metadata", "{base}/v1/robots/{blid}/imageupload/metadata"),
    ("imagesurl", "{base}/v1/robots/{blid}/imageupload/imagesurl"),
)
#: The app id of the second metadata request after a refusal: one this
#: account never logged in with.
OTHER_ASSOCIATION_ID = "roombapy-prime-never-registered"

#: Different shapes shown per list: a metadata file list mixes keys,
#: key lists and images.
_MAX_SHAPES = 6
#: A string that may be shown: a category or a status, like
#: `pet_waste` or `pending`.
_TOKEN = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
#: Keys whose token value is shown in any case, like `ODOA_KOZ` or
#: `SUCCESS`.
_STATE_KEYS = frozenset({
    "type", "event_type", "class_label", "approval_status", "error", "status", "triage_status",
})
_STATE_TOKEN = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,31}$")
#: Keys whose string value is never shown, whatever it looks like.
_NAMING_KEY = re.compile(r"(?i)(name|title|text|desc|id|url|uri|link|path|key|token)$")
#: Keys whose numbers are shown: counts and states, never positions.
_NUMBER_KEY = re.compile(
    r"(?i)^(n[A-Z_].*|.*(count|cnt|total|num|status|state|type|category|kind|level|"
    r"score|confidence|reviewed|approved|expires|expiry|ttl|version|ver))$"
)


def describe(value: Any, key: str = "", _depth: int = 0) -> Any:
    """The structure of a JSON value, with nothing private left in it."""
    if _depth > 12:
        return "<deeper>"
    if isinstance(value, dict):
        return {str(k): describe(v, str(k), _depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        shapes: list[Any] = []
        for item in value:
            shape = describe(item, key, _depth + 1)
            if shape not in shapes:
                shapes.append(shape)
            if len(shapes) == _MAX_SHAPES:
                break
        return {"<list>": len(value), "items": shapes}
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        if _NUMBER_KEY.match(key):
            return value
        return f"<{type(value).__name__}>"
    if isinstance(value, str):
        return _describe_string(value, key)
    return f"<{type(value).__name__}>"


def _describe_string(value: str, key: str) -> str:
    if value.startswith(("https://", "http://")):
        parts = urlsplit(value)
        names = sorted({name for name, _ in parse_qsl(parts.query, keep_blank_values=True)})
        return f"<url host={parts.hostname} query={','.join(names) or '-'}>"
    if _TOKEN.match(value) and not _NAMING_KEY.search(key):
        return value
    if key in _STATE_KEYS and _STATE_TOKEN.match(value):
        return value
    return f"<str len={len(value)}>"


def _walk(value: Any, key: str = "") -> Any:
    """Every (key, value) pair in a JSON value, depth first."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield str(k), v
            yield from _walk(v, str(k))
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item, key)


def summarize_metadata(
    answer: Any, association_id: str, now: float | None = None,
) -> dict[str, Any]:
    """What a metadata answer says, without anything that names or places.

    File types with their count, the categories and event types of the
    images, the review state, the age of the upload in days, how many
    phones hold a key, and whether this tool's app id is one of them."""
    now = time.time() if now is None else now
    types: dict[str, int] = {}
    labels: set[str] = set()
    events: set[str] = set()
    holders: list[str] = []
    approval = manifest_error = None
    created: float | None = None
    for key, value in _walk(answer):
        if key == "files" and isinstance(value, list):
            for item in value:
                if isinstance(item, dict) and isinstance(item.get("type"), str):
                    kind = _describe_string(item["type"], "type")
                    types[kind] = types.get(kind, 0) + 1
        elif key == "class_label" and isinstance(value, str):
            labels.add(_describe_string(value, "class_label"))
        elif key == "event_type" and isinstance(value, str):
            events.add(_describe_string(value, "event_type"))
        elif key == "association_id" and isinstance(value, str):
            holders.append(value)
        elif key == "approval_status" and isinstance(value, str) and approval is None:
            approval = _describe_string(value, key)
        elif key == "manifest" and isinstance(value, dict) and isinstance(value.get("error"), str):
            manifest_error = _describe_string(value["error"], "error")
        elif key == "creation_time" and isinstance(value, (int, float)) and created is None:
            created = float(value)
    return {
        "files_by_type": dict(sorted(types.items())),
        "class_labels": sorted(labels),
        "event_types": sorted(events),
        "approval_status": approval,
        "manifest_error": manifest_error,
        "age_days": round((now - created) / 86400, 1) if created is not None else None,
        "key_holders": len(holders),
        "this_app_id_holds_a_key": association_id in holders,
    }


#: Keys an error answer names its message under.
_MESSAGE_KEYS = ("message", "Message", "errorMessage", "error_message", "error", "__type", "code")
#: Long runs of letters and digits with a digit among them: ids, tokens,
#: signatures -- not words like "Authentication".
_LONG_TOKEN = re.compile(r"\b(?=[0-9A-Za-z_-]*\d)[0-9A-Za-z_-]{12,}\b")


def error_message(body: Any) -> str | None:
    """The server's own words for a refusal, made safe to post.

    The message under a usual key of a JSON answer, otherwise the text.
    URLs become their host, any run of 12 or more letters and digits
    with a digit among them becomes <id>, and it is cut at 160
    characters."""
    if body is None:
        return None
    text = body if isinstance(body, str) else str(body)
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = None
    if isinstance(parsed, dict):
        parts = [f"{key}: {parsed[key]}" for key in _MESSAGE_KEYS if isinstance(parsed.get(key), str)]
        if parts:
            text = "; ".join(parts)
    text = re.sub(
        r"https?://[^\s\"']+",
        lambda m: f"<url host={urlsplit(m.group(0)).hostname}>",
        text,
    )
    text = re.sub(r"[^\s@<>]+@[^\s@<>]+\.[A-Za-z]{2,}", "<email>", text)
    text = _LONG_TOKEN.sub("<id>", text)
    text = " ".join(text.split())
    return text[:160] or None


def recent_missions(history: Any, recent: int = RECENT) -> list[dict[str, Any]]:
    """Mission number, start time and odoaFeats of the newest missions."""
    records = history if isinstance(history, list) else []
    rows = []
    for record in records:
        if not isinstance(record, dict):
            continue
        features = record.get("odoaFeats")
        rows.append({
            "mission_number": record.get("nMssn"),
            "started": record.get("startTime"),
            "odoaFeats": (
                {
                    str(k): v if isinstance(v, (int, bool)) else describe(v, str(k))
                    for k, v in features.items()
                }
                if isinstance(features, dict) else describe(features, "odoaFeats")
            ),
        })
    rows.sort(key=lambda r: r["started"] if isinstance(r["started"], (int, float)) else 0, reverse=True)
    return rows[:recent]


#: What a 404 means, per endpoint. The app reads it as "no images" for
#: `metadata` only. `imagesurl` answered 404 for an app id without a key
#: while `metadata` listed an image (jamd-pt, j9+, 30 Nov 2026), so there
#: it says nothing about images.
_MEANING_OF_404 = {
    "metadata": "no images (the app's reading of a 404)",
    "imagesurl": "no image bundle for this app id; not a sign of no images",
}


async def _ask(
    client: Any, label: str, url: str, association_id: str, mission_number: int,
) -> tuple[dict[str, Any], Any]:
    entry: dict[str, Any] = {"endpoint": label}
    answer: Any = None
    try:
        answer = await client._request(  # noqa: SLF001 - tools are pinned to the core
            "GET", url,
            query={"association_id": association_id, "mission_num": str(mission_number)},
        )
    except RestHTTPError as exc:
        entry["status"] = exc.status
        if exc.status == 404:
            entry["meaning"] = _MEANING_OF_404.get(label, "not found")
        else:
            entry["error"] = exc.reason.value if exc.reason else None
            entry["message"] = error_message(exc.raw_response)
    except CloudError as exc:
        entry["status"] = None
        entry["error"] = exc.reason.value if exc.reason else type(exc).__name__
    else:
        entry["status"] = 200
        entry["answer"] = describe(answer)
    return entry, answer


async def probe(
    client: Any, blid: str, mission_number: int, association_id: str,
) -> list[dict[str, Any]]:
    """The GETs for one mission, each with its status and shape."""
    results = []
    base = client._http_base_auth  # noqa: SLF001 - tools are pinned to the core
    for label, template in ENDPOINTS:
        url = template.format(base=base, blid=blid)
        entry, answer = await _ask(client, label, url, association_id, mission_number)
        if label == "metadata" and entry["status"] == 200:
            entry["summary"] = summarize_metadata(answer, association_id)
        results.append(entry)
        if label == "metadata" and entry["status"] in (400, 403):
            other, _ = await _ask(
                client, "metadata, an app id this account never used",
                url, OTHER_ASSOCIATION_ID, mission_number,
            )
            results.append(other)
    return results


async def capture(
    username: str, password: str, country_code: str, blid: str,
    missions: list[int] | None = None, recent: int = RECENT,
) -> dict[str, Any]:
    """Log in, read the history, probe the missions. Returns the report."""
    async with aiohttp.ClientSession() as session:
        account = await CloudAccount.login(session, username, password, country_code)
        if blid not in account.robots:
            raise SystemExit(
                f"Robot {mask_id(blid)} is not on this account; check --blid."
            )
        entry = account.robots[blid]
        generation = account.generation(blid)
        client = account.prime_rest() if generation == "prime" else account.classic_rest()
        if isinstance(client, ClassicRestClient):
            history = await client.get_mission_history(blid)
        else:
            history = await client.get_mission_history(blid, max_reports=recent)
        rows = recent_missions(history, recent)
        if missions is None:
            # The newest: odoaFeats says nothing about which mission
            # had a detection (it is not a count).
            missions = [
                r["mission_number"] for r in rows if isinstance(r["mission_number"], int)
            ][:MAX_MISSIONS]
        # The app sends its own app id, the one it logged in with.
        association_id = account.app_id
        probes = {
            str(n): await probe(client, blid, n, association_id)
            for n in missions[:MAX_MISSIONS]
        }
        return {
            "robot": mask_id(blid),
            "sku": entry.sku,
            "generation": generation,
            "history_records": len(history) if isinstance(history, list) else describe(history),
            "association_id": "the app id this tool logged in with",
            "recent_missions": rows,
            "odoaFeats_same_in_every_mission": len(
                {json.dumps(r["odoaFeats"], sort_keys=True) for r in rows}
            ) <= 1,
            "probed": probes,
        }


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only: records the shape of the obstacle image review endpoints for "
            "recent missions. Downloads no image, approves nothing."
        )
    )
    add_account_arguments(parser)
    parser.add_argument(
        "--mission", type=int, action="append", default=None,
        help=f"A mission number to ask about (up to {MAX_MISSIONS}); "
        "without it, the newest missions.",
    )
    parser.add_argument(
        "--recent", type=int, default=RECENT,
        help=f"How many recent missions to list (default {RECENT}).",
    )
    parser.add_argument("--output", default=None, help="Also write the result to this file.")
    args = parser.parse_args()
    require_blid(args)
    username, password = resolve_credentials(args)

    code, result = run_and_keep(
        capture(username, password, args.country_code, args.blid, args.mission, args.recent)
    )
    if result is not None:
        text = json.dumps(result, indent=2, sort_keys=True)
        print(text)
        if args.output:
            with open(args.output, "w", encoding="utf-8") as handle:
                handle.write(text + "\n")
            print(f"\nWritten to {args.output}. Read it before you post it.")
    sys.exit(code)


if __name__ == "__main__":
    main()
