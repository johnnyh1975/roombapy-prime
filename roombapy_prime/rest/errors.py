"""The errors of the REST calls. When to try again:
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#errors"""
from __future__ import annotations

import datetime
import email.utils
from collections.abc import Mapping


from .._redact import redact_text
from ..errors import CloudError, CloudErrorReason, reason_for_status


class RestError(CloudError):
    """A REST call failed. Raised itself when the answer had another form than expected.

    `status` is the HTTP status. `raw_response` is the text of the answer, where there is
    one; passwords, tokens and the signatures of addresses are blanked in it."""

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
        self.raw_response = None if raw_response is None else redact_text(raw_response)


class RestSSLError(RestError):
    """iRobot's certificate could not be checked. `reason` says which of three causes."""

    reason: CloudErrorReason = CloudErrorReason.SSL_UNVERIFIED


class RestConnectionError(RestError):
    """There was no connection, or, with the reason CONNECTION_BROKEN, it broke off
    before the answer was complete."""

    reason: CloudErrorReason = CloudErrorReason.CONNECTION_FAILED


class RestTimeoutError(RestError):
    """No answer in time."""

    reason: CloudErrorReason = CloudErrorReason.TIMEOUT


class RestHTTPError(RestError):
    """The server answered with an error; `status` is the HTTP status.

    The subclasses say whether trying again can help."""

    status: int

    def __init__(self, message: str, status: int, raw_response: str | None = None) -> None:
        super().__init__(message, status=status, raw_response=raw_response)


class RestClientError(RestHTTPError):
    """4xx other than 429: the request was refused, for example not found or not
    allowed. Do not repeat it unchanged. A 403 comes only after a new login did not help."""

    reason: CloudErrorReason = CloudErrorReason.REQUEST_REFUSED


class RestRateLimitedError(RestHTTPError):
    """429: too many requests. `retry_after` is the wait in seconds, None if the server named none."""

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
    """The header Retry-After, a number or a date, as seconds from now. None if missing
    or unreadable, never negative."""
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
    """The error for an HTTP status of 400 or more."""
    if status == 429:
        retry_after = _retry_after_seconds((headers or {}).get("Retry-After"))
        return RestRateLimitedError(message, status, raw_response, retry_after=retry_after)
    if 400 <= status < 500:
        return RestClientError(message, status, raw_response)
    return RestServerError(message, status, raw_response)
