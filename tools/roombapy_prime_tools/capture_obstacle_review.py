"""Capture the shape of iRobot's obstacle image review for one robot.

READ ONLY, AND SHAPE ONLY (0.9.6). A robot with a camera (j7 and later,
Combo 10 Max) photographs what it avoided, and the iRobot app offers a
review of those photos for 30 days. The cloud endpoints behind it are
known by path, from a third-party client and from the app's own
configuration, but nobody here has seen an answer. Before the library
reads them for real (1.0), this records what they look like:

- the mission history's `odoaFeats` (a value per category; NOT a count
  of detections -- @jamd-pt's j9+ reported the same values in 20
  missions in a row) and the mission number for each recent mission;
- for the newest missions, or the ones given with --mission, the
  answer of two GET endpoints
  (`metadata`, `imagesurl`), each in the two path forms that are known
  (`/v1/robots/{blid}/imageupload/...?mission_num=` and
  `/v1/{blid}/imageupload/...?mssnN=`), with the HTTP status of each
  and, for a refusal, the server's own error message, ids and URLs
  masked: a 400 and a 403 say different things about a path.

WHAT IT NEVER DOES: download an image, call the approval endpoint, or
print a URL, a query string, an id, the BLID or a name. Answers are
reduced to their structure -- keys, types, list lengths -- and a string
is shown only when it looks like a category or a status (a lowercase
token) under a key that does not name something. URLs become their
host and the names of their query parameters, which tells how they are
signed without giving the signature. Read the output before you post it
anyway.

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

#: (label, path template, query key). {base} and {blid} are filled in.
ENDPOINTS: tuple[tuple[str, str, str], ...] = (
    ("metadata, robots form", "{base}/v1/robots/{blid}/imageupload/metadata", "mission_num"),
    ("imagesurl, robots form", "{base}/v1/robots/{blid}/imageupload/imagesurl", "mission_num"),
    ("metadata, short form", "{base}/v1/{blid}/imageupload/metadata", "mssnN"),
    ("imagesurl, short form", "{base}/v1/{blid}/imageupload/imagesurl", "mssnN"),
)

#: A string that may be shown: a category or a status, like
#: `pet_waste` or `pending`.
_TOKEN = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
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
            if len(shapes) == 2:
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
    return f"<str len={len(value)}>"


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


async def probe(client: Any, blid: str, mission_number: int) -> list[dict[str, Any]]:
    """The four GETs for one mission, each with its status and shape."""
    results = []
    base = client._http_base_auth  # noqa: SLF001 - tools are pinned to the core
    for label, template, query_key in ENDPOINTS:
        url = template.format(base=base, blid=blid)
        entry: dict[str, Any] = {"endpoint": label}
        try:
            answer = await client._request(  # noqa: SLF001 - see above
                "GET", url, query={query_key: str(mission_number)},
            )
        except RestHTTPError as exc:
            entry["status"] = exc.status
            entry["error"] = exc.reason.value if exc.reason else None
            entry["message"] = error_message(exc.raw_response)
        except CloudError as exc:
            entry["status"] = None
            entry["error"] = exc.reason.value if exc.reason else type(exc).__name__
        else:
            entry["status"] = 200
            entry["answer"] = describe(answer)
        results.append(entry)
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
        probes = {str(n): await probe(client, blid, n) for n in missions[:MAX_MISSIONS]}
        return {
            "robot": mask_id(blid),
            "sku": entry.sku,
            "generation": generation,
            "history_records": len(history) if isinstance(history, list) else describe(history),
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
