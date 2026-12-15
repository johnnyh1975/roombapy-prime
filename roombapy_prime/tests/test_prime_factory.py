"""Smoke test for roombapy_prime.prime_factory.PrimeFactory.

Monkeypatches auth.login() (no real network) to confirm the factory
wires blid, mqtt endpoint and http_base through to the right places --
not the login/network behaviour itself, which is out of scope here
(login() needs a real or heavily mocked aiohttp session, see
test_auth.py's docstring for why that's not covered at the unit level).
"""
from __future__ import annotations

import pytest

from roombapy_prime import prime_factory
from roombapy_prime.auth import CloudCredentials, ConnectionToken, LoginResult


def _fake_login_result() -> LoginResult:
    token = ConnectionToken(
        client_id="c1", iot_token="t", iot_signature="s",
        iot_authorizer_name="a", expires=123, devices=["BLID123"],
    )
    creds = CloudCredentials(
        access_key_id="ak", secret_key="sk", session_token="st", cognito_id="us-east-1:0",
    )
    return LoginResult(
        mqtt_endpoint="mqtt.example.invalid",
        http_base="https://http-base.example.invalid",
        http_base_auth="https://http-base-auth.example.invalid",
        credentials=creds,
        robots={"BLID123": {"sku": "i755640"}},
        connection_tokens=[token],
        raw={},
        irbt_topic_prefix="irbt-fake-prefix",
    )


@pytest.mark.asyncio
async def test_create_prime_robot_wires_blid_and_endpoints(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_login(session, username, password, country_code, app_id="roombapy-prime", **_kw):
        return _fake_login_result()

    monkeypatch.setattr(prime_factory, "login", fake_login)

    robot = await prime_factory.build_prime_robot(
        session=object(),  # never touched, since login() is monkeypatched
        username="user@example.invalid",
        password="hunter2",
        country_code="DE",
    )

    assert robot.blid == "BLID123"
    assert robot._mqtt._blid == "BLID123"
    assert robot._mqtt._endpoint == "mqtt.example.invalid"
    assert robot._rest._http_base_auth == "https://http-base-auth.example.invalid"
    assert robot._rest._credentials.access_key_id == "ak"
    assert robot._irbt_topic_prefix == "irbt-fake-prefix"


@pytest.mark.asyncio
async def test_create_prime_robot_respects_explicit_blid(monkeypatch: pytest.MonkeyPatch) -> None:
    """If the account has multiple robots, an explicit blid should win
    over primary_blid()'s "first in dict" default."""

    async def fake_login(session, username, password, country_code, app_id="roombapy-prime", **_kw):
        result = _fake_login_result()
        result.robots["OTHER_BLID"] = {"sku": "i755840"}
        return result

    monkeypatch.setattr(prime_factory, "login", fake_login)

    robot = await prime_factory.build_prime_robot(
        session=object(),
        username="user@example.invalid",
        password="hunter2",
        country_code="DE",
        blid="OTHER_BLID",
    )

    assert robot.blid == "OTHER_BLID"


@pytest.mark.asyncio
async def test_create_prime_robot_accepts_pre_fetched_login_result(monkeypatch: pytest.MonkeyPatch) -> None:
    """NEW (this session, prompted by a real "onboarding is slow" field
    report): passing an already-obtained LoginResult skips the internal
    login() call entirely -- this is the mechanism ha_roomba_plus's own
    short-lived cache uses to avoid a fully redundant second Gigya+
    iRobot login chain during the very first setup right after config
    flow. login() must NOT be called at all in this path."""
    login_call_count = 0

    async def fake_login(session, username, password, country_code, app_id="roombapy-prime", **_kw):
        nonlocal login_call_count
        login_call_count += 1
        return _fake_login_result()

    monkeypatch.setattr(prime_factory, "login", fake_login)

    pre_fetched = _fake_login_result()
    robot = await prime_factory.build_prime_robot(
        session=object(),
        username="user@example.invalid",
        password="hunter2",
        country_code="DE",
        login_result=pre_fetched,
    )

    assert login_call_count == 0, "login() should never be called when login_result is provided"
    assert robot.blid == "BLID123"
    assert robot._mqtt._endpoint == "mqtt.example.invalid"


@pytest.mark.asyncio
async def test_create_prime_robot_still_logs_in_when_login_result_not_given(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every existing caller (login_result left as the None default)
    must see no behaviour change -- a fresh login() call still
    happens, exactly as before this parameter existed."""
    login_call_count = 0

    async def fake_login(session, username, password, country_code, app_id="roombapy-prime", **_kw):
        nonlocal login_call_count
        login_call_count += 1
        return _fake_login_result()

    monkeypatch.setattr(prime_factory, "login", fake_login)

    robot = await prime_factory.build_prime_robot(
        session=object(), username="u", password="p", country_code="DE",
    )

    assert login_call_count == 1
    assert robot.blid == "BLID123"


@pytest.mark.asyncio
async def test_create_prime_robot_default_has_no_relogin(monkeypatch: pytest.MonkeyPatch) -> None:
    """auto_refresh defaults to False -- existing callers of this
    factory method see no behaviour change."""

    async def fake_login(session, username, password, country_code, app_id="roombapy-prime", **_kw):
        return _fake_login_result()

    monkeypatch.setattr(prime_factory, "login", fake_login)

    robot = await prime_factory.build_prime_robot(
        session=object(), username="u", password="p", country_code="DE",
    )

    assert robot._relogin is None


@pytest.mark.asyncio
async def test_create_prime_robot_auto_refresh_wires_relogin_closure(monkeypatch: pytest.MonkeyPatch) -> None:
    login_call_count = 0

    async def fake_login(session, username, password, country_code, app_id="roombapy-prime", **_kw):
        nonlocal login_call_count
        login_call_count += 1
        return _fake_login_result()

    monkeypatch.setattr(prime_factory, "login", fake_login)

    robot = await prime_factory.build_prime_robot(
        session=object(), username="u", password="p", country_code="DE",
        auto_refresh=True,
    )

    assert login_call_count == 1  # only the initial login so far
    assert robot._relogin is not None

    # calling relogin() re-runs the full login flow (re-using the same
    # closed-over credentials) rather than doing anything token-specific
    second_result = await robot._relogin()
    assert login_call_count == 2
    assert isinstance(second_result, LoginResult)


@pytest.mark.asyncio
async def test_the_robot_publishes_under_its_own_deployment() -> None:
    """0.8.3, @ecovictor75: the robot was on v011, discovery said v007,
    and commands under v007 were acknowledged and ignored."""
    from dataclasses import replace

    from roombapy_prime.auth import RobotLoginEntry

    moved = replace(
        _fake_login_result(),
        robots={"BLID123": RobotLoginEntry.from_json({"svcDeplId": "v011"})},
        irbt_topic_prefix="v007-irbthbu",
        deployments={"v011": {"irbtTopics": "v011-irbthbu"}},
    )
    robot = await prime_factory.build_prime_robot(
        session=object(), username="user@example.invalid", password="hunter2",
        country_code="FR", login_result=moved,
    )
    assert robot._irbt_topic_prefix == "v011-irbthbu"
    # 0.8.3: and it knows its deployment, for the diagnostics.
    assert robot.svc_deployment_id == "v011"


@pytest.mark.filterwarnings("ignore:PrimeRobot.*:DeprecationWarning")
@pytest.mark.asyncio
async def test_standalone_rest_renewal_exposes_prefix_signal(monkeypatch, deployment_login):
    from unittest.mock import AsyncMock
    from roombapy_prime.tests.test_account import _Session
    blid = '0123456789ABCDEF'
    before = deployment_login({blid: 'v007'}, token='old')
    after = deployment_login({blid: 'v011'})
    session = _Session(expired={'old'})
    authenticate = AsyncMock(return_value=after)
    monkeypatch.setattr(prime_factory, 'login', authenticate)
    robot = await prime_factory.build_prime_robot(
        session, 'user@example.com', 'synthetic', 'DE', blid,
        login_result=before, auto_refresh=True)
    await robot.get_robot_parts()
    assert robot.topic_prefix_changed is True
    assert robot._irbt_topic_prefix == 'v007-irbthbu'
    assert robot._mqtt._client is None
    authenticate.assert_awaited_once()


@pytest.mark.asyncio
async def test_app_id_and_request_timeout_reach_the_logins_and_the_rest_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """0.9.6: neither reached them. A CloudAccount with request_timeout=10
    gave its Prime robots REST requests with the 30 s default, and a
    robot's own relogin used the default app id."""
    calls: list[tuple[str, float | None]] = []

    async def fake_login(session, username, password, country_code, app_id="?", *, request_timeout=None):
        calls.append((app_id, request_timeout))
        return _fake_login_result()

    monkeypatch.setattr(prime_factory, "login", fake_login)

    robot = await prime_factory.build_prime_robot(
        session=object(), username="user@example.invalid", password="hunter2",
        country_code="DE", auto_refresh=True, app_id="IOS-APP", request_timeout=10.0,
    )
    await robot._relogin()

    assert calls == [("IOS-APP", 10.0), ("IOS-APP", 10.0)]
    assert robot._rest._request_timeout == 10.0


@pytest.mark.asyncio
async def test_the_old_entry_point_warns_and_still_works(monkeypatch: pytest.MonkeyPatch) -> None:
    """1.0: deprecated, not removed. Two robots built here evict each
    other; CloudAccount shares one login and one connection."""
    async def fake_login(session, username, password, country_code, app_id="roombapy-prime", **_kw):
        return _fake_login_result()

    monkeypatch.setattr(prime_factory, "login", fake_login)

    with pytest.warns(DeprecationWarning, match="CloudAccount.login"):
        robot = await prime_factory.PrimeFactory.create_prime_robot(
            session=object(), username="user@example.invalid", password="hunter2", country_code="DE",
        )
    assert robot.blid == "BLID123"


@pytest.mark.asyncio
async def test_the_deprecated_factory_passes_everything_on_and_says_what_instead(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # mutmut: the positional arguments and the warning's subject were
    # unpinned.
    seen = []

    async def build(*args, **kwargs):
        seen.append((args, kwargs))
        return "robot"

    monkeypatch.setattr(prime_factory, "build_prime_robot", build)
    with pytest.warns(DeprecationWarning, match=(
        r"^PrimeFactory\.create_prime_robot\(\) is deprecated since roombapy-prime 1\.0; "
        r"use CloudAccount\.login\(\) and account\.prime_robot\(\)"
    )):
        got = await prime_factory.PrimeFactory.create_prime_robot("s", "u", blid="B")
    assert got == "robot"
    assert seen == [(("s", "u"), {"blid": "B"})]


@pytest.mark.asyncio
async def test_every_login_gets_the_callers_account_and_the_robot_its_own_token_and_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """mutmut: the login's arguments, the second robot's token and id and
    the relogin handed to the REST client were unpinned."""
    from roombapy_prime.auth import RobotLoginEntry

    first, second = "0123456789ABCDE1", "0123456789ABCDE2"
    tokens = [
        ConnectionToken(client_id=f"c{n}", iot_token=f"t{n}", iot_signature="s",
                        iot_authorizer_name="a", expires=None, devices=[blid])
        for n, blid in enumerate((first, second))
    ]
    result = LoginResult(
        mqtt_endpoint="mqtt.example.invalid",
        http_base="https://http-base.example.invalid",
        http_base_auth="https://http-base-auth.example.invalid",
        credentials=CloudCredentials(
            access_key_id="ak", secret_key="sk", session_token="st", cognito_id="us-east-1:0",
        ),
        robots={first: RobotLoginEntry(robot_id="id-1"), second: RobotLoginEntry(robot_id="id-2")},
        connection_tokens=tokens,
        raw={},
        irbt_topic_prefix="irbt",
    )
    calls: list[tuple] = []
    session = object()

    async def fake_login(*args, **kwargs):
        calls.append((args, kwargs))
        return result

    monkeypatch.setattr(prime_factory, "login", fake_login)

    robot = await prime_factory.build_prime_robot(
        session, "user@example.com", "hunter2", "DE", second,
        auto_refresh=True, app_id="APP", request_timeout=9.0,
    )
    await robot._rest._relogin()

    expected = ((session, "user@example.com", "hunter2", "DE", "APP"), {"request_timeout": 9.0})
    assert calls == [expected, expected]
    assert robot._mqtt._token is tokens[1]
    assert robot.robot_id == "id-2"
