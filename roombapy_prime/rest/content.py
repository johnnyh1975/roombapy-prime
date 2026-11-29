"""The content host (`ContentStackHost` in the app): the parts and help
catalogues, unauthenticated. Public as roombapy_prime.content."""
from __future__ import annotations

from typing import Any

import aiohttp

from ..auth import DEFAULT_REQUEST_TIMEOUT

from ._transport import _parse_response, _path_segment, send


#: The content host, `ContentStackHost` in the app: unauthenticated, and
#: the same `content-{env}` pattern get_firmware_raw() documents. No
#: discovery field carries it, so production is written down here.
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
    """The parts catalogue for a model, unparsed, WITHOUT A LOGIN (1.0).

    The catalogue host is unauthenticated (see
    CloudRestClient.get_parts_catalog_raw()); until 1.0 the only way to
    it was through a REST client, which needs login credentials.
    Public as roombapy_prime.content.get_parts_catalog_raw()."""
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
    """The help catalogue for a model (error and readiness articles),
    unparsed, without a login (1.0): GET
    content-prod.iot.irobotapi.com/v2/help/{language}/{country}/{sku}.
    Roomba+ fetched it with its own HTTP until 1.0. Returned raw:
    the library has no model for it. Public as
    roombapy_prime.content.get_help_catalog_raw()."""
    url = (
        f"{_CONTENT_HOST}/v2/help/{_path_segment(language)}/{_path_segment(country)}"
        f"/{_path_segment(sku)}"
    )
    return await _get_content(session, url, request_timeout)
