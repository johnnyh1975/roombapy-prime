"""The robots of a home on a connection that changes under them: another topic prefix, a
token that expired during a drop, a home that closes, a login that is refused.

The real robots and the real MQTT client, on the fake broker of test_watch_reconnect.py.
"""
from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import Any
from unittest.mock import AsyncMock

import paho.mqtt.client as paho
import pytest

from roombapy_prime import (
    AuthCredentialsError,
    AuthRateLimitedError,
    AuthTimeoutError,
    CloudAccount,
    CloudError,
    CloudErrorReason,
    Home,
    PrimeRobot,
    RobotActivity,
    ShadowConnectionError,
    ShadowError,
    account as account_module,
    home as home_module,
)
from roombapy_prime.auth import LoginResult
from roombapy_prime.tests.test_home import PRIME, _broker_of, _login
from roombapy_prime.tests.test_watch_reconnect import NEVER, _Broker, _Cloud, _Conn, _token, _until

HOUR = 3600


def _home() -> Home:
    return Home(CloudAccount(None, "user@example.com", "pw", "DE", _login()))  # type: ignore[arg-type]


def _robot(home: Home) -> PrimeRobot:
    robot = home.robot("Downstairs", PrimeRobot)
    robot._repair._FIRST_RECONNECT_BACKOFF = 0.01
    robot._repair._SUBACK_RECHECK_SECONDS = 0.01
    return robot


def _next_login(monkeypatch: pytest.MonkeyPatch, answer: Any) -> AsyncMock:
    login = AsyncMock(side_effect=answer) if isinstance(answer, Exception) else AsyncMock(
        return_value=answer)
    monkeypatch.setattr(account_module, "login", login)
    return login


def _login_with(prefix: str = "irbt", expires_in: int = HOUR) -> LoginResult:
    result = _login(prefix)
    result.connection_tokens.append(_token(expires=int(time.time()) + expires_in))
    return result


def _follow(watch: AsyncIterator[Any], got: list[Any]) -> asyncio.Task[None]:
    async def run() -> None:
        async for one in watch:
            got.append(one)

    return asyncio.ensure_future(run())


async def _end(*tasks: asyncio.Future[Any]) -> None:
    for task in tasks:
        task.cancel()
    await asyncio.wait(tasks)


async def _listens(broker: _Broker, prefix: str, count: int = 1) -> None:
    await _until(lambda: bool(broker.conns) and sum(
        topic.startswith(f"{prefix}/") for topic in broker.live.subscribed) >= count)


# --- another topic prefix ---------------------------------------------------


@pytest.mark.asyncio
async def test_a_new_prefix_takes_the_watchers_along_before_the_reconnect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AWS closes a connection that asks for a topic its policy does not name. Asking for
    the old topics once more would end every new connection."""
    home = _home()
    broker = _broker_of(home)
    robot = _robot(home)
    allowed = "irbt"

    def suback(topic: str) -> Any:
        if topic.startswith(("irbt/", "new/")) and not topic.startswith(f"{allowed}/"):
            broker.live.drop("policy")
            return NEVER
        return [1]

    broker.suback = suback
    missions: list[Any] = []
    tasks = [_follow(robot.watch_mission(), missions), _follow(robot.watch_dock(), []),
             _follow(robot.watch_live_map(), [])]
    await _listens(broker, "irbt", 3)

    allowed = "new"
    _next_login(monkeypatch, _login_with("new"))
    await home.account.relogin()
    await _until(lambda: len(broker.conns) == 2)
    await _listens(broker, "new", 3)
    topic = next(one for one in broker.live.subscribed if one.endswith("mission/timeline/report"))
    broker.live.deliver(topic, json.dumps({"event": []}).encode())
    await _until(lambda: len(missions) == 1)

    assert len(broker.conns) == 2
    assert not any(one.startswith("irbt/") for one in broker.live.subscribed)
    assert not any(task.done() for task in tasks)
    await _end(*tasks)
    await home.close()


@pytest.mark.asyncio
async def test_a_login_for_a_rest_call_moves_commands_and_watchers_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The token is good for another hour, so nothing else would reconnect."""
    home = _home()
    broker = _broker_of(home, expires=int(time.time()) + HOUR)
    robot = _robot(home)
    task = _follow(robot.watch_mission(), [])
    await _listens(broker, "irbt")

    _next_login(monkeypatch, _login_with("new"))
    await robot._rest._relogin()  # type: ignore[union-attr,misc]
    await robot.start()
    await _listens(broker, "new")

    assert broker.conns[0].published[-1][0].startswith("new/") or (
        broker.live.published[-1][0].startswith("new/"))
    await _end(task)
    await home.close()


@pytest.mark.asyncio
async def test_a_watcher_left_during_the_move_leaves_nothing_behind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = _home()
    broker = _broker_of(home)
    robot = _robot(home)
    task = _follow(robot.watch_mission(), [])
    await _listens(broker, "irbt")
    _next_login(monkeypatch, _login_with("new"))

    await home.account.relogin()
    await _end(task)

    assert home.account._connection_for(PRIME)._subscriptions.watchers == {}
    await home.close()


# --- a token that expired during a drop ---------------------------------------


@pytest.mark.asyncio
async def test_a_call_after_a_drop_renews_the_expired_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A computer that slept: the connection is gone and the token too."""
    home = _home()
    broker = _broker_of(home, expires=int(time.time()) + HOUR)
    robot = _robot(home)
    await robot.find()
    await asyncio.sleep(0.01)  # The task that renews the token sleeps now.
    connection = home.account._connection_for(PRIME)
    home.account._login_result.connection_tokens[:] = [_token(expires=int(time.time()) - 60)]
    connection._connection.token = _token(expires=int(time.time()) - 60)
    broker.live.drop("sleep")
    await _until(lambda: not connection.connected)
    login = _next_login(monkeypatch, _login_with())

    await robot.find()

    left = connection._connection.token.seconds_until_expiry()
    assert left is not None and left > 0
    login.assert_awaited_once()
    await home.close()


@pytest.mark.asyncio
async def test_calls_that_waited_for_a_connect_share_its_failure() -> None:
    """Each trying on its own made the fifth call wait five times as long."""
    home = _home()
    broker = _broker_of(home)
    broker.connect_delay, broker.connect_fail = 0.02, 99
    robot = _robot(home)

    answers = await asyncio.gather(*(robot.find() for _ in range(5)), return_exceptions=True)

    assert len(broker.conns) == 1
    assert all(isinstance(one, ShadowError) for one in answers)
    with pytest.raises(ShadowError):
        await robot.find()
    assert len(broker.conns) == 2  # A later call tries again.
    await home.close()


@pytest.mark.asyncio
async def test_a_drop_ends_a_read_at_once_and_the_next_call_reconnects() -> None:
    """Waiting for its timeout, the read kept everyone from reconnecting."""
    home = _home()
    broker = _broker_of(home)
    cloud = _Cloud(broker)
    cloud.silent = True
    robot = _robot(home)
    read = asyncio.ensure_future(robot.get_current_state())
    await _until(lambda: bool(broker.conns) and bool(broker.live.published))

    broker.live.drop("while it waits")

    async with asyncio.timeout(1):
        with pytest.raises(ShadowConnectionError) as caught:
            await read
        cloud.silent = False
        assert (await robot.get_current_state()).bat_pct == 80
    assert caught.value.reason is CloudErrorReason.CONNECTION_BROKEN
    await home.close()


@pytest.mark.asyncio
async def test_a_command_does_not_wait_for_a_read_without_an_answer() -> None:
    home = _home()
    broker = _broker_of(home)
    _Cloud(broker).silent = True
    robot = _robot(home)
    read = asyncio.ensure_future(robot.get_current_state())
    await _until(lambda: bool(broker.conns) and bool(broker.live.published))

    async with asyncio.timeout(1):
        await robot.stop()

    assert json.loads(broker.live.published[-1][1])["command"] == "stop"
    await _end(read)
    await home.close()


# --- the end of the home --------------------------------------------------------


@pytest.mark.asyncio
async def test_a_home_closed_during_a_login_opens_no_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = _home()
    broker = _broker_of(home, expires=int(time.time()) - 60)
    robot = _robot(home)
    asked, go_on = asyncio.Event(), asyncio.Event()

    async def login(*_: Any, **__: Any) -> LoginResult:
        asked.set()
        await go_on.wait()
        return _login_with()

    monkeypatch.setattr(account_module, "login", login)
    call = asyncio.ensure_future(robot.find())
    await asked.wait()
    await home.close()
    go_on.set()

    with pytest.raises(ShadowConnectionError) as caught:
        await call
    assert caught.value.reason is CloudErrorReason.NOT_CONNECTED
    assert broker.conns == []


@pytest.mark.asyncio
@pytest.mark.parametrize("disconnected_before", [False, True])
async def test_closing_the_home_ends_its_watchers(disconnected_before: bool) -> None:
    home = _home()
    broker = _broker_of(home)
    _Cloud(broker)
    robot = _robot(home)
    states: list[Any] = []
    watches = [_follow(robot.watch_current_state(), states), _follow(robot.watch_live_map(), [])]
    await _until(lambda: bool(states))
    await _listens(broker, "irbt")
    if disconnected_before:
        await robot.disconnect()
        await asyncio.sleep(0.02)

    await home.close()

    done, _ = await asyncio.wait(watches, timeout=1)
    assert len(done) == 2
    for task in watches:
        error = task.exception()
        assert isinstance(error, ShadowError)
        assert error.reason is CloudErrorReason.NOT_CONNECTED


@pytest.mark.asyncio
async def test_closing_the_home_ends_its_watchers_beside_a_robot_of_the_account() -> None:
    """That robot holds the same connection open."""
    home = _home()
    _Cloud(_broker_of(home))
    other = await home.account.prime_robot(PRIME)
    await other.connect()
    states: list[Any] = []
    task = _follow(_robot(home).watch_current_state(), states)
    await _until(lambda: bool(states))

    await home.close()

    await asyncio.wait({task}, timeout=1)
    assert isinstance(task.exception(), ShadowError)
    assert other._session.mqtt.connected
    await other.disconnect()


# --- several calls on one connection ----------------------------------------------


class _Strict(_Conn):
    """Delivers only what is subscribed, as AWS does."""

    def __init__(self, broker: _Broker) -> None:
        super().__init__(broker)
        self.active: set[str] = set()

    async def subscribe(self, topic: str, qos: int = 0, timeout: float | None = None) -> Any:
        self.active.add(topic)
        await asyncio.sleep(0.005)
        return [1]

    async def unsubscribe(self, topic: str, timeout: float | None = None) -> None:
        self.active.discard(topic)

    def deliver(self, topic: str, payload: bytes) -> None:
        if any(paho.topic_matches_sub(one, topic) for one in self.active):
            super().deliver(topic, payload)


@pytest.mark.asyncio
async def test_a_setting_is_confirmed_while_another_command_ends() -> None:
    """Both listen to the same topics. The one that ends must not take them from the other."""
    home = _home()
    broker = _broker_of(home)
    cloud = _Cloud(broker)
    mission = {"phase": "run", "cycle": "clean", "nMssn": 3}
    cloud.reported = {"connected": True, "cleanMissionStatus": mission}

    def build(_timeout: float) -> _Conn:
        broker.conns.append(_Strict(broker))
        return broker.live

    home.account._connection_for(PRIME)._connection.build = build  # type: ignore[method-assign,assignment]
    later = asyncio.get_running_loop().call_later
    written = asyncio.Event()

    def publish(conn: _Conn, topic: str, payload: Any) -> None:
        if topic.endswith("/get"):
            cloud._answer(conn, topic, payload)
        elif topic.endswith("/update"):
            written.set()
            answer = b'{"state": {"desired": {"childLock": true}}}'
            # The pause is confirmed first, and its watcher leaves.
            cloud.report(conn, cleanMissionStatus={**mission, "phase": "pause"})
            later(0.1, conn.deliver, f"{topic}/accepted", answer)

    broker.on_publish = publish
    robot = _robot(home)
    await robot.get_current_state()
    pause = asyncio.ensure_future(robot.pause(wait=5))
    await _until(lambda: any("cmd" in topic for topic, _ in broker.live.published))

    async with asyncio.timeout(2):
        await robot.change_settings(child_lock=True)

    state = await pause
    assert written.is_set() and state.activity is RobotActivity.PAUSED
    await home.close()


# --- watching all robots -----------------------------------------------------------


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(home_module, "RETRY_FIRST", 0.01)
    monkeypatch.setattr(home_module, "RETRY_MOST", 0.01)
    monkeypatch.setattr(CloudAccount, "FAILURE_REUSE_SECONDS", 0.0)
    monkeypatch.setattr(CloudAccount, "REFUSAL_REUSE_SECONDS", 0.0)


async def _attempts(home: Home, login: AsyncMock) -> tuple[int, list[CloudErrorReason]]:
    """How many logins watching asks for in a while, and the reasons it reports."""
    reasons: list[CloudErrorReason] = []

    async def run() -> None:
        async with aclosing(home.watch_current_states()) as reports:
            async for one in reports:
                if one.error is not None:
                    reasons.append(one.error.reason)

    task = asyncio.ensure_future(run())
    await _until(lambda: bool(reasons))
    at_first = login.await_count
    await asyncio.sleep(0.15)
    await _end(task)
    return login.await_count - at_first, reasons


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [
    AuthCredentialsError("refused"),
    AuthCredentialsError("locked", reason=CloudErrorReason.ACCOUNT_LOCKED),
    AuthRateLimitedError("too many sessions"),
])
async def test_watching_asks_for_no_login_after_a_refused_one(
    quick: None, monkeypatch: pytest.MonkeyPatch, error: CloudError,
) -> None:
    home = _home()
    _broker_of(home, expires=int(time.time()) - 60)

    more, reasons = await _attempts(home, _next_login(monkeypatch, error))

    assert (more, reasons) == (0, [error.reason])
    await home.close()


@pytest.mark.asyncio
async def test_watching_goes_on_after_a_login_that_got_no_answer(
    quick: None, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = _home()
    _broker_of(home, expires=int(time.time()) - 60)

    more, reasons = await _attempts(home, _next_login(monkeypatch, AuthTimeoutError("none")))

    assert more > 1 and reasons == [CloudErrorReason.TIMEOUT]
    await home.close()


@pytest.mark.asyncio
async def test_a_lost_answer_about_online_is_asked_for_again(
    quick: None, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = _home()
    cloud = _Cloud(_broker_of(home))
    cloud.reported = {"batPct": 80, "connected": False}
    robot = _robot(home)
    asked = 0
    really = robot.watch_online

    async def watch_online() -> AsyncIterator[bool | None]:
        nonlocal asked
        asked += 1
        if asked == 1:
            raise ShadowError("no answer", reason=CloudErrorReason.TIMEOUT)
        async for one in really():
            yield one

    monkeypatch.setattr(robot, "watch_online", watch_online)
    online: list[bool | None] = []

    async def run() -> None:
        async for one in home.watch_current_states():
            online.append(one.online)

    task = asyncio.ensure_future(run())
    await _until(lambda: False in online)
    await _end(task)
    await home.close()
