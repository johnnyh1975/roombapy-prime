"""iRobot's content host: catalogues anyone may read, no login (1.0).

The parts catalogue (names, care guides and shop links per part, joined
to a robot's part counters on `part_id`) and the help catalogue (the
articles behind error and readiness codes) are served unauthenticated
by content-prod.iot.irobotapi.com. Until 1.0 the parts catalogue could
only be fetched through a REST client, which needs a login, and the
help catalogue not at all.

`language` and `country` are the app's form, `de-DE` and `DE`. `sku` is
the robot's own: part ids are numbered per model.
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
    """The parts catalogue for a model, parsed."""
    raw: Any = await get_parts_catalog_raw(
        session, sku, language, country, request_timeout=request_timeout,
    )
    return PartsCatalog.from_json(raw)
