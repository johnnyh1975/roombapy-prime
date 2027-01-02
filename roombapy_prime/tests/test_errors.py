"""RoombaError sits above every cloud error without moving any of them,
and every one of them says why it was raised."""
from __future__ import annotations

import importlib
import pkgutil
from pathlib import Path

import pytest

import roombapy_prime
from roombapy_prime import auth, errors, mqtt_client, rest_client
from roombapy_prime.errors import RoombaError, ErrorReason, reason_for_status


@pytest.mark.parametrize(
    "error",
    [
        auth.AuthError, auth.AuthCredentialsError, auth.AuthRateLimitedError,
        auth.AuthSSLError, auth.AuthConnectionError, auth.AuthTimeoutError,
        rest_client.RestError, rest_client.RestSSLError,
        rest_client.RestConnectionError, rest_client.RestTimeoutError,
        rest_client.RestHTTPError, rest_client.RestClientError,
        rest_client.RestRateLimitedError, rest_client.RestServerError,
        mqtt_client.ShadowError, mqtt_client.ShadowSSLError,
        mqtt_client.ShadowConnectionError, mqtt_client.SubscriptionRejectedError,
        errors.RobotNotReadyError, errors.InvalidArgumentError,
    ],
    ids=lambda c: c.__name__,
)
def test_every_cloud_error_is_a_cloud_error(error: type[Exception]) -> None:
    assert issubclass(error, RoombaError)


def test_the_names_of_1_2_are_the_same_classes() -> None:
    import roombapy_prime

    assert roombapy_prime.CloudError is RoombaError
    assert roombapy_prime.CloudErrorReason is ErrorReason


def test_the_families_stay_apart() -> None:
    """The new base must not make one family catch another's errors."""
    assert not issubclass(rest_client.RestError, auth.AuthError)
    assert not issubclass(auth.AuthError, rest_client.RestError)
    assert not issubclass(mqtt_client.ShadowError, rest_client.RestError)
    assert issubclass(auth.AuthCredentialsError, auth.AuthError)
    assert issubclass(rest_client.RestSSLError, rest_client.RestError)
    # An answer with an error status is not a broken connection.
    for http in (rest_client.RestClientError, rest_client.RestRateLimitedError,
                 rest_client.RestServerError):
        assert issubclass(http, rest_client.RestHTTPError)
        assert not issubclass(http, rest_client.RestConnectionError)


# ── reason (0.4.0) ─────────────────────────────────────────────────────────
#
# `reason` is what an application translates from, so it is interface:
# a closed set of names, one per cause, never UNKNOWN from this library.

_PACKAGE = Path(roombapy_prime.__file__).parent


def test_every_reason_name_is_its_own_value() -> None:
    """The value is what a translation file keys on; tying it to the
    name leaves no second spelling to drift."""
    for member in ErrorReason:
        assert member.value == member.name.lower()
        assert member.value.replace("_", "").isalpha()
    assert len({m.value for m in ErrorReason}) == len(ErrorReason)


def test_a_reason_is_a_plain_string_for_the_caller() -> None:
    """StrEnum: usable directly as a key -- f"cloud_{reason}" -- without
    `.value`, and equal to the string a caller wrote down."""
    assert f"cloud_{ErrorReason.TIMEOUT}" == "cloud_timeout"
    assert ErrorReason.TIMEOUT == "timeout"


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (400, ErrorReason.REQUEST_REFUSED),
        (403, ErrorReason.REQUEST_REFUSED),
        (404, ErrorReason.REQUEST_REFUSED),
        (429, ErrorReason.RATE_LIMITED),
        (499, ErrorReason.REQUEST_REFUSED),
        (500, ErrorReason.SERVER_ERROR),
        (503, ErrorReason.SERVER_ERROR),
        (200, ErrorReason.RESPONSE_MALFORMED),
        (302, ErrorReason.RESPONSE_MALFORMED),
    ],
)
def test_reason_for_status(status: int, reason: ErrorReason) -> None:
    assert reason_for_status(status) is reason


def test_a_cloud_error_built_without_a_reason_says_unknown() -> None:
    """The one place UNKNOWN comes from: code outside this library."""
    assert RoombaError("x").reason is ErrorReason.UNKNOWN
    assert RoombaError("x", reason=ErrorReason.TIMEOUT).reason is ErrorReason.TIMEOUT
    assert str(RoombaError("x", reason=ErrorReason.TIMEOUT)) == "x"


def test_a_reason_passed_to_one_error_does_not_leak_into_its_class() -> None:
    error = mqtt_client.ShadowError("x", reason=ErrorReason.TIMEOUT)
    assert error.reason is ErrorReason.TIMEOUT
    assert mqtt_client.ShadowError.reason is ErrorReason.UNKNOWN
    assert mqtt_client.ShadowError("y").reason is ErrorReason.UNKNOWN


def _library_modules() -> list[str]:
    return [
        info.name
        for info in pkgutil.walk_packages([str(_PACKAGE)], prefix="roombapy_prime.")
        if ".tests" not in info.name
    ]


def _library_cloud_errors() -> set[type[RoombaError]]:
    for name in _library_modules():
        importlib.import_module(name)
    found: set[type[RoombaError]] = set()
    stack: list[type[RoombaError]] = [RoombaError]
    while stack:
        for sub in stack.pop().__subclasses__():
            if sub.__module__.startswith("roombapy_prime.") and ".tests" not in sub.__module__:
                found.add(sub)
            stack.append(sub)
    return found


def _unknown_by_default() -> set[str]:
    """Error classes whose every raise must name its reason."""
    return {cls.__name__ for cls in _library_cloud_errors() if cls.reason is ErrorReason.UNKNOWN}


def test_only_the_catch_all_classes_leave_the_reason_to_each_raise() -> None:
    """Every other class names the reason its name implies. A new error
    class without one lands here -- either give it one, or add it to
    this set and to scripts/check_code_rules.py, which holds each raise to it."""
    assert _unknown_by_default() == {"ShadowError"}


@pytest.mark.parametrize("error", sorted(_library_cloud_errors(), key=lambda c: c.__name__),
                         ids=lambda c: c.__name__)
def test_every_error_class_default_is_a_member_of_the_set(error: type[RoombaError]) -> None:
    """Class defaults are members of the set, never a stray string."""
    assert isinstance(error.reason, ErrorReason)


class TestEveryErrorTheLibraryRaisesIsACloudError:
    """1.0: a robot without its topic prefix raised RuntimeError or
    ValueError, and Roomba+ catches RoombaError -- the error went past
    it. Both are CloudErrors now and keep their old base classes."""

    def test_not_ready_is_both_old_kinds(self) -> None:
        assert issubclass(errors.RobotNotReadyError, RuntimeError)
        assert issubclass(errors.RobotNotReadyError, ValueError)
        assert issubclass(errors.InvalidArgumentError, ValueError)

    def test_they_are_exported(self) -> None:
        for name in ("RobotNotReadyError", "InvalidArgumentError", "SubscriptionRejectedError"):
            assert name in roombapy_prime.__all__
