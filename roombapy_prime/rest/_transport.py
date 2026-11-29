"""What every REST call shares: path escaping, the one place a request
is sent under its timeout, and the mapping of what can go wrong on the
way to a RestError."""
from __future__ import annotations

import asyncio
import json
import logging
import urllib.parse
from json.decoder import JSONDecodeError
from collections.abc import Awaitable, Callable
from typing import Any, NoReturn, TypeVar

import aiohttp

from ..auth import _ssl_diagnosis
from .._redact import redact_url
from ..errors import CloudErrorReason

from .errors import (
    RestConnectionError,
    RestError,
    RestSSLError,
    RestTimeoutError,
    _http_error,
)


#: One logger name for the whole REST layer, the one it had as a single
#: module, so a filter on it keeps working.
_LOGGER = logging.getLogger("roombapy_prime.rest_client")


def _path_segment(value: str) -> str:
    """NEW (session 54, security hardening pass). Every identifier this
    library embeds into a URL path (BLIDs, p2map IDs, favorite IDs,
    household IDs, etc.) was previously interpolated directly via an
    f-string, with no escaping at all. In this library's own normal
    usage these values typically come from a trusted source (this
    library's own login/API responses, or values a developer passes
    directly) -- but this library provides no protection at all if a
    consuming application (e.g. a Home Assistant integration built on
    top of this, which is an explicit goal for this project) ever lets
    a corrupted config value or, in principle, untrusted input reach
    one of these parameters. A value like `"../whatever"` or one
    containing a literal `/` could redirect the request to an
    unintended path on the same host.

    `urllib.parse.quote(value, safe="")` is a no-op for any
    legitimate identifier this API actually uses (BLIDs, UUIDs, and
    similar are alphanumeric/hyphen strings, unaffected by
    URL-encoding) -- this is purely additive safety, not a behavior
    change for any well-formed input. Applied at every URL
    construction site in this file that embeds a caller-supplied
    identifier."""
    return urllib.parse.quote(str(value), safe="")


def _raise_clear_ssl_error(exc: aiohttp.ClientSSLError) -> NoReturn:
    """Re-raise an aiohttp SSL/certificate failure as a clear
    RestSSLError instead of letting the raw aiohttp exception bubble
    up as an opaque "unknown error occurred".

    NEW (V4/Prime prep, following the same fix in auth.py). This
    class's own _request() is the single chokepoint nearly every
    endpoint method in this file goes through, so wrapping it there
    covers p2maps, favorites, schedules, DND, mission history, and map
    editing all at once; download_map_bundle() is the one call that
    deliberately bypasses _request() (a different, unsigned host, see
    its own docstring) and is wrapped separately below for the same
    reason.

    SINCE 0.4.0 THE SAME DIAGNOSIS AS LOGIN (auth._ssl_diagnosis). Until
    then this said "almost always a temporary problem on iRobot's
    servers ... not something wrong with your setup" for every
    certificate failure -- wrong for a machine without a usable trust
    store, where waiting fixes nothing. Login had stopped saying it
    after a field report; REST had not."""
    reason, message = _ssl_diagnosis(exc)
    raise RestSSLError(message, reason=reason) from exc


def _raise_clear_connection_error(exc: aiohttp.ClientConnectorError) -> NoReturn:
    """Re-raise a connection failure (DNS, connection refused, network
    unreachable) as a clear RestConnectionError. See auth.py's
    equivalent for why this deliberately doesn't claim confident fault
    attribution the way _raise_clear_ssl_error() does."""
    raise RestConnectionError(
        "Could not connect to iRobot's cloud servers. This could be a "
        "temporary problem with iRobot's servers, or with your own "
        "internet connection -- check that other internet-dependent "
        "services are working, and try again in a few minutes."
    ) from exc


def _raise_clear_timeout_error(exc: BaseException) -> NoReturn:
    """Re-raise a request timeout as a clear RestTimeoutError. Accepts
    BaseException -- see auth.py's equivalent for why."""
    raise RestTimeoutError(
        "iRobot's cloud servers took too long to respond. This is "
        "usually temporary -- please try again in a few minutes."
    ) from exc


def _raise_transport_error(exc: BaseException) -> NoReturn:
    """Maps ANY failure of a REST request to its RestError -- the REST
    twin of auth._raise_transport_error(), and there for the same
    measured reason: a dropped connection (ServerDisconnectedError) and
    a timeout (bare TimeoutError) used to escape as raw aiohttp/asyncio,
    past every `except RestError` and `except CloudError`.

    Order matters: ClientSSLError is a ClientConnectorError, and
    aiohttp.ServerTimeoutError is a TimeoutError."""
    if isinstance(exc, aiohttp.ClientSSLError):
        _raise_clear_ssl_error(exc)
    if isinstance(exc, TimeoutError):
        _raise_clear_timeout_error(exc)
    if isinstance(exc, aiohttp.ClientConnectorError):
        _raise_clear_connection_error(exc)
    if isinstance(exc, aiohttp.ClientResponseError):
        # The server answered; the answer was the problem.
        message = f"iRobot's cloud answered unexpectedly: {exc.status} {exc.message}"
        if exc.status >= 400:
            raise _http_error(exc.status, message, headers=exc.headers) from exc
        raise RestError(message, status=exc.status) from exc
    raise RestConnectionError(
        "The connection to iRobot's cloud broke off mid-request "
        f"({type(exc).__name__}). This is usually temporary -- please try "
        "again in a few minutes.",
        reason=CloudErrorReason.CONNECTION_BROKEN,
    ) from exc


async def _parse_response(resp: aiohttp.ClientResponse) -> Any:
    """A response's JSON, or the RestError its status or body calls for."""
    text = await resp.text()
    if resp.status >= 400:
        raise _http_error(
            resp.status, f"HTTP {resp.status} from {redact_url(resp.url)}", text,
            # getattr: a real response always has headers; the check
            # keeps minimal test doubles working.
            getattr(resp, "headers", None),
        )
    if not text:
        return {}
    try:
        return json.loads(text)
    except JSONDecodeError as exc:
        raise RestError(
            f"Non-JSON response from {redact_url(resp.url)}: {text[:300]}", status=resp.status, raw_response=text
        ) from exc


_T = TypeVar("_T")


async def send(
    session: aiohttp.ClientSession,
    method: str,
    url: str,
    read: Callable[[aiohttp.ClientResponse], Awaitable[_T]],
    *,
    timeout: float | None,
    **kwargs: Any,
) -> _T:
    """Send one request and read its answer under one timeout; whatever
    goes wrong on the way becomes its RestError (_raise_transport_error).

    THE ONE PLACE A REST REQUEST IS SENT (1.0, review R8). The signed
    calls, the presigned and content-host downloads and the certificate
    requests each had their own copy of this block. `read` turns the
    response into the result, inside the timeout; an error it raises
    passes through unchanged."""
    request = getattr(session, method.lower())
    try:
        async with asyncio.timeout(timeout):
            async with request(url, **kwargs) as resp:
                return await read(resp)
    except (aiohttp.ClientError, TimeoutError) as exc:
        _raise_transport_error(exc)
