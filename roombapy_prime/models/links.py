"""Presigned URLs as a type of their own (1.0).

Part of roombapy_prime.models. A presigned URL carries its signature,
credential and session token in its query, and whoever holds the URL
can fetch what it points to until it expires. As a plain `str` it went
wherever a string goes: into log lines, exception texts, `repr()` of
the object holding it. A SignedUrl prints without its query; the URL
itself is only had by asking for it, with reveal().
"""
from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from .._redact import redact_secrets, redact_url

__all__ = ["MapLink", "SignedUrl"]


@dataclass(frozen=True)
class SignedUrl:
    """A URL that grants access by itself: printed redacted."""

    _value: str = field(repr=False)

    def reveal(self) -> str:
        """The URL, query and all -- for the request that uses it, and
        nothing else."""
        return self._value

    @property
    def host(self) -> str | None:
        return urlsplit(self._value).hostname

    @property
    def expires_at(self) -> datetime.datetime | None:
        """When an AWS presigned URL stops working (X-Amz-Date plus
        X-Amz-Expires), or None for any other kind."""
        query = dict(parse_qsl(urlsplit(self._value).query))
        try:
            start = datetime.datetime.strptime(query["X-Amz-Date"], "%Y%m%dT%H%M%SZ")
            seconds = int(query["X-Amz-Expires"])
        except (KeyError, ValueError):
            return None
        return start.replace(tzinfo=datetime.UTC) + datetime.timedelta(seconds=seconds)

    def __str__(self) -> str:
        return redact_url(self._value)

    def __repr__(self) -> str:
        return f"SignedUrl({redact_url(self._value)!r})"

    @classmethod
    def from_json(cls, value: Any) -> SignedUrl | None:
        """None for anything that is not an http(s) URL."""
        if isinstance(value, str) and value.startswith(("https://", "http://")):
            return cls(value)
        return None


@dataclass(frozen=True)
class MapLink:
    """The answer of a map version link request: where to download the
    map bundle (`map_url`, confirmed from P2MapURL's serializer).

    `raw` is the answer with the URL's query redacted, so the object as
    a whole prints safely."""

    url: SignedUrl | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_json(cls, data: Any) -> MapLink:
        if not isinstance(data, dict):
            return cls()
        url = SignedUrl.from_json(data.get("map_url"))
        if url is None:
            # Any other http value, as Roomba+ searched for one: the key
            # is confirmed, but an answer under another key costs nothing.
            url = next(
                (u for u in map(SignedUrl.from_json, data.values()) if u is not None), None,
            )
        return cls(url=url, raw=redact_secrets(data))
