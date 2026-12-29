"""What a log line, an error or a dump may show.

- mask_id(): a robot id as its last four characters.
- redact_topic(): an MQTT topic with its robot id masked.
- redact_ids(): a text with every long id in it masked.
- redact_url(): a URL without its query and with long ids masked.
- redact_secrets(): a copy of a JSON value with secret fields blanked.

Applications log the text of errors, and people paste logs into public issues."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

#: Replaces a secret value.
REDACTED = "<redacted>"


def mask_id(value: object) -> str:
    """A robot id by its last four characters: enough to tell two robots of one
    account apart."""
    text = str(value)
    return "…" + text[-4:] if len(text) > 4 else "…"


_THING = re.compile(r"(?<=/things/)[^/]+")


def redact_topic(topic: object) -> str:
    """A topic with its robot id masked."""
    return _THING.sub(lambda m: mask_id(m.group(0)), str(topic))


def redact_topics(topics: Any) -> list[str]:
    """Several topics, each masked."""
    return [redact_topic(t) for t in topics]


_LONG_ID = re.compile(r"(?<![0-9A-Za-z_-])(?=[A-Za-z_-]*\d)[0-9A-Za-z_-]{16,}(?![0-9A-Za-z_-])")


def redact_ids(text: str) -> str:
    """A text of another library with the ids in it masked: 16 or more letters and digits
    with at least one digit, and the robot id of a topic however short."""
    return _LONG_ID.sub(lambda m: mask_id(m.group(0)), redact_topic(text))


#: A path segment that is an id: 16 or more letters and digits with at
#: least one digit (robot ids, map ids, UUIDs without their dashes).
_ID_SEGMENT = re.compile(r"^(?=[^/]*\d)[0-9A-Za-z_-]{16,}$")


def redact_url(url: object) -> str:
    """Scheme, host and path of a URL, with ids masked and without the query.

    The whole query goes, not only names that are known: a signed address carries its
    signature and session token there."""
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
    """A copy of a JSON value with the values of SECRET_KEYS blanked and URLs without
    their query. The keys stay, so an error still shows what the server sent."""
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
