"""The REST layer of the iRobot cloud (1.0: a package instead of one
module).

- `errors`: the RestError family;
- `_transport`: path escaping, sending under a timeout, and mapping
  what goes wrong on the way to a RestError, shared by every call;
- `cloud`: CloudRestClient, what both generations share;
- `prime`: PrimeRestClient; `classic`: ClassicRestClient;
- `content`: the unauthenticated content host.

`roombapy_prime.rest_client` still holds every name it held; the public
ones are also at the top level of the package.
"""
from __future__ import annotations

from .classic import ClassicRestClient
from .cloud import CloudRestClient, Relogin, count_associated_robots
from .content import fetch_help_catalog_raw, fetch_parts_catalog_raw
from .errors import (
    RestClientError,
    RestConnectionError,
    RestError,
    RestHTTPError,
    RestRateLimitedError,
    RestServerError,
    RestSSLError,
    RestTimeoutError,
)
from .prime import PrimeRestClient

__all__ = [
    "ClassicRestClient",
    "CloudRestClient",
    "PrimeRestClient",
    "Relogin",
    "RestClientError",
    "RestConnectionError",
    "RestError",
    "RestHTTPError",
    "RestRateLimitedError",
    "RestServerError",
    "RestSSLError",
    "RestTimeoutError",
    "count_associated_robots",
    "fetch_help_catalog_raw",
    "fetch_parts_catalog_raw",
]
