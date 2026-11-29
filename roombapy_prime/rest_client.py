"""The REST clients, as one module: every name this module held before 1.0.

Since 1.0 the code lives in the package `roombapy_prime.rest`
(errors, transport, cloud, prime, classic, content). This module keeps
importing from here working, without a warning: the public names are
`roombapy_prime.__all__`, and the module path is not part of the API.
"""
# ruff: noqa: F401 -- the private names below stay importable from here.
from __future__ import annotations

from .rest._transport import (
    _LOGGER,
    _parse_response,
    _path_segment,
    _raise_clear_connection_error,
    _raise_clear_ssl_error,
    _raise_clear_timeout_error,
    _raise_transport_error,
)
from .rest.classic import ClassicRestClient
from .rest.cloud import (
    _ASSOCIATION_LIST_KEYS,
    CloudRestClient,
    Relogin,
    _either,
    count_associated_robots,
)
from .rest.content import (
    _CONTENT_HOST,
    _get_content,
    fetch_help_catalog_raw,
    fetch_parts_catalog_raw,
)
from .rest.errors import (
    RestClientError,
    RestConnectionError,
    RestError,
    RestHTTPError,
    RestRateLimitedError,
    RestServerError,
    RestSSLError,
    RestTimeoutError,
    _http_error,
    _retry_after_seconds,
)
from .rest.prime import PrimeRestClient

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
