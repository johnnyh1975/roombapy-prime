"""Tests for roombapy_prime.auth — ConnectionToken parsing plus the
login() orchestration chain.

Real-fixture tests use anonymized-but-structurally-real captures from
Classic-protocol robots (EPHEMERAL 980, SMART-tier i7x2). Synthetic
tests (clearly labeled) cover edge cases not present in any real
capture yet — missing optional fields, missing required fields.

login()/_login_gigya()/_login_irobot() ARE covered below (thirteenth
session, systematic review finding -- auth.py stood at only 55% test
coverage, with almost the entire login() chain including all "fail
loudly" validation gates unused). A _FakeSequentialSession replays the
three sequential HTTP calls (discovery GET, Gigya POST, iRobot POST)
in exactly the order login() actually triggers them.
"""
from __future__ import annotations

import asyncio
import json
import traceback
import logging
import sys
from pathlib import Path
from typing import Any

import aiohttp
import pytest

from roombapy_prime.errors import ErrorReason
from roombapy_prime.auth import (
    AuthConnectionError,
    AuthCredentialsError,
    AuthError,
    AuthRateLimitedError,
    AuthSSLError,
    AuthTimeoutError,
    CloudCredentials,
    ConnectionToken,
    LoginResult,
    login,
)
from roombapy_prime.rest import PrimeRestClient
from roombapy_prime.rest.errors import RestConnectionError


def _load(fixtures_dir: Path, name: str) -> dict:
    return json.loads((fixtures_dir / name).read_text())


def test_connection_token_from_real_ephemeral_fixture(fixtures_dir: Path) -> None:
    data = _load(fixtures_dir, "login_response_ephemeral.json")
    token = ConnectionToken.from_json(data["connection_tokens"][0])

    assert token.client_id == "app-IOS-fixture-example-00000000"
    assert token.iot_authorizer_name == "ElPaso256Login-AspenIoTAuthorizer-FAKESUFFIX"
    assert token.expires == 1783704579
    assert token.devices == ["0000000000000000"]


def test_connection_token_from_real_smart_tier_fixture(fixtures_dir: Path) -> None:
    data = _load(fixtures_dir, "login_response_smart_tier.json")
    token = ConnectionToken.from_json(data["connection_tokens"][0])

    assert token.client_id == "app-IOS-fixture-example-11111111"
    assert token.devices == ["1111111111111111"]
    assert token.expires == 1783704579


def test_connection_token_missing_optional_fields_is_defensive() -> None:
    """SYNTHETIC — no real capture is missing these fields (both real
    fixtures have expires/devices present). This only confirms the
    documented defensive .get()-handling in auth.py actually holds,
    in case a future (e.g. V4) response ever omits them."""
    minimal = {
        "client_id": "x",
        "iot_token": "t",
        "iot_signature": "s",
        "iot_authorizer_name": "a",
    }
    token = ConnectionToken.from_json(minimal)
    assert token.expires is None
    assert token.devices == []


def test_connection_token_missing_required_field_raises_keyerror() -> None:
    """SYNTHETIC — confirms the four fields documented as "required, not
    a minor field difference if missing" (see auth.py docstring) really
    do raise loudly rather than silently producing a broken token."""
    incomplete = {"iot_token": "t", "iot_signature": "s", "iot_authorizer_name": "a"}
    with pytest.raises(KeyError):
        ConnectionToken.from_json(incomplete)


def test_tier_signal_cap_pose_differs_between_fixtures(fixtures_dir: Path) -> None:
    """Not strictly an auth.py test, but pins down the fact the whole
    tier-detection logic hinges on:
    cap.pose=1 for EPHEMERAL, cap.pose=2 for SMART-tier. Regression
    guard against this fixture pair silently drifting apart."""
    ephemeral = _load(fixtures_dir, "login_response_ephemeral.json")
    smart = _load(fixtures_dir, "login_response_smart_tier.json")

    (_, robot_ephemeral), = ephemeral["robots"].items()
    (_, robot_smart), = smart["robots"].items()

    assert robot_ephemeral["cap"]["pose"] == 1
    assert robot_smart["cap"]["pose"] == 2


# --- ConnectionToken.seconds_until_expiry / LoginResult.token_for_blid --

def test_seconds_until_expiry_with_known_expires() -> None:
    token = ConnectionToken(
        client_id="x", iot_token="t", iot_signature="s",
        iot_authorizer_name="a", expires=2000, devices=[],
    )
    assert token.seconds_until_expiry(now=1000) == 1000


def test_seconds_until_expiry_unknown_returns_none() -> None:
    token = ConnectionToken(
        client_id="x", iot_token="t", iot_signature="s",
        iot_authorizer_name="a", expires=None, devices=[],
    )
    assert token.seconds_until_expiry() is None


def test_token_for_blid_finds_matching_token() -> None:
    from roombapy_prime.auth import CloudCredentials, LoginResult

    token_a = ConnectionToken(
        client_id="a", iot_token="t", iot_signature="s",
        iot_authorizer_name="auth", expires=None, devices=["BLID_A"],
    )
    token_b = ConnectionToken(
        client_id="b", iot_token="t", iot_signature="s",
        iot_authorizer_name="auth", expires=None, devices=["BLID_B"],
    )
    creds = CloudCredentials(
        access_key_id="ak", secret_key="sk", session_token="st", cognito_id="us-east-1:0",
    )
    result = LoginResult(
        mqtt_endpoint="e", http_base="h", http_base_auth="ha", credentials=creds,
        robots={"BLID_A": {}, "BLID_B": {}},
        connection_tokens=[token_a, token_b], raw={},
    )

    assert result.token_for_blid("BLID_B") is token_b
    assert result.token_for_blid("BLID_A") is token_a


def test_token_for_blid_falls_back_to_primary_when_no_match() -> None:
    """SYNTHETIC -- no real capture with multiple non-matching tokens
    exists; both real fixtures have exactly one token covering exactly
    one device (see docstring in auth.py's token_for_blid)."""
    from roombapy_prime.auth import CloudCredentials, LoginResult

    token_a = ConnectionToken(
        client_id="a", iot_token="t", iot_signature="s",
        iot_authorizer_name="auth", expires=None, devices=["OTHER_BLID"],
    )
    creds = CloudCredentials(
        access_key_id="ak", secret_key="sk", session_token="st", cognito_id="us-east-1:0",
    )
    result = LoginResult(
        mqtt_endpoint="e", http_base="h", http_base_auth="ha", credentials=creds,
        robots={},
        connection_tokens=[token_a], raw={},
    )

    assert result.token_for_blid("UNKNOWN_BLID") is token_a


# --- CloudCredentials (from ha_roomba_plus's cloud_api.py cross-reference) --

def test_cloud_credentials_from_real_ephemeral_fixture(fixtures_dir: Path) -> None:
    from roombapy_prime.auth import CloudCredentials

    data = _load(fixtures_dir, "login_response_ephemeral.json")
    creds = CloudCredentials.from_json(data["credentials"])

    assert creds.access_key_id == "test-access-key-id-not-a-real-aws-key"
    assert creds.cognito_id == "us-east-1:00000000-0000-0000-0000-000000000000"
    assert creds.region == "us-east-1"
    assert creds.expiration is not None
    assert creds.expiration.year == 2026


def test_cloud_credentials_from_real_smart_tier_fixture(fixtures_dir: Path) -> None:
    from roombapy_prime.auth import CloudCredentials

    data = _load(fixtures_dir, "login_response_smart_tier.json")
    creds = CloudCredentials.from_json(data["credentials"])

    assert creds.region == "us-east-1"
    assert creds.session_token


def test_robot_login_entry_from_real_smart_tier_fixture(fixtures_dir: Path) -> None:
    """NEW (session 52) -- RobotLoginEntry (confirmed via
    Robot$$serializer, found while sweeping the foundation/models
    package) against the same real fixture already used for
    CloudCredentials -- this fixture's "robots" entry has genuine,
    anonymized-but-authentic field content matching every confirmed
    key exactly."""
    from roombapy_prime.auth import RobotLoginEntry

    data = _load(fixtures_dir, "login_response_smart_tier.json")
    (blid, robot_raw), = data["robots"].items()
    robot = RobotLoginEntry.from_json(robot_raw)

    assert blid == "1111111111111111"
    assert robot.sku == "i755640"
    assert robot.software_version == "v2.x.x-fixture"
    assert robot.name == "Roomba"
    assert robot.svc_deployment_id == "v007"
    assert robot.cap is not None
    assert robot.cap.bin_full_detect == 2
    assert robot.cap.multi_pass == 2
    assert robot.digi_cap is not None
    # password/user_cert ARE present in the real fixture -- confirm they parse,
    # without asserting their literal value in this test's output (see the
    # repr=False protection on both fields, tested separately below)
    assert robot.password is not None


def test_robot_login_entry_password_and_user_cert_hidden_from_repr() -> None:
    """Regression test for the session-52 security fix: a default
    dataclass repr would otherwise print credential material in plain
    text on any accidental print()/log/traceback."""
    from roombapy_prime.auth import RobotLoginEntry

    robot = RobotLoginEntry.from_json({"password": "SUPERSECRET", "user_cert": "CERTDATA123", "sku": "i7"})

    assert "SUPERSECRET" not in repr(robot)
    assert "CERTDATA123" not in repr(robot)
    assert "i7" in repr(robot)  # non-sensitive fields still show normally
    # the actual values are still accessible, just not in the default repr
    assert robot.password == "SUPERSECRET"
    assert robot.user_cert == "CERTDATA123"


def test_cloud_credentials_missing_expiration_is_defensive() -> None:
    """SYNTHETIC -- both real fixtures have Expiration present. Confirms
    the defensive .get() handling doesn't blow up if a future response
    omits it."""
    from roombapy_prime.auth import CloudCredentials

    creds = CloudCredentials.from_json({
        "AccessKeyId": "a", "SecretKey": "s", "SessionToken": "t",
        "CognitoId": "eu-west-1:xyz",
    })
    assert creds.expiration is None
    assert creds.region == "eu-west-1"


# =========================================================================
# login() chain (thirteenth session -- see docstring above)
# =========================================================================

_DISCOVERY_RESPONSE = {
    "current_deployment": "prod",
    "deployments": {
        "prod": {
            "mqtt": "mqtt.example.invalid",
            "httpBase": "https://api.example.invalid",
            "httpBaseAuth": "https://api-auth.example.invalid",
        }
    },
    "gigya": {"datacenter_domain": "eu1.gigya.com", "api_key": "fake-api-key"},
}

_GIGYA_RESPONSE = {
    "errorCode": 0,
    "UID": "fake-uid",
    "UIDSignature": "fake-signature",
    "signatureTimestamp": "1234567890",
}

_IROBOT_LOGIN_RESPONSE = {
    "credentials": {
        "CognitoId": "us-east-1:fake",
        "AccessKeyId": "AKIDEXAMPLE",
        "SecretKey": "fakesecretkey",
        "SessionToken": "fakesessiontoken",
    },
    "connection_tokens": [],
    "robots": {"BLID123": {}},
}


class _FakeResp:
    def __init__(self, status: int, json_body: dict | None = None, text_body: str | None = None) -> None:
        self.status = status
        self._json_body = json_body
        self._text_body = text_body if text_body is not None else (json.dumps(json_body) if json_body is not None else "")

    async def json(self) -> Any:
        return self._json_body

    async def text(self) -> str:
        return self._text_body

    async def __aenter__(self) -> _FakeResp:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None


class _FakeSequentialSession:
    """Returns the prepared responses in the order login() actually
    calls them: GET (discovery), POST (Gigya), POST (iRobot). The
    method (get/post) is deliberately not checked -- login() calls
    them in a fixed, known order, that's enough."""

    def __init__(self, responses: list[_FakeResp]) -> None:
        self._responses = list(responses)
        self.calls: list[str] = []

    def get(self, url: str, **kwargs: object) -> _FakeResp:
        self.calls.append(f"GET {url}")
        return self._responses.pop(0)

    def post(self, url: str, **kwargs: object) -> _FakeResp:
        self.calls.append(f"POST {url}")
        return self._responses.pop(0)


def _full_success_session() -> _FakeSequentialSession:
    return _FakeSequentialSession(
        [
            _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
            _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
            _FakeResp(200, text_body=json.dumps(_IROBOT_LOGIN_RESPONSE)),
        ]
    )


class _RecordingSession(_FakeSequentialSession):
    """Also keeps what each POST sent, for the payload tests."""

    def __init__(self, responses: list[_FakeResp]) -> None:
        super().__init__(responses)
        self.posted: list[dict[str, object]] = []

    def post(self, url: str, **kwargs: object) -> _FakeResp:
        self.posted.append(kwargs)
        return super().post(url, **kwargs)


def _recording_success_session() -> _RecordingSession:
    return _RecordingSession(
        [
            _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
            _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
            _FakeResp(200, text_body=json.dumps(_IROBOT_LOGIN_RESPONSE)),
        ]
    )


@pytest.mark.asyncio
async def test_login_sends_the_callers_app_id_when_given() -> None:
    session = _recording_success_session()

    await login(session, "user@example.com", "hunter2", "US", app_id="IOS-CALLER")

    body = session.posted[1]["json"]
    assert body["app_id"] == "IOS-CALLER"
    assert body["app_info"]["device_id"] == "IOS-CALLER"


@pytest.mark.asyncio
async def test_login_full_success_chain() -> None:
    session = _full_success_session()

    result = await login(session, "user@example.com", "hunter2", "US")

    assert result.mqtt_endpoint == "mqtt.example.invalid"
    assert result.http_base_auth == "https://api-auth.example.invalid"
    assert result.credentials.access_key_id == "AKIDEXAMPLE"
    assert "BLID123" in result.robots
    assert result.robots["BLID123"].robot_id is None  # empty fixture entry, see test below for real fields
    assert len(session.calls) == 3
    assert session.calls[0].startswith("GET")
    assert session.calls[1].startswith("POST")
    assert session.calls[2].startswith("POST")


@pytest.mark.asyncio
async def test_login_keeps_the_gigya_session_out_of_sight() -> None:
    """The image key registration sends the Gigya tuple again (1.0); the
    login keeps it, and neither the result's repr nor the session's
    shows the uid or the signature."""
    result = await login(_full_success_session(), "user@example.com", "hunter2", "US")

    assert result.gigya is not None
    assert result.gigya.signature == "fake-signature"
    assert result.gigya.timestamp == "1234567890"
    assert result.gigya.data_center == "eu1.gigya.com"
    assert "fake-signature" not in repr(result) + repr(result.gigya)
    assert result.gigya.uid not in repr(result.gigya)


@pytest.mark.asyncio
async def test_login_reuses_cached_discovery_on_second_call() -> None:
    """NEW (this session, prompted by a real "onboarding is slow" field
    report): the discovery step depends only on country_code, not on
    any per-user data, so it's cached -- unlike credentials, which
    never are. Two full login() calls for the same country_code should
    only hit the discovery endpoint once between them (6 total HTTP
    calls for two full chains, not 3+3=6... wait, 2+3=5: one shared
    discovery GET, then two full Gigya+iRobot POST pairs)."""
    session = _FakeSequentialSession(
        [
            _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
            _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
            _FakeResp(200, text_body=json.dumps(_IROBOT_LOGIN_RESPONSE)),
            # No second discovery response queued -- if login() asks for
            # one anyway, .pop(0) on an empty list raises IndexError,
            # failing this test loudly rather than silently passing.
            _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
            _FakeResp(200, text_body=json.dumps(_IROBOT_LOGIN_RESPONSE)),
        ]
    )

    first = await login(session, "user@example.com", "hunter2", "US")
    second = await login(session, "user2@example.com", "hunter3", "US")

    assert first.mqtt_endpoint == second.mqtt_endpoint == "mqtt.example.invalid"
    assert len(session.calls) == 5
    get_calls = [c for c in session.calls if c.startswith("GET")]
    assert len(get_calls) == 1, "second login() should have reused the cached discovery response"


@pytest.mark.asyncio
async def test_login_uses_separate_cache_entries_per_country_code() -> None:
    """The cache is keyed by country_code -- a login for a different
    country must NOT reuse another country's cached discovery response
    (different countries can have genuinely different deployment
    endpoints)."""
    session = _FakeSequentialSession(
        [
            _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
            _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
            _FakeResp(200, text_body=json.dumps(_IROBOT_LOGIN_RESPONSE)),
            _FakeResp(200, json_body=_DISCOVERY_RESPONSE),  # separate country -> fresh discovery expected
            _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
            _FakeResp(200, text_body=json.dumps(_IROBOT_LOGIN_RESPONSE)),
        ]
    )

    await login(session, "user@example.com", "hunter2", "US")
    await login(session, "user@example.com", "hunter2", "DE")

    get_calls = [c for c in session.calls if c.startswith("GET")]
    assert len(get_calls) == 2, "a different country_code must not reuse another country's cached discovery"


@pytest.mark.asyncio
async def test_login_refetches_discovery_after_cache_expires(monkeypatch) -> None:
    """The cache has a bounded TTL, not an indefinite one -- see
    _DISCOVERY_CACHE's own comment for why (a real infrastructure
    change should be picked up within an hour, not require a process
    restart)."""
    from roombapy_prime import auth

    session = _FakeSequentialSession(
        [
            _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
            _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
            _FakeResp(200, text_body=json.dumps(_IROBOT_LOGIN_RESPONSE)),
            _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
            _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
            _FakeResp(200, text_body=json.dumps(_IROBOT_LOGIN_RESPONSE)),
        ]
    )

    fake_now = [1000.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: fake_now[0])

    await login(session, "user@example.com", "hunter2", "US")
    fake_now[0] += auth._DISCOVERY_CACHE_TTL_SECONDS + 1
    await login(session, "user@example.com", "hunter2", "US")

    get_calls = [c for c in session.calls if c.startswith("GET")]
    assert len(get_calls) == 2, "an expired cache entry should trigger a fresh discovery fetch"


@pytest.mark.asyncio
async def test_login_discovery_http_error_raises() -> None:
    session = _FakeSequentialSession([_FakeResp(403)])

    with pytest.raises(AuthError, match="Endpoint discovery failed") as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert excinfo.value.reason is ErrorReason.REQUEST_REFUSED


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "reason"),
    [(429, ErrorReason.RATE_LIMITED), (503, ErrorReason.SERVER_ERROR)],
)
async def test_a_discovery_error_status_says_whose_side_it_is(status, reason) -> None:
    """A plain AuthError is otherwise "the answer was malformed"; an
    error status says more than that, and the same way REST says it."""
    session = _FakeSequentialSession([_FakeResp(status)])

    with pytest.raises(AuthError) as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert excinfo.value.reason is reason


@pytest.mark.asyncio
async def test_login_discovery_missing_mqtt_endpoint_raises() -> None:
    """"Fail loudly, nicht mit einem verwirrenden KeyError tiefer unten" --
    genau der Gate-Fund, den diese Tests eigentlich pruefen sollen."""
    broken_discovery = {
        "current_deployment": "prod",
        "deployments": {"prod": {"httpBase": "https://api.example.invalid", "httpBaseAuth": "https://x"}},
        "gigya": _DISCOVERY_RESPONSE["gigya"],
    }
    session = _FakeSequentialSession([_FakeResp(200, json_body=broken_discovery)])

    with pytest.raises(AuthError, match="No mqtt endpoint"):
        await login(session, "user@example.com", "hunter2", "US")


@pytest.mark.asyncio
async def test_login_discovery_missing_http_base_auth_raises() -> None:
    broken_discovery = {
        "current_deployment": "prod",
        "deployments": {"prod": {"httpBase": "https://api.example.invalid", "mqtt": "mqtt.example.invalid"}},
        "gigya": _DISCOVERY_RESPONSE["gigya"],
    }
    session = _FakeSequentialSession([_FakeResp(200, json_body=broken_discovery)])

    with pytest.raises(AuthError, match="No httpBaseAuth"):
        await login(session, "user@example.com", "hunter2", "US")


@pytest.mark.asyncio
async def test_login_gigya_error_code_raises() -> None:
    session = _FakeSequentialSession(
        [
            _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
            _FakeResp(200, text_body=json.dumps({"errorCode": 403042, "errorMessage": "Invalid login"})),
        ]
    )

    with pytest.raises(AuthCredentialsError, match="password .* is wrong.*country code") as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert excinfo.value.reason is ErrorReason.CREDENTIALS_REJECTED
    assert "(Invalid login)" in str(excinfo.value)


_LEAK = {"credentials": {"SecretKey": "FAKE-SECRET"}, "robots": {"0123456789ABCDEF": {"password": "FAKE-SECRET"}}}


@pytest.mark.asyncio
@pytest.mark.parametrize("answers", [
    [json.dumps({"errorCode": 5, "sessionInfo": "FAKE-SECRET"})],
    [json.dumps(_LEAK)[:-1]],
    [json.dumps(["FAKE-SECRET"])],
    [json.dumps(_GIGYA_RESPONSE), json.dumps({"errorCode": 5, **_LEAK})],
    [json.dumps(_GIGYA_RESPONSE), json.dumps(_LEAK)[:-1]],
    [json.dumps(_GIGYA_RESPONSE), json.dumps(["FAKE-SECRET"])],
])
async def test_a_login_error_does_not_show_the_answer(answers: list[str]) -> None:
    """SYNTHETIC: no recording shows such an answer. An application logs the error."""
    session = _FakeSequentialSession([
        _FakeResp(200, json_body=_DISCOVERY_RESPONSE), *(_FakeResp(200, text_body=text) for text in answers),
    ])
    with pytest.raises(AuthError) as caught:
        await login(session, "user@example.com", "hunter2", "US")
    shown = "".join(traceback.format_exception(caught.value))
    assert "FAKE-SECRET" not in shown and "0123456789ABCDEF" not in shown


@pytest.mark.asyncio
async def test_a_refusal_without_a_message_names_the_code_and_the_fields() -> None:
    session = _FakeSequentialSession([
        _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
        _FakeResp(200, text_body=json.dumps({"errorCode": 5, "email": "user@example.com"})),
    ])
    with pytest.raises(AuthCredentialsError, match="errorCode 5, no message; fields: email, errorCode$"):
        await login(session, "user@example.com", "hunter2", "US")


@pytest.mark.asyncio
async def test_a_gigya_lockout_is_account_locked_not_credentials_rejected() -> None:
    """Same class -- see test_auth_lockout.py for why it must stay an
    AuthCredentialsError -- but the opposite advice: a person told
    "credentials rejected" re-enters the password, and each attempt
    extends the lockout. `reason` is where the two part."""
    session = _FakeSequentialSession(
        [
            _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
            _FakeResp(200, text_body=json.dumps(
                {"errorCode": 403041, "errorMessage": "Account temporarily locked out"}
            )),
        ]
    )

    with pytest.raises(AuthCredentialsError, match="Do not re-enter your password") as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert excinfo.value.reason is ErrorReason.ACCOUNT_LOCKED


@pytest.mark.asyncio
@pytest.mark.parametrize("credentials", [{}, {"credentials": "none"}], ids=["missing", "text"])
async def test_login_irobot_missing_credentials_raises(credentials) -> None:
    """The central "validate at the gate" finding from ha_roomba_plus's
    cloud_api.py, tested here for the first time."""
    response_without_creds = {"connection_tokens": [], "robots": {}, **credentials}
    session = _FakeSequentialSession(
        [
            _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
            _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
            _FakeResp(200, text_body=json.dumps(response_without_creds)),
        ]
    )

    with pytest.raises(AuthError, match="No credentials"):
        await login(session, "user@example.com", "hunter2", "US")


@pytest.mark.asyncio
async def test_login_irobot_missing_single_credential_key_raises() -> None:
    incomplete_creds = {
        "credentials": {"CognitoId": "x", "AccessKeyId": "y", "SecretKey": "z"},  # SessionToken missing
        "connection_tokens": [],
        "robots": {},
    }
    session = _FakeSequentialSession(
        [
            _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
            _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
            _FakeResp(200, text_body=json.dumps(incomplete_creds)),
        ]
    )

    with pytest.raises(AuthError, match="SessionToken"):
        await login(session, "user@example.com", "hunter2", "US")


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", ["client_id", "iot_token", "iot_signature", "iot_authorizer_name"])
async def test_login_irobot_connection_token_without_a_key_raises_auth_error(missing) -> None:
    # A bare KeyError passed every `except AuthError` before.
    token = {"client_id": "c", "iot_token": "t", "iot_signature": "s", "iot_authorizer_name": "a"}
    del token[missing]
    answer = {
        "credentials": {"CognitoId": "x", "AccessKeyId": "y", "SecretKey": "z", "SessionToken": "w"},
        "connection_tokens": [token],
        "robots": {},
    }
    session = _FakeSequentialSession(
        [
            _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
            _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
            _FakeResp(200, text_body=json.dumps(answer)),
        ]
    )

    with pytest.raises(AuthError, match=f"Missing '{missing}' in an iRobot connection token"):
        await login(session, "user@example.com", "hunter2", "US")


@pytest.mark.parametrize("expiration", [[1], 5, {"a": 1}, True])
def test_cloud_credentials_expiration_that_is_no_text_is_none(expiration) -> None:
    from roombapy_prime.auth import CloudCredentials

    credentials = CloudCredentials.from_json({
        "CognitoId": "x", "AccessKeyId": "y", "SecretKey": "z", "SessionToken": "w",
        "Expiration": expiration,
    })
    assert credentials.expiration is None


@pytest.mark.asyncio
async def test_login_irobot_mqtt_slot_rate_limit_gets_friendlier_message() -> None:
    """Confirmed, real failure mode from cloud_api.py -- the message
    is reworded, not just passed through."""
    session = _FakeSequentialSession(
        [
            _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
            _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
            _FakeResp(200, text_body=json.dumps({"errorCode": 1, "errorMessage": "no more mqtt slot available"})),
        ]
    )

    with pytest.raises(AuthRateLimitedError, match="rate-limited") as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert excinfo.value.reason is ErrorReason.TOO_MANY_SESSIONS


@pytest.mark.asyncio
async def test_login_irobot_generic_error_code_is_credentials_error() -> None:
    """NEW (this session) -- the non-rate-limit branch of the same
    errorCode check must land in AuthCredentialsError, distinct from
    the mqtt-slot case above."""
    session = _FakeSequentialSession(
        [
            _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
            _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
            _FakeResp(200, text_body=json.dumps({"errorCode": 42, "errorMessage": "account locked"})),
        ]
    )

    with pytest.raises(AuthCredentialsError, match="account locked"):
        await login(session, "user@example.com", "hunter2", "US")


@pytest.mark.asyncio
async def test_login_irobot_invalid_json_response_raises() -> None:
    session = _FakeSequentialSession(
        [
            _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
            _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
            _FakeResp(200, text_body="not valid json{{{"),
        ]
    )

    with pytest.raises(AuthError, match="not JSON"):
        await login(session, "user@example.com", "hunter2", "US")


@pytest.mark.asyncio
async def test_login_topic_prefixes_default_to_none_when_absent() -> None:
    """irbt_topic_prefix/iot_topic_prefix are best-guess field names --
    they're allowed to be absent, without causing login to fail."""
    session = _full_success_session()

    result = await login(session, "user@example.com", "hunter2", "US")

    assert result.irbt_topic_prefix is None
    assert result.iot_topic_prefix is None


@pytest.mark.asyncio
async def test_login_extracts_confirmed_topic_prefixes() -> None:
    """DEFINITIVELY CONFIRMED (session 43, chairstacker) -- regression
    test against ever reverting to the wrong, previously-guessed field
    names ("irbtTopicPrefix"/"iotTopicPrefix"). Real keys are
    "irbtTopics"/"iotTopics" (plural "Topics", not "TopicPrefix").
    Values below are the real, confirmed values from a live account,
    not placeholders -- see auth.py's LoginResult docstring for the
    full story, including the independent confirmation this "v011-
    irbthbu" value gives for the third-party GitHub project cited in
    the thirty-ninth session."""
    discovery_with_confirmed_fields = {
        "current_deployment": "prod",
        "deployments": {
            "prod": {
                "mqtt": "mqtt.example.invalid",
                "httpBase": "https://api.example.invalid",
                "httpBaseAuth": "https://api-auth.example.invalid",
                "irbtTopics": "v011-irbthbu",
                "iotTopics": "$aws",
            }
        },
        "gigya": {"datacenter_domain": "eu1.gigya.com", "api_key": "fake-api-key"},
    }
    session = _FakeSequentialSession(
        [
            _FakeResp(200, json_body=discovery_with_confirmed_fields),
            _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
            _FakeResp(200, text_body=json.dumps(_IROBOT_LOGIN_RESPONSE)),
        ]
    )

    result = await login(session, "user@example.com", "hunter2", "US")

    assert result.irbt_topic_prefix == "v011-irbthbu"
    assert result.iot_topic_prefix == "$aws"
    assert result.deployment["irbtTopics"] == "v011-irbthbu"


# =========================================================================
# SSL certificate error clarity (this session, moved here from
# ha_roomba_plus's cloud_api.py -- see _raise_clear_ssl_error()'s
# docstring for why this belongs in the shared library rather than only
# in the integration: every consumer of this library hits the exact
# same endpoints, including the standalone verify-* scripts chairstacker
# and jadestar1864 run directly, not just through Roomba+).
# =========================================================================


class _NetworkFailingSession:
    """Raises a given exception on the Nth HTTP call (0=discovery GET,
    1=Gigya POST, 2=iRobot POST), returns the prepared responses
    normally before that -- same call-order assumption as
    _FakeSequentialSession above. Generalized (this session) from the
    SSL-only _SSLFailingSession to also cover ClientConnectorError/
    ServerTimeoutError with the same call-order machinery."""

    def __init__(self, fail_at_call: int, exc: BaseException, prior_responses: list[_FakeResp]) -> None:
        self._fail_at_call = fail_at_call
        self._exc = exc
        self._responses = list(prior_responses)
        self._call_count = 0

    def _next(self) -> _FakeResp:
        call_index = self._call_count
        self._call_count += 1
        if call_index == self._fail_at_call:
            raise self._exc
        return self._responses.pop(0)

    def get(self, url: str, **kwargs: object) -> _FakeResp:
        return self._next()

    def post(self, url: str, **kwargs: object) -> _FakeResp:
        return self._next()


def _ssl_error() -> aiohttp.ClientSSLError:
    return aiohttp.ClientSSLError(None, OSError("certificate has expired"))


def _connector_error() -> aiohttp.ClientConnectorError:
    return aiohttp.ClientConnectorError(None, OSError("Name or service not known"))


def _timeout_error() -> aiohttp.ServerTimeoutError:
    return aiohttp.ServerTimeoutError("Connection timeout to host")


@pytest.mark.asyncio
async def test_login_discovery_ssl_error_gets_clear_message() -> None:
    session = _NetworkFailingSession(fail_at_call=0, exc=_ssl_error(), prior_responses=[])

    with pytest.raises(AuthSSLError) as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert "certificate" in str(excinfo.value).lower()
    # The fixture says "certificate has expired" -- a genuinely
    # SERVER-side cause, so the message must point there rather than
    # sending the user hunting through their own setup.
    assert "their end" in str(excinfo.value).lower()
    assert excinfo.value.reason is ErrorReason.SSL_CERTIFICATE_EXPIRED
    assert isinstance(excinfo.value.__cause__, aiohttp.ClientSSLError)


@pytest.mark.asyncio
async def test_login_gigya_ssl_error_gets_clear_message() -> None:
    session = _NetworkFailingSession(
        fail_at_call=1,
        exc=_ssl_error(),
        prior_responses=[_FakeResp(200, json_body=_DISCOVERY_RESPONSE)],
    )

    with pytest.raises(AuthSSLError) as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert "certificate" in str(excinfo.value).lower()
    assert isinstance(excinfo.value.__cause__, aiohttp.ClientSSLError)


@pytest.mark.asyncio
async def test_login_irobot_ssl_error_gets_clear_message() -> None:
    session = _NetworkFailingSession(
        fail_at_call=2,
        exc=_ssl_error(),
        prior_responses=[
            _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
            _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
        ],
    )

    with pytest.raises(AuthSSLError) as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert "certificate" in str(excinfo.value).lower()
    assert isinstance(excinfo.value.__cause__, aiohttp.ClientSSLError)


# =========================================================================
# ClientConnectorError / ServerTimeoutError -> AuthConnectionError /
# AuthTimeoutError (this session, following the user's request to also
# cover these -- deliberately hedged messages, no confident fault
# attribution, unlike the SSL case).
# =========================================================================


@pytest.mark.asyncio
async def test_login_discovery_connector_error_gets_clear_message() -> None:
    session = _NetworkFailingSession(fail_at_call=0, exc=_connector_error(), prior_responses=[])

    with pytest.raises(AuthConnectionError) as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert "connect" in str(excinfo.value).lower()
    assert isinstance(excinfo.value.__cause__, aiohttp.ClientConnectorError)


@pytest.mark.asyncio
async def test_login_gigya_connector_error_gets_clear_message() -> None:
    session = _NetworkFailingSession(
        fail_at_call=1,
        exc=_connector_error(),
        prior_responses=[_FakeResp(200, json_body=_DISCOVERY_RESPONSE)],
    )

    with pytest.raises(AuthConnectionError) as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert isinstance(excinfo.value.__cause__, aiohttp.ClientConnectorError)


@pytest.mark.asyncio
async def test_login_irobot_connector_error_gets_clear_message() -> None:
    session = _NetworkFailingSession(
        fail_at_call=2,
        exc=_connector_error(),
        prior_responses=[
            _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
            _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
        ],
    )

    with pytest.raises(AuthConnectionError) as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert isinstance(excinfo.value.__cause__, aiohttp.ClientConnectorError)


@pytest.mark.asyncio
async def test_login_discovery_timeout_error_gets_clear_message() -> None:
    session = _NetworkFailingSession(fail_at_call=0, exc=_timeout_error(), prior_responses=[])

    with pytest.raises(AuthTimeoutError) as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert "too long" in str(excinfo.value).lower()
    assert isinstance(excinfo.value.__cause__, aiohttp.ServerTimeoutError)


@pytest.mark.asyncio
async def test_login_gigya_timeout_error_gets_clear_message() -> None:
    session = _NetworkFailingSession(
        fail_at_call=1,
        exc=_timeout_error(),
        prior_responses=[_FakeResp(200, json_body=_DISCOVERY_RESPONSE)],
    )

    with pytest.raises(AuthTimeoutError) as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert isinstance(excinfo.value.__cause__, aiohttp.ServerTimeoutError)


@pytest.mark.asyncio
async def test_login_irobot_timeout_error_gets_clear_message() -> None:
    session = _NetworkFailingSession(
        fail_at_call=2,
        exc=_timeout_error(),
        prior_responses=[
            _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
            _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
        ],
    )

    with pytest.raises(AuthTimeoutError) as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert isinstance(excinfo.value.__cause__, aiohttp.ServerTimeoutError)


# ── every transport failure is an AuthError (0.4.0) ────────────────────────
#
# Each stage used to catch three aiohttp errors and let the rest escape.
# Measured against a local server: a dropped connection came through as
# aiohttp.ServerDisconnectedError, a session timeout as a bare
# TimeoutError -- neither an AuthError, so neither a RoombaError.

_STAGE_RESPONSES = [
    [],
    [_FakeResp(200, json_body=_DISCOVERY_RESPONSE)],
    [_FakeResp(200, json_body=_DISCOVERY_RESPONSE), _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE))],
]


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", [0, 1, 2], ids=["discovery", "gigya", "irobot"])
@pytest.mark.parametrize(
    ("make_exc", "expected", "reason"),
    [
        (aiohttp.ServerDisconnectedError, AuthConnectionError, ErrorReason.CONNECTION_BROKEN),
        (lambda: aiohttp.ClientOSError(104, "Connection reset by peer"), AuthConnectionError,
         ErrorReason.CONNECTION_BROKEN),
        (_connector_error, AuthConnectionError, ErrorReason.CONNECTION_FAILED),
        (TimeoutError, AuthTimeoutError, ErrorReason.TIMEOUT),
        (lambda: aiohttp.ClientResponseError(None, (), status=502, message="Bad Gateway"), AuthError,
         ErrorReason.SERVER_ERROR),
    ],
    ids=["server-disconnected", "connection-reset", "no-connection", "bare-timeout", "502"],
)
async def test_every_transport_failure_at_every_stage_is_an_auth_error(
    stage, make_exc, expected, reason
) -> None:
    from roombapy_prime.errors import RoombaError

    exc = make_exc()
    session = _NetworkFailingSession(
        fail_at_call=stage, exc=exc, prior_responses=list(_STAGE_RESPONSES[stage])
    )

    with pytest.raises(expected) as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert type(excinfo.value) is expected
    assert isinstance(excinfo.value, RoombaError)
    assert excinfo.value.__cause__ is exc
    assert excinfo.value.reason is reason


class _SlowResp(_FakeResp):
    async def __aenter__(self) -> _SlowResp:
        await asyncio.sleep(1.0)
        return self


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", [0, 1, 2], ids=["discovery", "gigya", "irobot"])
async def test_a_stage_that_takes_too_long_is_a_timeout(stage) -> None:
    responses = list(_STAGE_RESPONSES[stage]) + [_SlowResp(200, json_body={})]
    session = _FakeSequentialSession(responses)

    with pytest.raises(AuthTimeoutError) as excinfo:
        await login(session, "user@example.com", "hunter2", "US", request_timeout=0.05)

    assert excinfo.value.reason is ErrorReason.TIMEOUT


class _NotJsonResp(_FakeResp):
    async def json(self) -> Any:
        raise aiohttp.ContentTypeError(None, (), status=200, message="text/html")


@pytest.mark.asyncio
async def test_a_discovery_answer_that_is_not_json_is_a_response_error() -> None:
    """The server answered -- that must not read like a broken connection."""
    session = _FakeSequentialSession([_NotJsonResp(200, text_body="<html>")])

    with pytest.raises(AuthError) as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert type(excinfo.value) is AuthError
    assert excinfo.value.reason is ErrorReason.RESPONSE_MALFORMED


@pytest.mark.asyncio
async def test_a_discovery_answer_that_is_not_an_object_is_not_cached() -> None:
    """Cached, it would fail every login for an hour."""
    from roombapy_prime import auth as auth_module

    session = _FakeSequentialSession([_FakeResp(200, json_body=["not", "an", "object"])])

    with pytest.raises(AuthError, match="not an object"):
        await login(session, "user@example.com", "hunter2", "US")

    assert "US" not in auth_module._DISCOVERY_CACHE


@pytest.mark.asyncio
async def test_ssl_error_with_missing_local_issuer_blames_the_local_trust_store() -> None:
    """CORRECTED BEHAVIOUR (this session, real field report): the old
    message asserted every certificate failure was "almost always a
    temporary problem on iRobot's servers ... not something wrong with
    your setup". A macOS tester hit this repeatedly across sessions and
    versions, where the real cause is local -- Python from python.org
    ships its own CA bundle that must be installed once. Telling them
    to wait a few hours was actively unhelpful."""
    session = _NetworkFailingSession(
        fail_at_call=0,
        exc=aiohttp.ClientSSLError(None, OSError("unable to get local issuer certificate")),
        prior_responses=[],
    )

    with pytest.raises(AuthSSLError) as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert excinfo.value.reason is ErrorReason.SSL_LOCAL_TRUST_STORE
    message = str(excinfo.value)
    assert "LOCAL setup problem" in message
    assert "waiting will not fix it" in message.lower()
    assert "Install" in message and "Certificates.command" in message
    assert "certifi" in message
    # The running Python, not a fixed version: the first Mac tester had
    # 3.14 and was sent to a 3.13 folder that did not exist.
    import sys

    running = f"Python\\ {sys.version_info.major}.{sys.version_info.minor}/"
    assert running in message
    # certifi alone changes nothing for Python's default SSL context;
    # the hint has to say how to point it there.
    assert "SSL_CERT_FILE" in message


@pytest.mark.asyncio
async def test_ssl_error_with_an_unrecognised_reason_offers_both_causes() -> None:
    """When OpenSSL's reason doesn't match either known pattern, the
    message must present both possibilities rather than picking one --
    this error genuinely cannot distinguish them on its own."""
    session = _NetworkFailingSession(
        fail_at_call=0,
        exc=aiohttp.ClientSSLError(None, OSError("some unfamiliar TLS failure")),
        prior_responses=[],
    )

    with pytest.raises(AuthSSLError) as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert excinfo.value.reason is ErrorReason.SSL_UNVERIFIED
    message = str(excinfo.value)
    assert "trusted-root store" in message
    assert "iRobot's servers" in message


class TestPrimaryBlidRefusesToGuess:
    """REAL FIELD CASE (DaRealGuGu): two robots on one account.

    primary_blid() used to return the first key of a dict -- arbitrary,
    silent. His region-command tests went to the wrong robot for an
    entire session, while the Home Assistant integration (which asks
    for a specific BLID) was talking to the right one all along. The
    two tools disagreed about which robot was "the" robot, and nothing
    said so.

    A wrong-but-plausible default is worse than an error here: the
    command still sends, the robot still does nothing, and the result
    looks like a protocol mystery rather than a misconfiguration."""

    def _result(self, **robots):
        from unittest.mock import MagicMock

        from roombapy_prime.auth import LoginResult

        result = MagicMock(spec=LoginResult)
        result.robots = {
            blid: MagicMock(name_=name, sku="s", name=name)
            for blid, name in robots.items()
        }
        result.raw = {}
        result.primary_blid = lambda: LoginResult.primary_blid(result)
        return result

    def test_a_single_robot_is_returned_as_before(self):
        assert self._result(ONLYONE="Kitchen bot").primary_blid() == "ONLYONE"

    def test_two_robots_raise_rather_than_pick_one(self):
        from roombapy_prime.auth import AuthError

        with pytest.raises(AuthError) as exc:
            self._result(ID_FIRST="Roomba 505", ID_SECOND="Roomba 980").primary_blid()

        assert exc.value.reason is ErrorReason.ROBOT_AMBIGUOUS
        message = str(exc.value)
        assert "2 robots" in message
        assert "Roomba 505" in message and "Roomba 980" in message

    def test_the_error_tells_the_user_exactly_what_to_pass(self):
        """A tester hitting this must not have to work out the fix."""
        from roombapy_prime.auth import AuthError

        with pytest.raises(AuthError) as exc:
            self._result(A="one", B="two").primary_blid()

        message = str(exc.value)
        assert "The full ids are the keys of `robots`" in message

    def test_no_robots_still_raises_its_own_error(self):
        from roombapy_prime.auth import AuthError

        with pytest.raises(AuthError, match="no robots") as exc:
            self._result().primary_blid()
        assert exc.value.reason is ErrorReason.NO_ROBOTS


class TestPrimeSkuDetection:
    """Moved here from ha_roomba_plus so there is one copy, not two.

    The three-character prefix is load-bearing, not fussiness: R28 is
    Prime and R98 is Classic, and DaRealGuGu's account holds exactly
    that pair. A single-letter check would have called his Roomba 980 a
    Prime robot -- and the tools would then have aimed a region command
    at a robot that cannot speak the protocol at all."""

    def test_the_two_robots_on_one_real_account_are_told_apart(self):
        from roombapy_prime.auth import is_prime_sku

        assert is_prime_sku("N185240") is True    # Roomba Plus 505 Combo
        assert is_prime_sku("R980040") is False   # Roomba 980, classic

    def test_the_r_prefix_collision_is_handled(self):
        """R28 (Prime) and R98 (Classic) share a first letter. This is
        the case that forced a three-character check."""
        from roombapy_prime.auth import is_prime_sku

        assert is_prime_sku("R285020") is True
        assert is_prime_sku("R980020") is False
        assert is_prime_sku("R111840") is False

    def test_an_unknown_sku_is_not_treated_as_prime(self):
        """The table is explicitly incomplete for untested platforms, so
        False means 'not known to be Prime', never 'confirmed Classic'."""
        from roombapy_prime.auth import is_prime_sku

        assert is_prime_sku("ZZ99999") is False
        assert is_prime_sku(None) is False
        assert is_prime_sku("") is False

    def test_matching_is_case_insensitive(self):
        from roombapy_prime.auth import is_prime_sku

        assert is_prime_sku("n185240") is True


class TestSkuGeneration:
    """Two-character prefix matching, and why it is exactly two.

    ONE IS TOO FEW. SkuUtils.java uses "R" for both generations:
    R285020 is Prime, R980020 and R111840 are Classic. A single-letter
    check would eventually set a local-capable robot up as cloud-only —
    and one tester's account holds exactly that pair.

    THREE IS TOO MANY, which took field data to see. The APK table
    lists one default SKU per platform, not the variants actually sold.
    At three characters, four of five Classic field robots fall outside
    it — i755840 against the table's i71, i355640 against i31, and so
    on. At two they all match.

    Every SKU below is from a real robot in this project's field-test
    fleet."""

    _FLEET = [
        # Classic
        ("i755840", "classic", "Thonno, i7+"),
        ("i755640", "classic", "veronoicc, i7+"),
        ("i857640", "classic", "veronoicc, i8+"),
        ("i355640", "classic", "mdarocha, i3+"),
        ("R980040", "classic", "DaRealGuGu, Roomba 980"),
        ("S955840", "classic", "ronluna, s9+"),
        ("m613840", "classic", "boutXIII, Braava jet m6"),
        # 0.7.1: the Combo j-series starts with "c"; both were Prime by default.
        ("c755020", "classic", "connormxy, Combo j7+"),
        ("c975860", "classic", "kyoheimukaida, Combo j9+"),
        # 0.8.3: the 600 series was unknown and set up cloud-only.
        ("R694020", "classic", "tankdeer, Roomba 694"),
        ("R671020", "classic", "egold555, Roomba 6xx (reported as 617)"),
        # 0.9.1: the j8+ was unknown and set up cloud-only.
        ("j855020", "classic", "a tester, Roomba j8+"),
        # Prime
        ("G185020", "prime", "chairstacker"),
        ("N185240", "prime", "DaRealGuGu, 505 Combo"),
        ("Y414040", "prime", "arielgr"),
    ]

    @pytest.mark.parametrize(("sku", "expected", "who"), _FLEET)
    def test_every_real_field_device_is_classified(self, sku, expected, who):
        from roombapy_prime.auth import sku_generation

        assert sku_generation(sku) == expected, f"misclassified {who}'s robot"

    def test_the_R_pair_that_makes_one_character_wrong(self):
        """Both live on the same account. A single-letter check cannot
        separate them, and getting it wrong routes a Prime robot down
        the local path where it cannot work."""
        from roombapy_prime.auth import sku_generation

        assert sku_generation("R285020") == "prime"
        assert sku_generation("R980040") == "classic"

    def test_the_two_sets_do_not_overlap(self):
        """The property the whole scheme rests on. If a future SKU
        breaks it, two characters stop being enough and this fails
        loudly rather than misclassifying something."""
        from roombapy_prime.auth import _CLASSIC_PREFIXES_2, _PRIME_PREFIXES_2

        assert not (_PRIME_PREFIXES_2 & _CLASSIC_PREFIXES_2)

    def test_unknown_is_a_real_answer_not_a_default(self):
        """The distinction that matters most for callers. `not
        is_prime_sku(...)` treats unknown as Classic and would route an
        uncatalogued Prime robot down the local path."""
        from roombapy_prime.auth import is_classic_sku, is_prime_sku, sku_generation

        assert sku_generation("ZZ99999") == "unknown"
        assert not is_prime_sku("ZZ99999")
        assert not is_classic_sku("ZZ99999")

    def test_the_widened_classic_families_are_recognised(self):
        """Families iRobot shipped that SkuUtils.java does not list. The
        APK has one default SKU per internal platform; the retail range
        was wider. i8 was confirmed missing by a real device before this
        list was widened, which is what prompted checking the rest."""
        from roombapy_prime.auth import sku_generation

        for sku in ("i455640", "i555640", "i655640", "j555640", "j655640", "e515840"):
            assert sku_generation(sku) == "classic", sku

    def test_the_essentials_are_classic(self):
        """Vac and Combo Essential ("Congo" in iRobot Home 7.18). Three
        Combo Essentials (y014020, firmware congo) ran on the local
        connection; listed as Prime, they were set up cloud-only and the
        broker refused every status subscription. The Prime app's model
        table has neither."""
        from roombapy_prime.auth import is_prime_sku, sku_generation

        for sku in ("y014020", "Y011040", "Q012020", "q011020"):
            assert sku_generation(sku) == "classic", sku
            assert not is_prime_sku(sku), sku
        # The Prime 105 and 115 families are next door and stay Prime.
        for sku in ("Q355020", "Y354020", "Y414040"):
            assert sku_generation(sku) == "prime", sku

    def test_docks_are_neither(self):
        from roombapy_prime.auth import sku_generation

        assert sku_generation("4816446") == "dock"

    def test_empty_and_none_are_unknown(self):
        from roombapy_prime.auth import sku_generation

        assert sku_generation(None) == "unknown"
        assert sku_generation("") == "unknown"

    def test_matching_is_case_insensitive(self):
        """Real SKUs arrive in both cases -- i755840 lowercase from one
        source, R980040 uppercase from another."""
        from roombapy_prime.auth import sku_generation

        assert sku_generation("i755840") == sku_generation("I755840") == "classic"
        assert sku_generation("n185240") == sku_generation("N185240") == "prime"


class TestNoLoginFieldIsSilentlyDiscarded:
    """The login response is the one structure everything passes
    through and nothing guards.

    Shadow payloads have had a guard since `googleControl` turned up
    unmodelled, and capability flags since five of them were found being
    dropped. Both surfaced only because a tester happened to paste raw
    output. The login response has had no such check at all -- and it is
    read by every tester, on every run, more often than any shadow.

    What that already cost: `expires` is parsed and stored but never
    displayed anywhere, so whether Prime logins even carry it has been
    an open question for months while the answer passed through the code
    several times a day. Not overlooked -- treated defensively and then
    never revisited, which is the same outcome by a politer route.

    LoginResult keeps the whole response in `raw`, so unlike the shadow
    models nothing is lost here. The risk is different: a field that is
    present, parsed, and never surfaced is invisible in exactly the same
    way as one that was dropped."""

    _LOGIN_KEYS = {
        "client_id", "iot_token", "iot_signature", "iot_authorizer_name",
        "expires", "devices",
    }

    def test_every_known_connection_token_field_is_modelled(self):
        import dataclasses

        from roombapy_prime.auth import ConnectionToken

        modelled = {f.name for f in dataclasses.fields(ConnectionToken)}

        assert self._LOGIN_KEYS <= modelled

    def test_a_field_the_response_carries_but_we_do_not_model_is_still_reachable(self):
        """LoginResult keeps `raw`. That is the safety net the shadow
        models do not have, and the reason an unmodelled login field is
        recoverable rather than lost."""
        import dataclasses

        from roombapy_prime.auth import LoginResult

        assert "raw" in {f.name for f in dataclasses.fields(LoginResult)}

    def test_a_missing_expires_is_none_rather_than_a_guess(self):
        """Absent must not become a default lifetime. Scheduling a
        refresh against an invented expiry produces a reconnect at a
        time chosen by us rather than by the server -- worse than not
        refreshing, because it looks deliberate."""
        from roombapy_prime.auth import ConnectionToken

        token = ConnectionToken.from_json({
            "client_id": "c", "iot_token": "t",
            "iot_signature": "s", "iot_authorizer_name": "a",
        })

        assert token.expires is None
        assert token.seconds_until_expiry() is None

    def test_an_expiry_that_is_present_is_usable(self):
        import time

        from roombapy_prime.auth import ConnectionToken

        token = ConnectionToken.from_json({
            "client_id": "c", "iot_token": "t",
            "iot_signature": "s", "iot_authorizer_name": "a",
            "expires": int(time.time()) + 3600,
        })

        remaining = token.seconds_until_expiry()

        assert remaining is not None
        assert 3500 < remaining <= 3600

    def test_the_four_required_fields_fail_loudly_when_absent(self):
        """These four are confirmed both in live captures and as native
        strings in the app's binary. A missing one means the response
        shape changed fundamentally, and guessing past it would produce
        a connection that fails for an unexplainable reason."""
        import pytest

        from roombapy_prime.auth import ConnectionToken

        for missing in ("client_id", "iot_token", "iot_signature", "iot_authorizer_name"):
            payload = {
                "client_id": "c", "iot_token": "t",
                "iot_signature": "s", "iot_authorizer_name": "a",
            }
            del payload[missing]
            with pytest.raises(KeyError):
                ConnectionToken.from_json(payload)


class TestAllThirteenDigitalCapabilities:
    """`digiCap` carries thirteen flags in app 3.0.0. This class read
    one.

    They are what makes a feature model-dependent rather than
    firmware-dependent, and several answer questions this project has
    asked the hard way — `cwia` says whether presence-based cleaning
    exists on THIS robot at all, which was previously only inferable
    from IFTTT marketing text.
    """

    def _caps(self, **kwargs):
        from roombapy_prime.auth import RobotDigitalCapabilities

        return RobotDigitalCapabilities.from_json(kwargs)

    def test_clean_while_away_is_read(self):
        """The flag behind "start my robot when I leave home"."""
        assert self._caps(cwia=True).clean_while_away is True

    def test_dirt_detective_is_read(self):
        """iRobot's own demand cleaning — worth knowing before offering
        ours as if it were the only option."""
        assert self._caps(ddAutomation=True).dirt_detective_automation is True

    def test_time_estimate_support_is_read(self):
        """Whether asking for estimates is worth a call at all."""
        assert self._caps(cte=False).cleaning_time_estimates is False

    def test_the_integer_flags_keep_their_values(self):
        """`appVer`, `cleaningProfiles` and `smartClean` are Integer in
        the DTO, not Boolean — a truthiness check would lose the
        version."""
        caps = self._caps(appVer=3, cleaningProfiles=2, smartClean=1)

        assert (caps.app_ver, caps.cleaning_profiles) == (3, 2)
        assert caps.smart_clean == 1

    def test_every_flag_has_a_reader(self):
        """Thirteen in the DTO, thirteen here."""
        payload = {
            "appVer": 3, "cleaningProfiles": 2, "cte": True, "cwia": True,
            "ddAutomation": True, "digiSpot": True, "kozRecommendations": True,
            "matter": True, "perspective3DMap": True, "petFurniture": True,
            "smartClean": 1, "thresholds": True, "timeline": True,
        }
        caps = self._caps(**payload)
        unread = [
            f.name for f in __import__("dataclasses").fields(caps)
            if getattr(caps, f.name) is None
        ]

        assert not unread, f"declared but not parsed: {unread}"

    def test_an_absent_flag_is_none_not_false(self):
        """False means the robot says it cannot. None means it did not
        say — and hiding a feature because a flag was missing is worse
        than offering one that fails."""
        assert self._caps().clean_while_away is None


# ── no secret in any repr (0.4.0) ──────────────────────────────────────────
#
# repr(LoginResult) printed every robot's password and the AWS SecretKey,
# through `raw`, while the typed fields kept them out of their own repr.

_SECRET_KEYS = {"password", "secretkey", "sessiontoken", "iot_token", "iot_signature", "user_cert"}


def _plant_secrets(node: Any, planted: list[str], path: str = "") -> Any:
    """A copy of `node` with every secret-bearing value replaced by a
    marker that cannot occur anywhere by accident."""
    if isinstance(node, dict):
        out = {}
        for key, value in node.items():
            if key.lower() in _SECRET_KEYS and isinstance(value, str):
                marker = f"SECRET-MARKER-{len(planted)}-{key}"
                planted.append(marker)
                out[key] = marker
            else:
                out[key] = _plant_secrets(value, planted, f"{path}.{key}")
        return out
    if isinstance(node, list):
        return [_plant_secrets(v, planted, path) for v in node]
    return node


@pytest.mark.asyncio
@pytest.mark.parametrize("fixture", ["login_response_smart_tier.json", "login_response_ephemeral.json"])
async def test_no_secret_from_a_real_login_appears_in_any_repr(fixtures_dir: Path, fixture) -> None:
    planted: list[str] = []
    response = _plant_secrets(_load(fixtures_dir, fixture), planted)
    assert len(planted) >= 4, planted  # the fixture really carries secrets
    session = _FakeSequentialSession([
        _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
        _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
        _FakeResp(200, text_body=json.dumps(response)),
    ])

    result = await login(session, "user@example.com", "hunter2", "US")
    shown = "\n".join([
        repr(result), str(result), repr(result.credentials),
        *(repr(t) for t in result.connection_tokens),
        *(repr(r) for r in result.robots.values()),
    ])

    leaked = [marker for marker in planted if marker in shown]
    assert not leaked, leaked
    # ...and the data is still there for a caller who asks for it.
    assert all(marker in json.dumps(result.raw) for marker in planted)


# ── every response-shape problem is an AuthError (0.4.0) ───────────────────
#
# The chain read keys it never checked: a discovery without `httpBase`, a
# gigya block without its api key, a Gigya answer without `UID`, an answer
# that is a list -- each failed with a bare KeyError, TypeError or
# AttributeError, past `except AuthError` and `except RoombaError`.


def _with(base: dict, **changes: Any) -> dict:
    out = json.loads(json.dumps(base))
    for dotted, value in changes.items():
        node = out
        *parents, leaf = dotted.split("__")
        for key in parents:
            node = node[key]
        if value is _DROP:
            node.pop(leaf)
        else:
            node[leaf] = value
    return out


_DROP = object()

_BAD_DISCOVERY = {
    "no-httpBase": _with(_DISCOVERY_RESPONSE, deployments__prod__httpBase=_DROP),
    "no-gigya-api-key": _with(_DISCOVERY_RESPONSE, gigya__api_key=_DROP),
    "no-gigya-domain": _with(_DISCOVERY_RESPONSE, gigya__datacenter_domain=_DROP),
    "deployments-a-list": _with(_DISCOVERY_RESPONSE, deployments=["prod"]),
    "deployment-a-string": _with(_DISCOVERY_RESPONSE, deployments__prod="prod"),
    "gigya-a-string": _with(_DISCOVERY_RESPONSE, gigya="eu1"),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("discovery", list(_BAD_DISCOVERY.values()), ids=list(_BAD_DISCOVERY))
async def test_a_malformed_discovery_is_an_auth_error(discovery) -> None:
    session = _FakeSequentialSession([
        _FakeResp(200, json_body=discovery),
        _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
        _FakeResp(200, text_body=json.dumps(_IROBOT_LOGIN_RESPONSE)),
    ])

    with pytest.raises(AuthError):
        await login(session, "user@example.com", "hunter2", "US")


_BAD_GIGYA = {
    "a-list": [],
    "no-UID": _with(_GIGYA_RESPONSE, UID=_DROP),
    "no-signature": _with(_GIGYA_RESPONSE, UIDSignature=_DROP),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("gigya", list(_BAD_GIGYA.values()), ids=list(_BAD_GIGYA))
async def test_a_malformed_gigya_answer_is_an_auth_error(gigya) -> None:
    session = _FakeSequentialSession([
        _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
        _FakeResp(200, text_body=json.dumps(gigya)),
        _FakeResp(200, text_body=json.dumps(_IROBOT_LOGIN_RESPONSE)),
    ])

    with pytest.raises(AuthError):
        await login(session, "user@example.com", "hunter2", "US")


_BAD_IROBOT = {
    "a-list": [],
    "credentials-a-string": _with(_IROBOT_LOGIN_RESPONSE, credentials="x"),
    "robots-a-list": _with(_IROBOT_LOGIN_RESPONSE, robots=["BLID123"]),
    "robot-entry-a-string": _with(_IROBOT_LOGIN_RESPONSE, robots__BLID123="x"),
    "tokens-an-object": _with(_IROBOT_LOGIN_RESPONSE, connection_tokens={"a": 1}),
    "token-a-string": _with(_IROBOT_LOGIN_RESPONSE, connection_tokens=["x"]),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", list(_BAD_IROBOT.values()), ids=list(_BAD_IROBOT))
async def test_a_malformed_irobot_answer_is_an_auth_error(answer) -> None:
    session = _FakeSequentialSession([
        _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
        _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
        _FakeResp(200, text_body=json.dumps(answer)),
    ])

    with pytest.raises(AuthError):
        await login(session, "user@example.com", "hunter2", "US")


class TestPrimeProductModes:
    """App 3.2.0's model table (0.6.0).

    Five of its twenty-three prefixes were missing from
    PRIME_SKU_PREFIXES, two of them for models new in 3.2.0. A Prime
    robot whose SKU is not recognised is set up as a device of unknown
    generation, which for a cloud-only robot means not at all."""

    def test_the_five_missing_prefixes_are_prime_now(self):
        from roombapy_prime.auth import is_prime_sku, sku_generation

        for sku in ("Q4xxxxx", "Q5xxxxx", "F2xxxxx", "W3xxxxx", "Z2xxxxx"):
            assert is_prime_sku(sku) is True, sku
            assert sku_generation(sku) == "prime", sku

    def test_every_mode_of_the_table_is_recognised_as_prime(self):
        from roombapy_prime.auth import PRIME_PRODUCT_MODES, is_prime_sku

        assert len(PRIME_PRODUCT_MODES) == 23
        assert len({m.sku_prefix for m in PRIME_PRODUCT_MODES}) == 23
        for mode in PRIME_PRODUCT_MODES:
            assert is_prime_sku(mode.sku_prefix + "5020"), mode.mode

    def test_a_sku_names_its_model(self):
        from roombapy_prime.auth import prime_product_mode

        mode = prime_product_mode("W355020")
        assert mode is not None
        assert mode.mode == "robot_725_combo"
        assert mode.model_name == "Roomba® 725 Series Robot"
        assert mode.product_name == "Roomba® ProClean Max 725"
        assert prime_product_mode("g185020").mode == "robot_405_combo"

    def test_the_615_and_675_are_told_apart_by_the_longer_prefix(self):
        from roombapy_prime.auth import prime_product_mode

        assert prime_product_mode("V165020").product_name == "Roomba® 615"
        assert prime_product_mode("V184020").product_name == "Roomba® 615"
        assert prime_product_mode("V185020").product_name == "Roomba® 675"
        assert prime_product_mode("V105020").product_name == "Roomba® 675"
        unresolved = prime_product_mode("V125020")
        assert unresolved.mode == "robot_615_combo"
        assert unresolved.product_name is None

    def test_classic_and_unknown_skus_have_no_mode(self):
        from roombapy_prime.auth import prime_product_mode

        assert prime_product_mode("R980020") is None
        assert prime_product_mode("i755840") is None
        assert prime_product_mode(None) is None
        assert prime_product_mode("") is None


class TestOwnershipConflictFields:
    """`conflicted_robots` / `conflicted_user_count` (0.7.1).

    The Classic app 7.18.0 reads both from the `/v2/login` answer and
    offers to take the robots over. The library dropped them, so an
    account whose robot belongs to someone else (#93, and
    ha_roomba_plus #218) logged in with zero robots and nothing said why."""

    @staticmethod
    async def _login(answer: dict) -> Any:
        session = _FakeSequentialSession([
            _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
            _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
            _FakeResp(200, text_body=json.dumps(answer)),
        ])
        return await login(session, "user@example.com", "hunter2", "US")

    @pytest.mark.asyncio
    async def test_both_fields_are_read(self) -> None:
        result = await self._login(_with(
            _IROBOT_LOGIN_RESPONSE, robots={},
            conflicted_robots=["0123456789ABCDEF"], conflicted_user_count=1,
        ))
        assert result.conflicted_robots == ("0123456789ABCDEF",)
        assert result.conflicted_user_count == 1
        assert result.has_ownership_conflict() is True

    @pytest.mark.asyncio
    async def test_an_answer_without_them_reports_no_conflict(self) -> None:
        result = await self._login(_IROBOT_LOGIN_RESPONSE)
        assert result.conflicted_robots == ()
        assert result.conflicted_user_count is None
        assert result.has_ownership_conflict() is False

    @pytest.mark.asyncio
    @pytest.mark.parametrize("robots, count", [
        ("0123456789ABCDEF", "1"),
        ({"a": 1}, True),
        ([1, None, "", "0123456789ABCDEF"], -3),
        (None, 2.5),
    ])
    async def test_odd_shapes_never_fail_the_login(self, robots, count) -> None:
        result = await self._login(_with(
            _IROBOT_LOGIN_RESPONSE, conflicted_robots=robots, conflicted_user_count=count,
        ))
        assert all(isinstance(r, str) and r for r in result.conflicted_robots)
        assert result.conflicted_user_count is None

    def test_a_count_alone_is_a_conflict(self) -> None:
        result = LoginResult(
            mqtt_endpoint="m", http_base="h", http_base_auth="a",
            credentials=None,  # type: ignore[arg-type]
            robots={}, connection_tokens=[], raw={}, conflicted_user_count=2,
        )
        assert result.has_ownership_conflict() is True

    def test_no_robots_error_names_the_conflict_by_count_only(self) -> None:
        result = LoginResult(
            mqtt_endpoint="m", http_base="h", http_base_auth="a",
            credentials=None,  # type: ignore[arg-type]
            robots={}, connection_tokens=[], raw={},
            conflicted_robots=("0123456789ABCDEF",), conflicted_user_count=1,
        )
        with pytest.raises(AuthError) as exc:
            result.primary_blid()
        message = str(exc.value)
        assert exc.value.reason is ErrorReason.NO_ROBOTS
        assert "ownership conflict" in message
        assert "1 robot(s) listed as owned by another account" in message
        assert "0123456789ABCDEF" not in message

    def test_no_robots_error_without_conflict_is_unchanged(self) -> None:
        result = LoginResult(
            mqtt_endpoint="m", http_base="h", http_base_auth="a",
            credentials=None,  # type: ignore[arg-type]
            robots={}, connection_tokens=[], raw={},
        )
        with pytest.raises(AuthError) as exc:
            result.primary_blid()
        assert str(exc.value).startswith("Login succeeded but no robots were returned")
        assert "ownership" not in str(exc.value)

    @pytest.mark.asyncio
    async def test_the_login_log_line_carries_the_count_not_the_ids(self, caplog) -> None:
        caplog.set_level(logging.INFO, logger="roombapy_prime.auth")
        await self._login(_with(
            _IROBOT_LOGIN_RESPONSE, robots={},
            conflicted_robots=["0123456789ABCDEF"], conflicted_user_count=1,
        ))
        text = caplog.text
        assert "0 robot(s) found -- the login reports an ownership conflict" in text
        assert "0123456789ABCDEF" not in text


def test_the_combo_j_series_is_classic_by_its_whole_family() -> None:
    """0.7.1: matching is on two characters, so the entries for c755020
    and c975860 cover every Combo j7+/j9+ variant -- and none of it may
    touch Prime, whose prefixes have no "C"."""
    from roombapy_prime.auth import is_classic_sku, is_prime_sku

    for sku in ("c755020", "C755040", "c975860", "c975020", "C955840"):
        assert is_classic_sku(sku) is True, sku
        assert is_prime_sku(sku) is False, sku


# --- The robot's own deployment for the topic prefix (0.8.3) -------------

def _prefix_result(robot_depl, *, prefix="v007-irbthbu", deployments=None):
    from roombapy_prime.auth import CloudCredentials, LoginResult, RobotLoginEntry

    creds = CloudCredentials(
        access_key_id="ak", secret_key="sk", session_token="st", cognito_id="us-east-1:0",
    )
    return LoginResult(
        mqtt_endpoint="e", http_base="h", http_base_auth="ha", credentials=creds,
        robots={"0123456789ABCDEF": RobotLoginEntry.from_json({"svcDeplId": robot_depl})},
        connection_tokens=[], raw={},
        irbt_topic_prefix=prefix,
        deployments=deployments or {},
    )


def test_a_robot_moved_to_another_deployment_gets_its_prefix() -> None:
    """@ecovictor75 (Combo 105, FR, end of October 2026): the current
    deployment said v007-irbthbu, the robot's svcDeplId was v011.
    Commands under v007 were acknowledged and ignored; under v011 the
    robot started. The app takes the robot's deployment entry."""
    result = _prefix_result(
        "v011", deployments={"v007": {"irbtTopics": "v007-irbthbu"},
                             "v011": {"irbtTopics": "v011-irbthbu"}},
    )
    assert result.irbt_topic_prefix_for("0123456789ABCDEF") == "v011-irbthbu"


def test_a_deployment_the_discovery_does_not_list_is_warned_about(caplog) -> None:
    """Not invented from the name: the app falls back to the base
    prefix and says it may be wrong. So does this."""
    result = _prefix_result("v011")
    with caplog.at_level("WARNING"):
        assert result.irbt_topic_prefix_for("0123456789ABCDEF") == "v007-irbthbu"
    assert "deployment v011" in caplog.text
    assert "0123456789ABCDEF" not in caplog.text


def test_the_robots_deployment_from_discovery_wins() -> None:
    result = _prefix_result(
        "v011", deployments={"v011": {"irbtTopics": "v011-irbthbu-x"}},
    )
    assert result.irbt_topic_prefix_for("0123456789ABCDEF") == "v011-irbthbu-x"


@pytest.mark.parametrize("robot_depl", ["v007", None, ""])
def test_the_account_prefix_stays_otherwise(robot_depl, caplog) -> None:
    result = _prefix_result(robot_depl)
    with caplog.at_level("WARNING"):
        assert result.irbt_topic_prefix_for("0123456789ABCDEF") == "v007-irbthbu"
    assert caplog.text == ""


def test_an_unknown_robot_keeps_the_account_prefix() -> None:
    assert _prefix_result("v011").irbt_topic_prefix_for("FEDCBA9876543210") == "v007-irbthbu"


@pytest.mark.asyncio
async def test_login_keeps_every_deployment() -> None:
    discovery = {
        "current_deployment": "v007",
        "deployments": {
            "v007": {
                "mqtt": "mqtt.example.invalid",
                "httpBase": "https://api.example.invalid",
                "httpBaseAuth": "https://api-auth.example.invalid",
                "irbtTopics": "v007-irbthbu",
            },
            "v011": {"irbtTopics": "v011-irbthbu"},
            "broken": "not an object",
        },
        "gigya": {"datacenter_domain": "eu1.gigya.com", "api_key": "fake-api-key"},
    }
    session = _FakeSequentialSession(
        [
            _FakeResp(200, json_body=discovery),
            _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
            _FakeResp(200, text_body=json.dumps(_IROBOT_LOGIN_RESPONSE)),
        ]
    )

    result = await login(session, "user@example.com", "hunter2", "FR")

    assert set(result.deployments) == {"v007", "v011"}
    assert "deployments" not in repr(result)


def test_ecovictor75s_account_as_he_reported_it() -> None:
    """Discovery for FR: current v007, deployments v005/v007/v011, each
    with its own irbtTopics. Login: the Combo 105 on v011, the two other
    robots on v007. Only the Combo 105 ignored commands."""
    from roombapy_prime.auth import CloudCredentials, LoginResult, RobotLoginEntry

    result = LoginResult(
        mqtt_endpoint="e", http_base="h", http_base_auth="ha",
        credentials=CloudCredentials(
            access_key_id="ak", secret_key="sk", session_token="st", cognito_id="us-east-1:0",
        ),
        robots={
            "0123456789ABCDE1": RobotLoginEntry.from_json({"sku": "Y311240", "svcDeplId": "v011"}),
            "0123456789ABCDE2": RobotLoginEntry.from_json({"sku": "m613440", "svcDeplId": "v007"}),
            "0123456789ABCDE3": RobotLoginEntry.from_json({"sku": "i515440", "svcDeplId": "v007"}),
        },
        connection_tokens=[], raw={},
        irbt_topic_prefix="v007-irbthbu",
        deployments={d: {"irbtTopics": f"{d}-irbthbu"} for d in ("v005", "v007", "v011")},
    )
    assert result.irbt_topic_prefix_for("0123456789ABCDE1") == "v011-irbthbu"
    assert result.irbt_topic_prefix_for("0123456789ABCDE2") == "v007-irbthbu"
    assert result.irbt_topic_prefix_for("0123456789ABCDE3") == "v007-irbthbu"


class TestAnAuthErrorCarriesNoSecrets:
    """0.9.6: a LoginResult that found no connection tokens raised with
    the whole login answer attached -- every robot's password and the
    AWS session -- for anyone who prints `raw_response`."""

    def test_the_answer_keeps_its_shape_without_the_secrets(self) -> None:
        from roombapy_prime._redact import REDACTED
        from roombapy_prime.auth import AuthError

        answer = {
            "credentials": {"SecretKey": "SK", "SessionToken": "ST"},
            "robots": {"0123456789ABCDEF": {"password": ":1:0000000000:FAKE", "sku": "R980040"}},
        }
        error = AuthError("Login succeeded but no connection_tokens were returned", answer)

        assert error.raw_response == {
            "credentials": {"SecretKey": REDACTED, "SessionToken": REDACTED},
            "robots": {"0123456789ABCDEF": {"password": REDACTED, "sku": "R980040"}},
        }
        assert answer["credentials"]["SecretKey"] == "SK"


# ── A country iRobot does not serve ──────────────────────────────────────
#
# The discovery answers its `gigya` block only for countries iRobot serves;
# for New Caledonia, Vanuatu, an unknown code or a lower-case one it sends the
# deployments alone, and the login stopped with "missing 'gigya'".

_DISCOVERY_WITHOUT_LOGIN = {k: v for k, v in _DISCOVERY_RESPONSE.items() if k != "gigya"}


def _discovery_countries(session: _FakeSequentialSession) -> list[str]:
    return [c.rsplit("country_code=", 1)[1] for c in session.calls if c.startswith("GET")]


@pytest.mark.asyncio
async def test_a_country_without_login_settings_uses_those_of_the_us(caplog) -> None:
    session = _FakeSequentialSession([
        _FakeResp(200, json_body=_DISCOVERY_WITHOUT_LOGIN),
        _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
        _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
        _FakeResp(200, text_body=json.dumps(_IROBOT_LOGIN_RESPONSE)),
    ])

    with caplog.at_level(logging.INFO, logger="roombapy_prime.auth"):
        result = await login(session, "user@example.com", "hunter2", "NC")

    assert result.mqtt_endpoint == "mqtt.example.invalid"
    assert _discovery_countries(session) == ["NC", "US"]
    assert "no login settings for country 'NC'" in caplog.text


@pytest.mark.asyncio
async def test_without_login_settings_anywhere_the_error_says_so() -> None:
    session = _FakeSequentialSession([
        _FakeResp(200, json_body=_DISCOVERY_WITHOUT_LOGIN),
        _FakeResp(200, json_body=_DISCOVERY_WITHOUT_LOGIN),
    ])

    with pytest.raises(AuthError, match="no login settings for country 'NC'"):
        await login(session, "user@example.com", "hunter2", "NC")
    assert _discovery_countries(session) == ["NC", "US"]


@pytest.mark.asyncio
async def test_the_us_is_not_asked_twice() -> None:
    session = _FakeSequentialSession([_FakeResp(200, json_body=_DISCOVERY_WITHOUT_LOGIN)])

    with pytest.raises(AuthError, match="no login settings for country 'US'"):
        await login(session, "user@example.com", "hunter2", "US")
    assert _discovery_countries(session) == ["US"]


@pytest.mark.asyncio
@pytest.mark.parametrize("written", ["au", " AU", "Au "])
async def test_the_country_is_asked_as_the_discovery_reads_it(written) -> None:
    session = _full_success_session()

    await login(session, "user@example.com", "hunter2", written)

    assert _discovery_countries(session) == ["AU"]


# --- The certificate diagnosis itself ----------------------------------------
#
# Every surface (login, REST, MQTT) tells its user what this returns;
# mutmut found the branches and the reason extraction unpinned.

@pytest.mark.parametrize(("openssl_says", "reason", "phrase"), [
    ("unable to get local issuer certificate", "SSL_LOCAL_TRUST_STORE", "waiting will not fix it"),
    ("self signed certificate in certificate chain", "SSL_LOCAL_TRUST_STORE", "LOCAL setup problem"),
    ("unable to get issuer certificate", "SSL_LOCAL_TRUST_STORE", "Install\\ Certificates.command"),
    ("certificate has expired", "SSL_CERTIFICATE_EXPIRED", "This is on their end"),
    ("hostname mismatch", "SSL_UNVERIFIED", "cause 1 is far likelier"),
])
def test_ssl_diagnosis_tells_the_three_causes_apart(openssl_says, reason, phrase) -> None:
    import ssl

    from roombapy_prime.auth import _ssl_diagnosis

    error = ssl.SSLCertVerificationError(1, "verify failed")
    error.verify_message = openssl_says
    got, message = _ssl_diagnosis(error)
    assert got is getattr(ErrorReason, reason)
    assert phrase in message
    assert message.endswith(f"\n\nOpenSSL reported: {openssl_says}")


def test_ssl_diagnosis_without_a_reason_says_nothing_of_openssl() -> None:
    from roombapy_prime.auth import _ssl_diagnosis

    got, message = _ssl_diagnosis(RuntimeError())
    assert got is ErrorReason.SSL_UNVERIFIED
    assert "OpenSSL reported" not in message
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    assert f"/Applications/Python {version}/Install Certificates.command" in message
    assert 'export SSL_CERT_FILE="$(python -m certifi)"' in message


def test_ssl_diagnosis_for_a_local_store_gives_both_fixes() -> None:
    from roombapy_prime.auth import _ssl_diagnosis

    _reason, message = _ssl_diagnosis(OSError("unable to get local issuer certificate"))
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    assert f"/Applications/Python\\ {version}/Install\\ Certificates.command" in message
    assert "pip install --upgrade certifi\n" in message
    assert 'export SSL_CERT_FILE="$(python -m certifi)"' in message


def test_ssl_verify_reason_prefers_openssls_own_message() -> None:
    import ssl

    from roombapy_prime.auth import _ssl_verify_reason

    inner = ssl.SSLCertVerificationError(1, "x")
    inner.verify_message = "certificate has expired"
    outer = RuntimeError("wrapper text")
    outer.__cause__ = inner
    assert _ssl_verify_reason(outer) == "certificate has expired"

    hidden = RuntimeError("wrapper")
    hidden.__context__ = inner
    assert _ssl_verify_reason(hidden) == "certificate has expired"

    in_args = RuntimeError("wrapper", inner)
    assert _ssl_verify_reason(in_args) == "certificate has expired"


def test_ssl_verify_reason_falls_back_to_the_texts_and_survives_a_cycle() -> None:
    import ssl

    from roombapy_prime.auth import _ssl_verify_reason

    a = RuntimeError("first")
    b = OSError("second")
    a.__cause__ = b
    b.__context__ = a  # a cycle
    assert _ssl_verify_reason(a) == "first; second"

    silent = ssl.SSLCertVerificationError(1, "x")
    silent.verify_message = ""
    assert _ssl_verify_reason(silent) == "x"  # an empty verify_message is no message
    assert _ssl_verify_reason(RuntimeError()) is None


# --- LoginResult and the ownership helpers, built through the constructor ----

def _login_result(robots=None, tokens=(), conflicted=(), users=None):
    from roombapy_prime.auth import CloudCredentials, LoginResult, RobotLoginEntry

    return LoginResult(
        mqtt_endpoint="mqtt.example.invalid", http_base="https://h.example.invalid",
        http_base_auth="https://a.example.invalid",
        credentials=CloudCredentials(access_key_id="a", secret_key="s", session_token="t",
                                     cognito_id="c"),
        robots={blid: RobotLoginEntry.from_json(entry) for blid, entry in (robots or {}).items()},
        connection_tokens=list(tokens), raw={"answer": 1}, deployment={}, deployments={},
        conflicted_robots=tuple(conflicted), conflicted_user_count=users,
    )


def test_primary_token_without_tokens_says_so_and_keeps_the_answer() -> None:
    with pytest.raises(AuthError) as caught:
        _login_result().primary_token()
    assert caught.value.raw_response == {"answer": 1}


def test_primary_token_is_the_first() -> None:
    from roombapy_prime.auth import ConnectionToken

    first = ConnectionToken.from_json({"client_id": "1", "iot_token": "t", "iot_signature": "s",
                                       "iot_authorizer_name": "a"})
    second = ConnectionToken.from_json({"client_id": "2", "iot_token": "t", "iot_signature": "s",
                                        "iot_authorizer_name": "a"})
    assert _login_result(tokens=[first, second]).primary_token() is first


def test_primary_blid_lists_every_robot_with_name_and_sku() -> None:
    """The ids are masked: applications log this error."""
    result = _login_result({"0123456789ABCDEF": {"name": "Kitchen", "sku": "V185"},
                            "FEDCBA9876543210": {}})
    with pytest.raises(AuthError) as caught:
        result.primary_blid()
    text = str(caught.value)
    assert "…CDEF   Kitchen  (sku V185)" in text
    assert "…3210" in text
    assert "0123456789ABCDEF" not in text and "FEDCBA9876543210" not in text
    assert "keys of `robots`" in text
    assert caught.value.raw_response == {"answer": 1}


def test_primary_blid_without_robots_names_an_ownership_conflict() -> None:
    with pytest.raises(AuthError) as caught:
        _login_result(conflicted=("0123456789ABCDEF",), users=2).primary_blid()
    assert caught.value.reason is ErrorReason.NO_ROBOTS
    assert caught.value.raw_response == {"answer": 1}
    assert "ownership conflict" in str(caught.value)


def test_primary_blid_of_one_robot() -> None:
    assert _login_result({"0123456789ABCDEF": {}}).primary_blid() == "0123456789ABCDEF"


@pytest.mark.parametrize(("conflicted", "users", "expected"), [
    ((), None, False), ((), 0, False), ((), 1, True), (("0123456789ABCDEF",), None, True),
])
def test_has_ownership_conflict(conflicted, users, expected) -> None:
    assert _login_result(conflicted=conflicted, users=users).has_ownership_conflict() is expected


@pytest.mark.parametrize(("conflicted", "users", "hint"), [
    ((), None, ""), ((), 0, ""),
    ((), 1, " -- the login reports an ownership conflict: 1 other account(s) involved. "
            "Remove the robot from the other account in the iRobot app, then add it to this one."),
    (("a", "b"), None, " -- the login reports an ownership conflict: 2 robot(s) listed as owned by "
                       "another account. Remove the robot from the other account in the iRobot "
                       "app, then add it to this one."),
])
def test_ownership_hint(conflicted, users, hint) -> None:
    from roombapy_prime.auth import _ownership_hint

    assert _ownership_hint(conflicted, users) == hint


@pytest.mark.parametrize(("value", "count"), [
    (True, None), (False, None), (-1, None), ("3", None), (2.0, None), (0, 0), (5, 5),
])
def test_conflicted_user_count(value, count) -> None:
    from roombapy_prime.auth import _parse_conflicted_user_count

    assert _parse_conflicted_user_count(value) == count


@pytest.mark.parametrize(("sku", "mode", "prefix", "product"), [
    ("V1650020", "robot_615_combo", "V1", "Roomba® 615"),
    ("v1840020", "robot_615_combo", "V1", "Roomba® 615"),
    ("V1060020", "robot_615_combo", "V1", "Roomba® 675"),
    ("V1870020", "robot_615_combo", "V1", "Roomba® 675"),
    ("V1990020", "robot_615_combo", "V1", None),
    ("Q3000020", "robot_105_vac", "Q3", "Roomba® 105"),
])
def test_prime_product_mode(sku, mode, prefix, product) -> None:
    from roombapy_prime.auth import prime_product_mode

    entry = prime_product_mode(sku)
    assert (entry.mode, entry.sku_prefix, entry.product_name) == (mode, prefix, product)


@pytest.mark.parametrize("sku", [None, "", "R980020", "ZZ"])
def test_no_prime_product_mode(sku) -> None:
    from roombapy_prime.auth import prime_product_mode

    assert prime_product_mode(sku) is None


# --- The discovery: each shape it refuses, its fallbacks, its cache ----------
#
# mutmut found the messages and the answer attached to them unpinned, and
# the endpoint fallbacks, the country fallback and the cache boundary.

def _discovery(**changes):
    disc = json.loads(json.dumps(_DISCOVERY_RESPONSE))
    for path, value in changes.items():
        target = disc
        *parents, last = path.split("__")
        for parent in parents:
            target = target[parent]
        if value is _DELETE:
            del target[last]
        else:
            target[last] = value
    return disc


_DELETE = object()


@pytest.mark.asyncio
@pytest.mark.parametrize(("changes", "named"), [
    ({"current_deployment": _DELETE}, "'current_deployment'"),
    ({"current_deployment": "other"}, "'other'"),
    ({"deployments__prod": "text"}, "not an object"),
    ({"gigya": ["x"]}, "not an object"),
    ({"gigya__api_key": ""}, "api_key"),
    ({"gigya__datacenter_domain": _DELETE}, "datacenter_domain"),
    ({"deployments__prod__httpBase": _DELETE}, "httpBase"),
    ({"deployments__prod__mqtt": _DELETE}, "mqtt"),
    ({"deployments__prod__httpBaseAuth": ""}, "httpBaseAuth"),
    ({"gigya": _DELETE}, "'US'"),
])
async def test_a_discovery_it_cannot_use_says_why_and_keeps_it(changes, named) -> None:
    disc = _discovery(**changes)
    session = _FakeSequentialSession([_FakeResp(200, json_body=disc)])
    with pytest.raises(AuthError) as caught:
        await login(session, "user@example.com", "hunter2", "US")
    assert named in str(caught.value)
    assert caught.value.raw_response == disc


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["mqttApp", "mqttAts"])
async def test_the_mqtt_endpoint_falls_back_to_the_app_and_ats_names(key) -> None:
    disc = _discovery(deployments__prod__mqtt=_DELETE, **{f"deployments__prod__{key}": f"{key}.example.invalid"})
    session = _FakeSequentialSession([
        _FakeResp(200, json_body=disc),
        _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
        _FakeResp(200, text_body=json.dumps(_IROBOT_LOGIN_RESPONSE)),
    ])
    result = await login(session, "user@example.com", "hunter2", "US")
    assert result.mqtt_endpoint == f"{key}.example.invalid"


@pytest.mark.asyncio
async def test_a_country_without_login_settings_uses_the_us_ones() -> None:
    from roombapy_prime.auth import _discovery_url

    session = _FakeSequentialSession([
        _FakeResp(200, json_body=_discovery(gigya=_DELETE)),
        _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
        _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
        _FakeResp(200, text_body=json.dumps(_IROBOT_LOGIN_RESPONSE)),
    ])
    await login(session, "user@example.com", "hunter2", "DE")
    assert [c for c in session.calls if c.startswith("GET")] == [
        f"GET {_discovery_url('DE')}", f"GET {_discovery_url('US')}"]


def test_a_robot_on_its_own_deployment_is_logged_by_its_last_four(caplog) -> None:
    result = _prefix_result("v011", deployments={"v011": {"irbtTopics": "v011-irbthbu"}})
    with caplog.at_level("INFO"):
        result.irbt_topic_prefix_for("0123456789ABCDEF")
    assert "…CDEF" in caplog.text and "0123456789ABCDEF" not in caplog.text
    assert "v011-irbthbu" in caplog.text


def test_a_robot_whose_deployment_has_the_accounts_prefix_logs_nothing(caplog) -> None:
    result = _prefix_result("v007", deployments={"v007": {"irbtTopics": "v007-irbthbu"}})
    with caplog.at_level("INFO"):
        assert result.irbt_topic_prefix_for("0123456789ABCDEF") == "v007-irbthbu"
    assert caplog.text == ""


def test_an_unlisted_deployment_warning_names_the_robots_last_four(caplog) -> None:
    result = _prefix_result("v011")
    with caplog.at_level("WARNING"):
        result.irbt_topic_prefix_for("0123456789ABCDEF")
    assert [r.levelname for r in caplog.records] == ["WARNING"]
    assert "…CDEF" in caplog.text and "0123456789ABCDEF" not in caplog.text


def test_an_entry_whose_prefix_is_empty_is_not_taken() -> None:
    result = _prefix_result("v011", deployments={"v011": {"irbtTopics": ""}})
    assert result.irbt_topic_prefix_for("0123456789ABCDEF") == "v007-irbthbu"


# --- What the two login requests send, exactly, and their refusals ----------
#
# The login depends on every field; mutmut found the addresses, headers
# and several payload values unpinned.

@pytest.mark.asyncio
async def test_the_gigya_and_irobot_requests_exactly() -> None:
    import urllib.parse

    from roombapy_prime.auth import _USER_AGENT_APP

    session = _RecordingSession([
        _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
        _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
        _FakeResp(200, text_body=json.dumps(_IROBOT_LOGIN_RESPONSE)),
    ])
    await login(session, "user@example.com", "hunter2", "US", "APP-ID")

    assert session.calls[1:] == [
        "POST https://accounts.eu1.gigya.com/accounts.login",
        "POST https://api.example.invalid/v2/login",
    ]
    gigya, irobot = session.posted
    assert gigya["headers"] == {
        "Content-Type": "application/x-www-form-urlencoded", "User-Agent": _USER_AGENT_APP}
    assert dict(urllib.parse.parse_qsl(gigya["data"])) == {
        "loginMode": "standard", "loginID": "user@example.com", "password": "hunter2",
        "include": "profile,data,emails,subscriptions,preferences,", "includeUserInfo": "true",
        "targetEnv": "mobile", "source": "showScreenSet", "sdk": "ios_swift_1.3.0",
        "sessionExpiration": "-2", "apikey": "fake-api-key",
    }
    assert irobot["headers"] == {"Content-Type": "application/json"}
    assert irobot["json"] == {
        "app_id": "APP-ID",
        "app_info": {"device_id": "APP-ID", "device_name": "python", "language": "en_US",
                     "version": "7.16.2"},
        "assume_robot_ownership": "0",
        "authorizer_params": {"devices_per_token": 5},
        "gigya": {"signature": "fake-signature", "timestamp": "1234567890", "uid": "fake-uid"},
        "multiple_authorizer_token_support": True,
        "push_info": {"platform": "APNS", "push_token": "0" * 64,
                      "supported_push_types": ["cr", "cse", "bf", "ae", "pm", "te", "dt"]},
        "skip_ownership_check": "0",
    }


def _gigya_answer(body: str) -> _FakeSequentialSession:
    return _FakeSequentialSession([
        _FakeResp(200, json_body=_DISCOVERY_RESPONSE), _FakeResp(200, text_body=body)])


@pytest.mark.asyncio
@pytest.mark.parametrize(("body", "kind", "named", "keeps"), [
    ("<html>", AuthError, "not JSON, 6 characters", False),
    ("[1]", AuthError, "a list, not an object", False),
    (json.dumps({"errorCode": 403042, "errorMessage": "Invalid LoginID"}),
     AuthCredentialsError, "Invalid LoginID", True),
    (json.dumps({"errorCode": 1}), AuthCredentialsError, "errorCode", True),
    (json.dumps({"UID": "u", "UIDSignature": "s"}), AuthError, "signatureTimestamp", True),
])
async def test_a_gigya_answer_it_cannot_use(body, kind, named, keeps) -> None:
    with pytest.raises(kind) as caught:
        await login(_gigya_answer(body), "user@example.com", "hunter2", "US")
    assert type(caught.value) is kind
    assert named in str(caught.value)
    # The answer is kept with its secrets redacted, so by its keys.
    raw = caught.value.raw_response
    assert (sorted(raw) if raw is not None else None) == (sorted(json.loads(body)) if keeps else None)


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "reason", "says"), [
    (429, ErrorReason.RATE_LIMITED, "fewer requests"),
    (503, ErrorReason.SERVER_ERROR, "problem of its own"),
    (400, ErrorReason.REQUEST_REFUSED, "refused the request itself"),
    (403, ErrorReason.REQUEST_REFUSED, "refused the request itself"),
])
@pytest.mark.parametrize("body", ["", "<html>", '{"message": "x"}'])
@pytest.mark.parametrize("step", ["gigya", "irobot"])
async def test_a_busy_login_service_is_not_a_malformed_answer(
    status, reason, says, body, step
) -> None:
    first = [_FakeResp(200, json_body=_DISCOVERY_RESPONSE)]
    if step == "irobot":
        first.append(_FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)))
    session = _FakeSequentialSession([*first, _FakeResp(status, text_body=body)])

    with pytest.raises(AuthError, match=says) as caught:
        await login(session, "user@example.com", "hunter2", "US")

    assert (type(caught.value), caught.value.reason) == (AuthError, reason)


@pytest.mark.asyncio
@pytest.mark.parametrize("step", [0, 1, 2])
@pytest.mark.parametrize(("headers", "wait"), [({"Retry-After": "30"}, 30.0), ({}, None)])
async def test_a_busy_login_service_can_say_how_long(
    step: int, headers: dict[str, str], wait: float | None
) -> None:
    answers = [_FakeResp(200, json_body=_DISCOVERY_RESPONSE),
               _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE))]
    busy = _FakeResp(429, text_body="")
    busy.headers = headers
    session = _FakeSequentialSession([*answers[:step], busy])

    with pytest.raises(AuthError) as caught:
        await login(session, "user@example.com", "hunter2", "US")

    assert (caught.value.reason, caught.value.retry_after) == (ErrorReason.RATE_LIMITED, wait)


@pytest.mark.asyncio
async def test_a_session_that_was_closed_is_an_error_of_the_library() -> None:
    session = aiohttp.ClientSession()
    await session.close()
    credentials = CloudCredentials("key", "secret", "token", "identity")

    with pytest.raises(AuthConnectionError, match="session was closed") as at_login:
        await login(session, "user@example.com", "hunter2", "US")
    with pytest.raises(RestConnectionError, match="session was closed") as at_a_call:
        await PrimeRestClient(session, "https://example.com", credentials).get_user_households()

    assert at_login.value.reason is at_a_call.value.reason is ErrorReason.NOT_CONNECTED


@pytest.mark.asyncio
async def test_a_refusal_with_such_a_status_stays_a_refusal() -> None:
    session = _FakeSequentialSession([
        _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
        _FakeResp(503, text_body=json.dumps({"errorCode": 403042, "errorMessage": "Invalid LoginID"}))])
    with pytest.raises(AuthCredentialsError):
        await login(session, "user@example.com", "hunter2", "US")


@pytest.mark.asyncio
async def test_a_gigya_answer_without_an_error_code_is_a_success() -> None:
    answer = {k: v for k, v in _GIGYA_RESPONSE.items() if k != "errorCode"}
    session = _FakeSequentialSession([
        _FakeResp(200, json_body=_DISCOVERY_RESPONSE), _FakeResp(200, text_body=json.dumps(answer)),
        _FakeResp(200, text_body=json.dumps(_IROBOT_LOGIN_RESPONSE)),
    ])
    assert (await login(session, "user@example.com", "hunter2", "US")).robots


@pytest.mark.asyncio
@pytest.mark.parametrize("body", ["<html>", "[1]"])
async def test_an_irobot_answer_that_is_no_object(body) -> None:
    session = _FakeSequentialSession([
        _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
        _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)), _FakeResp(200, text_body=body),
    ])
    with pytest.raises(AuthError):
        await login(session, "user@example.com", "hunter2", "US")


# --- The login's checks, exactly -------------------------------------------
#
# mutmut: each malformed part of the iRobot login answer raised an
# AuthError, but nothing checked which message, or that the answer was
# attached for debugging. The fallback discovery's timeout and the
# result's identity fields were unpinned too.

_BAD_IROBOT_LOGIN = {
    "tokens-not-objects": (
        _with(_IROBOT_LOGIN_RESPONSE, connection_tokens=[1]), "connection_tokens",
    ),
    "token-without-a-key": (
        _with(_IROBOT_LOGIN_RESPONSE, connection_tokens=[{"client_id": "c"}]), "'iot_token'",
    ),
    "credentials-a-list": (
        _with(_IROBOT_LOGIN_RESPONSE, credentials=["x"]), "credentials",
    ),
    "credentials-without-a-key": (
        _with(_IROBOT_LOGIN_RESPONSE, credentials__SessionToken=_DROP), "'SessionToken'",
    ),
    "robots-not-objects": (
        _with(_IROBOT_LOGIN_RESPONSE, robots={"0123456789ABCDEF": 1}), "robots",
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "named"), list(_BAD_IROBOT_LOGIN.values()), ids=list(_BAD_IROBOT_LOGIN)
)
async def test_a_malformed_login_answer_is_named_and_attached(answer: dict, named: str) -> None:
    session = _FakeSequentialSession([
        _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
        _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
        _FakeResp(200, text_body=json.dumps(answer)),
    ])

    with pytest.raises(AuthError) as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert named in str(excinfo.value)
    assert isinstance(excinfo.value.raw_response, dict)
    assert set(excinfo.value.raw_response) == set(answer)


@pytest.mark.asyncio
async def test_the_fallback_discovery_keeps_the_callers_timeout(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import roombapy_prime.auth as auth_module

    timeouts: list[float | None] = []
    real_timeout = asyncio.timeout

    def record(delay: float | None) -> Any:
        timeouts.append(delay)
        return real_timeout(delay)

    monkeypatch.setattr(auth_module.asyncio, "timeout", record)
    session = _FakeSequentialSession([
        _FakeResp(200, json_body=_DISCOVERY_WITHOUT_LOGIN),
        _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
        _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
        _FakeResp(200, text_body=json.dumps(_IROBOT_LOGIN_RESPONSE)),
    ])

    with caplog.at_level(logging.INFO, logger="roombapy_prime.auth"):
        await login(session, "user@example.com", "hunter2", "NC", request_timeout=7.5)

    assert timeouts[:2] == [7.5, 7.5]


@pytest.mark.asyncio
async def test_the_result_carries_the_deployments_address_and_the_gigya_uid() -> None:
    result = await login(_full_success_session(), "user@example.com", "hunter2", "US")

    assert result.http_base == _DISCOVERY_RESPONSE["deployments"]["prod"]["httpBase"]
    assert result.gigya.uid == _GIGYA_RESPONSE["UID"]


@pytest.mark.asyncio
async def test_deployments_that_are_a_list_leave_the_others_empty() -> None:
    discovery = _with(
        _DISCOVERY_RESPONSE,
        deployments=[_DISCOVERY_RESPONSE["deployments"]["prod"]],
        current_deployment=0,
    )
    session = _FakeSequentialSession([
        _FakeResp(200, json_body=discovery),
        _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
        _FakeResp(200, text_body=json.dumps(_IROBOT_LOGIN_RESPONSE)),
    ])

    result = await login(session, "user@example.com", "hunter2", "US")

    assert result.deployments == {}


@pytest.mark.asyncio
async def test_the_login_line_names_an_ownership_conflict(
    caplog: pytest.LogCaptureFixture,
) -> None:
    answer = _with(
        _IROBOT_LOGIN_RESPONSE,
        conflicted_robots=["0123456789ABCDEF", "FEDCBA9876543210"],
        conflicted_user_count=1,
    )
    session = _FakeSequentialSession([
        _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
        _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
        _FakeResp(200, text_body=json.dumps(answer)),
    ])

    with caplog.at_level(logging.INFO, logger="roombapy_prime.auth"):
        await login(session, "user@example.com", "hunter2", "US")

    assert "ownership conflict" in caplog.records[-1].getMessage()


_REFUSALS = {
    "rate-limited": (
        {"errorCode": "x", "errorMessage": "No mqtt slot available"},
        AuthRateLimitedError, "Close the iRobot app",
    ),
    "refused": (
        {"errorCode": "x", "errorMessage": "Unknown user"}, AuthCredentialsError, "Unknown user",
    ),
    "refused-without-words": ({"errorCode": "x"}, AuthCredentialsError, "errorCode"),
}


@pytest.mark.asyncio
@pytest.mark.parametrize(("answer", "kind", "named"), list(_REFUSALS.values()), ids=list(_REFUSALS))
async def test_a_refused_irobot_login_says_why_and_keeps_the_answer(
    answer: dict, kind: type, named: str
) -> None:
    session = _FakeSequentialSession([
        _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
        _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
        _FakeResp(200, text_body=json.dumps(answer)),
    ])

    with pytest.raises(kind) as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert type(excinfo.value) is kind
    assert named in str(excinfo.value)
    assert excinfo.value.raw_response == answer


@pytest.mark.asyncio
async def test_a_gigya_lockout_keeps_gigyas_answer() -> None:
    answer = {"errorCode": 403041, "errorMessage": "Account temporarily locked out"}
    session = _FakeSequentialSession([
        _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
        _FakeResp(200, text_body=json.dumps(answer)),
    ])

    with pytest.raises(AuthCredentialsError) as excinfo:
        await login(session, "user@example.com", "hunter2", "US")

    assert excinfo.value.raw_response == answer


class _BrokenJson(_FakeResp):
    def __init__(self, error: BaseException) -> None:
        super().__init__(200)
        self._error = error

    async def json(self) -> Any:
        raise self._error


@pytest.mark.asyncio
async def test_a_discovery_that_is_not_an_object_says_what_it_was() -> None:
    from unittest.mock import MagicMock

    import aiohttp

    cases = [
        (_BrokenJson(aiohttp.ContentTypeError(MagicMock(), (), message="text/html")), "text/html", None),
        (_BrokenJson(json.JSONDecodeError("x", "doc", 0)), "JSON", None),
        (_FakeResp(200, json_body=["prod"]), "list", ["prod"]),  # type: ignore[arg-type]
    ]
    for response, named, raw in cases:
        with pytest.raises(AuthError) as excinfo:
            await login(_FakeSequentialSession([response]), "user@example.com", "hunter2", "US")
        assert named in str(excinfo.value)
        assert excinfo.value.raw_response == raw


def test_credentials_keep_each_of_their_four_parts() -> None:
    from roombapy_prime.auth import CloudCredentials

    creds = CloudCredentials.from_json(
        {"AccessKeyId": "a", "SecretKey": "s", "SessionToken": "t", "CognitoId": "c"}
    )

    assert (creds.access_key_id, creds.secret_key, creds.session_token, creds.cognito_id) == (
        "a", "s", "t", "c",
    )


def _login_with(**changes: Any) -> _RecordingSession:
    answer = {**_IROBOT_LOGIN_RESPONSE, **changes}
    return _RecordingSession([
        _FakeResp(200, json_body=_DISCOVERY_RESPONSE),
        _FakeResp(200, text_body=json.dumps(_GIGYA_RESPONSE)),
        _FakeResp(200, text_body=json.dumps(answer)),
    ])


_TOKEN = {"client_id": "c", "iot_token": "t", "iot_signature": "s", "iot_authorizer_name": "a"}


@pytest.mark.parametrize("changes", [
    {"credentials": {"CognitoId": 5, "AccessKeyId": "a", "SecretKey": "s", "SessionToken": "t"}},
    {"connection_tokens": [{**_TOKEN, "client_id": None}]},
], ids=["cognito id", "client id"])
@pytest.mark.asyncio
async def test_a_login_answer_of_the_wrong_kind_is_an_auth_error(changes) -> None:
    with pytest.raises(AuthError, match="is not a text"):
        await login(_login_with(**changes), "user@example.com", "pw", "US")


@pytest.mark.parametrize("expires", ["soon", True, [1], float("inf")])
@pytest.mark.asyncio
async def test_an_unreadable_expiry_is_unknown(expires) -> None:
    result = await login(
        _login_with(connection_tokens=[{**_TOKEN, "expires": expires, "devices": 5}]),
        "user@example.com", "pw", "US",
    )
    token = result.connection_tokens[0]
    assert token.seconds_until_expiry() is None and token.devices == []


@pytest.mark.asyncio
async def test_the_password_does_not_follow_a_redirect() -> None:
    session = _login_with()
    await login(session, "user@example.com", "pw", "US")
    assert [sent["allow_redirects"] for sent in session.posted] == [False, False]


def test_openssl_3_spells_self_signed_with_a_hyphen() -> None:
    import ssl

    from roombapy_prime.auth import _ssl_diagnosis

    error = ssl.SSLCertVerificationError(1, "certificate verify failed")
    error.verify_message = "self-signed certificate in certificate chain"
    reason, _ = _ssl_diagnosis(error)
    assert reason is ErrorReason.SSL_LOCAL_TRUST_STORE
