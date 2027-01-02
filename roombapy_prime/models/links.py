"""Addresses that give access by themselves.

Whoever has such an address can fetch what it points to until it expires, so it must
not end up in a log."""
from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from .._redact import redact_secrets, redact_url

__all__ = ["MapLink", "SignedUrl"]


@dataclass(frozen=True)
class SignedUrl:
    """An address that gives access by itself. It prints without its query; `reveal()`
    returns all of it."""

    _value: str = field(repr=False)

    def reveal(self) -> str:
        """The whole address, for the request that uses it and nothing else."""
        return self._value

    @property
    def host(self) -> str | None:
        return urlsplit(self._value).hostname

    @property
    def expires_at(self) -> datetime.datetime | None:
        """When the address stops working, None if it does not say."""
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
        """None for anything that is no http address."""
        if isinstance(value, str) and value.startswith(("https://", "http://")):
            return cls(value)
        return None


@dataclass(frozen=True)
class MapLink:
    """The link to the floor plan of a map version, for `download_map_bundle()`.

    `raw` is the answer without the secret part of the address.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#read-the-floor-plan"""

    url: SignedUrl | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_json(cls, data: Any) -> MapLink:
        if not isinstance(data, dict):
            return cls()
        url = SignedUrl.from_json(data.get("map_url"))
        if url is None:
            # In case the server changes the key: the only address in the answer.
            url = next(
                (u for u in map(SignedUrl.from_json, data.values()) if u is not None), None,
            )
        return cls(url=url, raw=redact_secrets(data))
