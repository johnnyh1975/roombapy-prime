"""Requests to iRobot's public catalogues. Public as `roombapy_prime.content`."""
from __future__ import annotations

from typing import Any

import aiohttp

from ..auth import DEFAULT_REQUEST_TIMEOUT

from ._transport import _parse_response, _path_segment, send


#: The discovery answer does not name this host, so it is written down here.
_CONTENT_HOST = "https://content-prod.iot.irobotapi.com"


async def _get_content(
    session: aiohttp.ClientSession, url: str, request_timeout: float | None
) -> Any:
    """An unauthenticated GET on the content host (no signature)."""
    return await send(
        session, "GET", url, _parse_response,
        timeout=request_timeout, headers={"Content-Type": "application/json"},
    )


async def fetch_parts_catalog_raw(
    session: aiohttp.ClientSession,
    sku: str,
    language: str = "en-US",
    country: str = "US",
    *,
    request_timeout: float | None = DEFAULT_REQUEST_TIMEOUT,
) -> Any:
    """The parts catalogue of a model as it was sent, without a login."""
    url = (
        f"{_CONTENT_HOST}/v2/{_path_segment(language)}/{_path_segment(country)}"
        f"/{_path_segment(sku)}/parts"
    )
    return await _get_content(session, url, request_timeout)


async def fetch_help_catalog_raw(
    session: aiohttp.ClientSession,
    sku: str,
    language: str = "en-US",
    country: str = "US",
    *,
    request_timeout: float | None = DEFAULT_REQUEST_TIMEOUT,
) -> Any:
    """iRobot's help pages for a model as they were sent, without a login.

    The entry for an error has the `id` that `prime_help_id()` or
    `classic_help_id()` returns.

    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/error-texts.md#find-the-help-page
    """
    url = (
        f"{_CONTENT_HOST}/v2/help/{_path_segment(language)}/{_path_segment(country)}"
        f"/{_path_segment(sku)}"
    )
    return await _get_content(session, url, request_timeout)
