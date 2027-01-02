"""How every REST call is sent, and which error its failure becomes."""
from __future__ import annotations

import asyncio
import json
import logging
import urllib.parse
from datetime import datetime
from json.decoder import JSONDecodeError
from collections.abc import Awaitable, Callable
from typing import Any, NoReturn, TypeVar

import aiohttp

from ..auth import _ssl_diagnosis
from .._redact import redact_url
from ..errors import ErrorReason, InvalidArgumentError

from .errors import (
    RestConnectionError,
    RestError,
    RestSSLError,
    RestTimeoutError,
    _http_error,
)


#: The name filters in applications use.
_LOGGER = logging.getLogger("roombapy_prime.rest_client")


def _path_segment(value: str) -> str:
    """An id as part of an address. Encoded, so that one with "/" cannot lead the request
    somewhere else. "." and ".." cannot be encoded and raise InvalidArgumentError."""
    if str(value) in (".", ".."):
        raise InvalidArgumentError(f"{str(value)!r} is not an id")
    return urllib.parse.quote(str(value), safe="")


def _page(limit: int | None, before: datetime | int | None) -> tuple[int | None, int | None]:
    """How many missions and from when on, in seconds since 1970. iRobot's cloud answers nonsense
    with an empty list, so this raises InvalidArgumentError."""
    if limit is not None and (type(limit) is not int or limit < 0):
        raise InvalidArgumentError(f"limit is how many missions, not {limit!r}")
    if isinstance(before, datetime):
        return limit, int(before.timestamp())
    if before is not None and type(before) is not int:
        raise InvalidArgumentError(
            f"before is the started_at of a mission or seconds since 1970, not {before!r}")
    return limit, before


def _raise_clear_ssl_error(exc: aiohttp.ClientSSLError) -> NoReturn:
    """Raise RestSSLError with the reason: the same diagnosis as at the login."""
    reason, message = _ssl_diagnosis(exc)
    raise RestSSLError(message, reason=reason) from exc


def _raise_clear_connection_error(exc: aiohttp.ClientConnectorError) -> NoReturn:
    """Raise RestConnectionError. Whose fault it is cannot be known here."""
    raise RestConnectionError(
        "Could not connect to iRobot's cloud servers. This could be a "
        "temporary problem with iRobot's servers, or with your own "
        "internet connection -- check that other internet-dependent "
        "services are working, and try again in a few minutes."
    ) from exc


def _raise_clear_timeout_error(exc: BaseException) -> NoReturn:
    """Raise RestTimeoutError."""
    raise RestTimeoutError(
        "iRobot's cloud servers took too long to respond. This is "
        "usually temporary -- please try again in a few minutes."
    ) from exc


def _raise_transport_error(exc: BaseException) -> NoReturn:
    """Raise the RestError for any failure of a request, so that no error of aiohttp
    or asyncio reaches the caller.

    The order matters: ClientSSLError is a ClientConnectorError, and
    aiohttp.ServerTimeoutError is a TimeoutError."""
    if type(exc) is RuntimeError:
        # What aiohttp raises for a session that its owner has closed.
        if "closed" not in str(exc):
            raise exc
        raise RestConnectionError(
            "The aiohttp session was closed; open the home again with an open one.",
            reason=ErrorReason.NOT_CONNECTED) from None
    if isinstance(exc, aiohttp.ClientSSLError):
        _raise_clear_ssl_error(exc)
    if isinstance(exc, TimeoutError):
        _raise_clear_timeout_error(exc)
    if isinstance(exc, aiohttp.ClientConnectorError):
        _raise_clear_connection_error(exc)
    if isinstance(exc, aiohttp.ClientResponseError):
        # The server answered; the answer was the problem. `from None`, here and for
        # InvalidURL: these errors show the address, which can be a signed one.
        message = f"iRobot's cloud answered unexpectedly: {exc.status} {exc.message}"
        if exc.status >= 400:
            raise _http_error(exc.status, message, headers=exc.headers) from None
        raise RestError(message, status=exc.status) from None
    raise RestConnectionError(
        "The connection to iRobot's cloud broke off mid-request "
        f"({type(exc).__name__}). This is usually temporary -- please try "
        "again in a few minutes.",
        reason=ErrorReason.CONNECTION_BROKEN,
    ) from (None if isinstance(exc, aiohttp.InvalidURL) else exc)


async def _parse_response(resp: aiohttp.ClientResponse) -> Any:
    """The JSON of an answer, or the RestError for its status or content."""
    text = await resp.text()
    if resp.status >= 400:
        raise _http_error(
            resp.status, f"HTTP {resp.status} from {redact_url(resp.url)}", text,
            # Test doubles may have none.
            getattr(resp, "headers", None),
        )
    if resp.status >= 300:
        # Not followed: a signed request belongs to one host.
        raise RestError(f"HTTP {resp.status}, a redirect, from {redact_url(resp.url)}", status=resp.status)
    if not text:
        return {}
    try:
        return json.loads(text)
    except (JSONDecodeError, RecursionError) as exc:
        raise RestError(
            f"Non-JSON response from {redact_url(resp.url)} ({len(text)} characters, see raw_response)",
            status=resp.status, raw_response=text,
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
    """Send a request and read its answer, both within `timeout` seconds.

    The only place where a REST request is sent. `read` turns the answer into the result; an
    error it raises is passed on."""
    request = getattr(session, method.lower())
    try:
        async with asyncio.timeout(timeout):
            async with request(url, **kwargs) as resp:
                return await read(resp)
    except (aiohttp.ClientError, TimeoutError, RuntimeError) as exc:
        _raise_transport_error(exc)
