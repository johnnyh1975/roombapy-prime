"""iRobot's public catalogues: parts and help pages, without a login.

`language` and `country` are written `de-DE` and `DE`. `sku` is the model
of the robot itself: each model numbers its parts on its own.

- Parts: https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/parts.md#name-the-parts
- Help pages: https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/error-texts.md#find-the-help-page
"""

from __future__ import annotations

from typing import Any

import aiohttp

from .auth import DEFAULT_REQUEST_TIMEOUT
from .models import PartsCatalog
from .rest.content import fetch_help_catalog_raw as get_help_catalog_raw
from .rest.content import fetch_parts_catalog_raw as get_parts_catalog_raw

__all__ = ["get_help_catalog_raw", "get_parts_catalog", "get_parts_catalog_raw"]


async def get_parts_catalog(
    session: aiohttp.ClientSession,
    sku: str,
    language: str = "en-US",
    country: str = "US",
    *,
    request_timeout: float | None = DEFAULT_REQUEST_TIMEOUT,
) -> PartsCatalog:
    """The parts of a model: names, care guides and where to buy them."""
    raw: Any = await get_parts_catalog_raw(
        session, sku, language, country, request_timeout=request_timeout,
    )
    return PartsCatalog.from_json(raw)
