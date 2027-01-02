"""The errors: login, REST and MQTT of iRobot's cloud, and robots on the local network.

All derive from `RoombaError`. The class says which part failed, `reason` says
why: a fixed name an application can translate. The message is English and
meant for logs. The names are part of the interface; new ones may come, none
is changed.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#errors
"""
from __future__ import annotations

import datetime
import email.utils
from enum import StrEnum
from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from .models import RobotState


class ErrorReason(StrEnum):
    """Why a RoombaError was raised. One name per cause a person would be
    told something different about."""

    # ── getting there ─────────────────────────────────────────────────
    CONNECTION_FAILED = "connection_failed"
    """No connection at all: DNS, refused, unreachable."""
    CONNECTION_BROKEN = "connection_broken"
    """A connection was made and broke off before the answer was complete."""
    TIMEOUT = "timeout"
    """Sent, and no complete answer in time."""
    SSL_LOCAL_TRUST_STORE = "ssl_local_trust_store"
    """This machine cannot check iRobot's certificate -- a local setup
    problem that waiting will not fix."""
    SSL_CERTIFICATE_EXPIRED = "ssl_certificate_expired"
    """iRobot's certificate has expired -- on their side, usually fixed
    within hours."""
    SSL_UNVERIFIED = "ssl_unverified"
    """The certificate could not be verified, and the cause is not known."""

    # ── the account ───────────────────────────────────────────────────
    CREDENTIALS_REJECTED = "credentials_rejected"
    """Wrong username or password, or the login was refused."""
    LOCAL_PASSWORD_REJECTED = "local_password_rejected"
    """A Classic robot refused its local password. It has another one after a factory
    reset; the one of the iRobot account is not meant."""
    ACCOUNT_LOCKED = "account_locked"
    """Locked after too many attempts. Clears by itself; re-entering the
    password extends it."""
    TOO_MANY_SESSIONS = "too_many_sessions"
    """Too many active app sessions for this account."""
    NO_ROBOTS = "no_robots"
    """The account has no robots."""
    ROBOT_AMBIGUOUS = "robot_ambiguous"
    """Several robots fit and none was named."""

    ROBOT_UNKNOWN = "robot_unknown"
    """The account has no robot with this id."""
    ROOM_UNKNOWN = "room_unknown"
    """No map of this robot has a room with this name or id."""
    FAVORITE_UNKNOWN = "favorite_unknown"
    """This robot has no favorite with this name or id."""
    SCHEDULE_UNKNOWN = "schedule_unknown"
    """The schedule is not there any more."""
    INVALID_ARGUMENT = "invalid_argument"
    """An argument cannot be used. Nothing was sent."""
    NOT_SUPPORTED = "not_supported"
    """This kind of robot does not have it, or not over this way."""

    # ── the answer ────────────────────────────────────────────────────
    REQUEST_REFUSED = "request_refused"
    """HTTP 4xx other than 429: the request itself was refused. `status`."""
    RATE_LIMITED = "rate_limited"
    """HTTP 429: too many requests. `retry_after` when the server gave one."""
    SERVER_ERROR = "server_error"
    """HTTP 5xx: a problem on iRobot's side. `status`."""
    RESPONSE_MALFORMED = "response_malformed"
    """An answer arrived and was not what the call expects: not JSON, not
    the documented shape, or missing a field the next step needs."""

    # ── MQTT ──────────────────────────────────────────────────────────
    NOT_CONNECTED = "not_connected"
    """Nothing is connected: before connect(), or after the robot or the home was
    closed."""
    CONNECT_REFUSED = "connect_refused"
    """The broker refused the MQTT connection after TLS succeeded."""
    PUBLISH_NOT_DELIVERED = "publish_not_delivered"
    """A message was refused locally or never confirmed sent."""
    SUBSCRIPTION_NOT_SENT = "subscription_not_sent"
    """A subscription failed before it reached the broker."""
    SUBSCRIPTION_REJECTED = "subscription_rejected"
    """The broker's policy denied a subscription."""
    SHADOW_REJECTED = "shadow_rejected"
    """The device shadow refused a read or a write."""
    ROBOT_DID_NOT_REACT = "robot_did_not_react"
    """A command or a setting was sent, and the robot did not do it in the time the
    caller gave it."""
    ROBOT_OFFLINE = "robot_offline"
    """A command was sent, and the cloud says that the robot cannot be reached."""

    UNKNOWN = "unknown"
    """Not raised by this library. For an error built elsewhere without a
    reason."""


#: Its name in 1.2, and valid throughout 1.x.
CloudErrorReason = ErrorReason


def reason_for_status(status: int) -> ErrorReason:
    """The reason for an HTTP answer with this status, the same way for
    login and REST. Below 400 an answer arrived, but not a usable one."""
    if status == 429:
        return ErrorReason.RATE_LIMITED
    if 400 <= status < 500:
        return ErrorReason.REQUEST_REFUSED
    if status >= 500:
        return ErrorReason.SERVER_ERROR
    return ErrorReason.RESPONSE_MALFORMED


def retry_after_seconds(value: str | None) -> float | None:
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


class RoombaError(Exception):
    """Base of every error of this library, also for a robot on the local network.

    `reason` says why, as a name from ErrorReason. Each subclass
    carries the reason its name implies; a raise with a more specific
    cause passes `reason=`."""

    reason: ErrorReason = ErrorReason.UNKNOWN

    def __init__(self, *args: object, reason: ErrorReason | None = None) -> None:
        super().__init__(*args)
        if reason is not None:
            self.reason = reason


#: Its name in 1.2, and valid throughout 1.x.
CloudError = RoombaError


class ShadowError(RoombaError):
    """A connection, a shadow read or write, or a publish failed. `reason`
    says why; every raise names one."""


class SubscriptionRejectedError(RoombaError):
    """A subscription failed. `reason` is SUBSCRIPTION_REJECTED when the
    cloud refused the topic, SUBSCRIPTION_NOT_SENT when the request never left.

    Not a ShadowError: every `watch_*()` call can raise it."""

    reason: ErrorReason = ErrorReason.SUBSCRIPTION_REJECTED


class ShadowSSLError(ShadowError):
    """iRobot's certificate could not be checked. `reason` tells a problem of
    this computer from an expired certificate."""

    reason: ErrorReason = ErrorReason.SSL_UNVERIFIED


class ShadowConnectionError(ShadowError):
    """No connection could be made. The cause may be iRobot's side or the
    local network. A broker that does not answer is a ShadowError with the
    reason TIMEOUT."""

    reason: ErrorReason = ErrorReason.CONNECTION_FAILED


_ErrorT = TypeVar("_ErrorT", bound=BaseException)


def copy_of(error: _ErrorT) -> _ErrorT:
    """The same error for somebody else, or to keep: without the traceback, which grows with
    each raise and holds whoever was calling."""
    # Not copy.copy(): it calls the constructor, which can want more than `args`.
    twin = type(error).__new__(type(error), *error.args)
    twin.__dict__.update(error.__dict__)
    if error.__cause__ is not None:
        # Its traceback holds the callers too.
        twin.__cause__ = copy_of(error.__cause__)
    return twin


def closed_error(what: str) -> ShadowConnectionError:
    return ShadowConnectionError(
        f"{what} was closed; call again on an open home", reason=ErrorReason.NOT_CONNECTED)


class RobotNotReadyError(RoombaError, RuntimeError, ValueError):
    """The login did not give what this call needs, usually the topic prefix.
    Also a RuntimeError and a ValueError, for callers that catch those."""

    reason = ErrorReason.RESPONSE_MALFORMED


class UnknownRobotError(RoombaError, KeyError):
    """The account has no robot with this id. Also a KeyError."""

    reason = ErrorReason.ROBOT_UNKNOWN

    #: KeyError would show the message in quotes.
    __str__ = Exception.__str__


class InvalidArgumentError(RoombaError, ValueError):
    """An argument cannot be used, and nothing was sent. Also a ValueError."""

    reason = ErrorReason.INVALID_ARGUMENT


class NotSupportedError(RoombaError):
    """This kind of robot does not have what was asked for."""

    reason = ErrorReason.NOT_SUPPORTED


class CommandError(RoombaError):
    """A command was not confirmed (PUBLISH_NOT_DELIVERED), the robot is offline
    (ROBOT_OFFLINE), or it did not do in time what it was told (ROBOT_DID_NOT_REACT).
    `state` is for the last two the one it reported last: what it does instead, and why it is
    not ready."""

    reason = ErrorReason.ROBOT_DID_NOT_REACT

    def __init__(
        self, *args: object, reason: ErrorReason | None = None,
        state: RobotState | None = None,
    ) -> None:
        super().__init__(*args, reason=reason)
        self.state = state
