"""Smoke tests for roombapy_prime.prime_robot.PrimeRobot.

These test that PrimeRobot correctly delegates to its mqtt/rest clients
(via asyncio.to_thread for the sync mqtt_client, directly for the
already-async rest_client) -- not the underlying network behaviour,
which is covered in test_mqtt_client.py / test_rest_client.py.

The watch_state()/watch_live_map() tests below drive the mocked
subscribe() callback directly (simulating "paho's background thread
just delivered a message") rather than going through any real network
or real paho client -- consistent with the rest of this file.
"""
from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, create_autospec, patch

from roombapy_prime._redact import mask_id

import pytest

from roombapy_prime.models import MapUpdateMessage, PositionUpdateMessage
from roombapy_prime.mqtt_client import ShadowResponse
from roombapy_prime.prime_robot import PrimeRobot
from roombapy_prime.rest_client import PrimeRestClient


#: PrimeMqttClient methods that are coroutines since 0.5.0 (aiomqtt).
#: PrimeRobot awaits them directly; up to 0.4.x it ran them through
#: asyncio.to_thread, and a plain MagicMock stood in.
_ASYNC_MQTT_METHODS = (
    "connect", "disconnect", "replace_token", "reconnect", "get_shadow",
    "update_shadow", "publish_cmd", "publish_cmd_payload",
    "request_mission_timeline", "subscribe", "unsubscribe",
    "wait_until_settled", "wait_until_open",
)


def _mqtt_mock() -> MagicMock:
    mqtt = MagicMock()
    for name in _ASYNC_MQTT_METHODS:
        setattr(mqtt, name, AsyncMock())
    # Every subscription acknowledged. A bare MagicMock answers with a
    # truthy mock here, which reads as "never acknowledged" -- and since
    # 0.5.0b1 that retry really retries (it used to break out, a bug).
    mqtt.resubscribe_still_unconfirmed.return_value = []
    mqtt.last_subscribe_unconfirmed = []
    # One connection, up, never closed: a MagicMock is truthy and not an
    # int, which the generation-based watchers cannot work with.
    mqtt.generation = 1
    mqtt.connected = True
    mqtt.closed = False
    mqtt.ended.return_value = None
    mqtt.disconnect_reason = None

    async def _backoff(timeout: float) -> None:
        await asyncio.sleep(timeout)

    mqtt.wait_for_state_change = AsyncMock(side_effect=_backoff)
    return mqtt


def _never_disconnects(mqtt: MagicMock) -> None:
    """NEW (this session, reconnect hardening). watch_state() now races
    queue.get() against self._mqtt.wait_for_disconnect() -- tests that
    only care about normal delta delivery need the disconnect side to
    simply never fire. A fresh, never-.set() asyncio.Event's wait()
    blocks forever, which is exactly that -- distinct from returning a
    plain MagicMock(), which isn't awaitable at all and would raise a
    TypeError from asyncio.ensure_future()."""
    async def _forever(*_args: Any, **_kwargs: Any) -> str:
        await asyncio.Event().wait()
        return "unreachable"

    mqtt.wait_for_disconnect = AsyncMock(side_effect=_forever)


@pytest.fixture(autouse=True)
def _short_reconnect_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    """The watchers' reconnect waits, scaled down: the same doubling and
    the same order of events, in hundredths of a second. Six tests slept
    11 s of real time on the defaults (1 s first backoff, 1 s SUBACK
    recheck). A test about the defaults themselves reads them from the
    class, which this leaves alone."""
    monkeypatch.setattr(PrimeRobot, "_FIRST_RECONNECT_BACKOFF", 0.01)
    monkeypatch.setattr(PrimeRobot, "_SUBACK_RECHECK_SECONDS", 0.01)


def _robot_with_mocks() -> tuple[PrimeRobot, MagicMock, MagicMock]:
    mqtt = _mqtt_mock()
    # A bare MagicMock answers truthy to every attribute, so the watcher
    # would read every drop as one of our own token refreshes and skip
    # the reconnect entirely -- the loop then spins on a disconnect it
    # never handles. These fixtures describe real drops.
    mqtt.last_disconnect_was_deliberate = False
    # NOW THE DEFAULT, not an opt-in. `watch_live_map()` races
    # `queue.get()` against `wait_for_disconnect()` too, so a bare
    # MagicMock here raises TypeError from `ensure_future()` -- which is
    # what four existing live-map tests started doing the moment that
    # race was added. A test that has to remember to describe the
    # connection as alive is a test that will forget.
    #
    # `_never_disconnects()` stays for readability where the intent
    # matters; callers that need a drop override this afterwards.
    _never_disconnects(mqtt)
    rest = MagicMock()
    robot = PrimeRobot(
        blid="BLID123", mqtt_client=mqtt, rest_client=rest,
        irbt_topic_prefix="irbt-fake-prefix",
    )
    return robot, mqtt, rest


@pytest.mark.asyncio
async def test_connect_disconnect_delegate_to_mqtt_client() -> None:
    robot, mqtt, _rest = _robot_with_mocks()

    await robot.connect(timeout=5.0)
    mqtt.connect.assert_called_once_with(5.0)

    await robot.disconnect()
    mqtt.disconnect.assert_called_once_with()


@pytest.mark.asyncio
async def test_get_state_uses_unnamed_shadow() -> None:
    robot, mqtt, _rest = _robot_with_mocks()
    mqtt.get_shadow.return_value = ShadowResponse(topic="t", payload={"ok": True})

    result = await robot.get_state()

    mqtt.get_shadow.assert_called_once_with(None, 8.0)
    assert result.payload == {"ok": True}


@pytest.mark.asyncio
async def test_get_settings_uses_named_shadow() -> None:
    robot, mqtt, _rest = _robot_with_mocks()
    mqtt.get_shadow.return_value = ShadowResponse(topic="t", payload={})

    await robot.get_settings()

    mqtt.get_shadow.assert_called_once_with("rw-settings", 8.0)


@pytest.mark.asyncio
async def test_get_named_shadow_accepts_any_name() -> None:
    """NEW (this session) -- the general form get_state()/get_settings()
    are thin wrappers around. Exists to investigate the three named
    shadows never queried before: rw-constatus/rw-schedule/rw-software."""
    robot, mqtt, _rest = _robot_with_mocks()
    mqtt.get_shadow.return_value = ShadowResponse(topic="t", payload={"some": "data"})

    result = await robot.get_named_shadow("rw-constatus")

    mqtt.get_shadow.assert_called_once_with("rw-constatus", 8.0)
    assert result.payload == {"some": "data"}


@pytest.mark.asyncio
async def test_get_named_shadow_respects_custom_timeout() -> None:
    robot, mqtt, _rest = _robot_with_mocks()
    mqtt.get_shadow.return_value = ShadowResponse(topic="t", payload={})

    await robot.get_named_shadow("rw-schedule", timeout=15.0)

    mqtt.get_shadow.assert_called_once_with("rw-schedule", 15.0)


@pytest.mark.asyncio
async def test_set_setting_writes_named_shadow() -> None:
    robot, mqtt, _rest = _robot_with_mocks()
    mqtt.update_shadow.return_value = ShadowResponse(topic="t", payload={})

    await robot.set_setting("binPause", True)

    mqtt.update_shadow.assert_called_once_with({"binPause": True}, "rw-settings", 8.0)


@pytest.mark.asyncio
async def test_set_setting_addresses_a_dotted_key_directly() -> None:
    """`padWetness.padPlate` and the five `langs2.*` keys appear in the
    app's own key switch with their dots intact — the sub-key is the
    address, not a path to walk. No read-modify-write of the enclosing
    map."""
    robot, mqtt, _rest = _robot_with_mocks()
    mqtt.update_shadow.return_value = ShadowResponse(topic="t", payload={})

    await robot.set_setting("padWetness.padPlate", 1)

    mqtt.get_shadow.assert_not_called()
    mqtt.update_shadow.assert_called_once_with(
        {"padWetness.padPlate": 1}, "rw-settings", 8.0
    )


class TestTheRegionOverrideCaveatIsNarrowedNotDropped:
    """This library carried the caveat that a region's params override
    the global value during a mission, naming `CommandParams.copyWith`
    as the mechanism. That mechanism is gone in app 3.0.0, along with
    `fillBlanksWith` and `onlyUserModifiableParams` — two separate
    command builders now, neither merging.

    THE CAVEAT DOES NOT SIMPLY EXPIRE. `params` is optional at region
    level, so a command MAY still carry per-region parameters that
    describe that region. What changed is the trigger: a global setting
    is outranked by a command that actually sends them, not by the mere
    presence of regions.

    Asserting on the docstring rather than behaviour is deliberate —
    the claim being guarded is a claim about the vendor, and the only
    thing this library can keep honest is what it says.
    """

    def test_the_dead_mechanism_is_named_as_dead(self):
        import inspect

        from roombapy_prime.prime_robot import PrimeRobot

        source = inspect.getsource(PrimeRobot.set_setting)

        assert "THAT MECHANISM IS GONE IN 3.0" in source
        assert "fillBlanksWith" in source

    def test_what_survives_is_stated(self):
        import inspect

        from roombapy_prime.prime_robot import PrimeRobot

        source = inspect.getsource(PrimeRobot.set_setting)

        assert "WHAT REMAINS" in source
        assert "OPTIONAL" in source


@pytest.mark.asyncio
async def test_trigger_echo_via_shadow_writes_rw_constatus() -> None:
    """NEW (this session, prompted by a real bug report -- the existing
    REST-based locate action doesn't actually chime the robot). Tests
    only the mechanics (writes {"echo": value} to "rw-constatus") --
    whether this actually triggers a chime on a real device is
    genuinely unconfirmed, see the method's own docstring."""
    robot, mqtt, _rest = _robot_with_mocks()
    mqtt.update_shadow.return_value = ShadowResponse(topic="t", payload={})

    await robot.trigger_echo_via_shadow()

    mqtt.update_shadow.assert_called_once_with({"echo": True}, "rw-constatus", 8.0)


@pytest.mark.asyncio
async def test_trigger_echo_via_shadow_accepts_a_custom_value() -> None:
    """The trigger value is genuinely unconfirmed -- this lets someone
    experiment with alternatives (1, a timestamp, etc.) without needing
    a new method for each guess."""
    robot, mqtt, _rest = _robot_with_mocks()
    mqtt.update_shadow.return_value = ShadowResponse(topic="t", payload={})

    await robot.trigger_echo_via_shadow(value=1, timeout=15.0)

    mqtt.update_shadow.assert_called_once_with({"echo": 1}, "rw-constatus", 15.0)


@pytest.mark.asyncio
async def test_send_simple_command_publishes_via_cmd_topic() -> None:
    """NEW (session 39) -- the corrected mission-control path. Verifies
    routing only (real topic/payload construction is tested in
    test_mqtt_client.py's test_cmd_topic_helper/
    test_publish_cmd_sends_expected_payload_shape)."""
    robot, mqtt, _rest = _robot_with_mocks()

    await robot.send_simple_command("start")

    mqtt.publish_cmd.assert_called_once_with("irbt-fake-prefix", "start", "localApp")


@pytest.mark.asyncio
async def test_send_simple_command_without_topic_prefix_raises_immediately() -> None:
    """Same missing-prefix gate as watch_live_map() -- see
    test_watch_live_map_without_topic_prefix_raises_immediately."""
    mqtt = _mqtt_mock()
    rest = MagicMock()
    robot = PrimeRobot(blid="BLID123", mqtt_client=mqtt, rest_client=rest, irbt_topic_prefix=None)

    with pytest.raises(RuntimeError, match="irbt_topic_prefix"):
        await robot.send_simple_command("start")

    mqtt.publish_cmd.assert_not_called()


@pytest.mark.asyncio
async def test_send_routine_command_via_cmd_topic_publishes_full_payload() -> None:
    """NEW (session 46) -- EXPERIMENTAL, UNCONFIRMED path, see the
    method's own docstring for the full hypothesis and risk caveat.
    Verifies routing only: command.to_json() gets passed through to
    publish_cmd_payload() unchanged."""
    from roombapy_prime.models import MissionCommandType, RoutineCommand

    robot, mqtt, _rest = _robot_with_mocks()
    cmd = RoutineCommand(command_type=MissionCommandType.START, asset_id="BLID123", favorite_id="fav1")

    await robot.send_routine_command_via_cmd_topic(cmd)

    # `initiator` IS ADDED BY THE SEND, not carried from the command.
    #
    # @chairstacker (#67): a favourite created in the iRobot app stores
    # `initiator: "rmtApp"`, and replaying that made Home Assistant
    # presses read as "iRobot app" in the Activity log. What we send is
    # who we are.
    expected = cmd.to_json()
    expected["initiator"] = "localApp"
    mqtt.publish_cmd_payload.assert_called_once_with("irbt-fake-prefix", expected)

    assert cmd.to_json().get("initiator") != "localApp" or cmd.initiator is None, (
        "the stored command must not be mutated -- writing a favourite "
        "back through create/update has to preserve what the app recorded"
    )


@pytest.mark.asyncio
async def test_send_routine_command_via_cmd_topic_without_topic_prefix_raises_immediately() -> None:
    """Same missing-prefix gate as send_simple_command()/watch_live_map()."""
    from roombapy_prime.models import MissionCommandType, RoutineCommand

    mqtt = _mqtt_mock()
    rest = MagicMock()
    robot = PrimeRobot(blid="BLID123", mqtt_client=mqtt, rest_client=rest, irbt_topic_prefix=None)
    cmd = RoutineCommand(command_type=MissionCommandType.START, asset_id="BLID123")

    with pytest.raises(RuntimeError, match="irbt_topic_prefix"):
        await robot.send_routine_command_via_cmd_topic(cmd)

    mqtt.publish_cmd_payload.assert_not_called()


@pytest.mark.asyncio
async def test_send_umi_get_request_publishes_do_args_id_payload() -> None:
    """NEW (this session) -- EXPERIMENTAL, UNCONFIRMED path, see the
    method's own docstring for the full hypothesis and risk caveat.
    Verifies the exact payload shape found as a literal string in
    libcorebase.so: {"do": "get", "args": [...], "id": ...}."""
    robot, mqtt, _rest = _robot_with_mocks()

    await robot.send_umi_get_request(["pose"], request_id=7)

    mqtt.publish_cmd_payload.assert_called_once_with(
        "irbt-fake-prefix", {"do": "get", "args": ["pose"], "id": 7}
    )


@pytest.mark.asyncio
async def test_send_umi_get_request_default_request_id() -> None:
    robot, mqtt, _rest = _robot_with_mocks()

    await robot.send_umi_get_request(["pose"])

    mqtt.publish_cmd_payload.assert_called_once_with(
        "irbt-fake-prefix", {"do": "get", "args": ["pose"], "id": 1}
    )


@pytest.mark.asyncio
async def test_send_umi_get_request_without_topic_prefix_raises_immediately() -> None:
    """Same missing-prefix gate as the other cmd_topic()-based methods."""
    mqtt = _mqtt_mock()
    rest = MagicMock()
    robot = PrimeRobot(blid="BLID123", mqtt_client=mqtt, rest_client=rest, irbt_topic_prefix=None)

    with pytest.raises(RuntimeError, match="irbt_topic_prefix"):
        await robot.send_umi_get_request(["pose"])

    mqtt.publish_cmd_payload.assert_not_called()


@pytest.mark.filterwarnings("ignore:PrimeRobot.*:DeprecationWarning")
@pytest.mark.asyncio
async def test_rest_backed_methods_delegate_directly() -> None:
    robot, _mqtt, rest = _robot_with_mocks()

    async def fake_get_map_metadata(p2map_id: str) -> dict:
        assert p2map_id == "map1"
        return {"id": "map1"}

    rest.get_map_metadata = fake_get_map_metadata

    result = await robot.get_map_metadata("map1")
    assert result == {"id": "map1"}


async def _wait_until(predicate, timeout: float = 1.0) -> None:
    """Small polling helper -- subscribe() runs via asyncio.to_thread, so
    there's a real (if tiny) race between scheduling that thread and the
    test being able to inspect its side effects. A short poll is more
    robust than a single fixed sleep."""
    waited = 0.0
    step = 0.01
    while not predicate() and waited < timeout:
        await asyncio.sleep(step)
        waited += step
    assert predicate(), f"condition not met within {timeout}s"


@pytest.mark.asyncio
async def test_watch_state_yields_deltas_as_they_arrive() -> None:
    robot, mqtt, _rest = _robot_with_mocks()
    _never_disconnects(mqtt)
    captured: dict = {}

    def fake_subscribe(topic, callback):
        captured["topic"] = topic
        captured["callback"] = callback

    mqtt.subscribe.side_effect = fake_subscribe

    agen = robot.watch_state()
    next_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "callback" in captured)

    # shadow_topic() itself is a MagicMock call here -- its actual
    # string-construction logic is covered by test_mqtt_client.py's
    # test_shadow_topic_helper against the real implementation. Here we
    # only confirm watch_state() asked for the right thing.
    mqtt.shadow_topic.assert_called_once_with("update/delta", named=None)

    captured["callback"](ShadowResponse(topic=captured["topic"], payload={"binPause": True}))
    result = await next_task

    assert result.payload == {"binPause": True}

    await agen.aclose()
    mqtt.unsubscribe.assert_called_once_with(captured["topic"], captured["callback"])


@pytest.mark.asyncio
async def test_watch_state_named_uses_named_shadow_delta_topic() -> None:
    robot, mqtt, _rest = _robot_with_mocks()
    _never_disconnects(mqtt)
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)

    agen = robot.watch_state(named="rw-settings")
    next_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "topic" in captured)

    mqtt.shadow_topic.assert_called_once_with("update/delta", named="rw-settings")

    next_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await next_task
    await agen.aclose()


@pytest.mark.asyncio
async def test_watch_state_delivers_multiple_messages_in_order() -> None:
    robot, mqtt, _rest = _robot_with_mocks()
    _never_disconnects(mqtt)
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)

    agen = robot.watch_state()
    first_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "callback" in captured)

    captured["callback"](ShadowResponse(topic=captured["topic"], payload={"n": 1}))
    captured["callback"](ShadowResponse(topic=captured["topic"], payload={"n": 2}))

    first = await first_task
    second = await agen.__anext__()

    assert first.payload == {"n": 1}
    assert second.payload == {"n": 2}

    await agen.aclose()


# =========================================================================
# Reconnect-after-disconnect (this session, reconnect hardening -- see
# mqtt_client.py's wait_for_disconnect()/reconnect() docstrings). Previously
# a dropped connection left this generator hung on an empty queue forever,
# with no signal to the caller anything was wrong.
# =========================================================================


@pytest.mark.asyncio
async def test_watch_topic_reconnect_uses_relogin_when_available() -> None:
    """CORRECTED (this session, prompted by a real field report: an
    integration stuck permanently reconnecting-but-never-succeeding),
    then NARROWED (self-review, same session): reconnect() alone is
    same-token by design -- if a disconnect lands after the token has
    already expired, blindly reusing it would retry forever without
    ever being able to succeed. But relogging in on EVERY reconnect
    (even for an ordinary transient blip with a still-valid token)
    would trade a fast MQTT-only reconnect for a full auth round-trip
    unconditionally -- so a relogin only happens when the token is
    actually at/near expiry (seconds_until_token_refresh_due() == 0.0,
    simulated here), not on every reconnect regardless of token
    freshness."""
    from roombapy_prime.auth import CloudCredentials, ConnectionToken, LoginResult
    from roombapy_prime.prime_robot import PrimeRobot

    mqtt = _mqtt_mock()
    rest = MagicMock()
    mqtt.seconds_until_token_refresh_due.return_value = 0.0  # token due for refresh
    # A real drop, not one of our own token refreshes -- a bare
    # MagicMock would answer truthy and the watcher would skip the
    # reconnect this test is about.
    mqtt.last_disconnect_was_deliberate = False

    fresh_token = ConnectionToken(
        client_id="c2", iot_token="fresh-token", iot_signature="s2",
        iot_authorizer_name="a", expires=999999, devices=["BLID123"],
    )
    fresh_login_result = LoginResult(
        mqtt_endpoint="mqtt.example.invalid", http_base="https://h.invalid",
        http_base_auth="https://ha.invalid",
        credentials=CloudCredentials(access_key_id="ak", secret_key="sk", session_token="st", cognito_id="c"),
        robots={"BLID123": {}}, connection_tokens=[fresh_token], raw={},
        irbt_topic_prefix="irbt-fake-prefix",
    )
    relogin = AsyncMock(return_value=fresh_login_result)

    robot = PrimeRobot(
        blid="BLID123", mqtt_client=mqtt, rest_client=rest,
        irbt_topic_prefix="irbt-fake-prefix", relogin=relogin,
    )

    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)

    disconnect_event = asyncio.Event()
    call_count = 0

    async def fake_wait_for_disconnect():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            await disconnect_event.wait()
            return "connection lost"
        await asyncio.Event().wait()

    mqtt.wait_for_disconnect = AsyncMock(side_effect=fake_wait_for_disconnect)
    mqtt.replace_token = AsyncMock()
    mqtt.reconnect = AsyncMock()

    agen = robot.watch_state()
    next_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "callback" in captured)

    disconnect_event.set()
    await _wait_until(lambda: mqtt.replace_token.called)

    relogin.assert_awaited_once()
    mqtt.replace_token.assert_called_once()
    passed_token = mqtt.replace_token.call_args.args[0]
    assert passed_token.iot_token == "fresh-token"
    # The plain, same-token path must NOT have been used when relogin
    # was available -- that's the entire point of this fix.
    mqtt.reconnect.assert_not_called()

    captured["callback"](ShadowResponse(topic=captured["topic"], payload={"after": "relogin_reconnect"}))
    result = await next_task
    assert result.payload == {"after": "relogin_reconnect"}

    await agen.aclose()


@pytest.mark.asyncio
async def test_watch_topic_reconnect_skips_relogin_when_token_still_valid() -> None:
    """The other half of the narrowing above: an ordinary transient
    disconnect with a still-valid token must use the fast, same-token
    reconnect() -- NOT pay for a full relogin it doesn't need."""
    from unittest.mock import AsyncMock

    robot, mqtt, _rest = _robot_with_mocks()
    robot._relogin = AsyncMock()
    mqtt.seconds_until_token_refresh_due.return_value = 300.0  # plenty of time left

    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)
    disconnect_event = asyncio.Event()
    call_count = 0

    async def fake_wait_for_disconnect():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            await disconnect_event.wait()
            return "connection lost"
        await asyncio.Event().wait()

    mqtt.wait_for_disconnect = AsyncMock(side_effect=fake_wait_for_disconnect)
    mqtt.reconnect = AsyncMock()

    agen = robot.watch_state()
    next_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "callback" in captured)

    disconnect_event.set()
    await _wait_until(lambda: mqtt.reconnect.called)

    robot._relogin.assert_not_awaited()
    mqtt.replace_token.assert_not_called()

    captured["callback"](ShadowResponse(topic=captured["topic"], payload={"after": "reconnect"}))
    await next_task
    await agen.aclose()


@pytest.mark.asyncio
async def test_watch_state_reconnects_after_disconnect() -> None:
    """A dropped connection must not end the generator or raise to the
    caller -- it triggers mqtt.reconnect() and resumes delivering deltas
    once reconnected, transparently to the `async for` consumer."""
    robot, mqtt, _rest = _robot_with_mocks()
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)

    disconnect_event = asyncio.Event()
    call_count = 0

    async def fake_wait_for_disconnect():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            await disconnect_event.wait()
            return "connection lost"
        await asyncio.Event().wait()  # subsequent calls: healthy again, never fires

    mqtt.wait_for_disconnect = AsyncMock(side_effect=fake_wait_for_disconnect)
    mqtt.reconnect = AsyncMock()  # succeeds immediately, no side_effect

    agen = robot.watch_state()
    next_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "callback" in captured)

    disconnect_event.set()
    await _wait_until(lambda: mqtt.reconnect.called)
    mqtt.reconnect.assert_called_once()

    # watch_state() re-subscribes with the SAME callback closure after a
    # successful reconnect (see reconnect()'s docstring on why it must be
    # the same closure, not a fresh subscribe() call) -- firing it again
    # simulates "reconnected, and a new delta has now arrived".
    captured["callback"](ShadowResponse(topic=captured["topic"], payload={"after": "reconnect"}))
    result = await next_task

    assert result.payload == {"after": "reconnect"}

    await agen.aclose()


@pytest.mark.asyncio
async def test_an_unacknowledged_resubscribe_really_is_retried() -> None:
    """Review finding (0.5.0b1; 0.4.x too): the branch for "reconnected,
    but the subscriptions were never acknowledged" promised a retry and
    never made one. The generation bumped for its own reconnect read, at
    the top of the loop, as another watcher's -- and the loop broke out
    with "another watcher already reconnected"."""
    robot, mqtt, _rest = _robot_with_mocks()
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)
    disconnect_event = asyncio.Event()
    calls = 0

    async def fake_wait_for_disconnect():
        nonlocal calls
        calls += 1
        if calls == 1:
            await disconnect_event.wait()
            return "connection lost"
        await asyncio.Event().wait()

    mqtt.wait_for_disconnect = AsyncMock(side_effect=fake_wait_for_disconnect)
    mqtt.reconnect = AsyncMock()
    mqtt.resubscribe_still_unconfirmed.side_effect = [["t/delta"], []]

    agen = robot.watch_state()
    next_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "callback" in captured)
    disconnect_event.set()
    await _wait_until(lambda: mqtt.reconnect.await_count == 2, timeout=6.0)

    captured["callback"](ShadowResponse(topic=captured["topic"], payload={"after": "retry"}))
    assert (await next_task).payload == {"after": "retry"}
    await agen.aclose()


@pytest.mark.asyncio
async def test_watch_state_retries_reconnect_with_backoff_on_failure() -> None:
    """If mqtt.reconnect() itself fails, watch_state() must retry rather
    than give up -- verified here with a fake that fails twice before
    succeeding. Real asyncio waits, not a patched asyncio.sleep (that
    would starve the callback/subscribe simulation this test relies
    on), scaled down by `_short_reconnect_waits`."""
    robot, mqtt, _rest = _robot_with_mocks()
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)

    disconnect_event = asyncio.Event()
    call_count = 0

    async def fake_wait_for_disconnect():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            await disconnect_event.wait()
            return "connection lost"
        await asyncio.Event().wait()

    mqtt.wait_for_disconnect = AsyncMock(side_effect=fake_wait_for_disconnect)
    mqtt.reconnect = AsyncMock(side_effect=[RuntimeError("still down"), RuntimeError("still down"), None])

    agen = robot.watch_state()
    next_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "callback" in captured)

    disconnect_event.set()
    await _wait_until(lambda: mqtt.reconnect.call_count == 3, timeout=5.0)

    captured["callback"](ShadowResponse(topic=captured["topic"], payload={"after": "retry"}))
    result = await next_task
    assert result.payload == {"after": "retry"}

    await agen.aclose()


@pytest.mark.asyncio
async def test_watch_state_outer_cancellation_does_not_leak_tasks() -> None:
    """Regression test for a real bug found while building the reconnect
    logic above: if the generator itself is cancelled (agen.aclose()/
    task.cancel()) while BOTH the queue-get and disconnect-wait race
    tasks are still pending, both must be cleaned up -- not just
    whichever one would have "lost" a normal race. Passing here mainly
    means pytest-homeassistant-custom-component's lingering-task check
    doesn't fail after this test.
    """
    robot, mqtt, _rest = _robot_with_mocks()
    _never_disconnects(mqtt)
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)

    agen = robot.watch_state()
    next_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "callback" in captured)

    next_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await next_task
    await agen.aclose()


@pytest.mark.asyncio
async def test_watch_live_map_subscribes_to_fixed_topic() -> None:
    """Corrected design (11. Juli, see PRIME_APP_GAP_ANALYSIS): the topic
    is a fixed pattern via mqtt.livemap_topic(), NOT derived from
    get_live_map_stream()'s REST response."""
    robot, mqtt, rest = _robot_with_mocks()
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)
    mqtt.livemap_topic.return_value = "irbt-fake-prefix/BLID123/livemap/update"

    async def fake_get_live_map_stream(blid: str):
        from roombapy_prime.models import LiveMapStreamInit
        return LiveMapStreamInit(mqtt_topic="unused-should-not-matter")

    rest.get_live_map_stream = fake_get_live_map_stream

    agen = robot.watch_live_map(keep_alive_interval=999.0)
    next_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "topic" in captured)

    mqtt.livemap_topic.assert_called_once_with("irbt-fake-prefix")
    assert captured["topic"] == "irbt-fake-prefix/BLID123/livemap/update"

    captured["callback"](ShadowResponse(
        topic=captured["topic"],
        payload={"pos_update": {"cur_path": [1, 0.0, 0.0, 0.0, 0, 1783704212]}},
    ))
    result = await next_task

    assert isinstance(result, PositionUpdateMessage)
    assert result.updates[0].point == (0.0, 0.0)

    await agen.aclose()
    mqtt.unsubscribe.assert_called_once_with(captured["topic"], captured["callback"])


@pytest.mark.asyncio
async def test_watch_live_map_without_topic_prefix_raises_immediately() -> None:
    mqtt = _mqtt_mock()
    rest = MagicMock()
    robot = PrimeRobot(blid="BLID123", mqtt_client=mqtt, rest_client=rest, irbt_topic_prefix=None)

    agen = robot.watch_live_map()
    with pytest.raises(RuntimeError, match="irbt_topic_prefix"):
        await agen.__anext__()

    mqtt.subscribe.assert_not_called()


@pytest.mark.asyncio
async def test_watch_live_map_sends_periodic_keep_alive() -> None:
    robot, mqtt, rest = _robot_with_mocks()
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)
    mqtt.livemap_topic.return_value = "irbt-fake-prefix/BLID123/livemap/update"

    keep_alive_calls = []

    async def fake_get_live_map_stream(blid: str):
        keep_alive_calls.append(blid)
        from roombapy_prime.models import LiveMapStreamInit
        return LiveMapStreamInit(mqtt_topic="ignored")

    rest.get_live_map_stream = fake_get_live_map_stream

    agen = robot.watch_live_map(keep_alive_interval=0.05)
    next_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "topic" in captured)

    # let a couple of keep-alive intervals elapse
    await asyncio.sleep(0.2)

    next_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await next_task
    await agen.aclose()

    assert len(keep_alive_calls) >= 2


@pytest.mark.asyncio
async def test_watch_live_map_pings_again_right_after_a_reconnect() -> None:
    """1.0.1, app 3.4.1 (`withKeepAliveOnReconnect`): the robot stops
    publishing when the connection drops. Resuming the subscription is
    not enough; the keep-alive is asked at once, not a whole interval
    later."""
    robot, mqtt, rest = _robot_with_mocks()
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)
    mqtt.livemap_topic.return_value = "irbt-fake-prefix/BLID123/livemap/update"
    pings = []

    async def fake_get_live_map_stream(blid: str):
        pings.append(blid)
        from roombapy_prime.models import LiveMapStreamInit
        return LiveMapStreamInit(mqtt_topic="ignored")

    rest.get_live_map_stream = fake_get_live_map_stream
    drop = asyncio.Event()
    calls = 0

    async def fake_wait_for_disconnect(*_args):
        nonlocal calls
        calls += 1
        if calls == 1:
            await drop.wait()
            return "connection lost"
        await asyncio.Event().wait()

    mqtt.wait_for_disconnect = AsyncMock(side_effect=fake_wait_for_disconnect)
    mqtt.reconnect = AsyncMock()

    agen = robot.watch_live_map(keep_alive_interval=999.0)
    next_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: len(pings) == 1)

    drop.set()
    await _wait_until(lambda: mqtt.reconnect.called)
    await _wait_until(lambda: len(pings) == 2)

    next_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await next_task
    await agen.aclose()


@pytest.mark.asyncio
async def test_watch_live_map_yields_map_update_message() -> None:
    robot, mqtt, rest = _robot_with_mocks()
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)
    mqtt.livemap_topic.return_value = "irbt-fake-prefix/BLID123/livemap/update"

    agen = robot.watch_live_map(keep_alive_interval=999.0)
    next_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "topic" in captured)

    captured["callback"](ShadowResponse(
        topic=captured["topic"],
        payload={"map_update": {"livemap_url": "https://example.invalid/m.png"}},
    ))
    result = await next_task

    assert isinstance(result, MapUpdateMessage)
    assert result.livemap_url == "https://example.invalid/m.png"

    await agen.aclose()


@pytest.mark.asyncio
async def test_watch_live_map_propagates_unrecognized_shape_as_error() -> None:
    """SYNTHETIC -- confirms an unrecognized message shape on a never
    live-tested channel surfaces loudly to the caller instead of being
    silently dropped (see watch_live_map()'s docstring)."""
    robot, mqtt, rest = _robot_with_mocks()
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)
    mqtt.livemap_topic.return_value = "irbt-fake-prefix/BLID123/livemap/update"

    agen = robot.watch_live_map(keep_alive_interval=999.0)
    next_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "topic" in captured)

    captured["callback"](ShadowResponse(topic=captured["topic"], payload={"something_else": True}))

    with pytest.raises(ValueError, match="Unrecognized"):
        await next_task

    await agen.aclose()


# --- proactive token refresh ---------------------------------------------

@pytest.mark.asyncio
async def test_connect_without_relogin_never_starts_refresh_task() -> None:
    """Existing behaviour, unchanged: no relogin passed -> no task."""
    robot, mqtt, _rest = _robot_with_mocks()
    mqtt.connect = AsyncMock()

    await robot.connect()

    assert robot._refresh_task is None


@pytest.mark.asyncio
async def test_connect_with_relogin_starts_refresh_task_disconnect_stops_it() -> None:
    robot, mqtt, _rest = _robot_with_mocks()
    mqtt.connect = AsyncMock()
    mqtt.disconnect = AsyncMock()
    mqtt.seconds_until_token_refresh_due.return_value = None  # never actually fires

    async def fake_relogin():
        raise AssertionError("should never be called -- refresh never due in this test")

    robot._relogin = fake_relogin

    await robot.connect()
    task = robot._refresh_task
    assert task is not None

    await robot.disconnect()

    assert robot._refresh_task is None
    assert task.done()
    # the loop may have finished naturally (seconds_until_token_refresh_due
    # returned None right away) or been cancelled by disconnect() -- both
    # are fine; what matters is it didn't raise anything else
    if not task.cancelled():
        assert task.exception() is None


@pytest.mark.asyncio
async def test_refresh_loop_relogins_and_replaces_token_then_stops() -> None:
    robot, mqtt, _rest = _robot_with_mocks()
    # due now; still due under the lock; the new token is not due; then
    # no longer schedulable -- exactly one refresh, then return.
    mqtt.seconds_until_token_refresh_due.side_effect = [0.0, 0.0, 3000.0, None]

    relogin_call_count = 0

    async def fake_relogin():
        nonlocal relogin_call_count
        relogin_call_count += 1
        login_result = MagicMock()
        login_result.token_for_blid.return_value = "new-token-sentinel"
        return login_result

    robot._relogin = fake_relogin

    await robot._refresh_loop()

    assert relogin_call_count == 1
    mqtt.replace_token.assert_called_once_with("new-token-sentinel")


@pytest.mark.asyncio
async def test_refresh_loop_never_refreshes_when_expiry_unknown() -> None:
    robot, mqtt, _rest = _robot_with_mocks()
    mqtt.seconds_until_token_refresh_due.return_value = None

    async def fake_relogin():
        raise AssertionError("must not be called when expiry is unknown")

    robot._relogin = fake_relogin

    await robot._refresh_loop()  # must return immediately, not hang or call relogin

    mqtt.replace_token.assert_not_called()


@pytest.mark.asyncio
async def test_refresh_loop_retries_after_a_failed_refresh_instead_of_dying() -> None:
    """HARDENED (this session, prompted by a real field report: an
    integration stuck permanently reconnecting, surviving even
    multiple full application restarts). Previously, ANY exception
    from relogin()/replace_token() here would propagate out of this
    fire-and-forget background task and kill it silently -- no further
    proactive refresh would EVER happen again for this PrimeRobot's
    lifetime, no log, nothing. This test asserts a failed attempt is
    retried, not fatal to the loop."""
    import roombapy_prime.prime_robot as prime_robot_module

    robot, mqtt, _rest = _robot_with_mocks()
    # First check: refresh due immediately. Second check (after the
    # retry sleep): also due immediately, so the retried attempt fires
    # right away too. Third check: no longer schedulable -- loop must
    # stop after exactly one failure + one successful retry.
    mqtt.seconds_until_token_refresh_due.side_effect = [0.0, 0.0, 0.0, 0.0, 3000.0, None]

    relogin_call_count = 0

    async def fake_relogin():
        nonlocal relogin_call_count
        relogin_call_count += 1
        if relogin_call_count == 1:
            raise ConnectionError("transient network blip")
        login_result = MagicMock()
        login_result.token_for_blid.return_value = "new-token-sentinel"
        return login_result

    robot._relogin = fake_relogin
    robot._REFRESH_RETRY_SECONDS = 0.0  # don't actually slow the test down

    sleep_calls: list[float] = []
    real_sleep = asyncio.sleep

    async def fake_sleep(seconds):
        sleep_calls.append(seconds)
        await real_sleep(0)  # yield control without really waiting

    with patch.object(prime_robot_module.asyncio, "sleep", fake_sleep):
        await robot._refresh_loop()

    assert relogin_call_count == 2, "the loop must retry after the first failure, not give up"
    mqtt.replace_token.assert_called_once_with("new-token-sentinel")


@pytest.mark.asyncio
async def test_refresh_loop_skips_a_refresh_a_watcher_already_did() -> None:
    """A watcher that reconnected with a due token has logged in; the
    loop's wait was computed from the old token (review finding)."""
    robot, mqtt, _rest = _robot_with_mocks()
    mqtt.seconds_until_token_refresh_due.side_effect = [0.0, 3000.0, None]
    relogin = AsyncMock()
    robot._relogin = relogin

    await robot._refresh_loop()

    relogin.assert_not_awaited()
    mqtt.replace_token.assert_not_awaited()


@pytest.mark.asyncio
async def test_refresh_loop_does_not_spin_on_a_token_that_is_due_at_once(caplog) -> None:
    """A new token already inside the margin made the next wait zero:
    7,645 logins in two seconds in the review's reproduction."""
    import roombapy_prime.prime_robot as prime_robot_module

    robot, mqtt, _rest = _robot_with_mocks()
    mqtt.seconds_until_token_refresh_due.side_effect = [0.0, 0.0, 0.0, None]
    login_result = MagicMock()
    login_result.token_for_blid.return_value = "tok"
    robot._relogin = AsyncMock(return_value=login_result)
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    with patch.object(prime_robot_module.asyncio, "sleep", fake_sleep):
        await robot._refresh_loop()

    assert sleeps == [0.0, robot._REFRESH_RETRY_SECONDS]
    assert "due for refresh at once" in caplog.text



@pytest.mark.asyncio
async def test_the_refresh_warnings_name_no_robot(caplog) -> None:
    """0.8.2: the three token-refresh warnings named the robot by its
    full id; they show its last four characters."""
    import roombapy_prime.prime_robot as prime_robot_module

    robot, mqtt, _rest = _robot_with_mocks()
    robot.blid = "0123456789ABCDEF"
    mqtt.seconds_until_token_refresh_due.side_effect = [0.0, 0.0, 0.0, None]
    robot._relogin = AsyncMock(side_effect=[TimeoutError("timed out"), RuntimeError("no"), MagicMock()])

    async def fake_sleep(_seconds):
        return None

    with patch.object(prime_robot_module.asyncio, "sleep", fake_sleep):
        await robot._refresh_loop()

    assert "0123456789ABCDEF" not in caplog.text
    assert "…CDEF" in caplog.text


# --- backpressure ---------------------------------------------------------

@pytest.mark.asyncio
async def test_put_with_backpressure_drops_oldest_when_full(caplog) -> None:
    """Unit-level test of the backpressure helper itself, rather than
    driving it through the full generator+thread-bridge machinery --
    that path already has flaky timing (asyncio.Queue's internal
    waiter wakeup isn't synchronous with call_soon_threadsafe, making
    "push 3 before consuming any" hard to assert deterministically
    through the public watch_*() interface). The generator's use of
    this helper is already exercised by the "delivers every message"
    tests above; this isolates the drop-oldest + logging behaviour."""
    import logging

    from roombapy_prime.prime_robot import _put_with_backpressure

    queue: asyncio.Queue = asyncio.Queue(maxsize=2)
    queue.put_nowait("a")
    queue.put_nowait("b")

    with caplog.at_level(logging.WARNING):
        _put_with_backpressure(queue, "c", "some/topic")

    assert queue.qsize() == 2
    assert queue.get_nowait() == "b"  # "a" (oldest) was dropped
    assert queue.get_nowait() == "c"
    assert "full" in caplog.text
    assert "some/topic" in caplog.text


@pytest.mark.asyncio
async def test_put_with_backpressure_no_drop_when_not_full() -> None:
    from roombapy_prime.prime_robot import _put_with_backpressure

    queue: asyncio.Queue = asyncio.Queue(maxsize=2)
    queue.put_nowait("a")

    _put_with_backpressure(queue, "b", "some/topic")

    assert queue.qsize() == 2
    assert queue.get_nowait() == "a"
    assert queue.get_nowait() == "b"


@pytest.mark.asyncio
async def test_put_with_backpressure_dropping_an_exception_logs_error_level(caplog) -> None:
    """NEU -- verlorener Fehler wird als ERROR geloggt, nicht WARNING,
    damit er nicht in der Masse gewoehnlicher Drops untergeht (siehe
    _put_with_backpressure()'s Docstring)."""
    import logging

    from roombapy_prime.prime_robot import _put_with_backpressure

    queue: asyncio.Queue = asyncio.Queue(maxsize=1)
    queue.put_nowait(ValueError("boom"))

    with caplog.at_level(logging.WARNING):
        _put_with_backpressure(queue, "normal message", "some/topic")

    error_records = [r for r in caplog.records if r.levelname == "ERROR"]
    assert len(error_records) == 1
    assert "an ERROR was dropped" in error_records[0].message
    assert queue.get_nowait() == "normal message"


# =========================================================================
# Systematic review finding (thirteenth session): almost all thin
# REST passthrough wrappers on PrimeRobot had no test at all (coverage
# report showed 81% for prime_robot.py, almost entirely unused wrapper
# lines). Table-driven instead of 20 individual tests -- create_autospec
# also automatically checks that the call signatures match the real
# PrimeRestClient class (would have caught the earlier missing-wrapper
# finding even before any manual review).
# =========================================================================


def _robot_with_autospec_rest() -> tuple[PrimeRobot, MagicMock]:
    mqtt = _mqtt_mock()
    rest = create_autospec(PrimeRestClient, instance=True)
    robot = PrimeRobot(
        blid="BLID123", mqtt_client=mqtt, rest_client=rest,
        irbt_topic_prefix="irbt-fake-prefix",
    )
    return robot, rest


@pytest.mark.filterwarnings("ignore:PrimeRobot.*:DeprecationWarning")
@pytest.mark.asyncio
async def test_get_active_map_versions_delegates() -> None:
    robot, rest = _robot_with_autospec_rest()
    rest.get_active_map_versions.return_value = [{"id": "map1"}]

    result = await robot.get_active_map_versions()

    rest.get_active_map_versions.assert_awaited_once_with("BLID123")
    assert result == [{"id": "map1"}]


@pytest.mark.filterwarnings("ignore:PrimeRobot.*:DeprecationWarning")
@pytest.mark.asyncio
async def test_get_map_geojson_link_delegates() -> None:
    """NEW (thirteenth session)."""
    robot, rest = _robot_with_autospec_rest()
    rest.get_map_geojson_link.return_value = {"link": "https://example.invalid/x"}

    result = await robot.get_map_geojson_link("map1", "3")

    rest.get_map_geojson_link.assert_awaited_once_with("map1", "3")
    assert result == {"link": "https://example.invalid/x"}


@pytest.mark.filterwarnings("ignore:PrimeRobot.*:DeprecationWarning")
@pytest.mark.asyncio
async def test_download_map_bundle_delegates() -> None:
    """NEW (thirteenth session)."""
    robot, rest = _robot_with_autospec_rest()
    rest.download_map_bundle.return_value = b"fake-bytes"

    result = await robot.download_map_bundle("https://example.invalid/bundle.tar.gz")

    rest.download_map_bundle.assert_awaited_once_with("https://example.invalid/bundle.tar.gz")
    assert result == b"fake-bytes"


@pytest.mark.asyncio
async def test_get_favorites_delegates_and_warns() -> None:
    robot, rest = _robot_with_autospec_rest()
    rest.get_favorites.return_value = []
    rest.create_favorite.return_value = {"created": True}
    rest.update_favorite.return_value = {"updated": True}
    rest.delete_favorite.return_value = {"deleted": True}
    favorite = MagicMock()

    with pytest.warns(DeprecationWarning, match=r"prime_rest\(\)\.get_favorites"):
        assert await robot.get_favorites() == []
    rest.get_favorites.assert_awaited_once_with()
    del favorite


@pytest.mark.filterwarnings("ignore:PrimeRobot.*:DeprecationWarning")
@pytest.mark.asyncio
async def test_get_mission_history_delegates_with_kwargs() -> None:
    robot, rest = _robot_with_autospec_rest()
    rest.get_mission_history.return_value = {"missions": []}

    result = await robot.get_mission_history("BLID123", max_reports=5)

    rest.get_mission_history.assert_awaited_once_with(
        "BLID123",
        max_reports=5,
        max_age=None,
        filter_type=None,
        exclusive_start_timestamp=None,
        supported_done_codes=None,
    )
    assert result == {"missions": []}


@pytest.mark.filterwarnings("ignore:PrimeRobot.*:DeprecationWarning")
@pytest.mark.asyncio
async def test_schedules_crud_delegate() -> None:
    robot, rest = _robot_with_autospec_rest()
    rest.get_schedules.return_value = {"schedules": []}
    rest.create_schedules.return_value = {"created": True}
    rest.update_schedules.return_value = {"updated": True}
    rest.delete_schedule.return_value = {"deleted": True}

    assert await robot.get_schedules("hh1") == {"schedules": []}
    rest.get_schedules.assert_awaited_once_with("hh1")

    assert await robot.create_schedules("hh1", []) == {"created": True}
    rest.create_schedules.assert_awaited_once_with("hh1", [])

    assert await robot.update_schedules("hh1", "sched1", []) == {"updated": True}
    rest.update_schedules.assert_awaited_once_with("hh1", "sched1", [])

    assert await robot.delete_schedule("hh1", "sched1") == {"deleted": True}
    rest.delete_schedule.assert_awaited_once_with("hh1", "sched1")


@pytest.mark.asyncio
async def test_dnd_settings_delegate_and_warn() -> None:
    robot, rest = _robot_with_autospec_rest()
    rest.get_user_households.return_value = {"households": []}
    rest.get_dnd_settings.return_value = {"enabled": False}
    rest.set_dnd_settings.return_value = {"ok": True}
    rest.get_cleaning_profiles.return_value = {"profiles": []}
    rest.get_default_routines.return_value = {"routines": []}

    with pytest.warns(DeprecationWarning):
        assert await robot.get_dnd_settings("hh1") == {"enabled": False}
    rest.get_dnd_settings.assert_awaited_once_with("hh1")

    with pytest.warns(DeprecationWarning):
        assert await robot.set_dnd_settings("hh1", {"enabled": True}) == {"ok": True}
    rest.set_dnd_settings.assert_awaited_once_with("hh1", {"enabled": True})


@pytest.mark.filterwarnings("ignore:PrimeRobot.*:DeprecationWarning")
@pytest.mark.asyncio
async def test_robot_parts_and_serial_number_delegate() -> None:
    """NEW (session 15) -- confirmed from base_roomba_config.json."""
    robot, rest = _robot_with_autospec_rest()
    rest.get_robot_parts.return_value = {"parts": []}
    rest.reset_robot_parts.return_value = {"ok": True}
    rest.get_serial_number_data.return_value = {"serial": "abc123"}

    assert await robot.get_robot_parts() == {"parts": []}
    rest.get_robot_parts.assert_awaited_once_with("BLID123")

    assert await robot.reset_robot_parts(["35"]) == {"ok": True}
    rest.reset_robot_parts.assert_awaited_once_with("BLID123", ["35"], None)

    assert await robot.get_serial_number_data() == {"serial": "abc123"}
    rest.get_serial_number_data.assert_awaited_once_with("BLID123")


@pytest.mark.asyncio
async def test_time_estimates_delegate_with_the_robots_blid() -> None:
    robot, rest = _robot_with_autospec_rest()
    rest.poll_echo_value.return_value = {"ok": True}
    rest.get_time_estimates.return_value = {"minutes": 30}
    rest.reset_robot.return_value = {"reset": True}
    rest.get_notifications.return_value = {"events": []}

    # No argument: the wrapper knows its own blid, and the body is a
    # single robot_id field.
    with pytest.warns(DeprecationWarning):
        assert await robot.get_time_estimates() == {"minutes": 30}
    rest.get_time_estimates.assert_awaited_once_with(robot.blid)


# =========================================================================
# watch_mission_timeline() (this session) -- EXPLORATORY, see its own
# docstring for exact confidence level. Mirrors watch_state()'s own test
# structure, since both now share _watch_topic() as their common core.
# =========================================================================


@pytest.mark.asyncio
async def test_watch_mission_timeline_subscribes_to_correct_topic() -> None:
    robot, mqtt, _rest = _robot_with_mocks()
    robot._irbt_topic_prefix = "irbt-prefix"
    _never_disconnects(mqtt)
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)

    agen = robot.watch_mission_timeline()
    next_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "callback" in captured)

    mqtt.mission_timeline_topic.assert_called_once_with("irbt-prefix", report=True)

    captured["callback"](ShadowResponse(topic=captured["topic"], payload={"phase": "run"}))
    result = await next_task

    assert result.payload == {"phase": "run"}

    await agen.aclose()


@pytest.mark.asyncio
async def test_watch_mission_timeline_without_irbt_prefix_raises() -> None:
    """Same guard as send_simple_command()/watch_live_map() -- this
    topic is built from irbt_topic_prefix, which isn't always
    available (see LoginResult's own docstring)."""
    robot, _mqtt, _rest = _robot_with_mocks()
    robot._irbt_topic_prefix = None

    with pytest.raises(ValueError, match="irbt_topic_prefix"):
        await robot.watch_mission_timeline().__anext__()


@pytest.mark.asyncio
async def test_watch_mission_timeline_reconnects_after_disconnect() -> None:
    """Confirms the shared _watch_topic() reconnect-hardening (see
    watch_state()'s own equivalent test) also applies to this newer
    method, not just the original one it was extracted from."""
    robot, mqtt, _rest = _robot_with_mocks()
    robot._irbt_topic_prefix = "irbt-prefix"
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)

    disconnect_event = asyncio.Event()
    call_count = 0

    async def fake_wait_for_disconnect():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            await disconnect_event.wait()
            return "connection lost"
        await asyncio.Event().wait()

    mqtt.wait_for_disconnect = AsyncMock(side_effect=fake_wait_for_disconnect)
    mqtt.reconnect = AsyncMock()

    agen = robot.watch_mission_timeline()
    next_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "callback" in captured)

    disconnect_event.set()
    await _wait_until(lambda: mqtt.reconnect.called)
    mqtt.reconnect.assert_called_once()

    captured["callback"](ShadowResponse(topic=captured["topic"], payload={"phase": "run"}))
    result = await next_task

    assert result.payload == {"phase": "run"}

    await agen.aclose()


# =========================================================================
# watch_rejected_commands() (this session) -- same confidence level and
# reasoning as watch_mission_timeline(), see its own docstring. Directly
# complements the already-live-confirmed send_simple_command().
# =========================================================================


@pytest.mark.asyncio
async def test_watch_rejected_commands_subscribes_to_correct_topic() -> None:
    robot, mqtt, _rest = _robot_with_mocks()
    robot._irbt_topic_prefix = "irbt-prefix"
    _never_disconnects(mqtt)
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)

    agen = robot.watch_rejected_commands()
    next_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "callback" in captured)

    mqtt.rejected_report_topic.assert_called_once_with("irbt-prefix")

    captured["callback"](ShadowResponse(topic=captured["topic"], payload={"reason": "busy"}))
    result = await next_task

    assert result.payload == {"reason": "busy"}

    await agen.aclose()


@pytest.mark.asyncio
async def test_watch_rejected_commands_without_irbt_prefix_raises() -> None:
    robot, _mqtt, _rest = _robot_with_mocks()
    robot._irbt_topic_prefix = None

    with pytest.raises(ValueError, match="irbt_topic_prefix"):
        await robot.watch_rejected_commands().__anext__()


@pytest.mark.asyncio
@pytest.mark.parametrize("report_type", [None, "paddry"])
async def test_watch_dock_reports_subscribes_to_its_topic(report_type) -> None:
    # No test ran this method before (mutmut: every change survived).
    robot, mqtt, _rest = _robot_with_mocks()
    robot._irbt_topic_prefix = "irbt-prefix"
    _never_disconnects(mqtt)
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)

    agen = robot.watch_dock_reports(report_type)
    next_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "callback" in captured)

    mqtt.dock_report_topic.assert_called_once_with("irbt-prefix", report_type)
    assert captured["topic"] is mqtt.dock_report_topic.return_value

    captured["callback"](ShadowResponse(topic="t", payload={"reportType": "paddry"}))
    assert (await next_task).payload == {"reportType": "paddry"}

    await agen.aclose()


@pytest.mark.asyncio
async def test_watch_dock_reports_without_irbt_prefix_raises() -> None:
    robot, _mqtt, _rest = _robot_with_mocks()
    robot._irbt_topic_prefix = None

    with pytest.raises(ValueError, match="^watch_dock_reports\\(\\) needs irbt_topic_prefix"):
        await robot.watch_dock_reports().__anext__()


@pytest.mark.asyncio
async def test_watch_raw_topic_subscribes_to_exact_given_topic() -> None:
    """NEW (this session) -- unlike watch_state()/watch_mission_timeline(),
    this method builds no topic itself -- confirms it subscribes to
    exactly what the caller passes, unmodified."""
    robot, mqtt, _rest = _robot_with_mocks()
    _never_disconnects(mqtt)
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)

    agen = robot.watch_raw_topic("irbt-prefix/things/BLID123/#")
    next_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "callback" in captured)

    assert captured["topic"] == "irbt-prefix/things/BLID123/#"

    captured["callback"](ShadowResponse(topic=captured["topic"], payload={"anything": True}))
    result = await next_task
    assert result.payload == {"anything": True}

    await agen.aclose()
    mqtt.unsubscribe.assert_called_once_with(captured["topic"], captured["callback"])


@pytest.mark.asyncio
async def test_watch_named_shadows_updates_subscribes_to_plus_wildcard() -> None:
    """CONFIRMED SAFE (this session): a single-level ("+") wildcard on
    the shadow-name segment of update/accepted, distinct from the
    multi-level ("#") wildcard already removed elsewhere
    (--watch-aws-tree) after a real connection disruption. Each
    yielded response's own .topic reveals which named shadow it came
    from -- a wildcard subscription resolves to the real topic in the
    actual message, not the wildcard pattern itself."""
    robot, mqtt, _rest = _robot_with_mocks()
    _never_disconnects(mqtt)
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)

    agen = robot.watch_named_shadows_updates()
    next_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "callback" in captured)

    assert captured["topic"] == "$aws/things/BLID123/shadow/name/+/update/accepted"

    resolved_topic = "$aws/things/BLID123/shadow/name/ro-currentstate/update/accepted"
    captured["callback"](ShadowResponse(topic=resolved_topic, payload={"state": {"batPct": 72}}))
    result = await next_task
    assert result.topic == resolved_topic
    assert result.payload == {"state": {"batPct": 72}}

    await agen.aclose()


@pytest.mark.asyncio
async def test_watch_state_aclose_propagates_to_inner_watch_topic_generator() -> None:
    """Regression test for a real bug found this session, while
    extracting _watch_topic() as shared code behind watch_state() AND
    watch_mission_timeline(): a bare `async for x in inner_gen(): yield
    x` does NOT guarantee inner_gen's .aclose() runs when the OUTER
    generator (watch_state() here) is closed -- unsubscribe() in
    _watch_topic()'s own `finally` block silently never fired on
    agen.aclose(), only on natural exhaustion. Fixed via
    contextlib.aclosing() wrapping the inner generator; this test
    exists so a future refactor can't quietly reintroduce the same gap."""
    robot, mqtt, _rest = _robot_with_mocks()
    _never_disconnects(mqtt)
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)

    agen = robot.watch_state()
    next_task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "callback" in captured)

    captured["callback"](ShadowResponse(topic=captured["topic"], payload={"n": 1}))
    await next_task

    await agen.aclose()

    mqtt.unsubscribe.assert_called_once_with(captured["topic"], captured["callback"])


class TestGetHouseholdId:
    """get_household_id() -- handles BOTH possible get_user_households()
    response shapes (see that method's own docstring for why: a single
    household dict with top-level keys, per the CONFIRMED real
    response, vs. a list of dicts, per parse_user_households()'s own
    type hint -- these were never reconciled against a real
    multi-household account)."""

    @pytest.mark.asyncio
    async def test_single_household_dict_shape_with_matching_robot(self) -> None:
        robot, rest = _robot_with_autospec_rest()
        rest.get_user_households.return_value = {
            "household_id": "hh1",
            "household_robots": [{"household_id": "hh1", "robot_id": "BLID123"}],
        }

        result = await robot.get_household_id()

        assert result == "hh1"

    @pytest.mark.asyncio
    async def test_list_of_households_shape_with_matching_robot(self) -> None:
        robot, rest = _robot_with_autospec_rest()
        rest.get_user_households.return_value = [
            {"household_id": "hh1", "household_robots": [{"robot_id": "OTHER_BLID"}]},
            {"household_id": "hh2", "household_robots": [{"robot_id": "BLID123"}]},
        ]

        result = await robot.get_household_id()

        assert result == "hh2"

    @pytest.mark.asyncio
    async def test_no_matching_robot_returns_none_not_raises(self) -> None:
        robot, rest = _robot_with_autospec_rest()
        rest.get_user_households.return_value = {
            "household_id": "hh1",
            "household_robots": [{"robot_id": "SOME_OTHER_BLID"}],
        }

        result = await robot.get_household_id()

        assert result is None

    @pytest.mark.asyncio
    async def test_unexpected_shape_returns_none_not_raises(self) -> None:
        robot, rest = _robot_with_autospec_rest()
        rest.get_user_households.return_value = "totally unexpected string response"

        result = await robot.get_household_id()

        assert result is None


class TestHouseholdLookupWithMismatchedIdentifiers:
    """REAL FIELD CASE (DaRealGuGu): a 16-character BLID
    "0123456789ABCDEF" alongside a 32-character robot_id
    "FEDCBA9876543210FEDCBA9876543210".

    The household lookup used to compare only robot_id == blid, so on
    that account it returned None -- silently, with no error. Every
    household-scoped operation, schedule writes above all, would have
    failed there for reasons that would have looked like anything
    except an identifier mismatch.

    A first attempt to fix this matched against a `blid` attribute on
    the household robot entries. Those entries carry only robot_id and
    never had such a field, so it changed nothing. The identifier we
    actually needed was in the login response all along."""

    def _robot(self, blid, robot_id=None):
        from unittest.mock import MagicMock

        from roombapy_prime.prime_robot import PrimeRobot

        return PrimeRobot(
            blid=blid, mqtt_client=MagicMock(), rest_client=MagicMock(),
            irbt_topic_prefix="v005-irbthbu", robot_id=robot_id,
        )

    def test_robot_id_defaults_to_blid_when_not_supplied(self):
        """Correct wherever the two match, which is every account this
        project had seen before."""
        assert self._robot("SAME123").robot_id == "SAME123"

    def test_a_supplied_robot_id_is_kept_distinct_from_the_blid(self):
        robot = self._robot("0123456789ABCDEF", "FEDCBA9876543210FEDCBA9876543210")

        assert robot.blid == "0123456789ABCDEF"
        assert robot.robot_id == "FEDCBA9876543210FEDCBA9876543210"

    @pytest.mark.asyncio
    async def test_household_is_found_via_robot_id_not_blid(self):
        """The actual regression: the household lists the robot under
        its robot_id, and we know that value only from the login."""
        from unittest.mock import AsyncMock

        robot = self._robot("0123456789ABCDEF", "FEDCBA9876543210FEDCBA9876543210")
        robot._rest.get_user_households = AsyncMock(return_value={
            "household_id": "HH-1",
            "household_robots": [{"robot_id": "FEDCBA9876543210FEDCBA9876543210"}],
        })

        assert await robot.get_household_id() == "HH-1"

    @pytest.mark.asyncio
    async def test_a_genuinely_absent_robot_still_returns_none(self):
        """Widening the match must not turn 'not found' into a false
        positive."""
        from unittest.mock import AsyncMock

        robot = self._robot("BLID-A", "ROBOT-A")
        robot._rest.get_user_households = AsyncMock(return_value={
            "household_id": "HH-1",
            "household_robots": [{"robot_id": "SOMEONE-ELSE"}],
        })

        assert await robot.get_household_id() is None


class TestWrapperSignaturesMatchTheRestClient:
    """PrimeRobot is a thin wrapper over PrimeRestClient. When the two
    drift apart, the failure is a TypeError raised before anything
    reaches the network.

    THIS HAPPENED (a28): `response_type` was added to the REST client
    and not to the wrapper. A field experiment that was supposed to try
    three request shapes died on all three before a single request left
    the machine -- and the script then announced that the parameter had
    been ruled out, which was false. An entire testing round produced
    nothing but a wrong conclusion.

    A signature mismatch is trivially detectable and expensive to miss,
    which is exactly what a test is for."""

    _WRAPPED = [
        "edit_map", "edit_map_v2", "get_robot_parts", "get_favorites",
        "get_schedules", "get_schedules_raw", "get_clean_score_raw", "get_automations_raw",
        "get_dnd_settings_raw",
        "get_mission_history",
        "get_active_map_versions",
    ]

    @pytest.mark.parametrize("name", _WRAPPED)
    def test_the_wrapper_accepts_everything_the_client_does(self, name):
        import inspect

        from roombapy_prime.prime_robot import PrimeRobot
        from roombapy_prime.rest_client import PrimeRestClient

        wrapper = getattr(PrimeRobot, name, None)
        client = getattr(PrimeRestClient, name, None)
        if wrapper is None or client is None:
            pytest.skip(f"{name} is not present on both")

        # blid is supplied by the wrapper itself, so the client having
        # it while the wrapper does not is expected and correct.
        client_params = set(inspect.signature(client).parameters) - {"self", "blid"}
        wrapper_params = set(inspect.signature(wrapper).parameters) - {"self"}

        missing = sorted(client_params - wrapper_params)

        assert not missing, (
            f"PrimeRobot.{name}() cannot pass {missing} through to "
            f"PrimeRestClient.{name}(). Callers using those arguments will fail with "
            "TypeError before any request is made."
        )


class TestLiveMapKeepAlivePingsBeforeSleeping:
    """The loop used to sleep first.

    The subscription was in place but nothing had asked the robot to
    publish, so `watch_live_map()` sat in `await queue.get()` on an
    empty queue -- no messages, no exception, no counter movement. And
    if the first ping then failed, the handler logged a warning and
    carried on, making the state permanent and completely silent.

    A field capture showed exactly that: mid-mission, every live-map
    counter at zero, no error recorded anywhere.
    """

    def _loop_source(self):
        import inspect

        from roombapy_prime.prime_robot import PrimeRobot

        return inspect.getsource(PrimeRobot.watch_live_map)

    def test_the_ping_comes_before_the_sleep(self):
        src = self._loop_source()
        body = src[src.index("_keep_alive_loop"):]
        ping = body.index("await self._rest.get_live_map_stream(self.blid)")
        # MATCHED LOOSELY, ON PURPOSE. This asserted on the exact text
        # `await asyncio.sleep(expiry.next_delay(` and broke when a
        # backoff branch made the call multi-line -- a passing behaviour
        # failing a test that only ever cared about the ORDER of two
        # statements. The pacing expression is allowed to change; the
        # ping coming first is what this guards.
        sleep = body.index("asyncio.sleep(")
        assert ping < sleep, "the loop sleeps before asking the robot to publish"

    def test_consecutive_failures_are_counted(self):
        """One hiccup and "this has never worked" have to be
        distinguishable -- continuing after a single failure is right,
        continuing after fifty is how a dead stream stays invisible."""
        src = self._loop_source()
        assert "_live_map_ping_failures" in src
        assert "self._live_map_ping_failures = 0" in src

    def test_a_success_resets_the_counter(self):
        """Otherwise a robot that recovers still looks broken."""
        src = self._loop_source()
        body = src[src.index("_keep_alive_loop"):]
        reset = body.index("self._live_map_ping_failures = 0")
        increment = body.index("self._live_map_ping_failures + 1")
        assert reset < increment, "the reset must sit on the success path"


class TestKeepAliveIsPacedByTheRobot:
    """Every position message carries `update_expire_ts`: when the
    stream lapses unless asked again.

    The app schedules its next ping at `expiration - now -
    refreshWindowMillis`, with that window defaulting to ten seconds --
    a SAFETY MARGIN before the stream would lapse, not an interval.

    This library polled at a flat ten seconds, which is the same number
    meaning something else entirely: 8,640 REST calls per robot per day,
    running whether or not anything moves. With a one-minute validity
    window the same coverage costs about sixty.
    """

    def _expiry(self, seconds_from_now=None):
        from datetime import UTC, datetime, timedelta

        from roombapy_prime.prime_robot import _StreamExpiry

        holder = _StreamExpiry()
        if seconds_from_now is not None:
            holder.set_result_if_pending(
                datetime.now(tz=UTC) + timedelta(seconds=seconds_from_now)
            )
        return holder

    def test_the_ping_lands_a_window_before_the_stream_lapses(self):
        assert round(self._expiry(60).next_delay(10.0)) == 50

    def test_the_fallback_applies_until_the_robot_says_something(self):
        """And it keeps applying for robots that never send the field --
        those keep the old fixed cadence rather than losing their
        stream."""
        assert self._expiry().next_delay(10.0) == 10.0

    def test_an_expiry_inside_the_window_does_not_spin(self):
        """Five seconds of validity is less than the ten-second margin.
        Zero delay would hammer the endpoint."""
        assert self._expiry(5).next_delay(10.0) == 1.0

    def test_an_already_lapsed_expiry_pings_almost_at_once(self):
        assert self._expiry(-300).next_delay(10.0) == 1.0

    def test_an_absurd_expiry_is_capped(self):
        """A bad value must not leave the stream unattended for days.
        An hour is generous for something the app handles in seconds."""
        assert self._expiry(60 * 60 * 24 * 30).next_delay(10.0) == 3600.0


class TestTheExpiryIsReadOffTheEnvelope:
    """It rides beside `pos_update`, not inside it, and used to be
    discarded: the inner object was parsed and the wrapper thrown away.
    """

    def _parse(self, expire_ts):
        from roombapy_prime.models.livemap import parse_livemap_message_data

        return parse_livemap_message_data({
            "update_expire_ts": expire_ts,
            "pos_update": {"cur_path": [1, 1.5, 2.5, 0.0, 2.0, 1700000000]},
        })

    def test_seconds_and_milliseconds_both_work(self):
        """Which unit the wire uses is not settled -- the app types it as
        a Date, which says nothing, and no capture carrying the field has
        been seen. Values past the year 2200 are read as milliseconds: a
        threshold rather than a guess, since an epoch in seconds does not
        reach it for another 175 years."""
        assert self._parse(1785800000).expires_at == self._parse(
            1785800000000
        ).expires_at

    def test_a_message_without_it_still_parses(self):
        """Pacing information. Getting it wrong should cost the pacing,
        not the stream."""
        for value in (None, 0, -1, "later", True):
            assert self._parse(value).expires_at is None

    def test_the_points_are_unaffected(self):
        message = self._parse(1785800000)

        assert len(message.updates) == 1
        assert message.updates[0].point == (1.5, 2.5)


class TestTheRegionCommandShapeThatWorks:
    """CONFIRMED on real hardware (@Echovictor37, Combo 105, sku
    Y311240): the robot cleaned only the targeted room, and
    `operating_mode` selected vacuum-only versus vacuum-and-mop, both
    visually verified.

    **A THIRD FAILURE MODE came with it.** With `command_type=CLEAN` and
    `map_id=None`, the broker returned a PUBACK and the robot cleaned the
    whole house — not the requested room, and not nothing either.

    This project knew two ways a command fails: no effect, and a PUBACK
    followed by silence. This is a third: accepted, effective, and not
    what was asked. **A confirmed send proves delivery, never intent.**
    """

    def _command(self, command_type, map_id):
        from roombapy_prime.models.mission_control import (
            CommandParams,
            Region,
            RegionType,
            RoutineCommand,
        )

        return RoutineCommand(
            command_type=command_type,
            asset_id="BLID",
            map_id=map_id,
            regions=[Region(
                region_id="11", region_type=RegionType.RID,
                params=CommandParams(operating_mode=2),
            )],
            initiator="rmtApp",
        )

    def test_the_confirmed_shape_serialises_with_start(self):
        from roombapy_prime.models.mission_control import MissionCommandType

        body = self._command(MissionCommandType.START, "M1").to_json()

        assert body["command"] == "start"

    def test_the_map_id_is_carried(self):
        """Omitting it was half of what turned a room clean into a
        whole-house clean."""
        from roombapy_prime.models.mission_control import MissionCommandType

        body = self._command(MissionCommandType.START, "M1").to_json()

        assert "M1" in str(body)

    def test_the_initiator_is_carried(self):
        from roombapy_prime.models.mission_control import MissionCommandType

        body = self._command(MissionCommandType.START, "M1").to_json()

        assert body.get("initiator") == "rmtApp"

    def test_the_region_keeps_its_operating_mode(self):
        from roombapy_prime.models.mission_control import MissionCommandType

        body = self._command(MissionCommandType.START, "M1").to_json()

        assert "operatingMode" in str(body)

    def test_the_docstring_records_the_confirmation_and_the_caveat(self):
        """So the next person reading it does not repeat the whole-house
        clean to find out."""
        import inspect

        from roombapy_prime.prime_robot import PrimeRobot

        doc = inspect.getdoc(PrimeRobot.send_routine_command_via_cmd_topic)

        assert "CONFIRMED WORKING" in doc
        assert "THIRD FAILURE MODE" in doc
        assert "clean_all" in doc


class TestTheDoNotDisturbCommands:
    """Confirmed from `BasicCommandBuilder`: both appear in its explicit
    `supportedTypes` list, and `build()` emits `command`, `initiator` and
    `time` with every other position null.

    So they switch Do Not Disturb on and off **ad hoc**. The window
    itself is separate, set through
    `PUT /v1/households/{id}/settings/dnd`.
    """

    def test_the_wire_values_are_snake_case(self):
        """CORRECTED. This test previously asserted camelCase, citing
        `CommandType`'s source as `startDoNotDisturb("startDoNotDisturb")`
        — "the value is in the bracket, not inferred from the constant
        name".

        The value really is in the bracket. It is also just the member
        name repeated, which is what an unannotated enum looks like.
        `mission_model.toPayload`, the function that builds the
        published command body, sends `start_dnd`."""
        from roombapy_prime.models.mission_control import MissionCommandType

        assert MissionCommandType.START_DND.value == "start_dnd"
        assert MissionCommandType.STOP_DND.value == "stop_dnd"

    def test_they_match_their_lowercase_neighbours(self):
        """No spelling split: `toPayload` carries all twenty commands
        lowercase, these two among them."""
        from roombapy_prime.models.mission_control import MissionCommandType

        assert MissionCommandType.WASHPAD.value == "washpad"
        assert MissionCommandType.START_DND.value == MissionCommandType.START_DND.value.lower()

    @pytest.mark.asyncio
    async def test_the_simple_command_path_carries_them(self):
        """`BasicCommandBuilder` sends nothing this library does not
        already send, so no new path is needed."""

        from roombapy_prime.models.mission_control import MissionCommandType
        from roombapy_prime.prime_robot import PrimeRobot

        mqtt = _mqtt_mock()
        mqtt.publish_cmd = AsyncMock(return_value=True)
        robot = PrimeRobot(
            blid="B", mqtt_client=mqtt, rest_client=MagicMock(), irbt_topic_prefix="irbt"
        )

        await robot.send_simple_command(MissionCommandType.START_DND.value)

        # publish_cmd takes the command as a string and builds the
        # envelope itself -- which is precisely why no new path was
        # needed for these two.
        assert "start_dnd" in robot._mqtt.publish_cmd.call_args.args

    def test_the_confirmed_shape_is_written_down(self):
        """So nobody adds a window parameter looking for one."""
        import inspect

        from roombapy_prime.models import mission_control

        source = inspect.getsource(mission_control)

        assert "THEY CARRY NO WINDOW" in source
        assert "BasicCommandBuilder" in source


class TestTheTimelineCanBeAskedFor:
    """This library subscribed to `mission/timeline/report` and took
    whatever arrived, so a caller wanting the current mission's progress
    waited for the robot to volunteer it.

    `MissionTimelineManager.getEncodedRequest()` publishes
    `{"timelineRequestId": <n>}` to the matching `request` topic, and the
    report comes back carrying the same id — which is what
    `MissionTimelineDto.timelineRequestId` is for.
    """

    def _robot(self):

        from roombapy_prime.prime_robot import PrimeRobot

        robot = PrimeRobot(
            blid="B", mqtt_client=_mqtt_mock(), rest_client=MagicMock(), irbt_topic_prefix="irbt"
        )
        return robot

    @pytest.mark.asyncio
    async def test_the_counter_starts_at_one(self):
        """As the app's does."""
        from roombapy_prime.prime_robot import PrimeRobot

        robot = self._robot()

        assert await PrimeRobot.request_mission_timeline(robot) == 1

    @pytest.mark.asyncio
    async def test_each_request_gets_its_own_id(self):
        """Reusing one would make two requests indistinguishable, which
        is the single thing the field exists to prevent."""
        from roombapy_prime.prime_robot import PrimeRobot

        robot = self._robot()
        ids = [await PrimeRobot.request_mission_timeline(robot) for _ in range(3)]

        assert ids == [1, 2, 3]

    @pytest.mark.asyncio
    async def test_the_id_reaches_the_publish(self):
        from roombapy_prime.prime_robot import PrimeRobot

        robot = self._robot()
        await PrimeRobot.request_mission_timeline(robot)

        assert 1 in robot._mqtt.request_mission_timeline.call_args.args

    def test_the_request_topic_is_the_report_topic_reversed(self):
        """One helper, two directions -- so a prefix change cannot move
        one and leave the other."""

        from roombapy_prime.mqtt_client import PrimeMqttClient

        from roombapy_prime.auth import ConnectionToken

        token = ConnectionToken(
            client_id="c", iot_token="t", iot_signature="s",
            iot_authorizer_name="a", expires=999999, devices=["B"],
        )
        client = PrimeMqttClient(token, "mqtt.example.invalid", "B")

        report = client.mission_timeline_topic("irbt", report=True)
        request = client.mission_timeline_topic("irbt", report=False)

        assert report.endswith("/report")
        assert request.endswith("/request")
        assert report[: -len("report")] == request[: -len("request")]


class TestThereIsNoWholeHouseShapeOnThisPath:
    """@Echovictor37 tested `clean_all=True` with a valid map id and
    operating mode, both with `regions` omitted and with an explicit
    empty list. **PUBACK both times, no effect either time** — and
    notably not the whole-house clean his earlier `CLEAN`/`map_id=None`
    command produced.

    The APK says why: `CommandDTO` has thirteen fields and `select_all`
    is not one of them. iRobot's own code strips it before sending, so
    the robot never sees the key.

    **A whole-house clean is `send_simple_command("start")`**, confirmed
    on several robots. This test exists so nobody spends another
    hardware session looking for a payload that does not exist.
    """

    def test_the_dead_end_is_documented_where_it_is_reached(self):
        import inspect

        from roombapy_prime.prime_robot import PrimeRobot

        doc = inspect.getdoc(PrimeRobot.send_routine_command_via_cmd_topic)

        assert "no clean_all payload shape to find" in doc
        assert 'send_simple_command("start")' in doc

    def test_the_field_is_marked_inert_rather_than_removed(self):
        """Removing it would change a confirmed-working region payload,
        and it costs nothing where it is."""
        import inspect

        from roombapy_prime.models import mission_control

        source = inspect.getsource(mission_control)

        assert "IS INERT, CONFIRMED ON HARDWARE" in source

    def test_a_region_command_is_unaffected(self):
        from roombapy_prime.models.mission_control import (
            MissionCommandType,
            Region,
            RegionType,
            RoutineCommand,
        )

        body = RoutineCommand(
            command_type=MissionCommandType.START, asset_id="B", map_id="M1",
            regions=[Region(region_id="11", region_type=RegionType.RID)],
            initiator="rmtApp",
        ).to_json()

        assert body["regions"][0]["region_id"] == "11"
        assert body["select_all"] is False


class TestACorrectCommandCanStillDoNothing:
    """@utkjmitch's Y351020 ignored `start`, `stop`, `dock` and `find`
    for **61 hours** — each broker-confirmed, each without effect, robot
    idle and mid-mission alike, on fresh sessions and old ones.

    A full "simple verbs are dead on this SKU" report was drafted before
    the pattern showed itself: the robot's cloud document had frozen
    after an errored mission, and **every failure predated the power
    cycle that cleared it, every success came after**.

    A fourth failure mode, beside the three about payload shape: the
    command is right, the transport is right, and the robot's own state
    makes it inert.
    """

    def test_the_docstring_warns_before_the_call(self):
        """Where somebody debugging a dead command actually looks."""
        import inspect

        from roombapy_prime.prime_robot import PrimeRobot

        doc = inspect.getdoc(PrimeRobot.send_simple_command)

        assert "CORRECT COMMAND CAN STILL DO NOTHING" in doc
        assert "power cycle" in doc

    def test_the_check_is_named(self):
        """A reader should be able to rule it out without reproducing
        61 hours of it."""
        import inspect

        from roombapy_prime.prime_robot import PrimeRobot

        doc = inspect.getdoc(PrimeRobot.send_simple_command)

        assert "batPct" in doc
        assert "mutually exclusive" in doc

    def test_the_confirmed_verbs_are_recorded(self):
        import inspect

        from roombapy_prime.prime_robot import PrimeRobot

        doc = inspect.getdoc(PrimeRobot.send_simple_command)

        assert "VERBS CONFIRMED" in doc


class TestAnIdleRobotDoesNotAnswerATimelineRequest:
    """@jouwdan watched for a report on a single MQTT connection —
    subscription and request on the same client, so no second client to
    evict — with the phone app closed and Home Assistant stopped.

    The publish was accepted. **No report arrived in 35 seconds** on a
    robot that was idle and stayed idle.

    A clean negative rather than an inconclusive one: it points at
    reports being tied to a mission rather than available on demand.
    """

    def test_the_expectation_is_recorded_where_it_is_raised(self):
        """The docstring previously said a report *should* follow. It
        does not, at rest, and somebody watching for one deserves to
        know before they spend a session on it."""
        import inspect

        from roombapy_prime.mqtt_client import PrimeMqttClient

        doc = inspect.getdoc(PrimeMqttClient.request_mission_timeline)

        assert "IDLE ROBOT DOES NOT ANSWER" in doc
        assert "35 seconds" in doc

    def test_the_open_half_is_named(self):
        """Whether a request during a mission pulls a report earlier is
        untested, and is a different question from whether one arrives
        at all."""
        import inspect

        from roombapy_prime.mqtt_client import PrimeMqttClient

        doc = inspect.getdoc(PrimeMqttClient.request_mission_timeline)

        assert "during a mission" in doc

    def test_the_request_still_works(self):
        """The negative is about the answer, not the asking."""

        from roombapy_prime.prime_robot import PrimeRobot

        robot = PrimeRobot(
            blid="B", mqtt_client=_mqtt_mock(), rest_client=MagicMock(), irbt_topic_prefix="irbt"
        )

        import asyncio

        assert asyncio.run(robot.request_mission_timeline()) == 1


class TestFrequentDropsAreNamedWithoutClaimingACause:
    """Drops are normal and recover. @ratpic83 force-quit the iRobot app
    on every phone in the household and they continued — roughly 82 and
    55 minutes apart, which reads like a session lifetime rather than a
    race — while his robot ran a full job and docked correctly.

    So eviction is one cause to rule out, not the explanation. What
    still points at it is FREQUENCY: a session lifetime does not expire
    every few seconds.

    The first version of this message told users to close the app as
    though that were the answer. It was written the day before his data
    arrived.
    """

    def test_three_drops_in_five_minutes_is_the_threshold(self):
        """Two could be one bad minute. Three is a pattern, and the
        remedy costs the reader nothing to try."""
        import inspect

        from roombapy_prime import prime_robot

        source = inspect.getsource(prime_robot)

        assert "len(recent) >= 3" in source
        assert "300.0" in source

    def test_the_message_suggests_rather_than_concludes(self):
        """Another client is "the first thing to rule out", not the
        cause. And the message points at the recovery line, because the
        drop is only alarming if nothing follows it."""
        import inspect

        from roombapy_prime import prime_robot

        source = inspect.getsource(prime_robot)

        assert "first thing to rule out" in source
        assert "watch resumed" in source
        assert "Closing the others is the test" not in source

    def test_the_disproof_is_recorded_beside_the_hypothesis(self):
        """So the next reader does not re-derive eviction from the same
        symptom and stop there."""
        import inspect

        from roombapy_prime import prime_robot

        source = inspect.getsource(prime_robot)

        assert "force-quit the iRobot app" in source
        assert "does the reconnect succeed" in source

    def test_the_recovery_is_logged_at_the_level_of_the_problem(self):
        """The drop is WARNING and the recovery used to be INFO, so at
        default level a user saw the failure and never the fix. That is
        what sent @ratpic83 looking for a dead reconnect."""
        import inspect

        from roombapy_prime import prime_robot

        source = inspect.getsource(prime_robot)
        idx = source.find("MQTT reconnected, watch resumed")
        assert idx > 0

        # The nearest _LOGGER call BEFORE the message, rather than
        # anything within 400 characters: comments in between used to
        # move the match, so an unrelated edit could fail this test
        # while the log level was still correct.
        preceding = source[:idx]
        last_call = max(
            preceding.rfind("_LOGGER.warning("),
            preceding.rfind("_LOGGER.info("),
            preceding.rfind("_LOGGER.debug("),
            preceding.rfind("_LOGGER.exception("),
        )
        assert preceding[last_call:].startswith("_LOGGER.warning("), (
            "the recovery message must be WARNING: the drop is warned "
            "about, so a user at default level would otherwise see the "
            "failure and never the fix"
        )


class TestRatpic83sFiftyFiveMinuteClock:
    """26 disconnects in one day, each exactly 55 minutes after the
    last, on a robot that was docked, cleaning and idle across them.

    The ordering in the log was the finding: authenticate, reconnect,
    THEN the drop is reported. "Normal disconnection" is paho's phrase
    for a clean client-initiated close — ours, from the proactive token
    refresh calling disconnect() on the old connection.

    So the watcher warned about a planned event and started a second
    reconnect racing the one already running. The b5 warning text told
    users to close the iRobot app, which is why closing it helped
    nobody whose drops arrive on a fixed interval.
    """

    @pytest.mark.asyncio
    async def test_a_deliberate_disconnect_is_flagged_as_such(self):
        from roombapy_prime.mqtt_client import PrimeMqttClient

        client = PrimeMqttClient(token=MagicMock(), endpoint="e", blid="B")
        client._client = MagicMock(__aexit__=AsyncMock())
        client._connected = True

        await client.disconnect()

        assert client.last_disconnect_was_deliberate is True
        assert client._disconnect_reason == "deliberate: token refresh or reconnect"

    @pytest.mark.asyncio
    async def test_an_external_drop_is_not(self):
        """The flag must not stick: the next real drop has to reconnect."""
        from roombapy_prime.mqtt_client import PrimeMqttClient

        client = PrimeMqttClient(token=MagicMock(), endpoint="e", blid="B")
        client._client = MagicMock(__aexit__=AsyncMock())
        client._connected = True
        await client.disconnect()               # a refresh
        client._connected = True                # the next connection

        client._connection_lost("Unspecified error")

        assert client.last_disconnect_was_deliberate is False
        assert client._disconnect_reason == "Unspecified error"

    @pytest.mark.asyncio
    async def test_reconnecting_an_already_dropped_connection_leaves_no_flag(self):
        """Found while porting to aiomqtt (0.5.0b1). A connection that
        had already dropped reports nothing when it is disconnected
        again, so the flag disconnect() set survived into the next
        connection -- and its first REAL drop read as deliberate, which
        the watcher answers by not reconnecting."""
        from roombapy_prime.mqtt_client import PrimeMqttClient

        client = PrimeMqttClient(token=MagicMock(), endpoint="e", blid="B")
        client._client = MagicMock(__aexit__=AsyncMock())
        client._connected = True
        client._connection_lost("network gone")  # the real drop
        await client.disconnect()                # the watcher's reconnect
        client._connected = True                 # ...connected again

        client._connection_lost("network gone again")

        assert client.last_disconnect_was_deliberate is False


@pytest.mark.asyncio
async def test_keep_alive_backs_off_after_a_failure() -> None:
    """A failing ping must not be retried at the same cadence.

    On a failure no message arrives, so the stream expiry is never set,
    so the delay falls back to `keep_alive_interval` -- which used to
    mean the loop kept hitting a failing endpoint at a fixed rate for as
    long as it kept failing.
    """
    robot, mqtt, rest = _robot_with_mocks()
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)
    mqtt.livemap_topic.return_value = "irbt-fake-prefix/BLID123/livemap/update"

    delays: list[float] = []
    real_sleep = asyncio.sleep

    async def recording_sleep(seconds: float) -> None:
        delays.append(seconds)
        await real_sleep(0)

    async def always_fails(blid: str):
        raise RuntimeError("nope")

    rest.get_live_map_stream = always_fails

    with patch("roombapy_prime.prime_robot.asyncio.sleep", recording_sleep):
        agen = robot.watch_live_map(keep_alive_interval=1.0)
        next_task = asyncio.ensure_future(agen.__anext__())
        await _wait_until(lambda: len([d for d in delays if d > 1.0]) >= 2)
        next_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await next_task
        await agen.aclose()

    # FILTERED, because the patch catches every sleep in the module and
    # other loops in this class sleep too. Only delays longer than the
    # interval can have come from the backoff -- an unfiltered delays[0]
    # picked up an unrelated 0.01s wait and failed for the wrong reason.
    grew = [d for d in delays if d > 1.0]
    assert grew, f"no retry waited longer than the interval, got {delays}"
    assert grew[1] > grew[0], (
        f"the delay must grow while failures continue, got {grew[:3]}"
    )


@pytest.mark.asyncio
async def test_a_rate_limit_backs_off_much_further() -> None:
    """HTTP 429 is a statement about the whole ACCOUNT, not this robot.

    @jpatchMC ran two Prime robots on one account and both keep-alive
    loops hit `/v1/p2maps/livemap` twelve times a minute between them.
    Another watcher is asking too, so both have to give way or neither
    recovers -- a doubled ten seconds does not clear that.
    """
    robot, mqtt, rest = _robot_with_mocks()
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)
    mqtt.livemap_topic.return_value = "irbt-fake-prefix/BLID123/livemap/update"

    delays: list[float] = []
    real_sleep = asyncio.sleep

    async def recording_sleep(seconds: float) -> None:
        delays.append(seconds)
        await real_sleep(0)

    async def rate_limited(blid: str):
        from roombapy_prime.rest_client import RestError
        raise RestError("HTTP 429", status=429)

    rest.get_live_map_stream = rate_limited

    with patch("roombapy_prime.prime_robot.asyncio.sleep", recording_sleep):
        agen = robot.watch_live_map(keep_alive_interval=1.0)
        next_task = asyncio.ensure_future(agen.__anext__())
        await _wait_until(lambda: any(d >= 60.0 for d in delays))
        next_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await next_task
        await agen.aclose()

    long_waits = [d for d in delays if d > 1.0]
    assert long_waits, f"a 429 produced no backoff at all, got {delays}"
    assert min(long_waits) >= 60.0, (
        f"a 429 must back off to at least a minute, got {long_waits}"
    )
    assert max(long_waits) <= 300.0, (
        f"and stay capped so the stream is not abandoned, got {long_waits}"
    )


class TestTopicPrefixChangeSignal:
    @pytest.mark.asyncio
    async def test_renewal_signals_once_without_retargeting_or_replaying(self, deployment_login, caplog):
        blid = '0123456789ABCDEF'
        renewed = deployment_login({blid: 'v011'})
        mqtt = _mqtt_mock()
        robot = PrimeRobot(blid=blid, mqtt_client=mqtt, rest_client=AsyncMock(),
                           irbt_topic_prefix='v007-irbthbu', relogin=AsyncMock(return_value=renewed))
        callback = MagicMock()
        robot.set_topic_prefix_changed_callback(callback)
        assert robot.topic_prefix_changed is False
        assert await robot._relogin() is renewed
        await robot._relogin()
        assert robot.topic_prefix_changed is True
        callback.assert_called_once_with()
        assert robot._irbt_topic_prefix == 'v007-irbthbu'
        mqtt.publish_cmd.assert_not_awaited()
        mqtt.replace_token.assert_not_awaited()  # observer does not drive recovery
        assert caplog.text.count('MQTT topic prefix changed') == 1
        assert blid not in caplog.text

    @pytest.mark.asyncio
    async def test_no_change_or_failed_login_does_not_signal(self, deployment_login):
        blid = '0123456789ABCDEF'
        login = AsyncMock(return_value=deployment_login({blid: 'v007'}))
        robot = PrimeRobot(blid=blid, mqtt_client=_mqtt_mock(), rest_client=AsyncMock(),
                           irbt_topic_prefix='v007-irbthbu', relogin=login)
        callback = MagicMock()
        robot.set_topic_prefix_changed_callback(callback)
        await robot._relogin()
        login.side_effect = RuntimeError('synthetic login failed')
        with pytest.raises(RuntimeError, match='synthetic login failed'):
            await robot._relogin()
        assert robot.topic_prefix_changed is False
        callback.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize('incomplete', ['missing_robot', 'missing_deployment', 'missing_prefix', 'invalid_prefix'])
    async def test_incomplete_discovery_is_not_reported_as_a_move(self, deployment_login, incomplete):
        from dataclasses import replace
        blid = '0123456789ABCDEF'
        result = deployment_login({blid: 'v011'})
        if incomplete == 'missing_robot':
            result = replace(result, robots={})
        elif incomplete == 'missing_deployment':
            result = replace(result, deployments={})
        else:
            result = replace(result, deployments={'v011': {'irbtTopics': None if incomplete == 'missing_prefix' else {'invalid': True}}})
        robot = PrimeRobot(blid=blid, mqtt_client=_mqtt_mock(), rest_client=AsyncMock(),
                           irbt_topic_prefix='v011-irbthbu', relogin=AsyncMock(return_value=result))
        callback = MagicMock()
        robot.set_topic_prefix_changed_callback(callback)
        await robot._relogin()
        assert robot.topic_prefix_changed is False
        callback.assert_not_called()

    @pytest.mark.asyncio
    async def test_late_observer_is_replayed_once_and_can_detach(self, deployment_login, caplog):
        blid = '0123456789ABCDEF'
        login = AsyncMock(return_value=deployment_login({blid: 'v011'}))
        robot = PrimeRobot(blid=blid, mqtt_client=_mqtt_mock(), rest_client=AsyncMock(),
                           irbt_topic_prefix='v007-irbthbu', relogin=login)
        await robot._relogin()
        callback = MagicMock()
        robot.set_topic_prefix_changed_callback(callback)
        robot.set_topic_prefix_changed_callback(callback)
        callback.assert_called_once_with()
        robot.set_topic_prefix_changed_callback(None)
        login.return_value = deployment_login({blid: 'v007'})
        await robot._relogin()
        assert robot.topic_prefix_changed is True  # do not oscillate or reset an old instance
        callback.assert_called_once()
        assert caplog.text.count('MQTT topic prefix changed') == 1

    @pytest.mark.asyncio
    async def test_observer_failure_cannot_break_authentication(self, deployment_login, caplog):
        blid = '0123456789ABCDEF'
        result = deployment_login({blid: 'v011'})
        robot = PrimeRobot(blid=blid, mqtt_client=_mqtt_mock(), rest_client=AsyncMock(),
                           irbt_topic_prefix='v007-irbthbu', relogin=AsyncMock(return_value=result))
        robot.set_topic_prefix_changed_callback(MagicMock(side_effect=RuntimeError('private synthetic detail')))
        assert await robot._relogin() is result
        assert robot.topic_prefix_changed is True
        assert 'observer failed' in caplog.text
        assert 'private synthetic detail' not in caplog.text

    @pytest.mark.asyncio
    async def test_robot_and_account_deployments_can_differ_without_a_session_change(self, deployment_login, caplog):
        blid = '0123456789ABCDEF'
        result = deployment_login({blid: 'v011'})  # account default remains v007
        robot = PrimeRobot(blid=blid, mqtt_client=_mqtt_mock(), rest_client=AsyncMock(),
                           irbt_topic_prefix='v011-irbthbu', relogin=AsyncMock(return_value=result))
        caplog.set_level(20, logger='roombapy_prime')
        await robot._relogin()
        assert robot.topic_prefix_changed is False
        assert not caplog.records


class TestWhatAnApplicationMayReadOffTheRobot:
    """1.0: Roomba+ read `robot._irbt_topic_prefix` and
    `robot._mqtt._token` with getattr, out of sight of mypy."""

    def test_the_prefix_and_the_token_lifetime(self) -> None:
        import time

        from roombapy_prime.auth import ConnectionToken
        from roombapy_prime.mqtt_client import PrimeMqttClient

        token = ConnectionToken(
            client_id="c", iot_token="t", iot_signature="s", iot_authorizer_name="a",
            expires=int(time.time()) + 600, devices=[],
        )
        robot = PrimeRobot(
            blid="0123456789ABCDEF",
            mqtt_client=PrimeMqttClient(token=token, endpoint="e.example.invalid", blid="0123456789ABCDEF"),
            rest_client=MagicMock(),
            irbt_topic_prefix="v011-irbthbu",
        )
        assert robot.irbt_topic_prefix == "v011-irbthbu"
        assert robot.token_expires_at == token.expires
        remaining = robot.token_seconds_remaining()
        assert remaining is not None and 590 < remaining <= 600

    def test_shadow_names_compare_as_strings(self) -> None:
        from roombapy_prime.models import NamedShadow

        assert NamedShadow.CURRENT_STATE == "ro-currentstate"
        assert {NamedShadow.SETTINGS: 1}["rw-settings"] == 1



@pytest.mark.filterwarnings("ignore:PrimeRobot.*:DeprecationWarning")
@pytest.mark.asyncio
async def test_the_mission_history_defaults_to_the_robots_own_blid() -> None:
    """1.0: it had to be passed again (robot.get_mission_history(robot.blid))."""
    robot, rest = _robot_with_autospec_rest()
    rest.get_mission_history.return_value = []

    await robot.get_mission_history(max_reports=5)

    assert rest.get_mission_history.await_args.args[0] == robot.blid


# --- 1.0: REST lives on the REST client ------------------------------------

#: The REST passthroughs PrimeRobot had and neither Roomba+ nor a known
#: outside user called; 1.0 removed them.
#: The calls are on account.prime_rest().
_REMOVED = (
    "set_map_name", "set_map_orientation", "delete_map", "get_map_region_ids",
    "get_map_raw_link", "get_map_link", "list_maps", "edit_map", "edit_map_checked",
    "edit_map_v2", "edit_map_v2_checked", "get_live_map_stream", "create_favorite",
    "update_favorite", "delete_favorite", "order_favorite", "get_dnd_settings_raw",
    "get_automations_raw", "get_firmware_raw", "get_firmware", "get_user_households",
    "get_cleaning_profiles", "get_default_routines", "poll_echo_value", "reset_robot",
    "get_notifications", "send_mission_command",
)

#: The passthroughs ha_roomba_plus 4.7 calls: kept until 2.0, warning.
_KEPT_WITH_WARNING = (
    "get_active_map_versions", "get_map_metadata", "get_map_region_names",
    "get_map_geojson_link", "download_map_bundle", "get_favorites", "get_favorites_raw",
    "get_mission_history", "get_schedules", "get_clean_score_raw", "get_schedules_raw",
    "create_schedules", "update_schedules", "delete_schedule", "get_dnd_settings",
    "set_dnd_settings", "get_robot_parts", "reset_robot_parts", "get_serial_number_data",
    "get_time_estimates",
)


@pytest.mark.parametrize("name", _REMOVED)
def test_a_removed_passthrough_is_gone_and_the_rest_client_has_the_call(name: str) -> None:
    assert not hasattr(PrimeRobot, name)
    if name != "send_mission_command" and not name.startswith("edit_map_v2"):
        assert callable(getattr(PrimeRestClient, name))


def _dummy_args(method: object) -> list[object]:
    import inspect

    params = list(inspect.signature(method).parameters.values())[1:]
    return [
        f"arg-{p.name}" for p in params
        if p.default is inspect.Parameter.empty
        and p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("name", _KEPT_WITH_WARNING)
async def test_a_kept_passthrough_warns_with_its_replacement_and_still_answers(name: str) -> None:
    robot, rest = _robot_with_autospec_rest()
    rest.get_map_version.return_value = {}
    method = getattr(robot, name)

    with pytest.warns(DeprecationWarning, match=r"account\.prime_rest\(\)\.") as caught:
        await method(*_dummy_args(getattr(PrimeRobot, name)))

    assert f"PrimeRobot.{name}()" in str(caught[0].message)
    target = "get_map_version" if name == "get_map_region_names" else name
    getattr(rest, target).assert_awaited_once()


def test_prime_robot_keeps_exactly_the_rest_passthroughs_ha_roomba_plus_uses() -> None:
    """Every method on PrimeRobot that still calls the REST client is in
    _KEPT_WITH_WARNING, apart from get_household_id (a lookup over the
    households, not a passthrough) and watch_live_map (MQTT; it pings the
    REST stream endpoint to keep it alive)."""
    import ast
    import inspect

    from roombapy_prime import prime_robot

    tree = ast.parse(inspect.getsource(prime_robot))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "PrimeRobot")
    calling_rest = {
        f.name for f in cls.body
        if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
        and not f.name.startswith("_") and "self._rest." in ast.unparse(f)
    }
    assert calling_rest - {"get_household_id", "watch_live_map"} == set(_KEPT_WITH_WARNING)


# --- The refresh loop's boundaries and messages, and what the watchers pass --
#
# mutmut found these unpinned: the one-second boundary under the lock,
# the robot whose token is taken, the timeout-or-not split of a failure,
# the retry wait, and the arguments several wrappers pass on.

def _fresh_login(token="new-token"):
    login_result = MagicMock()
    login_result.token_for_blid.return_value = token
    return login_result


_real_sleep = asyncio.sleep


async def _no_wait(_seconds=0):
    await _real_sleep(0)


@pytest.mark.asyncio
@pytest.mark.parametrize(("under_lock", "relogs"), [(1.0, True), (0.5, True), (1.5, False)])
async def test_refresh_loop_refreshes_only_within_a_second_of_due(under_lock, relogs) -> None:
    robot, mqtt, _rest = _robot_with_mocks()
    mqtt.seconds_until_token_refresh_due.side_effect = (
        [0.0, under_lock, 3000.0, None] if relogs else [0.0, under_lock, None])
    calls = []

    async def relogin():
        calls.append(1)
        return _fresh_login()

    robot._relogin = relogin
    with patch("roombapy_prime.prime_robot.asyncio.sleep", _no_wait):
        await robot._refresh_loop()
    assert len(calls) == (1 if relogs else 0)


@pytest.mark.asyncio
async def test_refresh_loop_takes_the_token_of_its_own_robot() -> None:
    robot, mqtt, _rest = _robot_with_mocks()
    mqtt.seconds_until_token_refresh_due.side_effect = [0.0, 0.0, 3000.0, None]
    login = _fresh_login()

    async def relogin():
        return login

    robot._relogin = relogin
    await robot._refresh_loop()
    login.token_for_blid.assert_called_once_with(robot.blid)


@pytest.mark.asyncio
@pytest.mark.parametrize(("error", "timed_out"), [
    (TimeoutError(), True), (RuntimeError("Request Timed Out"), True),
    (RuntimeError("refused"), False),
])
async def test_refresh_loop_tells_a_timeout_from_a_failure(caplog, error, timed_out) -> None:
    import logging

    robot, mqtt, _rest = _robot_with_mocks()
    mqtt.seconds_until_token_refresh_due.side_effect = [0.0, 0.0, None]

    async def relogin():
        raise error

    robot._relogin = relogin
    robot._REFRESH_RETRY_SECONDS = 7.0
    waits: list[float] = []

    async def sleep(seconds):
        waits.append(seconds)

    with caplog.at_level(logging.WARNING), patch("roombapy_prime.prime_robot.asyncio.sleep", sleep):
        await robot._refresh_loop()
    masked = mask_id(robot.blid)
    if timed_out:
        assert f"token refresh for {masked} timed out -- retrying in 7s" in caplog.text
        assert not any(r.exc_info for r in caplog.records)
    else:
        assert f"proactive token refresh failed for {masked} -- will retry in 7s" in caplog.text
        assert any(r.exc_info for r in caplog.records)
    assert waits == [0.0, 7.0]


@pytest.mark.asyncio
async def test_refresh_loop_warns_of_a_token_due_at_once(caplog) -> None:
    import logging

    robot, mqtt, _rest = _robot_with_mocks()
    mqtt.seconds_until_token_refresh_due.side_effect = [0.0, 0.0, 0.0, None]

    async def relogin():
        return _fresh_login()

    robot._relogin = relogin
    robot._REFRESH_RETRY_SECONDS = 9.0
    waits: list[float] = []

    async def sleep(seconds):
        waits.append(seconds)

    with caplog.at_level(logging.WARNING), patch("roombapy_prime.prime_robot.asyncio.sleep", sleep):
        await robot._refresh_loop()
    assert (f"the new token for {mask_id(robot.blid)} is due for refresh at once -- is the "
            "system clock right? Next attempt in 9s") in caplog.text
    assert waits == [0.0, 9.0]


@pytest.mark.asyncio
async def test_request_mission_timeline_asks_with_the_robots_prefix() -> None:
    robot, mqtt, _rest = _robot_with_mocks()
    robot._irbt_topic_prefix = "irbt-prefix"
    mqtt.request_mission_timeline = AsyncMock(return_value=True)
    first = await robot.request_mission_timeline()
    second = await robot.request_mission_timeline()
    assert second == first + 1
    assert mqtt.request_mission_timeline.await_args_list[-1].args == ("irbt-prefix", second)


@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "args"), [
    ("watch_mission_timeline", ()), ("watch_dock_reports", ()),
    ("watch_rejected_commands", ()), ("watch_raw_topic", ("some/topic",)),
])
async def test_a_watcher_passes_its_queue_and_backoff_on(method, args) -> None:
    robot, mqtt, _rest = _robot_with_mocks()
    robot._irbt_topic_prefix = "irbt-prefix"
    seen = []

    async def watch(topic, *, queue_maxsize, max_reconnect_backoff):
        seen.append((topic, queue_maxsize, max_reconnect_backoff))
        yield "message"

    robot._watch_topic = watch
    agen = getattr(robot, method)(*args, queue_maxsize=3, max_reconnect_backoff=11.0)
    assert await agen.__anext__() == "message"
    await agen.aclose()
    assert seen[0][1:] == (3, 11.0)
    assert seen[0][0] is not None


def test_token_seconds_remaining_asks_at_the_given_time() -> None:
    robot, mqtt, _rest = _robot_with_mocks()
    mqtt._token.seconds_until_expiry.return_value = 42.0
    assert robot.token_seconds_remaining(123.0) == 42.0
    mqtt._token.seconds_until_expiry.assert_called_once_with(123.0)


# --- The live map's keep-alive: the backoff, exactly -------------------------

async def _keep_alive_delays(robot, rest, pings, count, interval=1.0):
    """Run watch_live_map until `count` backoff waits have happened and
    return them. `pings` is a list of outcomes: an exception to raise or
    None for a successful ping, consumed in order."""
    outcomes = list(pings)
    asked: list[str] = []
    delays: list[float] = []
    real_sleep = asyncio.sleep

    async def ping(blid: str):
        asked.append(blid)
        outcome = outcomes.pop(0) if outcomes else RuntimeError("again")
        if outcome is not None:
            raise outcome

    async def sleep(seconds: float) -> None:
        if seconds >= 2.0:
            delays.append(seconds)
        await real_sleep(0)

    rest.get_live_map_stream = ping
    with patch("roombapy_prime.prime_robot.asyncio.sleep", sleep):
        agen = robot.watch_live_map(keep_alive_interval=interval)
        task = asyncio.ensure_future(agen.__anext__())
        # Polled with the real sleep: _wait_until's would be the patched
        # one, and a successful ping waits its interval for real.
        for _ in range(1000):
            if len(delays) >= count:
                break
            await real_sleep(0.01)
        assert len(delays) >= count, delays
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await agen.aclose()
    return delays[:count], asked


class _Refused(Exception):
    def __init__(self, status):
        super().__init__(f"HTTP {status}")
        self.status = status


@pytest.mark.asyncio
async def test_the_keep_alive_doubles_to_64_times_its_interval() -> None:
    robot, mqtt, rest = _robot_with_mocks()
    mqtt.livemap_topic.return_value = "t"
    delays, asked = await _keep_alive_delays(robot, rest, [], 8)
    assert delays == [2.0, 4.0, 8.0, 16.0, 32.0, 64.0, 64.0, 64.0]
    assert set(asked) == {robot.blid}


@pytest.mark.asyncio
async def test_the_keep_alive_is_capped_at_five_minutes() -> None:
    robot, mqtt, rest = _robot_with_mocks()
    mqtt.livemap_topic.return_value = "t"
    delays, _asked = await _keep_alive_delays(robot, rest, [], 6, interval=10.0)
    assert delays == [20.0, 40.0, 80.0, 160.0, 300.0, 300.0]


@pytest.mark.asyncio
async def test_a_rate_limited_keep_alive_waits_at_least_a_minute() -> None:
    robot, mqtt, rest = _robot_with_mocks()
    mqtt.livemap_topic.return_value = "t"
    delays, _asked = await _keep_alive_delays(robot, rest, [_Refused(429)] * 7, 7)
    assert delays == [60.0, 60.0, 60.0, 60.0, 60.0, 64.0, 64.0]


@pytest.mark.asyncio
async def test_a_successful_ping_starts_the_backoff_over(caplog) -> None:
    import logging

    robot, mqtt, rest = _robot_with_mocks()
    mqtt.livemap_topic.return_value = "t"
    with caplog.at_level(logging.WARNING):
        delays, _asked = await _keep_alive_delays(
            robot, rest, [_Refused(503), _Refused(503), None, RuntimeError("x")], 3)
    assert delays == [2.0, 4.0, 2.0]
    assert ("keep-alive ping failed (2 in a row, HTTP 503), retrying in 4s") in caplog.text
    assert "keep-alive ping failed (1 in a row, HTTP ?), retrying in 2s" in caplog.text
    assert all(r.exc_info for r in caplog.records if "keep-alive ping failed" in r.getMessage())


@pytest.mark.asyncio
async def test_a_live_map_message_that_is_no_object_reaches_the_caller_as_an_error() -> None:
    robot, mqtt, _rest = _robot_with_mocks()
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)
    mqtt.livemap_topic.return_value = "t"

    agen = robot.watch_live_map(keep_alive_interval=999.0)
    task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "topic" in captured)
    captured["callback"](ShadowResponse(topic="t", payload="not an object"))
    with pytest.raises(ValueError, match="^Expected JSON object on livemap topic, got: 'not an object'$"):
        await task
    await agen.aclose()


@pytest.mark.asyncio
async def test_a_live_map_position_hands_its_expiry_to_the_pacing(monkeypatch) -> None:
    import roombapy_prime.prime_robot as prime_robot_module

    seen: list = []

    class _Recording(prime_robot_module._StreamExpiry):
        def set_result_if_pending(self, value):
            seen.append(value)
            super().set_result_if_pending(value)

    monkeypatch.setattr(prime_robot_module, "_StreamExpiry", _Recording)
    robot, mqtt, _rest = _robot_with_mocks()
    captured: dict = {}
    mqtt.subscribe.side_effect = lambda topic, cb: captured.update(topic=topic, callback=cb)
    mqtt.livemap_topic.return_value = "t"
    agen = robot.watch_live_map(keep_alive_interval=999.0)
    task = asyncio.ensure_future(agen.__anext__())
    await _wait_until(lambda: "topic" in captured)
    captured["callback"](ShadowResponse(topic="t", payload={
        "pos_update": {"cur_path": [1, 0.0, 0.0, 0.0, 0, 1783704212]}, "update_expire_ts": 1900000000}))
    message = await task
    captured["callback"](ShadowResponse(topic="t", payload={
        "pos_update": {"cur_path": [2, 0.0, 0.0, 0.0, 0, 1783704212]}}))
    await agen.__anext__()
    await agen.aclose()
    assert seen == [message.expires_at]


def test_the_pacing_falls_back_and_stays_between_a_second_and_an_hour() -> None:
    from datetime import UTC, datetime, timedelta

    from roombapy_prime.prime_robot import _LIVEMAP_REFRESH_WINDOW_S, _StreamExpiry

    expiry = _StreamExpiry()
    assert expiry.next_delay(7.0) == 7.0
    now = datetime.now(tz=UTC)
    for ahead, low, high in ((40.0, 29.0, 30.0), (5.0, 1.0, 1.0), (99999.0, 3600.0, 3600.0)):
        expiry = _StreamExpiry()
        expiry.set_result_if_pending(now + timedelta(seconds=ahead))
        delay = expiry.next_delay(7.0)
        assert low <= delay <= high, (ahead, delay, _LIVEMAP_REFRESH_WINDOW_S)


# --- The resume after a drop, stage by stage --------------------------------
#
# mutmut left most of `_resume_after_end()` unpinned: which drop reason is
# reported, how the backoff grows, how long each stage took and which
# connection a reconnect is meant for. The connection below is scripted
# and the clock only moves when the connection does something, so every
# duration in `reconnect_log` is exact.

_RESUME_TOPIC = "$aws/things/0123456789ABCDEF/livemap/update"
_RESUME_SHOWN = "$aws/things/…CDEF/livemap/update"


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def monotonic(self) -> float:
        return self.now


class _ScriptedConnection:
    """What `_resume_after_end()` and `_confirm_subscriptions()` read of a
    connection, scripted. Each step moves the clock by a fixed amount."""

    def __init__(self, clock: _Clock, *, generation: int = 1) -> None:
        self.clock = clock
        self.generation = generation
        self.connected = False
        self.closed = False
        self.disconnect_reason: str | None = "keepalive timeout"
        self.ends: dict[int, tuple[str, bool]] = {}
        self.token_due = False
        self.reconnect_failures: list[Exception] = []
        self.reconnects: list[int | None] = []
        self.tokens: list[str] = []
        self.state_waits: list[float] = []
        self.unconfirmed: list[list[str]] = []
        self.open_generation = generation

    async def wait_until_settled(self) -> None:
        self.clock.now += 0.25

    def ended(self, generation: int) -> tuple[str, bool] | None:
        return self.ends.get(generation)

    def seconds_until_token_refresh_due(self) -> float:
        return 0.0 if self.token_due else 600.0

    def _come_up(self) -> None:
        self.generation += 1
        self.connected = True

    async def reconnect(self, *, if_generation: int | None = None) -> None:
        self.reconnects.append(if_generation)
        self.clock.now += 2.0
        if self.reconnect_failures:
            raise self.reconnect_failures.pop(0)
        self._come_up()

    async def replace_token(self, token: str) -> None:
        self.tokens.append(token)
        self.clock.now += 1.0
        if self.reconnect_failures:
            raise self.reconnect_failures.pop(0)
        self._come_up()

    async def wait_for_state_change(self, timeout: float) -> None:
        self.state_waits.append(timeout)
        self.clock.now += timeout

    async def wait_until_open(self) -> None:
        self.closed = False
        self.generation = self.open_generation

    def resubscribe_still_unconfirmed(self) -> list[str]:
        return self.unconfirmed.pop(0) if self.unconfirmed else []


class TestResumeAfterEnd:
    @pytest.fixture
    def clock(self, monkeypatch: pytest.MonkeyPatch) -> _Clock:
        import roombapy_prime.prime_robot as module

        clock = _Clock()
        monkeypatch.setattr(module, "_time", clock)
        # The waits are not slept here, so they keep whole seconds.
        monkeypatch.setattr(PrimeRobot, "_FIRST_RECONNECT_BACKOFF", 1.0)
        monkeypatch.setattr(PrimeRobot, "_SUBACK_RECHECK_SECONDS", 1.0)
        return clock

    @pytest.fixture
    def no_sleep(self, monkeypatch: pytest.MonkeyPatch) -> list[float]:
        real_sleep = asyncio.sleep
        slept: list[float] = []

        async def _sleep(delay: float, *args: Any) -> None:
            slept.append(delay)
            await real_sleep(0)

        monkeypatch.setattr(asyncio, "sleep", _sleep)
        return slept

    @staticmethod
    def _robot(connection: _ScriptedConnection, relogin: Any = None) -> PrimeRobot:
        return PrimeRobot(
            blid="0123456789ABCDEF", mqtt_client=connection, rest_client=MagicMock(),
            irbt_topic_prefix="irbt", relogin=relogin,
        )

    @staticmethod
    def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
        return [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]

    @staticmethod
    def _entry(robot: PrimeRobot) -> dict[str, Any]:
        (entry,) = robot.reconnect_log
        del entry["at"]
        return entry

    @pytest.mark.asyncio
    async def test_a_drop_another_caller_repaired_is_reported_with_its_reason(
        self, clock: _Clock, caplog: pytest.LogCaptureFixture
    ) -> None:
        connection = _ScriptedConnection(clock)
        connection.generation, connection.connected = 2, True
        connection.ends = {1: ("broker closed", False)}
        robot = self._robot(connection)
        caplog.set_level("DEBUG", logger="roombapy_prime")

        assert await robot._resume_after_end(1, _RESUME_TOPIC, 30.0) == 2

        assert self._warnings(caplog) == [
            "roombapy-prime: MQTT connection dropped (broker closed) while watching "
            f"{_RESUME_SHOWN} -- reconnecting",
            f"roombapy-prime: MQTT reconnected, watch resumed for {_RESUME_SHOWN} after "
            "0.2s (rebuilt by another caller; waited 0.2s for it)",
        ]
        assert self._entry(robot) == {
            "reason": "broker closed", "rebuilt_by": "another_caller",
            "total_s": 0.25, "waiting_s": 0.25, "login_s": 0.0, "connecting_s": 0.0,
            "failed_attempts": 0, "backoff_s": 0.0, "subscriptions_s": 0.0,
        }

    @pytest.mark.asyncio
    async def test_our_own_end_repaired_by_another_caller_is_only_a_debug_line(
        self, clock: _Clock, caplog: pytest.LogCaptureFixture
    ) -> None:
        connection = _ScriptedConnection(clock)
        connection.generation, connection.connected = 2, True
        connection.ends = {1: ("token refresh", True)}
        robot = self._robot(connection)
        caplog.set_level("DEBUG", logger="roombapy_prime")

        assert await robot._resume_after_end(1, _RESUME_TOPIC, 30.0) == 2

        assert [r.getMessage() for r in caplog.records] == [
            f"roombapy-prime: resuming {_RESUME_SHOWN} on connection 2",
        ]
        assert robot.reconnect_log == ()

    @pytest.mark.asyncio
    async def test_this_watcher_rebuilds_with_a_doubling_backoff_and_times_each_stage(
        self, clock: _Clock, no_sleep: list[float], caplog: pytest.LogCaptureFixture
    ) -> None:
        connection = _ScriptedConnection(clock, generation=3)
        connection.reconnect_failures = [OSError("refused"), OSError("refused"), OSError("reset")]
        robot = self._robot(connection)
        caplog.set_level("WARNING", logger="roombapy_prime")

        assert await robot._resume_after_end(3, _RESUME_TOPIC, 3.0) == 4

        assert connection.reconnects == [3, 3, 3, 3]
        assert connection.state_waits == [1.0, 2.0, 3.0]
        assert self._warnings(caplog) == [
            "roombapy-prime: MQTT connection dropped (keepalive timeout) while watching "
            f"{_RESUME_SHOWN} -- reconnecting",
            "roombapy-prime: MQTT reconnect attempt failed (refused) -- retrying in 1s",
            "roombapy-prime: MQTT reconnect attempt failed (refused) -- retrying in 2s",
            "roombapy-prime: MQTT reconnect attempt failed (reset) -- retrying in 3s",
            f"roombapy-prime: MQTT reconnected, watch resumed for {_RESUME_SHOWN} after "
            "14.2s (waiting for another reconnect 0.2s, login 0.0s, connecting 8.0s, "
            "3 failed attempt(s) with 6.0s backoff, subscriptions 0.0s)",
        ]
        assert self._entry(robot) == {
            "reason": "keepalive timeout", "rebuilt_by": "this_watcher",
            "total_s": 14.25, "waiting_s": 0.25, "login_s": 0.0, "connecting_s": 8.0,
            "failed_attempts": 3, "backoff_s": 6.0, "subscriptions_s": 0.0,
        }

    @pytest.mark.asyncio
    async def test_a_drop_without_a_reason_is_reported_as_unknown(
        self, clock: _Clock, no_sleep: list[float], caplog: pytest.LogCaptureFixture
    ) -> None:
        connection = _ScriptedConnection(clock)
        connection.disconnect_reason = None
        robot = self._robot(connection)
        caplog.set_level("WARNING", logger="roombapy_prime")

        await robot._resume_after_end(1, _RESUME_TOPIC, 30.0)

        assert "MQTT connection dropped (unknown)" in self._warnings(caplog)[0]
        assert self._entry(robot)["reason"] == "unknown"

    @pytest.mark.asyncio
    async def test_a_due_token_logs_in_and_each_try_adds_to_the_login_time(
        self, clock: _Clock, no_sleep: list[float]
    ) -> None:
        connection = _ScriptedConnection(clock)
        connection.token_due = True
        connection.reconnect_failures = [OSError("refused")]
        asked: list[str] = []

        class _Login:
            def token_for_blid(self, blid: str) -> str:
                asked.append(blid)
                return f"token-{len(asked)}"

        async def relogin() -> Any:
            clock.now += 3.0
            return _Login()

        robot = self._robot(connection, relogin)
        robot._check_topic_prefix = lambda result: None  # type: ignore[method-assign]

        assert await robot._resume_after_end(1, _RESUME_TOPIC, 30.0) == 2

        assert asked == ["0123456789ABCDEF", "0123456789ABCDEF"]
        assert connection.tokens == ["token-1", "token-2"]
        assert connection.reconnects == []
        entry = self._entry(robot)
        assert (entry["login_s"], entry["connecting_s"], entry["backoff_s"]) == (6.0, 2.0, 1.0)

    @pytest.mark.asyncio
    async def test_a_client_closed_during_a_failed_try_waits_until_it_is_opened(
        self, clock: _Clock, no_sleep: list[float]
    ) -> None:
        connection = _ScriptedConnection(clock)
        connection.open_generation = 9

        async def fail_and_close(*, if_generation: int | None = None) -> None:
            connection.closed = True
            raise OSError("closed")

        connection.reconnect = fail_and_close  # type: ignore[method-assign]
        robot = self._robot(connection)

        assert await robot._resume_after_end(1, _RESUME_TOPIC, 30.0) == 9
        assert connection.state_waits == []

    @pytest.mark.asyncio
    async def test_the_restored_subscriptions_are_checked_with_the_topic_and_backoff(
        self, clock: _Clock, no_sleep: list[float], caplog: pytest.LogCaptureFixture
    ) -> None:
        connection = _ScriptedConnection(clock)
        topic_b = "$aws/things/0123456789ABCDEF/rejected/report"
        connection.connected = True
        connection.unconfirmed = [[topic_b], [topic_b], [topic_b]]
        robot = self._robot(connection)
        caplog.set_level("WARNING", logger="roombapy_prime")

        await robot._confirm_subscriptions(_RESUME_TOPIC, 3.0, 10.0)

        shown_b = "$aws/things/…CDEF/rejected/report"
        assert connection.reconnects == [1, 2]
        assert no_sleep == [1.0, 3.0, 1.0, 6.0, 1.0]
        assert self._warnings(caplog) == [
            f"roombapy-prime: MQTT reconnected for {_RESUME_SHOWN} but 1 subscription(s) "
            f"were never acknowledged (['{shown_b}']) -- reconnecting again in 3s (1 of 2)",
            f"roombapy-prime: MQTT reconnected for {_RESUME_SHOWN} but 1 subscription(s) "
            f"were never acknowledged (['{shown_b}']) -- reconnecting again in 6s (2 of 2)",
            f"roombapy-prime: after 2 reconnects, 1 subscription(s) are still "
            f"unacknowledged (['{shown_b}']) -- resuming anyway. Some sessions deliver "
            f"without a visible SUBACK; if {_RESUME_SHOWN} stays silent, this is why.",
        ]

    @pytest.mark.asyncio
    async def test_a_failed_reconnect_for_a_subscription_ends_the_check(
        self, clock: _Clock, no_sleep: list[float], caplog: pytest.LogCaptureFixture
    ) -> None:
        connection = _ScriptedConnection(clock, generation=5)
        connection.connected = True
        connection.unconfirmed = [["a"], ["a"], ["a"]]
        connection.reconnect_failures = [OSError("refused")]
        robot = self._robot(connection)
        caplog.set_level("WARNING", logger="roombapy_prime")

        await robot._confirm_subscriptions(_RESUME_TOPIC, 1.0, 10.0)

        assert connection.reconnects == [5]
        assert self._warnings(caplog)[-1] == "roombapy-prime: MQTT reconnect attempt failed (refused)"

    @pytest.mark.asyncio
    async def test_a_rebuilt_connection_checks_the_watched_topics_subscriptions(
        self, clock: _Clock, no_sleep: list[float], caplog: pytest.LogCaptureFixture
    ) -> None:
        """The watcher hands its own topic to the subscription check, so
        the warning names the watch that may stay silent."""
        connection = _ScriptedConnection(clock)
        connection.unconfirmed = [["x"], ["x"], ["x"]]
        robot = self._robot(connection)
        caplog.set_level("WARNING", logger="roombapy_prime")

        await robot._resume_after_end(1, _RESUME_TOPIC, 30.0)

        assert f"if {_RESUME_SHOWN} stays silent" in self._warnings(caplog)[-2]

    @pytest.mark.asyncio
    async def test_the_third_drop_in_five_minutes_names_the_usual_cause(
        self, clock: _Clock, caplog: pytest.LogCaptureFixture
    ) -> None:
        robot = self._robot(_ScriptedConnection(clock))
        caplog.set_level("WARNING", logger="roombapy_prime")

        for generation in (1, 2, 3):
            robot._report_drop(generation, "gone", _RESUME_TOPIC)
            clock.now += 100.0

        assert self._warnings(caplog)[-1] == (
            f"roombapy-prime: 3 disconnections in five minutes on {_RESUME_SHOWN} -- "
            "faster than a session lifetime, so something is cutting them short. Our "
            "own token refresh is no longer a candidate: those are recognised and not "
            "reported here. Another client on the same account (a second Home "
            "Assistant, a diagnostic script, the iRobot app) is the thing to rule out "
            "-- AWS IoT evicts the older connection when a second one uses the same "
            "client_id, and this server assigns it. Each drop reconnects on its own; "
            "watch for the 'watch resumed' line."
        )


@pytest.mark.filterwarnings("ignore:PrimeRobot.*:DeprecationWarning")
@pytest.mark.asyncio
async def test_the_deprecated_rest_passthroughs_hand_on_every_argument() -> None:
    """mutmut: the arguments of these passthroughs were unpinned, so a
    dropped one would have gone unnoticed until they are removed."""
    robot, rest = _robot_with_autospec_rest()
    rest.get_map_version.return_value = {}

    await robot.get_favorites_raw("2")
    await robot.get_favorites_raw()
    await robot.get_favorites("2")
    await robot.get_clean_score_raw("p2map-1")
    await robot.get_schedules_raw("household-1")
    await robot.reset_robot_parts(["filter"], {"filter": 0})
    await robot.get_time_estimates(region_id="7")
    await robot.get_map_region_names("map-1", "v-2")
    await robot.get_mission_history(
        max_reports=3, max_age=4, filter_type="f", exclusive_start_timestamp=5,
        supported_done_codes=["ok"],
    )

    assert [c.args for c in rest.get_favorites_raw.await_args_list] == [("2",), ()]
    rest.get_favorites.assert_awaited_once_with("2")
    rest.get_clean_score_raw.assert_awaited_once_with("p2map-1")
    rest.get_schedules_raw.assert_awaited_once_with("household-1")
    rest.reset_robot_parts.assert_awaited_once_with("BLID123", ["filter"], {"filter": 0})
    rest.get_time_estimates.assert_awaited_once_with("BLID123", region_id="7")
    rest.get_map_version.assert_awaited_once_with("map-1", "v-2")
    rest.get_mission_history.assert_awaited_once_with(
        "BLID123", max_reports=3, max_age=4, filter_type="f", exclusive_start_timestamp=5,
        supported_done_codes=["ok"],
    )


def test_a_full_watch_queue_names_the_topic_and_what_it_dropped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from roombapy_prime.prime_robot import _put_with_backpressure

    queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=1)
    queue.put_nowait(ValueError("lost"))
    _put_with_backpressure(queue, "a", _RESUME_TOPIC)
    _put_with_backpressure(queue, "b", _RESUME_TOPIC)

    assert [r.getMessage() for r in caplog.records] == [
        f"watch_*() queue for topic {_RESUME_SHOWN} full -- an ERROR was dropped while "
        "discarding the oldest entry (not just a routine message): ValueError('lost'). "
        "The caller missed this error signal.",
        f"watch_*() queue for topic {_RESUME_SHOWN} full -- oldest entry dropped to make "
        "room (consumer is falling behind)",
    ]
    assert queue.get_nowait() == "b"


def test_an_empty_or_missing_fallback_prefix_is_no_evidence() -> None:
    robot = PrimeRobot(
        blid="0123456789ABCDEF", mqtt_client=_mqtt_mock(), rest_client=MagicMock(),
        irbt_topic_prefix="v1-irbt", deployment={"irbtTopics": "v1-irbt"},
    )

    assert robot._fallback_is_evidence("", None) is False
    assert robot._fallback_is_evidence(None, None) is False
    assert robot._fallback_is_evidence("v2-irbt", None) is True


def test_a_changed_topic_prefix_is_logged_with_the_robot_id_masked(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from roombapy_prime.auth import LoginResult, RobotLoginEntry

    robot = PrimeRobot(
        blid="0123456789ABCDEF", mqtt_client=_mqtt_mock(), rest_client=MagicMock(),
        irbt_topic_prefix="v1-irbt", deployment={"irbtTopics": "v1-irbt"},
    )
    result = LoginResult(
        mqtt_endpoint="", http_base="", http_base_auth="", credentials=None,  # type: ignore[arg-type]
        robots={"0123456789ABCDEF": RobotLoginEntry(svc_deployment_id=5)},  # type: ignore[arg-type]
        connection_tokens=[], raw={}, irbt_topic_prefix="v2-irbt",
    )

    robot._check_topic_prefix(result)

    assert [r.getMessage() for r in caplog.records] == [
        "roombapy-prime: MQTT topic prefix changed for robot …CDEF in a renewed login; "
        "rebuild the robot to use it",
    ]


def test_the_robots_documented_defaults() -> None:
    import inspect

    assert inspect.signature(PrimeRobot.connect).parameters["timeout"].default == 10.0
    assert inspect.signature(PrimeRobot.watch_live_map).parameters["keep_alive_interval"].default == 10.0


@pytest.mark.asyncio
async def test_a_deprecation_warning_points_at_the_caller() -> None:
    robot, _rest = _robot_with_autospec_rest()

    with pytest.warns(DeprecationWarning) as record:
        await robot.get_favorites()

    assert record[0].filename == __file__
