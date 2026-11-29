"""The errors of the REST calls: one RestError family, mapped from the
HTTP status (`_http_error`)."""
from __future__ import annotations

import datetime
import email.utils
from collections.abc import Mapping


from ..errors import CloudError, CloudErrorReason, reason_for_status


class RestError(CloudError):
    """Raised for any non-2xx response or unparseable body, with the
    raw response text attached where available.

    A PLAIN RestError is an answer in a shape the call did not expect,
    so that is its reason -- unless it carries an HTTP error status, in
    which case the status says why (reason_for_status), exactly as for
    the RestHTTPError subclasses. A subclass with a reason of its own
    keeps it."""

    reason: CloudErrorReason = CloudErrorReason.RESPONSE_MALFORMED

    def __init__(
        self,
        message: str,
        status: int | None = None,
        raw_response: str | None = None,
        *,
        reason: CloudErrorReason | None = None,
    ) -> None:
        if (
            reason is None
            and status is not None
            and status >= 400
            and type(self).reason is CloudErrorReason.RESPONSE_MALFORMED
        ):
            reason = reason_for_status(status)
        super().__init__(message, reason=reason)
        self.status = status
        self.raw_response = raw_response


class RestSSLError(RestError):
    """TLS/certificate verification failure -- see
    _raise_clear_ssl_error(). `reason` says which of three causes."""

    reason: CloudErrorReason = CloudErrorReason.SSL_UNVERIFIED


class RestConnectionError(RestError):
    """Could not establish a connection at all (DNS failure, connection
    refused, network unreachable) -- see _raise_clear_connection_error().
    Deliberately does NOT claim to know whether this is iRobot's fault
    or the caller's own network.

    `reason` is CONNECTION_BROKEN when a connection was made and broke
    off mid-answer, CONNECTION_FAILED when none was made."""

    reason: CloudErrorReason = CloudErrorReason.CONNECTION_FAILED


class RestTimeoutError(RestError):
    """Request was sent but no response came back in time -- see
    _raise_clear_timeout_error()."""

    reason: CloudErrorReason = CloudErrorReason.TIMEOUT


class RestHTTPError(RestError):
    """The server answered with an HTTP error status (4xx or 5xx);
    `status` is always set.

    NEW IN 0.4.0, and only a finer name for what was raised before:
    until then every such answer was a plain RestError with the status
    in an attribute, so a caller could not tell "do not send this again"
    from "try again later" without reading numbers. The three subclasses
    below say it. Every `except RestError` still catches all of them."""

    status: int

    def __init__(self, message: str, status: int, raw_response: str | None = None) -> None:
        super().__init__(message, status=status, raw_response=raw_response)


class RestClientError(RestHTTPError):
    """4xx other than 429: the request itself was refused -- not found,
    not allowed, malformed. Sending it again unchanged will not help.
    A 403 reaches here only after the one relogin has not cured it."""

    reason: CloudErrorReason = CloudErrorReason.REQUEST_REFUSED


class RestRateLimitedError(RestHTTPError):
    """429: too many requests. Try again later -- `retry_after` is the
    wait in seconds the server asked for, or None when it named none."""

    reason: CloudErrorReason = CloudErrorReason.RATE_LIMITED

    def __init__(
        self,
        message: str,
        status: int = 429,
        raw_response: str | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message, status, raw_response)
        self.retry_after = retry_after


class RestServerError(RestHTTPError):
    """5xx: the problem is on iRobot's side. Usually temporary."""

    reason: CloudErrorReason = CloudErrorReason.SERVER_ERROR


def _retry_after_seconds(value: str | None) -> float | None:
    """A Retry-After header as seconds from now: either a number of
    seconds or an HTTP date (RFC 9110). None when absent or unreadable,
    and never negative."""
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=datetime.UTC)
    return max(0.0, (when - datetime.datetime.now(datetime.UTC)).total_seconds())


def _http_error(
    status: int,
    message: str,
    raw_response: str | None = None,
    headers: Mapping[str, str] | None = None,
) -> RestHTTPError:
    """The RestHTTPError subclass for an error status."""
    if status == 429:
        retry_after = _retry_after_seconds((headers or {}).get("Retry-After"))
        return RestRateLimitedError(message, status, raw_response, retry_after=retry_after)
    if 400 <= status < 500:
        return RestClientError(message, status, raw_response)
    return RestServerError(message, status, raw_response)
