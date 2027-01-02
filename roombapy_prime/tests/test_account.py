"""CloudAccount: one login per account, the right client per robot, and
one relogin however many clients notice a 403 at once."""
from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from aiomqtt.exceptions import MqttConnectError
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode

from roombapy_prime import CloudErrorReason, NotSupportedError, ShadowError, UnknownRobotError
from roombapy_prime import account as account_module
from roombapy_prime._mqtt_connection import MqttConnection
from roombapy_prime.account import CLASSIC, PRIME, CloudAccount
from roombapy_prime.auth import (
    AuthCredentialsError,
    CloudCredentials,
    ConnectionToken,
    LoginResult,
    RobotLoginEntry,
)
from roombapy_prime.mqtt_client import PrimeMqttClient
from roombapy_prime.rest_client import ClassicRestClient, PrimeRestClient, RestClientError

_CLASSIC_BLID = "CLASSIC1"
_PRIME_BLID = "PRIME1"
_UNKNOWN_BLID = "UNKNOWN1"


def _login_result(token: str = "t1") -> LoginResult:
    return LoginResult(
        mqtt_endpoint="mqtt.example.invalid",
        http_base="https://base.example.invalid",
        http_base_auth="https://auth.example.invalid",
        credentials=CloudCredentials(
            access_key_id="A", secret_key="S", session_token=token, cognito_id="us-east-1:0",
        ),
        robots={
            _CLASSIC_BLID: RobotLoginEntry(sku="i355640"),
            _PRIME_BLID: RobotLoginEntry(sku="W155020"),
            _UNKNOWN_BLID: RobotLoginEntry(sku="Z000000"),
        },
        connection_tokens=[ConnectionToken(
            client_id="app-client", iot_token="tok", iot_signature="sig",
            iot_authorizer_name="auth", expires=None,
            devices=[_CLASSIC_BLID, _PRIME_BLID, _UNKNOWN_BLID],
        )],
        raw={},
    )


def _account(login_result: LoginResult | None = None, session=None) -> CloudAccount:
    return CloudAccount(
        session, "user", "secret", "DE", login_result or _login_result(), app_id="IOS-APP",
    )


class _Response:
    def __init__(self, status: int, body: str) -> None:
        self.status = status
        self._body = body
        self.url = ""

    async def text(self) -> str:
        return self._body

    async def __aenter__(self) -> _Response:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


class _Session:
    """Answers 403 to any request signed with a token in `expired`."""

    def __init__(self, expired: set[str]) -> None:
        self.expired = expired
        self.tokens_seen: list[str] = []

    def get(self, url, params=None, headers=None, data=None, allow_redirects=True) -> _Response:
        token = headers["x-amz-security-token"]
        self.tokens_seen.append(token)
        if token in self.expired:
            return _Response(403, "{}")
        return _Response(200, json.dumps({"robot_id": "X", "num_parts": 0, "parts": []}))


@pytest.mark.asyncio
async def test_login_logs_in_once_with_the_app_id() -> None:
    fake_login = AsyncMock(return_value=_login_result())
    with patch.object(account_module, "login", fake_login):
        account = await CloudAccount.login(None, "user", "secret", "DE", app_id="IOS-APP")

    fake_login.assert_awaited_once_with(
        None, "user", "secret", "DE", app_id="IOS-APP", request_timeout=30.0
    )
    assert account.app_id == "IOS-APP"
    assert set(account.robots) == {_CLASSIC_BLID, _PRIME_BLID, _UNKNOWN_BLID}


def test_generation_has_three_answers_and_refuses_a_foreign_blid() -> None:
    account = _account()

    assert account.generation(_CLASSIC_BLID) == CLASSIC
    assert account.generation(_PRIME_BLID) == PRIME
    assert account.generation(_UNKNOWN_BLID) is None
    with pytest.raises(UnknownRobotError) as caught:
        account.generation("NOT-ON-THIS-ACCOUNT")
    assert caught.value.reason is CloudErrorReason.ROBOT_UNKNOWN
    assert str(caught.value) == "…OUNT is not a robot on this account"


def test_rest_hands_out_the_generations_client_and_never_guesses() -> None:
    account = _account()

    classic = account.rest(_CLASSIC_BLID)
    prime = account.rest(_PRIME_BLID)

    assert type(classic) is ClassicRestClient
    assert type(prime) is PrimeRestClient
    assert classic.app_id == "IOS-APP"
    with pytest.raises(ValueError, match="neither SKU table"):
        account.rest(_UNKNOWN_BLID)


@pytest.mark.asyncio
async def test_prime_robot_reuses_the_login_and_refuses_a_classic_robot() -> None:
    account = _account()
    with patch.object(account_module, "login", AsyncMock()) as login:
        robot = await account.prime_robot(_PRIME_BLID, auto_refresh=True)
        with pytest.raises(ValueError, match="Classic"):
            await account.prime_robot(_CLASSIC_BLID)
        login.assert_not_awaited()

        login.return_value = account.login_result
        assert robot._session.relogin is not None
        await robot._session.relogin()
        # The account's login with its app id and timeout, not one of the robot's own.
        assert login.await_args.kwargs["app_id"] == "IOS-APP"
        assert login.await_args.kwargs["request_timeout"] == account.request_timeout
    assert robot._rest._request_timeout == account.request_timeout
    assert (robot.name, robot.on_account) == (_PRIME_BLID, True)


@pytest.mark.asyncio
async def test_a_classic_robot_is_built_when_the_caller_allows_it() -> None:
    """An Essential that is set up over the cloud, where it worked."""
    robot = await _account().prime_robot(_CLASSIC_BLID, allow_classic=True)

    assert (robot.blid, robot._from_classic) == (_CLASSIC_BLID, True)
    assert str(robot.kind).startswith("classic")
    with pytest.raises(NotSupportedError, match="classic_rest"):
        await robot.list_rooms()


@pytest.mark.asyncio
async def test_a_403_relogs_through_the_account_once() -> None:
    session = _Session(expired={"t1"})
    account = _account(session=session)
    classic = account.classic_rest()
    fresh = _login_result("t2")
    fake_login = AsyncMock(return_value=fresh)

    with patch.object(account_module, "login", fake_login):
        await classic.get_robot_parts_raw(_CLASSIC_BLID)

    fake_login.assert_awaited_once_with(
        session, "user", "secret", "DE", app_id="IOS-APP", request_timeout=30.0
    )
    assert account.login_result is fresh
    assert session.tokens_seen == ["t1", "t2"]


@pytest.mark.asyncio
async def test_a_client_with_replaced_credentials_takes_the_new_ones_without_a_login() -> None:
    """The case that would otherwise cost one session per client."""
    session = _Session(expired={"t1"})
    account = _account(session=session)
    first, second = account.classic_rest(), account.prime_rest()
    fake_login = AsyncMock(return_value=_login_result("t2"))

    with patch.object(account_module, "login", fake_login):
        await first.get_robot_parts_raw(_CLASSIC_BLID)
        await second.get_robot_parts_raw(_PRIME_BLID)

    assert fake_login.await_count == 1
    assert session.tokens_seen == ["t1", "t2", "t1", "t2"]


@pytest.mark.asyncio
async def test_a_403_that_stays_costs_one_login_and_not_one_per_call(monkeypatch) -> None:
    now = [1000.0]
    monkeypatch.setattr(account_module.time, "monotonic", lambda: now[0])
    account = _account(session=_Session(expired={"t1", "t2", "t3"}))
    client = account.classic_rest()
    logins = iter([_login_result("t2"), _login_result("t3")])
    fake_login = AsyncMock(side_effect=lambda *_a, **_k: next(logins))
    with patch.object(account_module, "login", fake_login):
        for _ in range(3):
            with pytest.raises(RestClientError):
                await client.get_robot_parts_raw(_CLASSIC_BLID)
        assert fake_login.await_count == 1
        now[0] += account.REFUSAL_REUSE_SECONDS
        with pytest.raises(RestClientError):
            await client.get_robot_parts_raw(_CLASSIC_BLID)
    assert fake_login.await_count == 2


@pytest.mark.asyncio
async def test_a_token_for_a_robot_of_another_account_is_refused() -> None:
    """It would be the first token, which does not cover the robot."""
    with pytest.raises(UnknownRobotError):
        await _account().ensure_mqtt_token("NOT-ON-THIS-ACCOUNT")


@pytest.mark.asyncio
async def test_clients_that_hit_403_together_share_one_login() -> None:
    session = _Session(expired={"t1"})
    account = _account(session=session)
    clients = [account.classic_rest(), account.prime_rest(), account.classic_rest()]

    async def slow_login(*_a, **_k):
        await asyncio.sleep(0.01)
        return _login_result("t2")

    fake_login = AsyncMock(side_effect=slow_login)
    with patch.object(account_module, "login", fake_login):
        await asyncio.gather(*(c.get_robot_parts_raw(_CLASSIC_BLID) for c in clients))

    assert fake_login.await_count == 1


@pytest.mark.asyncio
async def test_an_explicit_relogin_always_logs_in() -> None:
    account = _account()
    fresh = _login_result("t2")
    with patch.object(account_module, "login", AsyncMock(return_value=fresh)):
        assert await account.relogin() is fresh
    assert account.login_result is fresh


@pytest.mark.asyncio
async def test_the_request_timeout_reaches_every_login_and_every_client() -> None:
    fake_login = AsyncMock(return_value=_login_result())
    with patch.object(account_module, "login", fake_login):
        account = await CloudAccount.login(None, "u", "p", "DE", request_timeout=7.5)
        await account.relogin()

    assert [c.kwargs["request_timeout"] for c in fake_login.await_args_list] == [7.5, 7.5]
    assert account.classic_rest()._request_timeout == 7.5
    assert account.prime_rest()._request_timeout == 7.5


# --- one login for every Prime robot (0.5.0b2) -------------------------------


def _prime_login(token: str, expires_in: float | None, blids=(_PRIME_BLID, "PRIME2")) -> LoginResult:
    import time as _time

    from roombapy_prime.auth import ConnectionToken

    result = _login_result(token)
    return LoginResult(
        mqtt_endpoint=result.mqtt_endpoint,
        http_base=result.http_base,
        http_base_auth=result.http_base_auth,
        credentials=result.credentials,
        robots={**result.robots, "PRIME2": RobotLoginEntry(sku="W155020")},
        connection_tokens=[
            ConnectionToken(
                client_id=f"cid-{blid}", iot_token=token, iot_signature="s",
                iot_authorizer_name="a",
                expires=None if expires_in is None else int(_time.time() + expires_in),
                devices=[blid],
            )
            for blid in blids
        ],
        raw={},
    )


class TestOneLoginForEveryPrimeRobot:
    """b1 of ha_roomba_plus 4.3 promised it: Prime robots renew their MQTT
    token through the account's login. Until 0.5.0b2 every robot had a
    relogin of its own, so three robots from one login logged in three
    times when their tokens ran out together."""

    @pytest.mark.asyncio
    async def test_two_robots_due_together_log_in_once(self) -> None:
        account = _account(_prime_login("old", expires_in=60))
        first = await account.prime_robot(_PRIME_BLID, auto_refresh=True)
        second = await account.prime_robot("PRIME2", auto_refresh=True)
        fresh = _prime_login("new", expires_in=3600)
        fake_login = AsyncMock(return_value=fresh)

        with patch.object(account_module, "login", fake_login):
            got = await asyncio.gather(first._session.relogin(), second._session.relogin())

        fake_login.assert_awaited_once()
        assert got[0] is fresh and got[1] is fresh
        assert account.login_result is fresh

    @pytest.mark.asyncio
    async def test_a_robot_takes_a_fresh_login_another_made(self) -> None:
        account = _account(_prime_login("fresh", expires_in=3600))
        robot = await account.prime_robot(_PRIME_BLID, auto_refresh=True)
        fake_login = AsyncMock()

        with patch.object(account_module, "login", fake_login):
            got = await robot._session.relogin()

        fake_login.assert_not_awaited()
        assert got is account.login_result

    @pytest.mark.asyncio
    async def test_a_token_without_expiry_logs_in(self) -> None:
        """Nothing says it is fresh, and the robot only asks when it
        believes its token is due."""
        account = _account(_prime_login("t", expires_in=None))
        robot = await account.prime_robot(_PRIME_BLID, auto_refresh=True)
        fresh = _prime_login("new", expires_in=3600)

        with patch.object(account_module, "login", AsyncMock(return_value=fresh)):
            assert await robot._session.relogin() is fresh

    @pytest.mark.asyncio
    async def test_the_robots_rest_client_relogs_through_the_account(self) -> None:
        account = _account(_prime_login("t1", expires_in=3600))
        robot = await account.prime_robot(_PRIME_BLID, auto_refresh=True)
        fresh = _prime_login("t2", expires_in=3600)
        fake_login = AsyncMock(return_value=fresh)

        with patch.object(account_module, "login", fake_login):
            await robot._rest._relogin()

        fake_login.assert_awaited_once()
        assert account.login_result is fresh

    @pytest.mark.asyncio
    async def test_without_auto_refresh_there_is_no_relogin(self) -> None:
        account = _account(_prime_login("t", expires_in=3600))
        robot = await account.prime_robot(_PRIME_BLID)

        assert robot._session.relogin is None

    @pytest.mark.asyncio
    async def test_a_failed_login_answers_for_half_a_minute(self) -> None:
        """Against a locked account every attempt extends the lock."""
        from roombapy_prime.auth import AuthRateLimitedError

        account = _account(_prime_login("old", expires_in=60))
        robot = await account.prime_robot(_PRIME_BLID, auto_refresh=True)
        fake_login = AsyncMock(side_effect=AuthRateLimitedError("locked"))

        with patch.object(account_module, "login", fake_login):
            for _ in range(3):
                with pytest.raises(AuthRateLimitedError):
                    await robot._session.relogin()

        fake_login.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_after_half_a_minute_it_tries_again(self) -> None:
        from roombapy_prime.auth import AuthRateLimitedError

        account = _account(_prime_login("old", expires_in=60))
        robot = await account.prime_robot(_PRIME_BLID, auto_refresh=True)
        fresh = _prime_login("new", expires_in=3600)

        with patch.object(account_module, "login", AsyncMock(side_effect=AuthRateLimitedError("x"))):
            with pytest.raises(AuthRateLimitedError):
                await robot._session.relogin()
        account._failure = (account._failure[0] - 31, account._failure[1])
        with patch.object(account_module, "login", AsyncMock(return_value=fresh)):
            assert await robot._session.relogin() is fresh


    @pytest.mark.asyncio
    @pytest.mark.parametrize("reason", [CloudErrorReason.ACCOUNT_LOCKED, CloudErrorReason.CREDENTIALS_REJECTED])
    async def test_a_refused_login_is_not_tried_again_for_a_quarter_of_an_hour(self, reason) -> None:
        """A robot with auto_refresh asks every minute; each attempt counts
        towards the lock of the account."""
        account = _account(_prime_login("old", expires_in=60))
        robot = await account.prime_robot(_PRIME_BLID, auto_refresh=True)
        refused = AuthCredentialsError("refused", reason=reason)
        fake_login = AsyncMock(side_effect=refused)
        clock = MagicMock(return_value=1000.0)

        with patch.object(account_module, "login", fake_login), \
                patch.object(account_module.time, "monotonic", clock):
            for minute in range(15):
                clock.return_value = 1000.0 + 60 * minute
                with pytest.raises(AuthCredentialsError) as caught:
                    await robot._session.relogin()
                assert str(caught.value) == str(refused)
                assert caught.value.reason is refused.reason
            assert fake_login.await_count == 1

            # Somebody who asks on purpose is not held back.
            with pytest.raises(AuthCredentialsError):
                await account.relogin()
            assert fake_login.await_count == 2

            clock.return_value += 15 * 60 + 1
            with pytest.raises(AuthCredentialsError):
                await robot._session.relogin()
            assert fake_login.await_count == 3


@pytest.mark.asyncio
async def test_associated_robots_needs_no_robot_and_relogs_through_the_account() -> None:
    """0.7.1: the account-level call works on a login that listed no
    robot -- the very case it exists for -- and a 403 relogs once."""
    empty = LoginResult(
        mqtt_endpoint="mqtt.example.invalid",
        http_base="https://base.example.invalid",
        http_base_auth="https://auth.example.invalid",
        credentials=CloudCredentials(
            access_key_id="A", secret_key="S", session_token="t1", cognito_id="us-east-1:0",
        ),
        robots={}, connection_tokens=[], raw={},
    )
    session = _Session(expired={"t1"})
    account = _account(empty, session=session)
    fake_login = AsyncMock(return_value=_login_result("t2"))

    with patch.object(account_module, "login", fake_login):
        data = await account.get_associated_robots_raw()

    assert data == {"robot_id": "X", "num_parts": 0, "parts": []}
    assert session.tokens_seen == ["t1", "t2"]
    fake_login.assert_awaited_once()


def test_robots_of_one_token_share_one_connection_also_after_a_new_client_id() -> None:
    """#91: one connection per token. A login that brought a new client
    id must not give a robot added after it a second connection."""
    account = _account()
    first = account._connection_for(_PRIME_BLID)
    assert account._connection_for(_PRIME_BLID) is first
    assert account._connection_for(_UNKNOWN_BLID) is first

    renewed = _login_result("t2")
    renewed.connection_tokens[0] = ConnectionToken(
        client_id="app-client-2", iot_token="tok2", iot_signature="sig",
        iot_authorizer_name="auth", expires=None, devices=[_PRIME_BLID, _UNKNOWN_BLID],
    )
    account._login_result = renewed
    assert account._connection_for(_UNKNOWN_BLID) is first

    other = _login_result("t3")
    other.connection_tokens[0] = ConnectionToken(
        client_id="elsewhere", iot_token="tok3", iot_signature="sig",
        iot_authorizer_name="auth", expires=None, devices=["0000000000000001"],
    )
    account._login_result = other
    assert account._connection_for("0000000000000001") is not first


@pytest.mark.asyncio
async def test_login_signals_changed_companions_without_blocking_construction(deployment_login):
    a, b = '0123456789ABCDEF', 'FEDCBA9876543210'
    account = _account(deployment_login({a: 'v007', b: 'v007'}, token='old'))
    first, second = await account.prime_robot(a), await account.prime_robot(b)
    calls = []
    second.set_topic_prefix_changed_callback(lambda: calls.append('B'))
    await first._session.share.lock.acquire()  # represents existing persistent recovery
    try:
        third = await asyncio.wait_for(account.prime_robot(b), .5)
        with patch.object(account_module, 'login', AsyncMock(return_value=deployment_login({a: 'v007', b: 'v011'}))):
            await account.relogin()
        assert first.topic_prefix_changed is False
        assert second.topic_prefix_changed is third.topic_prefix_changed is True
        assert calls == ['B']
        fresh = await asyncio.wait_for(account.prime_robot(b), .5)
        assert fresh.topic_prefix_changed is False
        assert fresh._session.prefix == 'v011-irbthbu'
        assert second._session.prefix == 'v007-irbthbu'
    finally:
        first._session.share.lock.release()


@pytest.mark.asyncio
@pytest.mark.parametrize('separate', [False, True])
async def test_rest_relogin_notifies_only_changed_handles_on_shared_or_separate_connections(deployment_login, separate):
    from dataclasses import replace
    a, b = '0123456789ABCDEF', 'FEDCBA9876543210'
    before = deployment_login({a: 'v007', b: 'v007'}, token='old')
    after = deployment_login({a: 'v007', b: 'v011'})
    if separate:
        def partition(result):
            return replace(result, connection_tokens=[replace(result.primary_token(), client_id=f'synthetic-{i}', devices=[blid])
                                                       for i, blid in enumerate([a, b])])
        before, after = partition(before), partition(after)
    session = _Session(expired={'old'})
    account = _account(before, session)
    first, second = await account.prime_robot(a), await account.prime_robot(b)
    assert (first._session.mqtt.connection is second._session.mqtt.connection) is not separate
    with patch.object(account_module, 'login', AsyncMock(return_value=after)) as authenticate:
        await account.prime_rest().get_robot_parts_raw(a)
    authenticate.assert_awaited_once()
    assert account.login_result is after
    assert first.topic_prefix_changed is False
    assert second.topic_prefix_changed is True
    assert second._session.prefix == 'v007-irbthbu'
    assert all(c._connection.client is None for c in account._connections)  # signal opens nothing


@pytest.mark.asyncio
async def test_account_observation_does_not_keep_abandoned_robot_handles(deployment_login):
    import gc
    import weakref
    blid = '0123456789ABCDEF'
    account = _account(deployment_login({blid: 'v007'}))
    robot = await account.prime_robot(blid)
    reference = weakref.ref(robot)
    del robot
    gc.collect()
    assert reference() is None
    assert len(account._prime_robots) == 0


@pytest.mark.asyncio
async def test_closing_the_account_ends_the_token_renewal_of_a_dropped_robot(
    deployment_login
) -> None:
    import gc
    blid = '0123456789ABCDEF'
    account = _account(deployment_login({blid: 'v007'}))
    robot = await account.prime_robot(blid)
    robot._session.relogin = AsyncMock()
    with patch.object(PrimeMqttClient, "seconds_until_token_refresh_due", lambda _self: 3600.0):
        renewal = asyncio.ensure_future(robot._session._refresh_loop())
        robot._session._refresh_task = renewal
        await asyncio.sleep(0)
    del robot
    gc.collect()

    await account.close()

    assert renewal.cancelled()


@pytest.mark.asyncio
async def test_a_dropped_robot_reports_no_moved_topics(
    deployment_login, caplog: pytest.LogCaptureFixture
) -> None:
    """Also before the garbage collector has run."""
    import gc
    blid = '0123456789ABCDEF'
    account = _account(deployment_login({blid: 'v007'}))
    after = deployment_login({blid: 'v011'})
    gc.disable()
    try:
        robot = await account.prime_robot(blid)
        del robot
        with patch.object(account_module, 'login', AsyncMock(return_value=after)):
            await account.relogin()
    finally:
        gc.enable()
    assert "rebuild the robot" not in caplog.text


@pytest.mark.asyncio
async def test_prefix_observer_reads_the_committed_login_snapshot(deployment_login):
    blid = '0123456789ABCDEF'
    before = deployment_login({blid: 'v007'}, token='old')
    after = deployment_login({blid: 'v011'})
    account = _account(before)
    robot = await account.prime_robot(blid)
    observed = []
    robot.set_topic_prefix_changed_callback(lambda: observed.append(account.login_result))
    with patch.object(account_module, 'login', AsyncMock(return_value=after)):
        await account.relogin()
    assert observed == [after]


def _discovery(current: str, robot_deployment: str | None, listed: tuple[str, ...]) -> LoginResult:
    """A login as login() builds it: the account prefix and `deployment` both
    come from the CURRENT deployment; `deployments` lists what discovery has."""
    blid = '0123456789ABCDEF'
    known = {d: {'irbtTopics': f'{d}-irbthbu', 'mqtt': 'mqtt.example.invalid'} for d in listed}
    return LoginResult(
        mqtt_endpoint='mqtt.example.invalid', http_base='https://base.example.invalid',
        http_base_auth='https://auth.example.invalid',
        credentials=CloudCredentials(access_key_id='A', secret_key='S',
                                     session_token=current, cognito_id='synthetic'),
        robots={blid: RobotLoginEntry(sku='W155020', svc_deployment_id=robot_deployment)},
        connection_tokens=[ConnectionToken(client_id='synthetic', iot_token=current,
            iot_signature='synthetic', iot_authorizer_name='synthetic', expires=None, devices=[blid])],
        raw={}, irbt_topic_prefix=f'{current}-irbthbu',
        deployment={'irbtTopics': f'{current}-irbthbu', 'mqtt': 'mqtt.example.invalid'},
        deployments=known,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize('case, before, after, signalled', [
    # The account's fallback is what the robot was built with, and it changes.
    ('no_robot_deployment', ('v007', None, ('v007',)), ('v011', None, ('v011',)), True),
    ('own_deployment_becomes_current', ('v007', 'v011', ()), ('v011', 'v011', ()), True),
    ('fallback_to_explicit', ('v007', 'v011', ('v007',)), ('v011', 'v011', ('v011',)), True),
    # Explicit prefixes, as before.
    ('explicit_to_explicit', ('v007', 'v007', ('v007',)), ('v007', 'v011', ('v007', 'v011')), True),
    # No evidence of a move: rebuilding would leave a known prefix for a guess.
    ('explicit_replaced_by_fallback', ('v007', 'v011', ('v007', 'v011')), ('v007', 'v011', ('v007',)), False),
    ('deployment_dropped_from_login', ('v007', 'v011', ('v007', 'v011')), ('v007', None, ('v007',)), False),
    ('explicit_equal_to_account_then_deployment_lost', ('v007', 'v007', ('v007',)), ('v011', None, ('v011',)), False),
    # A fallback 0.9.1 itself warns "may be wrong" for the robot.
    ('fallback_not_the_robots_deployment', ('v007', 'v011', ('v007',)), ('v028', 'v011', ('v028',)), False),
    ('fallback_unchanged', ('v007', None, ('v007',)), ('v007', None, ('v007',)), False),
])
async def test_signal_follows_the_prefix_a_rebuild_resolves(case, before, after, signalled, caplog):
    """The signal compares the robot with what LoginResult.irbt_topic_prefix_for()
    and the factory would build now -- and a rebuild then stays quiet (no loop)."""
    blid = '0123456789ABCDEF'
    account = _account(_discovery(*before))
    robot = await account.prime_robot(blid)
    assert robot._session.prefix == account.login_result.irbt_topic_prefix_for(blid)
    renewed = _discovery(*after)
    with patch.object(account_module, 'login', AsyncMock(return_value=renewed)):
        await account.relogin()
    assert robot.topic_prefix_changed is signalled
    assert caplog.text.count('MQTT topic prefix changed') == int(signalled)
    rebuilt = await account.prime_robot(blid)
    assert rebuilt._session.prefix == renewed.irbt_topic_prefix_for(blid)
    if signalled:
        assert rebuilt._session.prefix != robot._session.prefix
    with patch.object(account_module, 'login', AsyncMock(return_value=_discovery(*after))):
        await account.relogin()
    assert rebuilt.topic_prefix_changed is False


@pytest.mark.asyncio
async def test_a_robot_missing_from_the_renewed_login_is_not_a_move():
    from dataclasses import replace
    blid = '0123456789ABCDEF'
    account = _account(_discovery('v007', None, ('v007',)))
    robot = await account.prime_robot(blid)
    renewed = replace(_discovery('v011', None, ('v011',)), robots={})
    with patch.object(account_module, 'login', AsyncMock(return_value=renewed)):
        await account.relogin()
    assert robot.topic_prefix_changed is False


@pytest.mark.asyncio
async def test_an_own_prefix_named_unlike_its_deployment_is_not_replaced_by_the_fallback():
    """Deployment ids and prefixes are separate discovery fields: an own prefix
    need not start with its id. Losing that mapping is still not a move."""
    from dataclasses import replace
    blid = '0123456789ABCDEF'
    before = _discovery('v007', 'v011', ('v007',))
    before = replace(before, deployments={**before.deployments, 'v011': {'irbtTopics': 'v028-irbthbu'}})
    account = _account(before)
    robot = await account.prime_robot(blid)
    assert robot._session.prefix == 'v028-irbthbu'
    with patch.object(account_module, 'login', AsyncMock(return_value=_discovery('v011', None, ('v011',)))):
        await account.relogin()
    assert robot.topic_prefix_changed is False


@pytest.mark.asyncio
async def test_closing_the_account_closes_its_robots_and_connections() -> None:
    """1.0: nothing closed an account. A caller disconnected each robot,
    and the account kept its connections listed for good."""
    account = _account()
    robot = await account.prime_robot(_PRIME_BLID)
    connection = account._connections[0]

    async with account:
        pass

    assert robot._session.mqtt.closed and connection.closed
    assert account._connections == []
    await account.close()  # again: nothing left to close


@pytest.mark.asyncio
async def test_closing_the_account_ends_the_renewal_of_its_robots() -> None:
    """It would go on logging in every hour."""
    account = _account()
    robot = await account.prime_robot(_PRIME_BLID, auto_refresh=True)
    renewal = asyncio.ensure_future(asyncio.sleep(3600))
    robot._session._refresh_task = renewal
    await account.close()
    assert renewal.cancelled()


class TestEnsureMqttToken:
    """1.0: Roomba+ kept its own copy of this check, with its own
    failure reuse, beside the library's."""

    @staticmethod
    def _with_expiry(seconds_left: float | None) -> CloudAccount:
        import time
        from dataclasses import replace

        result = _login_result()
        expires = None if seconds_left is None else int(time.time() + seconds_left)
        token = replace(result.connection_tokens[0], expires=expires)
        return _account(replace(result, connection_tokens=[token]))

    @pytest.mark.asyncio
    async def test_a_fresh_token_needs_no_login(self) -> None:
        account = self._with_expiry(3600)
        with patch.object(account_module, "login", AsyncMock()) as fresh_login:
            assert await account.ensure_mqtt_token(_PRIME_BLID) is account.login_result
        fresh_login.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_token_about_to_expire_is_renewed(self) -> None:
        account = self._with_expiry(60)
        new = _login_result("t2")
        with patch.object(account_module, "login", AsyncMock(return_value=new)) as fresh_login:
            assert await account.ensure_mqtt_token(_PRIME_BLID) is new
        fresh_login.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_without_expiry_the_age_of_the_login_decides(self) -> None:
        account = self._with_expiry(None)
        with patch.object(account_module, "login", AsyncMock(return_value=_login_result())) as fresh_login:
            await account.ensure_mqtt_token(_PRIME_BLID)
            fresh_login.assert_not_awaited()
            account._login_at -= 3600
            await account.ensure_mqtt_token(_PRIME_BLID)
        fresh_login.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_a_failed_login_answers_for_the_next_caller(self) -> None:
        from roombapy_prime.auth import AuthCredentialsError

        account = self._with_expiry(60)
        failing = AsyncMock(side_effect=AuthCredentialsError("locked"))
        with patch.object(account_module, "login", failing):
            for _ in range(2):
                with pytest.raises(AuthCredentialsError):
                    await account.ensure_mqtt_token(_PRIME_BLID)
        failing.assert_awaited_once()


# --- Boundaries and pass-throughs mutmut found unpinned ----------------------

_NOW = 1_800_000_000


def _tokens(expiries: dict[str, float | None]) -> LoginResult:
    """A login whose MQTT tokens, one per robot, expire at the given
    seconds after _NOW."""
    base = _login_result()
    return LoginResult(
        mqtt_endpoint=base.mqtt_endpoint, http_base=base.http_base,
        http_base_auth=base.http_base_auth, credentials=base.credentials,
        robots={blid: RobotLoginEntry(sku="W155020") for blid in expiries},
        connection_tokens=[
            ConnectionToken(client_id=f"cid-{blid}", iot_token="t", iot_signature="s",
                            iot_authorizer_name="a",
                            expires=None if left is None else int(_NOW + left), devices=[blid])
            for blid, left in expiries.items()
        ],
        raw={},
    )


class _Clock:
    def __init__(self, monotonic: float = 1000.0) -> None:
        self.monotonic_now = monotonic

    def time(self) -> float:
        return float(_NOW)

    def monotonic(self) -> float:
        return self.monotonic_now


@pytest.fixture
def clock(monkeypatch):
    from roombapy_prime import auth as auth_module

    c = _Clock()
    monkeypatch.setattr(auth_module.time, "time", c.time)
    monkeypatch.setattr(account_module.time, "monotonic", c.monotonic)
    return c


class TestTokenFreshnessBoundaries:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(("left", "logs_in"), [(600, False), (599, True)])
    async def test_ensure_mqtt_token_at_its_minimum(self, clock, left, logs_in) -> None:
        account = _account(_tokens({"P1": left, "P2": 0}))
        fresh = _tokens({"P1": 3600, "P2": 3600})
        with patch.object(account_module, "login", AsyncMock(return_value=fresh)) as fake:
            got = await account.ensure_mqtt_token("P1", min_remaining=600)
        assert fake.await_count == (1 if logs_in else 0)
        assert got is (fresh if logs_in else account.login_result)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("since_login", "logs_in"), [(599.0, False), (600.0, True)])
    async def test_ensure_mqtt_token_without_expiry_goes_by_the_login_time(
        self, clock, since_login, logs_in
    ) -> None:
        account = _account(_tokens({"P1": None}))
        clock.monotonic_now += since_login
        with patch.object(account_module, "login", AsyncMock(return_value=_tokens({"P1": 3600}))) as fake:
            await account.ensure_mqtt_token("P1", min_remaining=600)
        assert fake.await_count == (1 if logs_in else 0)

    @pytest.mark.asyncio
    async def test_a_login_resets_the_login_time(self, clock) -> None:
        account = _account(_tokens({"P1": None}))
        clock.monotonic_now += 5000
        with patch.object(account_module, "login", AsyncMock(return_value=_tokens({"P1": None}))) as fake:
            await account.ensure_mqtt_token("P1", min_remaining=600)  # logs in, at 6000
            await account.ensure_mqtt_token("P1", min_remaining=600)  # fresh now
        assert fake.await_count == 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("extra", "logs_in"), [(0, True), (1, False)])
    async def test_a_robots_relogin_needs_more_than_the_fresh_margin(self, clock, extra, logs_in) -> None:
        margin = CloudAccount.PRIME_TOKEN_FRESH_SECONDS
        account = _account(_tokens({"P1": margin + extra, "P2": 0}))
        with patch.object(account_module, "login", AsyncMock(return_value=_tokens({"P1": 3600}))) as fake:
            await account._prime_relogin("P1")
        assert fake.await_count == (1 if logs_in else 0)


class TestATokenRefusedBeforeItsTime:
    """Seen with simulated logins that end early; iRobot's cloud answers the same way to a
    token that has expired."""

    @pytest.fixture
    def refused(self, monkeypatch: pytest.MonkeyPatch) -> set[str]:
        """The tokens that the cloud refuses."""
        tokens: set[str] = set()

        class Client:
            def __init__(self, token: str) -> None:
                self._token = token
                self._closed = asyncio.Event()

            async def __aenter__(self) -> Client:
                if self._token in tokens:
                    raise MqttConnectError(ReasonCode(PacketTypes.CONNACK, "Not authorized"))
                return self

            async def __aexit__(self, *exc_info: object) -> None:
                self._closed.set()

            @property
            async def messages(self):
                await self._closed.wait()
                return
                yield

        monkeypatch.setattr(
            MqttConnection, "build", lambda self, timeout: Client(self.token.iot_token))
        return tokens

    @pytest.mark.asyncio
    async def test_the_next_connect_logs_in_again(self, refused: set[str]) -> None:
        account = _account(_prime_login("old", 3600))
        robot = await account.prime_robot(_PRIME_BLID, auto_refresh=True)
        refused.add("old")
        with patch.object(
                account_module, "login", AsyncMock(return_value=_prime_login("new", 3600))) as fake:
            with pytest.raises(ShadowError) as caught:
                await robot.connect()
            assert caught.value.reason is CloudErrorReason.CONNECT_REFUSED
            await robot.connect()
        assert fake.await_count == 1
        await account.close()

    @pytest.mark.asyncio
    async def test_a_cloud_that_refuses_every_token_gets_one_login_in_15_minutes(
        self, refused: set[str], clock: _Clock
    ) -> None:
        account = _account(_prime_login("old", 3600))
        robot = await account.prime_robot(_PRIME_BLID, auto_refresh=True)
        refused |= {"old", "new"}
        with patch.object(
                account_module, "login", AsyncMock(return_value=_prime_login("new", 3600))) as fake:
            for later, logins in ((0, 0), (1, 1), (1, 1), (890, 1), (20, 2)):
                clock.monotonic_now += later
                with pytest.raises(ShadowError):
                    await robot.connect()
                assert fake.await_count == logins
        await account.close()


class TestAFailedLoginIsReused:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(("later", "tries_again"), [(29.0, False), (30.0, True)])
    async def test_for_thirty_seconds(self, clock, later, tries_again) -> None:
        account = _account(_tokens({"P1": None}))
        failure, second = RuntimeError("refused"), RuntimeError("refused again")
        with patch.object(account_module, "login", AsyncMock(side_effect=[failure, second])) as fake:
            with pytest.raises(RuntimeError):
                await account._login()
            clock.monotonic_now += later
            with pytest.raises(RuntimeError) as again:
                await account._login()
        assert fake.await_count == (2 if tries_again else 1)
        assert str(again.value) == ("refused again" if tries_again else "refused")


@pytest.mark.asyncio
async def test_a_login_asks_with_the_accounts_own_details() -> None:
    account = CloudAccount(object(), "user@example.com", "pw", "DE", _login_result(),
                           app_id="IOS-APP", request_timeout=7.0)
    with patch.object(account_module, "login", AsyncMock(return_value=_login_result())) as fake:
        await account._login()
    fake.assert_awaited_once_with(account._session, "user@example.com", "pw", "DE",
                                  app_id="IOS-APP", request_timeout=7.0)


@pytest.mark.asyncio
async def test_the_account_login_keeps_what_it_logged_in_with() -> None:
    session = object()
    result = _login_result()
    with patch.object(account_module, "login", AsyncMock(return_value=result)) as fake:
        account = await CloudAccount.login(session, "user@example.com", "pw", "DE",
                                           app_id="APP", request_timeout=9.0)
        await account.relogin()
    asked = call(session, "user@example.com", "pw", "DE", app_id="APP", request_timeout=9.0)
    assert fake.await_args_list == [asked, asked]
    assert account.login_result is result
    assert (account.app_id, account.request_timeout) == ("APP", 9.0)


@pytest.mark.asyncio
async def test_close_disconnects_only_what_is_still_open() -> None:
    account = _account()

    class _Connection:
        def __init__(self, closed: bool) -> None:
            self.closed = closed
            self.disconnects = 0

        async def disconnect(self) -> None:
            self.disconnects += 1

    open_one, closed_one = _Connection(False), _Connection(True)
    account._connections.extend([open_one, closed_one])
    await account.close()
    assert (open_one.disconnects, closed_one.disconnects) == (1, 0)
    assert account._connections == []


@pytest.mark.asyncio
async def test_associated_robots_are_asked_with_the_accounts_timeout(monkeypatch) -> None:
    from roombapy_prime.rest import cloud

    seen = []

    async def raw(self):
        seen.append(self._request_timeout)
        return []

    monkeypatch.setattr(cloud.CloudRestClient, "get_associated_robots_raw", raw)
    account = CloudAccount(object(), "u", "p", "DE", _login_result(), request_timeout=6.5)
    await account.get_associated_robots_raw()
    assert seen == [6.5]


@pytest.mark.asyncio
async def test_the_errors_about_a_robot_mask_its_id() -> None:
    """Applications log these errors and users paste them into public
    issues: the robot id shows as its last four characters, as in every
    log line of the library."""
    account = _account()

    with pytest.raises(KeyError) as foreign:
        account.generation("0123456789ABCDEF")
    with pytest.raises(ValueError) as unknown:
        account.rest(_UNKNOWN_BLID)
    with pytest.raises(ValueError) as classic:
        await account.prime_robot(_CLASSIC_BLID)

    for excinfo, blid in (
        (foreign, "0123456789ABCDEF"), (unknown, _UNKNOWN_BLID), (classic, _CLASSIC_BLID),
    ):
        assert f"…{blid[-4:]}" in str(excinfo.value)
        assert blid not in str(excinfo.value)


class TestEachRobotByItsOwnToken:
    """mutmut: the freshness checks and the robot's connection read the
    first robot's token, or no robot at all, without a test noticing.
    The robot asked about is the second here, with the first one due."""

    @pytest.mark.asyncio
    async def test_the_freshness_checks_read_the_robots_own_token(self, clock) -> None:
        account = _account(_tokens({"P1": 0, "P2": 3600}))
        with patch.object(account_module, "login", AsyncMock()) as fake:
            await account.ensure_mqtt_token("P2", min_remaining=600)
            await account._prime_relogin("P2")
        fake.assert_not_awaited()

    def test_a_new_connection_goes_to_the_endpoint_for_its_robot(self) -> None:
        account = _account(_tokens({"P1": None, "P2": None}))

        connection = account._connection_for("P2")

        assert connection._connection._endpoint == account.login_result.mqtt_endpoint
        assert connection._blid == "P2"

    @pytest.mark.asyncio
    async def test_a_robot_is_built_with_the_accounts_login_and_its_own_relogin(self) -> None:
        session = object()
        account = CloudAccount(session, "user@example.com", "secret", "DE", _tokens({"P1": None, "P2": None}))
        fresh = _tokens({"P1": None, "P2": None})
        with patch.object(account_module, "login", AsyncMock(return_value=fresh)) as login:
            robot = await account.prime_robot("P2", auto_refresh=True)
            assert robot._session.relogin is not None
            assert await robot._session.relogin() is fresh

        assert login.await_args.args == (session, "user@example.com", "secret", "DE")
        assert robot._rest._session is session
