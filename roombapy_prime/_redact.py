"""What a log line, an exception or a dump may show (0.9.6).

One place for the library's redaction, used by the transport layers
and the diagnostics alike. Until 0.9.6 it lived in the diagnostics
command line tool, and the REST errors put presigned URLs, signature
and session token included, into their messages, which applications
log.

- mask_id(): a robot id as its last four characters.
- redact_topic(): an MQTT topic with its robot id masked.
- redact_url(): a URL without its query and with long ids masked.
- redact_secrets(): a copy of a JSON value with secret fields blanked.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

#: Replaces a secret value.
REDACTED = "<redacted>"


def mask_id(value: object) -> str:
    """A robot id as a log may show it: its last four characters (0.8.2).

    THE FULL ID WAS IN EVERY RECONNECT WARNING. The topics this library
    logs are `$aws/things/<blid>/...`, and Home Assistant users paste
    those lines into public issues (@glowpartyy noticed, and kept them
    out). Four characters still tell two robots of one account apart.
    """
    text = str(value)
    return "…" + text[-4:] if len(text) > 4 else "…"


_THING = re.compile(r"(?<=/things/)[^/]+")


def redact_topic(topic: object) -> str:
    """A topic with its robot id masked (mask_id), for a log line."""
    return _THING.sub(lambda m: mask_id(m.group(0)), str(topic))


def redact_topics(topics: Any) -> list[str]:
    """Several topics, each masked (redact_topic)."""
    return [redact_topic(t) for t in topics]


#: A path segment that is an id: 16 or more letters and digits with at
#: least one digit (robot ids, map ids, UUIDs without their dashes).
_ID_SEGMENT = re.compile(r"^(?=[^/]*\d)[0-9A-Za-z_-]{16,}$")


def redact_url(url: object) -> str:
    """A URL as an exception or a log may show it.

    THE WHOLE QUERY GOES, not known parameter names: a presigned URL
    carries its signature, credential and session token there, and a
    URL signed some other way would carry its own names. What stays is
    scheme, host and path, with every id-like segment masked, which is
    enough to tell which endpoint failed.
    """
    text = str(url)
    try:
        parts = urlsplit(text)
    except ValueError:
        return REDACTED
    if not parts.scheme or not parts.netloc:
        return REDACTED
    path = "/".join(
        mask_id(segment) if _ID_SEGMENT.match(segment) else segment
        for segment in parts.path.split("/")
    )
    query = REDACTED if parts.query else ""
    return urlunsplit((parts.scheme, parts.netloc.rsplit("@", 1)[-1], path, query, ""))


#: Field names whose value is a secret wherever they occur. Compared
#: case-insensitively.
SECRET_KEYS = frozenset(
    key.lower()
    for key in (
        "password", "passwordHash", "secretKey", "SecretKey", "sessionToken",
        "SessionToken", "accessKeyId", "AccessKeyId", "iot_token",
        "iot_signature", "user_cert", "cognitoId", "IdentityId", "token",
        "refresh_token", "access_token", "id_token", "UIDSignature",
        "signatureTimestamp", "sessionInfo", "cookieValue", "login_token",
    )
)


def redact_secrets(value: Any, _depth: int = 0) -> Any:
    """A copy of a JSON value with every secret field blanked.

    The shape stays, so an error that carries a server answer still
    shows which keys were there; the values of SECRET_KEYS do not.
    Strings that are URLs lose their query (redact_url).
    """
    if _depth > 32:
        return REDACTED
    if isinstance(value, dict):
        return {
            key: (
                REDACTED
                if isinstance(key, str) and key.lower() in SECRET_KEYS
                else redact_secrets(item, _depth + 1)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact_secrets(item, _depth + 1) for item in value]
    if isinstance(value, str) and value.startswith(("https://", "http://")) and "?" in value:
        return redact_url(value)
    return value
