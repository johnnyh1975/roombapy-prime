"""The REST side of iRobot's cloud.

- `cloud`: what the clients of both kinds of robots share
- `prime`, `classic`: the client of each kind
- `content`: the public catalogues, without a login
- `errors`: the RestError family
- `_transport`: how a request is sent, and what its failures become"""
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
