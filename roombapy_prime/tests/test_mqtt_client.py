"""Tests for roombapy_prime.mqtt_client — shadow topic construction,
get_shadow/update_shadow response handling, subscriptions, the
connection lifecycle and its errors.

No network. Since 0.5.0 the transport is aiomqtt, and _FakeAioClient
below stands in for `aiomqtt.Client`: it records subscribe/publish
calls, answers SUBACKs and PUBACKs the way a test asks it to, and lets
publish() deliver a fixture payload straight into the client's own
deliver() -- "the broker responded", without timing.

The field history behind each behaviour is kept in the test docstrings:
most of these exist because a tester hit the failure they guard.
"""
from __future__ import annotations

import asyncio
import gc
import json
import logging
import ssl
import time
import weakref
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import aiomqtt
from aiomqtt import MqttCodeError, MqttError
from aiomqtt.exceptions import MqttConnectError

from roombapy_prime._mqtt_subscriptions import _suback_is_failure
from roombapy_prime._mqtt_topics import shadow_base
from roombapy_prime.auth import ConnectionToken
from roombapy_prime.errors import RoombaError, ErrorReason
from roombapy_prime.mqtt_client import (
    CLOUD_IDLE_LIMIT_SEC,
    PrimeMqttClient,
    ShadowConnectionError,
    ShadowError,
    ShadowResponse,
    ShadowSSLError,
    SubscriptionRejectedError,
)

#: A SUBACK that never comes.
NEVER = object()


def _load(fixtures_dir: Path, name: str) -> dict:
    return json.loads((fixtures_dir / name).read_text())


class _FakeAioClient:
    """Stand-in for aiomqtt.Client. No sockets involved.

    `suback(topic)` decides each SUBACK: a list of reason codes, an
    exception to raise (MqttCodeError: never sent), NEVER (no SUBACK),
    or a coroutine function awaited first (a delayed SUBACK)."""

    def __init__(self, suback: Callable[[str], Any] | None = None) -> None:
        self.subscribed: list[str] = []
        self.subscribe_args: list[tuple[str, int, float | None]] = []
        self.unsubscribed: list[str] = []
        self.published: list[tuple[str, Any]] = []
        self.on_publish_react: Callable[[str, Any], None] | None = None
        #: False: no PUBACK (aiomqtt raises "Operation timed out").
        self.publish_confirmed = True
        #: Raised by publish() instead, e.g. MqttCodeError(4, ...).
        self.publish_error: BaseException | None = None
        self.suback = suback or (lambda _topic: [0])
        self.order: list[str] = []
        self.exited = False

    async def subscribe(self, topic: str, qos: int = 0, timeout: float | None = None) -> Any:
        self.subscribed.append(topic)
        self.subscribe_args.append((topic, qos, timeout))
        self.order.append(f"subscribe:{topic}")
        answer = self.suback(topic)
        if asyncio.iscoroutine(answer):
            answer = await answer
        if answer is NEVER:
            await asyncio.Event().wait()
        if isinstance(answer, BaseException):
            raise answer
        return answer

    async def unsubscribe(self, topic: str, timeout: float | None = None) -> None:
        self.unsubscribed.append(topic)

    async def publish(self, topic: str, payload: Any = None, qos: int = 0, timeout: float | None = None) -> None:
        self.published.append((topic, payload))
        self.order.append(f"publish:{topic}")
        if self.publish_error is not None:
            raise self.publish_error
        if self.on_publish_react is not None:
            self.on_publish_react(topic, payload)
        if not self.publish_confirmed:
            raise MqttError("Operation timed out")

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        """aiomqtt's signature: three arguments, none optional."""
        self.exited = True


def _dummy_token(client_id: str = "x") -> ConnectionToken:
    return ConnectionToken(
        client_id=client_id, iot_token="t", iot_signature="s",
        iot_authorizer_name="a", expires=None, devices=[],
    )


def _connected_client(
    blid: str = "0000000000000000", fake: _FakeAioClient | None = None
) -> tuple[PrimeMqttClient, _FakeAioClient]:
    client = PrimeMqttClient(token=_dummy_token(), endpoint="fake.example.com", blid=blid)
    fake = fake or _FakeAioClient()
    client._connection.client = fake  # type: ignore[assignment]  # bypass connect() -- no network
    client._connection.connected = True
    return client, fake


def _react_with(client: PrimeMqttClient, verb: str, response_topic_suffix: str, payload: dict) -> Callable:
    """When publish() goes to .../{verb}, deliver `payload` on
    .../{verb}/{response_topic_suffix} through the client's deliver()."""

    def react(topic: str, _payload: object) -> None:
        if topic.endswith(f"/{verb}"):
            response_topic = topic[: -len(f"/{verb}")] + f"/{verb}/{response_topic_suffix}"
            client._subscriptions.deliver(response_topic, json.dumps(payload).encode())

    return react


# --- shadow_base and topic builders ------------------------------------

def test_shadow_base_classic() -> None:
    assert shadow_base("BLID123", None) == "$aws/things/BLID123/shadow"


def test_shadow_base_named() -> None:
    assert shadow_base("BLID123", "rw-settings") == "$aws/things/BLID123/shadow/name/rw-settings"


def test_shadow_topic_helper() -> None:
    client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="BLID1")
    assert client.shadow_topic("update/delta") == "$aws/things/BLID1/shadow/update/delta"
    assert (
        client.shadow_topic("update/delta", named="rw-settings")
        == "$aws/things/BLID1/shadow/name/rw-settings/update/delta"
    )


def test_livemap_topic_helper() -> None:
    client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="BLID1")
    assert client.livemap_topic("irbt-prefix") == "irbt-prefix/things/BLID1/livemap/update"


def test_dock_report_topic_named_and_wildcard() -> None:
    """dock/{reportType}/report family. `paddry` is confirmed live;
    the no-argument form is a `+` wildcard for discovering siblings."""
    client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="BLID1")
    assert client.dock_report_topic("pfx", "paddry") == "pfx/things/BLID1/dock/paddry/report"
    assert client.dock_report_topic("pfx") == "pfx/things/BLID1/dock/+/report"


def test_dock_report_model_reads_the_family_key() -> None:
    from roombapy_prime.models import DockPadDryReport, DockReport

    assert DockReport is DockPadDryReport
    report = DockReport.from_json({"reportType": "paddry", "dockId": "NA"})
    assert report.report_type == "paddry"
    assert report.dock_id == "NA"


def test_cmd_topic_helper() -> None:
    client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="BLID1")
    assert client.cmd_topic("irbt-prefix") == "irbt-prefix/things/BLID1/cmd"


def test_mission_timeline_topic_helper_report_and_request() -> None:
    client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="BLID1")
    assert client.mission_timeline_topic("irbt-prefix") == "irbt-prefix/things/BLID1/mission/timeline/report"
    assert (
        client.mission_timeline_topic("irbt-prefix", report=False)
        == "irbt-prefix/things/BLID1/mission/timeline/request"
    )


def test_rejected_report_topic_helper() -> None:
    client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="BLID1")
    assert client.rejected_report_topic("irbt-prefix") == "irbt-prefix/things/BLID1/rejected/report"


# --- get_shadow / update_shadow ------------------------------------------

@pytest.mark.asyncio
async def test_get_shadow_classic_ephemeral(fixtures_dir: Path) -> None:
    client, fake = _connected_client(blid="0000000000000000")
    fake.on_publish_react = _react_with(
        client, "get", "accepted", _load(fixtures_dir, "shadow_get_classic_ephemeral.json")
    )

    response = await client.get_shadow(timeout=1.0)

    assert response.payload["state"]["reported"]["sku"] == "R980040"
    assert response.payload["state"]["reported"]["cap"]["pose"] == 1
    assert response.payload["version"] == 90131


@pytest.mark.asyncio
async def test_get_shadow_classic_smart_tier(fixtures_dir: Path) -> None:
    client, fake = _connected_client(blid="1111111111111111")
    fake.on_publish_react = _react_with(
        client, "get", "accepted", _load(fixtures_dir, "shadow_get_classic_smart_tier.json")
    )

    response = await client.get_shadow(timeout=1.0)

    assert response.payload["state"]["reported"]["sku"] == "i755640"
    assert response.payload["state"]["reported"]["cap"]["pmaps"] == 9


@pytest.mark.asyncio
async def test_get_shadow_named_responds_on_smart_tier(fixtures_dir: Path) -> None:
    client, fake = _connected_client(blid="1111111111111111")
    fake.on_publish_react = _react_with(
        client, "get", "accepted", _load(fixtures_dir, "shadow_get_rw_settings_smart_tier.json")
    )

    response = await client.get_shadow(named="rw-settings", timeout=1.0)

    assert response.payload["state"]["reported"]["audio"]["volume"] == 100
    assert fake.subscribed == [
        "$aws/things/1111111111111111/shadow/name/rw-settings/get/accepted",
        "$aws/things/1111111111111111/shadow/name/rw-settings/get/rejected",
    ]


@pytest.mark.asyncio
async def test_get_shadow_reconnects_first_when_connection_known_down(fixtures_dir: Path) -> None:
    """A caller doing sequential get_shadow() calls with no reconnect
    logic of its own would, after one silent
    mid-run disconnect, time out forever. get_shadow() reconnects when it
    already knows the connection is down."""
    client, fake = _connected_client()
    client._connection.connected = False

    async def fake_reconnect(timeout: float = 10.0) -> None:
        client._connection.connected = True

    client._connection.reconnect = fake_reconnect  # type: ignore[method-assign]
    fake.on_publish_react = _react_with(
        client, "get", "accepted", _load(fixtures_dir, "shadow_get_classic_ephemeral.json")
    )

    response = await client.get_shadow(timeout=1.0)

    assert response.payload["state"]["reported"]["sku"] == "R980040"


@pytest.mark.asyncio
async def test_get_shadow_named_times_out_on_ephemeral() -> None:
    """EPHEMERAL's named-shadow behaviour IS total silence: the publish
    goes out, nothing arrives, and get_shadow times out rather than
    hanging or raising the wrong error."""
    client, _fake = _connected_client()

    with pytest.raises(ShadowError, match="Ask once more, then go on without it. .GET on") as excinfo:
        await client.get_shadow(named="rw-settings", timeout=0.1)

    assert excinfo.value.reason is ErrorReason.TIMEOUT


@pytest.mark.asyncio
async def test_a_timed_out_read_leaves_no_waiter_behind() -> None:
    """Up to 0.4.x the waiter stayed registered after a timeout and took
    the next answer on that topic. Harmless under the lock, but a waiter
    nobody awaits is a leak."""
    client, _fake = _connected_client()

    with pytest.raises(ShadowError):
        await client.get_shadow(timeout=0.05)

    assert client._subscriptions.waiters == {}


@pytest.mark.asyncio
async def test_get_shadow_rejected() -> None:
    client, fake = _connected_client()
    fake.on_publish_react = _react_with(client, "get", "rejected", {"code": 404, "message": "no shadow"})

    with pytest.raises(ShadowError, match="rejected") as excinfo:
        await client.get_shadow(timeout=1.0)

    assert excinfo.value.reason is ErrorReason.SHADOW_REJECTED


@pytest.mark.asyncio
async def test_update_shadow_accepted(fixtures_dir: Path) -> None:
    client, fake = _connected_client()
    fake.on_publish_react = _react_with(
        client, "update", "accepted", _load(fixtures_dir, "shadow_update_accepted.json")
    )

    response = await client.update_shadow({"binPause": False}, timeout=1.0)

    assert response.payload["version"] == 90132
    publish_topic, publish_payload = fake.published[0]
    assert publish_topic.endswith("/update")
    assert json.loads(publish_payload)["state"]["desired"] == {"binPause": False}


@pytest.mark.asyncio
@pytest.mark.parametrize("request_name", ["get", "update"])
async def test_a_refusal_shows_no_robot_id_and_no_secret(request_name: str) -> None:
    client, fake = _connected_client()
    fake.on_publish_react = _react_with(client, request_name, "rejected", {
        "code": 404, "token": "abc", "message": "No shadow for 0123456789ABCDEF"})

    with pytest.raises(ShadowError, match="404") as refused:
        if request_name == "get":
            await client.get_shadow(timeout=1.0)
        else:
            await client.update_shadow({"binPause": False}, timeout=1.0)

    assert "0123456789ABCDEF" not in str(refused.value)
    assert "abc" not in str(refused.value)
    assert "…CDEF" in str(refused.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("request_name", ["get", "update"])
@pytest.mark.parametrize(("code", "reason", "says"), [
    (429, ErrorReason.RATE_LIMITED, "too many requests"),
    (500, ErrorReason.SERVER_ERROR, "has a problem"),
    (400, ErrorReason.SHADOW_REJECTED, "refused"),
    ("429", ErrorReason.SHADOW_REJECTED, "refused"),
])
async def test_a_busy_cloud_is_no_mistake_of_the_caller(
    request_name: str, code: Any, reason: ErrorReason, says: str
) -> None:
    """The codes of AWS IoT's error documents."""
    client, fake = _connected_client()
    fake.on_publish_react = _react_with(client, request_name, "rejected", {"code": code})

    with pytest.raises(ShadowError, match=says) as refused:
        if request_name == "get":
            await client.get_shadow(timeout=1.0)
        else:
            await client.update_shadow({"binPause": False}, timeout=1.0)

    assert refused.value.reason is reason


@pytest.mark.asyncio
async def test_update_shadow_rejected_and_unanswered() -> None:
    client, fake = _connected_client()
    fake.on_publish_react = _react_with(client, "update", "rejected", {"code": 400, "message": "no"})
    with pytest.raises(ShadowError, match="UPDATE rejected") as rejected:
        await client.update_shadow({"binPause": False}, timeout=1.0)

    client, fake = _connected_client()
    with pytest.raises(ShadowError, match="did not answer within 0.1 s: .*UPDATE on") as unanswered:
        await client.update_shadow({"binPause": False}, timeout=0.1)

    assert rejected.value.reason is ErrorReason.SHADOW_REJECTED
    assert unanswered.value.reason is ErrorReason.TIMEOUT


@pytest.mark.asyncio
async def test_get_shadow_before_connect_raises_a_readable_error() -> None:
    """The exact path a field tester hit: a diagnostic script asked for
    a named shadow without opening the connection. The error used to be
    a bare assert four frames down."""
    client = PrimeMqttClient(token=_dummy_token(), endpoint="fake.example.com", blid="x")

    with pytest.raises(ShadowError, match="Not connected") as excinfo:
        await client.get_shadow(timeout=0.1)

    assert excinfo.value.reason is ErrorReason.NOT_CONNECTED
    assert "Call connect() first" in str(excinfo.value)


class TestAShadowGetIsActuallySent:
    """A queued-but-unsent request produced exactly the symptom
    @DaRealGuGu reported: no answer within eight seconds, no error, and
    nothing to distinguish "this robot has no such shadow" from "we
    never asked"."""

    @pytest.mark.asyncio
    async def test_a_refused_publish_says_the_request_never_left(self) -> None:
        client, fake = _connected_client()
        fake.publish_error = MqttCodeError(4, "Could not publish message")

        with pytest.raises(ShadowError, match="Not sent: .* Try again") as excinfo:
            await client.get_shadow(timeout=1.0)

        assert "rc=4" in str(excinfo.value)
        assert excinfo.value.reason is ErrorReason.PUBLISH_NOT_DELIVERED

    @pytest.mark.asyncio
    async def test_a_publish_without_puback_is_caught(self) -> None:
        """The connection accepts messages and does not deliver them --
        the state that looks healthiest and works least."""
        client, fake = _connected_client()
        fake.publish_confirmed = False

        with pytest.raises(ShadowError, match="did not confirm the message within .* before you send it again") as excinfo:
            await client.get_shadow(timeout=1.0)

        assert excinfo.value.reason is ErrorReason.PUBLISH_NOT_DELIVERED

    @pytest.mark.asyncio
    async def test_an_answer_that_arrived_anyway_wins(self, fixtures_dir: Path) -> None:
        """No PUBACK, but the answer came: the request evidently arrived."""
        client, fake = _connected_client()
        fake.publish_confirmed = False
        fake.on_publish_react = _react_with(
            client, "get", "accepted", _load(fixtures_dir, "shadow_get_classic_ephemeral.json")
        )

        response = await client.get_shadow(timeout=1.0)

        assert response.topic.endswith("/get/accepted")


class TestTheBrokersReasonIsCarriedIntoTheError:
    """Three accounts, three symptoms, one wall: @DaRealGuGu (publish
    queued, never sent), @jouwdan (no SUBACK, then no response),
    @utkjmitch (publish refused, rc=4). A broker that drops a client for
    an unauthorised subscribe says why on disconnect, and the library
    recorded that reason and never showed it."""

    async def _refuse(self, reason: str | None) -> str:
        client, fake = _connected_client()
        client._connection.disconnect_reason = reason
        fake.publish_error = MqttCodeError(4, "Could not publish message")
        with pytest.raises(ShadowError) as excinfo:
            await client.request_mission_timeline("pfx", 1)
        return str(excinfo.value)

    @pytest.mark.asyncio
    async def test_the_reason_reaches_the_message(self) -> None:
        assert "Not authorized to subscribe" in await self._refuse("Not authorized to subscribe")

    @pytest.mark.asyncio
    async def test_without_a_reason_the_message_does_not_invent_one(self) -> None:
        message = await self._refuse(None)
        assert "rc=4" in message
        assert "disconnect reason" not in message


# --- SUBSCRIBE before PUBLISH, and not twice -----------------------------

@pytest.mark.asyncio
async def test_get_shadow_waits_for_subscribe_confirmation_before_publishing() -> None:
    """Session 33: publish() may only happen AFTER the SUBACKs. A
    response arriving before the SUBACK was lost -- chairstacker's
    "get_settings() sometimes responds, sometimes doesn't"."""

    async def late(_topic: str) -> list[int]:
        await asyncio.sleep(0.02)
        return [1]

    fake = _FakeAioClient(suback=late)
    client, fake = _connected_client(blid="X", fake=fake)
    fake.on_publish_react = lambda topic, _p: client._subscriptions.deliver(
        "$aws/things/X/shadow/get/accepted", b"{}"
    ) if topic.endswith("/get") else None

    await client.get_shadow(timeout=2.0)

    publish_index = next(i for i, e in enumerate(fake.order) if e.startswith("publish:"))
    assert all(
        i < publish_index for i, e in enumerate(fake.order) if e.startswith("subscribe:")
    )


class TestARepeatReadDoesNotResubscribe:
    """@DaRealGuGu's second `rw-settings` read in one session got no
    SUBACK within three seconds and then no response within eight,
    while the first read had worked: every read re-subscribed to topics
    the broker had already granted."""

    @pytest.mark.asyncio
    async def test_a_second_read_of_the_same_shadow_does_not_subscribe(self) -> None:
        client, fake = _connected_client(blid="B")
        fake.on_publish_react = _react_with(client, "get", "accepted", {})

        await client.get_shadow(named="rw-settings", timeout=1.0)
        await client.get_shadow(named="rw-settings", timeout=1.0)

        assert len(fake.subscribed) == 2  # accepted + rejected, once

    @pytest.mark.asyncio
    async def test_a_different_shadow_still_subscribes(self) -> None:
        client, fake = _connected_client(blid="B")
        fake.on_publish_react = _react_with(client, "get", "accepted", {})

        await client.get_shadow(named="rw-settings", timeout=1.0)
        await client.get_shadow(timeout=1.0)

        assert len(fake.subscribed) == 4

    def test_a_disconnect_forgets_everything(self) -> None:
        """A NEW SESSION GRANTS NOTHING."""
        client, _fake = _connected_client()
        client._subscriptions.answers.update(dict.fromkeys(["a/get/accepted", "b/get/rejected"]))

        client._connection._connection_lost("session ended")

        assert client._subscriptions.answers == {}


class TestGetSubscriptionsAreBounded:
    """@levidus: three Prime robots on one account share one connection
    (0.9.0). Every GET kept its two answer topics subscribed for good:
    nine shadows per robot made 54 on one connection, over AWS IoT's 50.
    The broker refused the rest with "Unspecified error", the status
    watch among them, and every robot's refresh failed."""

    @staticmethod
    def _active(fake: _FakeAioClient) -> set[str]:
        active: set[str] = set()
        for topic in fake.subscribed:
            active.add(topic)
        for topic in fake.unsubscribed:
            active.discard(topic)
        return active

    @pytest.mark.asyncio
    async def test_three_robots_with_nine_shadows_stay_under_the_limit(self) -> None:
        client, fake = _connected_client(blid="A")
        fake.on_publish_react = _react_with(client, "get", "accepted", {})
        most = 0

        for blid in ("A", "B", "C"):
            for n in range(9):
                await client.get_shadow(named=f"shadow-{n}", timeout=1.0, blid=blid)
                most = max(most, len(self._active(fake)))

        assert most <= PrimeMqttClient.GET_SUBSCRIPTION_CACHE + 2
        assert len(client._subscriptions.answers) <= PrimeMqttClient.GET_SUBSCRIPTION_CACHE

    @pytest.mark.asyncio
    async def test_a_shadow_read_again_is_kept_and_not_resubscribed(self) -> None:
        """The @DaRealGuGu rule stands for what is read often."""
        client, fake = _connected_client(blid="A")
        fake.on_publish_react = _react_with(client, "get", "accepted", {})

        await client.get_shadow(named="ro-currentstate", timeout=1.0)
        for n in range(20):
            await client.get_shadow(named=f"other-{n}", timeout=1.0)
            await client.get_shadow(named="ro-currentstate", timeout=1.0)

        hot = "$aws/things/A/shadow/name/ro-currentstate/get/accepted"
        assert fake.subscribed.count(hot) == 1
        assert hot not in fake.unsubscribed

    @pytest.mark.asyncio
    async def test_a_persistent_subscription_is_never_released(self) -> None:
        client, fake = _connected_client(blid="A")
        fake.on_publish_react = _react_with(client, "get", "accepted", {})
        watched = "$aws/things/A/shadow/name/shadow-0/get/accepted"

        await client.get_shadow(named="shadow-0", timeout=1.0)
        await client.subscribe(watched, lambda _r: None)
        for n in range(1, 20):
            await client.get_shadow(named=f"shadow-{n}", timeout=1.0)

        assert watched not in fake.unsubscribed

    @pytest.mark.asyncio
    async def test_five_robots_reading_and_writing_stay_under_the_limit(self) -> None:
        """0.9.6: every write subscribed its three UPDATE topics again and
        never released them. Five robots with four watches each, nine
        shadows read and one written per robot, stay under the 50."""
        client, fake = _connected_client(blid="A")

        def answer(topic: str, _payload: object) -> None:
            for request in ("get", "update"):
                if topic.endswith(f"/{request}"):
                    client._subscriptions.deliver(f"{topic}/accepted", b"{}")

        fake.on_publish_react = answer
        robots = ("A", "B", "C", "D", "E")
        for blid in robots:
            for n in range(4):
                await client.subscribe(f"$aws/things/{blid}/watch-{n}", lambda _r: None)
        most = 0
        for blid in robots:
            for n in range(9):
                await client.get_shadow(named=f"shadow-{n}", timeout=1.0, blid=blid)
                most = max(most, len(self._active(fake)))
            await client.update_shadow({"x": 1}, named="rw-settings", timeout=1.0, blid=blid)
            most = max(most, len(self._active(fake)))

        assert most < 50

    @pytest.mark.asyncio
    async def test_a_second_write_of_the_same_shadow_does_not_subscribe(self) -> None:
        client, fake = _connected_client(blid="A")
        fake.on_publish_react = _react_with(client, "update", "accepted", {})

        await client.update_shadow({"x": 1}, named="rw-settings", timeout=1.0)
        await client.update_shadow({"x": 2}, named="rw-settings", timeout=1.0)

        assert len(fake.subscribed) == 3  # accepted, rejected, delta: once

    @pytest.mark.asyncio
    async def test_an_unconfirmed_release_stays_recorded(self) -> None:
        """It may not have happened; re-subscribing a granted topic is
        what left @DaRealGuGu's second read without an answer."""
        client, fake = _connected_client(blid="A")
        fake.on_publish_react = _react_with(client, "get", "accepted", {})

        async def unconfirmed(topic: str, timeout: float | None = None) -> None:
            raise MqttError("Operation timed out")

        fake.unsubscribe = unconfirmed  # type: ignore[method-assign]
        for n in range(12):
            await client.get_shadow(named=f"shadow-{n}", timeout=1.0)

        assert "$aws/things/A/shadow/name/shadow-0/get/accepted" in client._subscriptions.answers


# --- persistent subscribe / unsubscribe / dispatch -----------------------

@pytest.mark.asyncio
async def test_persistent_wildcard_subscription_receives_matching_messages() -> None:
    """A live wildcard capture came back empty despite matching traffic
    (chairstacker): persistent subscribers were looked up by exact key,
    and a message never arrives on the literal wildcard string."""
    client, _fake = _connected_client(blid="BLID1")
    received: list[ShadowResponse] = []
    await client.subscribe("prefix/things/BLID1/#", received.append)

    client._subscriptions.deliver("prefix/things/BLID1/mission/timeline/report", b'{"phase": "run"}')

    assert [r.payload for r in received] == [{"phase": "run"}]


@pytest.mark.asyncio
async def test_persistent_exact_and_wildcard_subscriptions_both_fire_for_same_message() -> None:
    client, _fake = _connected_client(blid="BLID1")
    exact: list[ShadowResponse] = []
    wildcard: list[ShadowResponse] = []
    topic = "prefix/things/BLID1/mission/timeline/report"
    await client.subscribe(topic, exact.append)
    await client.subscribe("prefix/things/BLID1/#", wildcard.append)

    client._subscriptions.deliver(topic, b'{"phase": "run"}')

    assert len(exact) == 1 and len(wildcard) == 1


@pytest.mark.asyncio
async def test_persistent_wildcard_subscription_ignores_non_matching_topics() -> None:
    client, _fake = _connected_client(blid="BLID1")
    received: list[ShadowResponse] = []
    await client.subscribe("prefix/things/BLID1/mission/#", received.append)

    client._subscriptions.deliver("prefix/things/BLID1/rejected/report", b'{"reason": "busy"}')

    assert received == []


@pytest.mark.asyncio
async def test_subscribe_delivers_every_message_not_just_first() -> None:
    client, _fake = _connected_client()
    received: list[Any] = []
    await client.subscribe("some/topic", lambda resp: received.append(resp.payload))

    for n in (1, 2, 3):
        client._subscriptions.deliver("some/topic", json.dumps({"n": n}).encode())

    assert received == [{"n": 1}, {"n": 2}, {"n": 3}]


def test_a_payload_that_is_not_json_arrives_as_text() -> None:
    client, _fake = _connected_client()
    received: list[Any] = []
    client._subscriptions.watchers["t"] = [lambda resp: received.append(resp.payload)]

    client._subscriptions.deliver("t", b"\xffnot json")
    client._subscriptions.deliver("t", None)

    assert received[0].endswith("not json") and received[1] == ""


@pytest.mark.asyncio
async def test_subscribe_only_calls_broker_subscribe_once_per_topic() -> None:
    client, fake = _connected_client()
    await client.subscribe("t", lambda resp: None)
    await client.subscribe("t", lambda resp: None)

    assert fake.subscribed.count("t") == 1


@pytest.mark.asyncio
async def test_unsubscribe_removes_only_that_callback() -> None:
    client, fake = _connected_client()
    received_a: list[Any] = []
    received_b: list[Any] = []

    def cb_a(resp: ShadowResponse) -> None:
        received_a.append(resp.payload)

    def cb_b(resp: ShadowResponse) -> None:
        received_b.append(resp.payload)

    await client.subscribe("t", cb_a)
    await client.subscribe("t", cb_b)
    await client.unsubscribe("t", cb_a)
    client._subscriptions.deliver("t", b'{"x": 1}')

    assert received_a == [] and received_b == [{"x": 1}]


@pytest.mark.asyncio
async def test_unsubscribe_last_callback_unsubscribes_at_broker_level() -> None:
    """Broker-level unsubscribe only when the LAST callback goes, so two
    watchers on one topic don't kill each other's subscription."""
    client, fake = _connected_client()

    def cb_a(_resp: ShadowResponse) -> None: ...

    def cb_b(_resp: ShadowResponse) -> None: ...

    await client.subscribe("t", cb_a)
    await client.subscribe("t", cb_b)
    await client.unsubscribe("t", cb_a)
    assert "t" not in fake.unsubscribed

    await client.unsubscribe("t", cb_b)
    assert "t" in fake.unsubscribed


@pytest.mark.asyncio
async def test_an_unsubscribe_ends_with_the_connection() -> None:
    """Else closing leaves a task behind for the three seconds it waits."""
    client, fake = _connected_client()
    await client.subscribe("t", print)
    asked = asyncio.Event()

    async def unanswered(_topic: str, timeout: float | None = None) -> None:
        asked.set()
        await asyncio.sleep(timeout or 0)

    fake.unsubscribe = unanswered  # type: ignore[method-assign]
    leaving = asyncio.ensure_future(client.unsubscribe("t", print))
    await asked.wait()
    client._connection._connection_lost(None)

    await asyncio.wait_for(leaving, 1)


@pytest.mark.asyncio
async def test_unsubscribe_unknown_topic_is_a_noop() -> None:
    client, fake = _connected_client()
    await client.unsubscribe("never/subscribed", lambda resp: None)
    assert fake.unsubscribed == []


@pytest.mark.asyncio
async def test_unsubscribe_on_a_dead_connection_does_not_reconnect_or_raise() -> None:
    """It runs from finally-blocks: raising would mask the original
    error, and rebuilding a connection to tear it down is absurd."""
    client, fake = _connected_client()
    await client.subscribe("t", print)
    client._connection.connected = False
    client._connection.reconnect = AsyncMock()  # type: ignore[method-assign]

    await client.unsubscribe("t", print)

    client._connection.reconnect.assert_not_awaited()
    assert fake.unsubscribed == []


@pytest.mark.asyncio
async def test_an_unconfirmed_unsubscribe_is_only_logged() -> None:
    client, fake = _connected_client()
    await client.subscribe("t", print)

    async def fails(topic: str, timeout: float | None = None) -> None:
        raise MqttError("Operation timed out")

    fake.unsubscribe = fails  # type: ignore[method-assign]

    await client.unsubscribe("t", print)  # must not raise

    assert "t" not in client._subscriptions.watchers


class TestACallbackCannotTakeDownTheConnection:
    """In 0.4.x a raising callback killed paho's network thread, and the
    connection looked alive while delivering nothing (@jouwdan: 21 keys,
    then silence; @DaRealGuGu: "queued but never sent"). Since 0.5.0 it
    would end the message task -- the same silence."""

    def test_a_raising_one_shot_callback_is_survived(self) -> None:
        client, _fake = _connected_client()
        client._subscriptions.waiters["t/1"] = [lambda _r: (_ for _ in ()).throw(ValueError("x"))]
        client._subscriptions.deliver("t/1", b"{}")

    def test_a_raising_watcher_is_survived(self) -> None:
        client, _fake = _connected_client()
        client._subscriptions.watchers["t/#"] = [lambda _r: (_ for _ in ()).throw(RuntimeError("x"))]
        client._subscriptions.deliver("t/1", b"{}")

    def test_one_bad_callback_does_not_stop_the_others(self) -> None:
        seen: list[ShadowResponse] = []
        client, _fake = _connected_client()
        client._subscriptions.waiters["t/1"] = [lambda _r: (_ for _ in ()).throw(ValueError("x")), seen.append]
        client._subscriptions.watchers["t/#"] = [lambda _r: (_ for _ in ()).throw(ValueError("y")), seen.append]

        client._subscriptions.deliver("t/1", b"{}")

        assert len(seen) == 2


def test_dispatch_survives_a_subscription_starting_mid_message() -> None:
    """A watcher that registers another subscription while dispatch walks
    the registrations must not break the walk ("dictionary changed
    size during iteration" would end the message task)."""
    client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="BLID1")
    seen: list[str] = []

    def watcher(_response: object) -> None:
        seen.append("first")
        client._subscriptions.watchers.setdefault(f"other/{len(seen)}", []).append(lambda _r: None)

    client._subscriptions.watchers["prefix/things/BLID1/#"] = [watcher]

    client._subscriptions.deliver("prefix/things/BLID1/livemap/update", b"{}")

    assert seen == ["first"]


class TestAFailedSubscribeLeavesNoPoisonedTopic:
    """@jouwdan's Max 705 stayed broken across retries (PR #62): the
    callback was registered before the broker subscribe, so a failing
    subscribe left the topic registered with no subscription, and every
    later subscribe() skipped the broker call."""

    @pytest.mark.asyncio
    async def test_a_rejected_subscribe_registers_nothing_and_a_retry_subscribes(self) -> None:
        client, _fake = _connected_client()
        client._subscriptions.request = AsyncMock(  # type: ignore[method-assign]
            side_effect=SubscriptionRejectedError("broker denied")
        )
        with pytest.raises(SubscriptionRejectedError):
            await client.subscribe("things/x/shadow", MagicMock())
        assert "things/x/shadow" not in client._subscriptions.watchers

        client._subscriptions.request.reset_mock(side_effect=True)
        await client.subscribe("things/x/shadow", MagicMock())

        assert client._subscriptions.request.await_count == 1
        assert len(client._subscriptions.watchers["things/x/shadow"]) == 1


# --- SUBACK outcomes -----------------------------------------------------

class TestSubscribeAndWaitOutcomes:
    """Three outcomes, kept apart: never sent, rejected, unconfirmed.
    A rejection used to be recorded exactly like a success -- chairstacker
    triggered a favourite and a room clean while our wildcard watcher saw
    nothing at all."""

    @pytest.mark.asyncio
    async def test_a_granted_subscription_does_not_raise(self) -> None:
        client, fake = _connected_client(fake=_FakeAioClient(suback=lambda _t: [1]))
        await client.subscribe("some/topic", lambda msg: None)
        assert "some/topic" in fake.subscribed
        assert client.last_subscribe_unconfirmed == []

    @pytest.mark.asyncio
    async def test_a_rejected_suback_raises(self) -> None:
        client, _fake = _connected_client(fake=_FakeAioClient(suback=lambda _t: [0x80]))

        with pytest.raises(SubscriptionRejectedError) as exc_info:
            await client.subscribe("restricted/topic", lambda msg: None)

        assert "restricted/topic" in str(exc_info.value)
        assert exc_info.value.reason is ErrorReason.SUBSCRIPTION_REJECTED

    @pytest.mark.asyncio
    async def test_only_the_rejected_topic_is_named(self) -> None:
        codes = {"good/topic": [1], "bad/topic": [0x80]}
        client, _fake = _connected_client(fake=_FakeAioClient(suback=codes.__getitem__))

        with pytest.raises(SubscriptionRejectedError) as exc_info:
            await client._subscriptions.request(["good/topic", "bad/topic"])

        assert "bad/topic" in str(exc_info.value)
        assert "good/topic" not in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_after_a_refusal_only_what_was_accepted_is_given_back_first(self) -> None:
        """A topic subscribed twice can leave a read without its answer. One that the
        broker refused was never subscribed."""
        client, fake = _connected_client(fake=_FakeAioClient(
            suback=lambda topic: [0x80] if topic.endswith("/rejected") else [1]))
        with pytest.raises(SubscriptionRejectedError):
            await client.get_shadow("rw-settings", timeout=0.1)
        accepted = [topic for topic in fake.subscribed if not topic.endswith("/rejected")]

        fake.suback = lambda _topic: [1]
        fake.on_publish_react = _react_with(client, "get", "accepted", {"state": {"reported": {}}})
        await client.get_shadow("rw-settings", timeout=0.5)

        assert accepted and fake.unsubscribed == accepted

    @pytest.mark.asyncio
    async def test_a_subscription_never_sent_is_not_a_rejection(self) -> None:
        """The broker never saw it, so "the broker's policy denied this"
        would be the wrong thing to say."""
        client, _fake = _connected_client(
            fake=_FakeAioClient(suback=lambda _t: MqttCodeError(4, "Could not subscribe to topic"))
        )

        with pytest.raises(SubscriptionRejectedError, match="had just dropped. Try again") as excinfo:
            await client._subscriptions.request(["p/things/0123456789ABCDEF/cmd"], timeout=0.2)

        assert excinfo.value.reason is ErrorReason.SUBSCRIPTION_NOT_SENT
        assert "p/things/…CDEF/cmd" in str(excinfo.value)
        assert "0123456789ABCDEF" not in str(excinfo.value)

    @pytest.mark.asyncio
    async def test_no_suback_is_warned_about_not_raised(self, caplog: pytest.LogCaptureFixture) -> None:
        """Some Prime sessions deliver traffic without a visible SUBACK.
        An unconfirmed subscription is RECORDED AS UNCONFIRMED and
        warned about -- never raised (b3 onwards)."""
        client, _fake = _connected_client(fake=_FakeAioClient(suback=lambda _t: NEVER))

        topic = "$aws/things/0123456789ABCDEF/shadow/get/accepted"
        await client._subscriptions.request([topic], timeout=0.02)

        assert client.last_subscribe_unconfirmed == [topic]
        assert client.subscribe_unconfirmed_count == 1
        assert "no SUBACK within" in caplog.text
        before = len(caplog.records)
        # Nobody waits for it any more.
        client._connection.closed = True
        await client._subscriptions.request([topic.replace("get", "update")], timeout=0.02)
        assert len(caplog.records) == before
        assert "socket is probably still open" in caplog.text
        assert "…CDEF" in caplog.text and "0123456789ABCDEF" not in caplog.text


class TestALateSubackIsStillASuback:
    """@utkjmitch (b7): EVERY reconnect logs `no SUBACK within 3.0s`, on
    the 55-minute cycle. Acting on the snapshot at the deadline would
    put him into a reconnect loop for subscriptions acknowledged a
    moment later."""

    @pytest.mark.asyncio
    async def test_a_suback_arriving_after_the_wait_clears_the_topic(self) -> None:
        release = asyncio.Event()

        async def late(_topic: str) -> list[int]:
            await release.wait()
            return [1]

        client, _fake = _connected_client(fake=_FakeAioClient(suback=late))
        client._subscriptions.watchers.update({"a/topic": [print], "b/topic": [print]})

        await client._subscriptions.request(["a/topic", "b/topic"], timeout=0.02)
        assert client.resubscribe_still_unconfirmed() == ["a/topic", "b/topic"]

        release.set()
        await asyncio.sleep(0.01)

        assert client.resubscribe_still_unconfirmed() == []

    @pytest.mark.asyncio
    async def test_one_that_never_arrives_is_still_reported(self) -> None:
        async def only_a(topic: str) -> Any:
            return [1] if topic == "a/topic" else NEVER

        client, _fake = _connected_client(fake=_FakeAioClient(suback=only_a))
        client._subscriptions.watchers.update({"a/topic": [print], "b/topic": [print]})

        await client._subscriptions.request(["a/topic", "b/topic"], timeout=0.02)

        assert client.resubscribe_still_unconfirmed() == ["b/topic"]

    @pytest.mark.asyncio
    async def test_it_asks_about_the_watchers_topics_not_the_last_subscribe(self) -> None:
        """A shadow read in the second after a reconnect replaced the
        list this checked, and the watcher then read "all acknowledged"
        for subscriptions that were not (review finding)."""
        client, _fake = _connected_client(fake=_FakeAioClient(suback=lambda _t: NEVER))
        client._subscriptions.watchers["watched/topic"] = [print]
        await client._subscriptions.request(["watched/topic"], timeout=0.02)

        _fake.suback = lambda _t: [1]
        await client._subscriptions.request(["read/get/accepted"], timeout=0.02)

        assert client.resubscribe_still_unconfirmed() == ["watched/topic"]

    @pytest.mark.asyncio
    async def test_a_late_rejection_is_logged(self, caplog: pytest.LogCaptureFixture) -> None:
        release = asyncio.Event()

        async def late_no(_topic: str) -> list[int]:
            await release.wait()
            return [0x80]

        client, _fake = _connected_client(fake=_FakeAioClient(suback=late_no))
        await client._subscriptions.request(["a/topic"], timeout=0.02)

        release.set()
        await asyncio.sleep(0.01)

        assert "late SUBACK REJECTED" in caplog.text

    @pytest.mark.asyncio
    async def test_a_disconnect_stops_waiting_for_them(self) -> None:
        client, _fake = _connected_client(fake=_FakeAioClient(suback=lambda _t: NEVER))
        await client._subscriptions.request(["a/topic"], timeout=0.02)
        task = client._subscriptions.tasks["a/topic"]

        client._connection._connection_lost("gone")
        await asyncio.sleep(0)

        assert task.cancelled()
        assert client.resubscribe_still_unconfirmed() == []


@pytest.mark.asyncio
async def test_no_client_after_reconnect_is_a_cloud_error() -> None:
    """Was a builtin ConnectionError, past every `except RoombaError`."""
    client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="x")
    client._connection.reconnect = AsyncMock()  # type: ignore[method-assign]  # leaves no client

    with pytest.raises(RoombaError) as excinfo:
        await client._subscriptions.request(["some/topic"], timeout=0.2)

    assert isinstance(excinfo.value, ShadowError)
    assert excinfo.value.reason is ErrorReason.CONNECTION_FAILED


class TestSubackReasonCodeHandling:
    """REAL FIELD CRASH (DaRealGuGu, v0.1.11a22): `int(rc) >= 0x80` on a
    paho 2.x ReasonCode OBJECT raised TypeError on paho's network thread,
    killed the client, and every later read and PUBACK timed out -- which
    was then reported to the tester as a policy-level block."""

    class _ReasonCode:
        def __init__(self, value: int, is_failure: bool) -> None:
            self.value = value
            self.is_failure = is_failure

        def __int__(self) -> int:
            raise TypeError("int() argument must be a string, a bytes-like object or a real number")

    def test_paho2_reason_code_objects_do_not_raise(self) -> None:
        assert _suback_is_failure(self._ReasonCode(0, is_failure=False)) is False
        assert _suback_is_failure(self._ReasonCode(0x80, is_failure=True)) is True

    def test_plain_ints_still_work(self) -> None:
        assert _suback_is_failure(0) is False
        assert _suback_is_failure(0x80) is True

    def test_an_unrecognised_type_is_treated_as_not_a_failure(self) -> None:
        assert _suback_is_failure(object()) is False


class TestAgainstRealPahoReasonCodes:
    """The real class, because the crash happened exactly at the
    boundary between the assumed type and the actual one. The packet
    type argument is `SUBACK >> 4`, not SUBACK."""

    def _code(self, value: int) -> Any:
        from paho.mqtt.client import SUBACK
        from paho.mqtt.reasoncodes import ReasonCode

        return ReasonCode(SUBACK >> 4, identifier=value)

    @pytest.mark.parametrize("value", [0x00, 0x01, 0x02])
    def test_granted_qos_codes_are_not_failures(self, value: int) -> None:
        assert _suback_is_failure(self._code(value)) is False

    @pytest.mark.parametrize("value", [0x80, 0x87, 0x8F, 0x9E, 0xA1])
    def test_real_failure_codes_are_detected(self, value: int) -> None:
        assert _suback_is_failure(self._code(value)) is True

    @pytest.mark.asyncio
    async def test_a_real_rejection_code_from_the_client_raises(self) -> None:
        client, _fake = _connected_client(fake=_FakeAioClient(suback=lambda _t: [self._code(0x87)]))
        with pytest.raises(SubscriptionRejectedError):
            await client._subscriptions.request(["t"])


# --- commands ------------------------------------------------------------

@pytest.mark.asyncio
async def test_publish_cmd_sends_expected_payload_shape() -> None:
    client, fake = _connected_client(blid="BLID1")

    assert await client.publish_cmd("irbt-prefix", "start", initiator="localApp") is True

    topic, payload = fake.published[0]
    assert topic == "irbt-prefix/things/BLID1/cmd"
    body = json.loads(payload)
    assert body["command"] == "start" and body["initiator"] == "localApp"
    # Seconds, not milliseconds.
    assert isinstance(body["time"], int) and abs(body["time"] - time.time()) < 60


@pytest.mark.asyncio
async def test_publish_cmd_payload_sends_arbitrary_dict_via_cmd_topic() -> None:
    client, fake = _connected_client(blid="BLID1")
    await client.publish_cmd_payload("irbt-prefix", {"command": "start", "robot_id": "BLID1", "regions": []})

    topic, payload = fake.published[0]
    body = json.loads(payload)
    assert topic == "irbt-prefix/things/BLID1/cmd"
    assert body["robot_id"] == "BLID1" and body["regions"] == []
    assert isinstance(body["time"], int)


@pytest.mark.asyncio
async def test_publish_cmd_payload_does_not_override_existing_time_field() -> None:
    client, fake = _connected_client(blid="BLID1")
    await client.publish_cmd_payload("irbt-prefix", {"command": "start", "time": 12345})
    assert json.loads(fake.published[0][1])["time"] == 12345


class TestPublishCmdPayloadPubackConfirmation:
    """QoS 1 was set, but nothing checked the broker's PUBACK. That
    matters: rejected/report is published BY THE ROBOT, so a command the
    broker silently drops never reaches the robot to be rejected, and
    "no rejection" is no proof of delivery."""

    @pytest.mark.asyncio
    async def test_true_when_the_broker_confirms(self) -> None:
        client, _fake = _connected_client()
        assert await client.publish_cmd_payload("p", {"command": "start"}) is True

    @pytest.mark.asyncio
    async def test_false_without_puback(self) -> None:
        client, fake = _connected_client()
        fake.publish_confirmed = False
        assert await client.publish_cmd_payload("p", {"command": "start"}) is False
        assert await client.publish_cmd("p", "start") is False

    @pytest.mark.asyncio
    async def test_a_refused_publish_is_false_not_an_exception(self) -> None:
        client, fake = _connected_client()
        fake.publish_error = MqttCodeError(4, "Could not publish message")
        assert await client.publish_cmd_payload("p", {"command": "start"}) is False


class TestPublishRevivesADeadConnection:
    """@DaRealGuGu, three sessions: the FIRST send of every session got no
    PUBACK. The connection was already dead before the send -- killed by
    the interactive pause while a human read the payload -- and publish
    only checked that a client object existed."""

    def _client(self, *, connected: bool) -> PrimeMqttClient:
        client, _fake = _connected_client()
        client._connection.connected = connected

        async def revive(**_kw: Any) -> None:
            client._connection.connected = True

        client.reconnect = AsyncMock(side_effect=revive)  # type: ignore[method-assign]
        return client

    @pytest.mark.asyncio
    async def test_a_dead_connection_is_reconnected_before_publishing(self) -> None:
        client = self._client(connected=False)
        assert await client.publish_cmd_payload("v005-irbthbu", {"command": "start"}) is True
        client.reconnect.assert_awaited_once()
        assert client._connection.client.published  # type: ignore[union-attr]

    @pytest.mark.asyncio
    async def test_a_live_connection_is_not_needlessly_reconnected(self) -> None:
        """Reconnecting a healthy connection would drop the
        subscriptions watchers depend on."""
        client = self._client(connected=True)
        await client.publish_cmd_payload("v005-irbthbu", {"command": "start"})
        client.reconnect.assert_not_awaited()


class TestSubscribeAlsoRevivesADeadConnection:
    """Subscribing to a dead connection fails SILENTLY: the watcher then
    observes nothing, and a real robot reaction is reported as "nothing
    happened"."""

    @pytest.mark.asyncio
    async def test_a_dead_connection_is_reconnected_before_subscribing(self) -> None:
        client, fake = _connected_client()
        client._connection.connected = False

        async def revive(**_kw: Any) -> None:
            client._connection.connected = True

        client._connection.reconnect = AsyncMock(side_effect=revive)  # type: ignore[method-assign]

        await client._subscriptions.request(["some/topic"], timeout=0.05)

        client._connection.reconnect.assert_awaited_once()
        assert fake.subscribed == ["some/topic"]


@pytest.mark.asyncio
async def test_a_mission_timeline_request_is_published_on_a_connection() -> None:
    client, fake = _connected_client()

    assert await client.request_mission_timeline("irbt-prefix", 7) is True
    assert json.loads(fake.published[-1][1]) == {"timelineRequestId": 7}


@pytest.mark.asyncio
async def test_publishing_before_connect_is_not_connected() -> None:
    """A caller's mistake, not the cloud's -- a translation should not
    send anyone to check their internet for it."""
    client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="x")

    with pytest.raises(ShadowError) as timeline:
        await client.request_mission_timeline("irbt-prefix", 1)
    with pytest.raises(ShadowError) as command:
        await client.publish_cmd_payload("irbt-prefix", {"command": "start"})

    assert timeline.value.reason is ErrorReason.NOT_CONNECTED
    assert command.value.reason is ErrorReason.NOT_CONNECTED


@pytest.mark.asyncio
async def test_a_publish_on_a_dead_connection_says_so() -> None:
    client, fake = _connected_client()
    client._connection.connected = False

    with pytest.raises(ShadowError, match="Not sent: .* is down. Try again") as excinfo:
        await client.request_mission_timeline("irbt-prefix", 1)

    assert excinfo.value.reason is ErrorReason.PUBLISH_NOT_DELIVERED
    assert fake.published == []


# --- token refresh, reconnect --------------------------------------------

def test_seconds_until_token_refresh_due_applies_margin() -> None:
    token = ConnectionToken(
        client_id="x", iot_token="t", iot_signature="s",
        iot_authorizer_name="a", expires=time.time() + 1000, devices=[],
    )
    client = PrimeMqttClient(token=token, endpoint="e", blid="x")
    assert 695 < client.seconds_until_token_refresh_due() <= 700  # type: ignore[operator]


def test_seconds_until_token_refresh_due_never_negative() -> None:
    token = ConnectionToken(
        client_id="x", iot_token="t", iot_signature="s",
        iot_authorizer_name="a", expires=time.time() + 10, devices=[],
    )
    client = PrimeMqttClient(token=token, endpoint="e", blid="x")
    assert client.seconds_until_token_refresh_due() == 0.0


def test_seconds_until_token_refresh_due_unknown_expiry_is_none() -> None:
    client, _fake = _connected_client()
    assert client.seconds_until_token_refresh_due() is None


def _swap_connection(client: PrimeMqttClient, new_fake: _FakeAioClient, calls: list[Any]) -> None:
    async def fake_open(timeout: float = 10.0) -> None:
        calls.append(("connect", timeout))
        client._connection.client = new_fake  # type: ignore[assignment]
        client._connection.connected = True
        client._connection.generation += 1

    async def fake_close(deliberate: bool = True) -> None:
        calls.append(("disconnect", deliberate))
        client._connection.connected = False

    client._connection._open = fake_open  # type: ignore[method-assign]
    client._connection._close = fake_close  # type: ignore[method-assign]


@pytest.mark.asyncio
async def test_replace_token_swaps_token_reconnects_and_restores_subscriptions() -> None:
    client, _fake = _connected_client()
    received: list[Any] = []
    await client.subscribe("topic/a", lambda resp: received.append(resp.payload))
    await client.subscribe("topic/b", lambda resp: None)
    new_fake = _FakeAioClient()
    calls: list[Any] = []
    _swap_connection(client, new_fake, calls)
    new_token = _dummy_token("new")

    await client.replace_token(new_token, timeout=7.0)

    assert client._connection.token is new_token
    assert calls == [("disconnect", True), ("connect", 7.0)]
    assert set(new_fake.subscribed) == {"topic/a", "topic/b"}
    client._subscriptions.deliver("topic/a", b'{"ok": true}')
    assert received == [{"ok": True}]


@pytest.mark.asyncio
async def test_reconnect_keeps_the_issued_client_id_and_restores_subscriptions() -> None:
    """THE CLIENT ID IS NOT OURS TO CHOOSE. b2 rotated it on reconnect;
    @DaRealGuGu's run then failed outright -- "Connect timed out" every
    time. The id is issued by iRobot's login, and the broker expects it."""
    client, _fake = _connected_client()
    await client.subscribe("topic/a", lambda resp: None)
    new_fake = _FakeAioClient()
    calls: list[Any] = []
    _swap_connection(client, new_fake, calls)
    original = client._connection.token

    await client.reconnect(timeout=7.0)

    assert client._connection.token is original
    assert calls == [("disconnect", True), ("connect", 7.0)]
    assert new_fake.subscribed == ["topic/a"]


@pytest.mark.asyncio
async def test_reconnect_and_replace_token_before_connect_raise_readably() -> None:
    client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="x")

    with pytest.raises(ShadowError) as reconnect:
        await client.reconnect()
    with pytest.raises(ShadowError):
        await client.replace_token(_dummy_token("new"))

    assert "Not connected" in str(reconnect.value)
    assert reconnect.value.reason is ErrorReason.NOT_CONNECTED


@pytest.mark.asyncio
async def test_the_lock_serializes_get_shadow_and_replace_token() -> None:
    """A token swap must not tear the connection down in the middle of a
    shadow read: replace_token() waits for the running get_shadow()."""
    client, _fake = _connected_client()
    calls: list[Any] = []
    _swap_connection(client, _FakeAioClient(), calls)
    order: list[str] = []

    async def slow_read() -> None:
        order.append("get start")
        with pytest.raises(ShadowError):
            await client.get_shadow(timeout=0.1)
        order.append("get end")

    read = asyncio.ensure_future(slow_read())
    await asyncio.sleep(0.01)
    order.append("replace start")
    await client.replace_token(_dummy_token("new"))
    order.append("replace end")
    await read

    assert order.index("get end") < order.index("replace end")
    assert order.index("replace start") < order.index("get end")


def _as_broker(client: PrimeMqttClient, fake: _FakeAioClient) -> set[str]:
    """An answer only reaches a topic that is subscribed right now. Returns those."""
    active: set[str] = set()
    subscribe, unsubscribe = fake.subscribe, fake.unsubscribe

    async def add(topic: Any, *args: Any, **kwargs: Any) -> Any:
        active.update([topic] if isinstance(topic, str) else [one for one, _qos in topic])
        return await subscribe(topic, *args, **kwargs)

    async def remove(topic: str, timeout: float | None = None) -> None:
        active.discard(topic)
        await unsubscribe(topic, timeout)

    def react(topic: str, _payload: Any) -> None:
        if f"{topic}/accepted" in active:
            client._subscriptions.deliver(f"{topic}/accepted", b"{}")

    fake.subscribe = add  # type: ignore[method-assign]
    fake.unsubscribe = remove  # type: ignore[method-assign]
    fake.on_publish_react = react
    return active


class TestSeveralRobotsOnOneConnection:
    """One login gives all Prime robots of an account the same connection."""

    @staticmethod
    def _reading(answer: asyncio.Event) -> tuple[PrimeMqttClient, _FakeAioClient, Callable[..., Any]]:
        """A client whose broker answers reads once `answer` is set."""
        client, fake = _connected_client("A")
        waiting: list[asyncio.Task[None]] = []

        async def reply(topic: str) -> None:
            await answer.wait()
            client._subscriptions.deliver(f"{topic}/accepted", b"{}")

        fake.on_publish_react = lambda topic, _p: waiting.append(asyncio.ensure_future(reply(topic)))
        return client, fake, lambda blid, name: asyncio.ensure_future(
            client.get_shadow(name, timeout=1.0, blid=blid))

    @pytest.mark.asyncio
    async def test_reads_of_two_robots_run_side_by_side(self) -> None:
        answer = asyncio.Event()
        _client, fake, read = self._reading(answer)
        reads = [read("A", "x"), read("B", "x")]
        await asyncio.sleep(0.01)
        sent = [topic for topic, _payload in fake.published]
        answer.set()
        answers = await asyncio.gather(*reads)
        assert sent == ["$aws/things/A/shadow/name/x/get", "$aws/things/B/shadow/name/x/get"]
        assert [one.topic.split("/")[2] for one in answers] == ["A", "B"]

    @pytest.mark.asyncio
    async def test_reads_of_one_robot_go_one_after_the_other(self) -> None:
        answer = asyncio.Event()
        _client, fake, read = self._reading(answer)
        reads = [read("A", "x"), read("A", "x")]
        # Turns of the loop, not a time: a pause of the computer must not look like a wait.
        for _ in range(50):
            await asyncio.sleep(0)
        assert len(fake.published) == 1
        answer.set()
        await asyncio.gather(*reads)
        assert len(fake.published) == 2

    @pytest.mark.asyncio
    async def test_a_new_token_waits_for_every_read_and_holds_up_the_next(self) -> None:
        answer = asyncio.Event()
        client, fake, read = self._reading(answer)
        reads = [read("A", "x"), read("B", "x")]
        await asyncio.sleep(0.01)
        published_at_reconnect: list[int] = []

        async def reconnect(**_kwargs: Any) -> None:
            assert all(one.done() for one in reads)
            await asyncio.sleep(0.01)
            published_at_reconnect.append(len(fake.published))

        client.reconnect = reconnect  # type: ignore[method-assign]
        swap = asyncio.ensure_future(client.replace_token(_dummy_token("new")))
        await asyncio.sleep(0)
        late = read("C", "x")
        answer.set()
        await asyncio.gather(*reads, swap, late)
        assert published_at_reconnect == [2] and len(fake.published) == 3

    @pytest.mark.asyncio
    async def test_a_change_to_one_robot_does_not_wait_for_another(self) -> None:
        answer = asyncio.Event()
        client, fake, _read = self._reading(answer)
        changes = [
            asyncio.ensure_future(client.update_shadow({"n": 1}, "x", timeout=1.0, blid=blid))
            for blid in ("A", "B")
        ]
        await asyncio.sleep(0.01)
        sent = len(fake.published)
        answer.set()
        await asyncio.gather(*changes)
        assert sent == 2

    @pytest.mark.asyncio
    async def test_a_topic_that_another_robot_waits_for_is_not_released(self) -> None:
        answer = asyncio.Event()
        client, fake, read = self._reading(answer)
        client.GET_SUBSCRIPTION_CACHE = 2  # type: ignore[misc]
        reads = [read("A", "x"), read("B", "x")]
        await asyncio.sleep(0.01)
        assert fake.unsubscribed == []
        answer.set()
        await asyncio.gather(*reads)
        await read("C", "x")
        assert {topic.split("/")[2] for topic in fake.unsubscribed} == {"A", "B"}

    @pytest.mark.asyncio
    async def test_a_read_waits_while_another_robot_releases_its_topic(self) -> None:
        """Its subscription could overtake the release, and it would get no answer."""
        answer, released = asyncio.Event(), asyncio.Event()
        answer.set()
        client, fake, read = self._reading(answer)
        client.GET_SUBSCRIPTION_CACHE = 2  # type: ignore[misc]
        await read("B", "x")

        async def unsubscribe(topic: str, timeout: float | None = None) -> None:
            await released.wait()
            fake.order.append(f"unsubscribe:{topic}")

        fake.unsubscribe = unsubscribe  # type: ignore[method-assign]
        fake.order.clear()
        reads = [read("A", "x")]
        await asyncio.sleep(0)
        reads.append(read("B", "x"))
        await asyncio.sleep(0.01)
        assert fake.order == []
        released.set()
        await asyncio.gather(*reads)
        topic = "$aws/things/B/shadow/name/x/get/accepted"
        assert fake.order.index(f"unsubscribe:{topic}") < fake.order.index(f"subscribe:{topic}")

    @pytest.mark.asyncio
    async def test_reads_that_release_each_others_topics_and_a_new_token_all_end(self) -> None:
        """The release of B's topics queued behind B's next read, that one behind the new
        token, and the token behind the release: nobody went on."""
        answer = asyncio.Event()
        answer.set()
        client, fake, read = self._reading(answer)
        client.GET_SUBSCRIPTION_CACHE = 4  # type: ignore[misc]
        await read("B", "x")
        await read("B", "y")
        plain = fake.unsubscribe

        async def unsubscribe(topic: str, timeout: float | None = None) -> None:
            await asyncio.sleep(0.01)
            await plain(topic, timeout)

        fake.unsubscribe = unsubscribe  # type: ignore[method-assign]
        client.reconnect = AsyncMock()  # type: ignore[method-assign]
        calls = [read("A", "x")]
        await asyncio.sleep(0.005)
        calls.append(read("B", "y"))
        calls.append(asyncio.ensure_future(client.replace_token(_dummy_token("new"))))
        _done, hanging = await asyncio.wait(calls, timeout=2.0)
        for call in hanging:
            call.cancel()
        assert not hanging

    @pytest.mark.asyncio
    async def test_five_robots_changed_together_stay_under_the_limit(self) -> None:
        """AWS IoT refuses the 51st subscription. With six watchers for each robot, 16 are
        left for the answers and 4 to spare."""
        client, fake = _connected_client("A")
        robots = ("A", "B", "C", "D", "E")
        for blid in robots:
            for n in range(6):
                await client.subscribe(f"t/{blid}/{n}", lambda _r: None)
        most = 0

        def answer(topic: str, _payload: Any) -> None:
            nonlocal most
            most = max(most, len(set(fake.subscribed)) - len(set(fake.unsubscribed)))
            asyncio.get_running_loop().call_later(
                0.001, client._subscriptions.deliver, f"{topic}/accepted", b"{}")

        fake.on_publish_react = answer

        async def change(blid: str) -> None:
            for name in ("a", "b", "c"):
                await client.update_shadow({"n": 1}, name, timeout=1.0, blid=blid)

        await asyncio.gather(*(change(blid) for blid in robots))
        assert 30 < most <= 46

    @pytest.mark.asyncio
    async def test_a_command_reconnects_without_waiting_for_a_read(self) -> None:
        client, fake, read = self._reading(asyncio.Event())
        waiting = read("A", "x")
        await asyncio.sleep(0.01)
        client._connection.connected = False

        async def reconnect(**_kwargs: Any) -> None:
            client._connection.connected = True

        client.reconnect = reconnect  # type: ignore[method-assign]
        await asyncio.wait_for(client.publish_cmd_payload("p", {"command": "stop"}, blid="B"), 0.5)
        assert not waiting.done() and "B" in fake.published[-1][0]
        waiting.cancel()


# --- the connection itself, against a stand-in aiomqtt client ------------

class _LiveFake(_FakeAioClient):
    """Also enters and yields messages, as aiomqtt.Client does."""

    def __init__(self, enter_error: BaseException | None = None) -> None:
        super().__init__()
        self.enter_error = enter_error
        self.queue: asyncio.Queue[Any] = asyncio.Queue()

    async def __aenter__(self) -> _LiveFake:
        if self.enter_error is not None:
            raise self.enter_error
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        """aiomqtt's signature: three arguments, none optional."""
        self.exited = True
        await self.queue.put(MqttError("Disconnected during message iteration"))

    def drop(self, cause: BaseException | None) -> None:
        error = MqttError("Disconnected during message iteration")
        error.__cause__ = cause
        self.queue.put_nowait(error)

    @property
    def messages(self) -> Any:
        fake = self

        class _Messages:
            def __aiter__(self) -> _Messages:
                return self

            async def __anext__(self) -> Any:
                item = await fake.queue.get()
                if isinstance(item, BaseException):
                    raise item
                return item

        return _Messages()


def _message(topic: str, payload: bytes) -> Any:
    msg = MagicMock()
    msg.topic = topic
    msg.payload = payload
    return msg


async def _live_client(monkeypatch: pytest.MonkeyPatch, fake: _LiveFake) -> PrimeMqttClient:
    client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="B")
    monkeypatch.setattr(client._connection, "build", lambda timeout: fake)
    await client.connect(timeout=1.0)
    return client


@pytest.mark.asyncio
async def test_connect_starts_dispatching_incoming_messages(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _LiveFake()
    client = await _live_client(monkeypatch, fake)
    received: list[Any] = []
    await client.subscribe("t/#", lambda resp: received.append(resp.payload))

    await fake.queue.put(_message("t/1", b'{"n": 1}'))
    await asyncio.sleep(0.01)

    assert client._connection.connected is True
    assert received == [{"n": 1}]
    await client.disconnect()


@pytest.mark.asyncio
async def test_a_dropped_connection_is_reported_with_the_brokers_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _LiveFake()
    client = await _live_client(monkeypatch, fake)
    client._subscriptions.answers["a/get/accepted"] = None
    waiting = asyncio.ensure_future(client.wait_for_disconnect())
    await asyncio.sleep(0.01)
    assert not waiting.done()

    fake.drop(MqttCodeError(7, "Unexpected disconnection"))

    reason = await asyncio.wait_for(waiting, 1.0)
    assert "[code:7]" in reason
    assert client._connection.connected is False
    assert client.last_disconnect_was_deliberate is False
    assert client._subscriptions.answers == {}


@pytest.mark.asyncio
async def test_our_own_disconnect_is_marked_deliberate(monkeypatch: pytest.MonkeyPatch) -> None:
    """@ratpic83: 26 "drops" a day, each 55 minutes apart -- our own
    reconnects, which the watcher then answered with a second reconnect."""
    fake = _LiveFake()
    client = await _live_client(monkeypatch, fake)
    waiting = asyncio.ensure_future(client.wait_for_disconnect())
    await asyncio.sleep(0.01)

    await client.disconnect()

    assert await asyncio.wait_for(waiting, 1.0) == "deliberate: token refresh or reconnect"
    assert client.last_disconnect_was_deliberate is True
    assert fake.exited is True


@pytest.mark.asyncio
async def test_wait_for_disconnect_can_be_awaited_again_after_reconnect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each call waits for the NEXT drop; a second wait after a reconnect
    must not return at once because the first one fired."""
    first = _LiveFake()
    client = await _live_client(monkeypatch, first)
    first_wait = asyncio.ensure_future(client.wait_for_disconnect())
    await asyncio.sleep(0.01)
    first.drop(RuntimeError("first drop"))
    assert await asyncio.wait_for(first_wait, 1.0) == "first drop"

    second = _LiveFake()
    monkeypatch.setattr(client._connection, "build", lambda timeout: second)
    await client.reconnect(timeout=1.0)
    second_wait = asyncio.ensure_future(client.wait_for_disconnect())
    await asyncio.sleep(0.01)
    assert not second_wait.done()

    second.drop(RuntimeError("second drop"))
    assert await asyncio.wait_for(second_wait, 1.0) == "second drop"


@pytest.mark.asyncio
async def test_a_disconnect_without_a_message_task_still_records_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _LiveFake()
    client = await _live_client(monkeypatch, fake)
    assert client._connection._pump_task is not None
    client._connection._pump_task.cancel()
    await asyncio.sleep(0)

    await client.disconnect()

    assert client._connection.connected is False


def _aiomqtt_style_failure(original: BaseException) -> MqttError:
    """What aiomqtt's __aenter__ raises for a socket-level failure:
    `raise MqttError(str(exc)) from None` inside the except block."""
    try:
        try:
            raise original
        except OSError as exc:
            raise MqttError(str(exc)) from None
    except MqttError as wrapped:
        return wrapped
    raise AssertionError("unreachable")


@pytest.mark.parametrize(
    ("openssl_says", "reason"),
    [
        ("unable to get local issuer certificate", ErrorReason.SSL_LOCAL_TRUST_STORE),
        ("certificate has expired", ErrorReason.SSL_CERTIFICATE_EXPIRED),
        ("some unfamiliar TLS failure", ErrorReason.SSL_UNVERIFIED),
    ],
    ids=["local-trust-store", "expired", "unknown"],
)
@pytest.mark.asyncio
async def test_connect_certificate_failure_is_diagnosed_as_login_diagnoses_it(
    monkeypatch: pytest.MonkeyPatch, openssl_says: str, reason: ErrorReason
) -> None:
    """aiomqtt drops the original error from the chain (`from None`);
    the certificate diagnosis needs it, and finds it as __context__."""
    fake = _LiveFake(enter_error=_aiomqtt_style_failure(ssl.SSLCertVerificationError(openssl_says)))

    with pytest.raises(ShadowSSLError) as excinfo:
        await _live_client(monkeypatch, fake)

    assert excinfo.value.reason is reason
    assert isinstance(excinfo.value.__cause__, ssl.SSLError)
    assert "almost always a temporary problem" not in str(excinfo.value)


@pytest.mark.parametrize(
    "original", [ConnectionRefusedError("Connection refused"), OSError("Name or service not known")]
)
@pytest.mark.asyncio
async def test_connect_without_any_connection_is_connection_failed(
    monkeypatch: pytest.MonkeyPatch, original: OSError
) -> None:
    fake = _LiveFake(enter_error=_aiomqtt_style_failure(original))

    with pytest.raises(ShadowConnectionError) as excinfo:
        await _live_client(monkeypatch, fake)

    assert excinfo.value.reason is ErrorReason.CONNECTION_FAILED
    assert isinstance(excinfo.value.__cause__, OSError)


@pytest.mark.asyncio
async def test_a_refused_connack_is_connect_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """TLS worked; the broker said no. Not a network problem."""
    from paho.mqtt.packettypes import PacketTypes
    from paho.mqtt.reasoncodes import ReasonCode

    fake = _LiveFake(enter_error=MqttConnectError(ReasonCode(PacketTypes.CONNACK, "Not authorized")))

    with pytest.raises(ShadowError, match="Log in again and reconnect") as excinfo:
        await _live_client(monkeypatch, fake)

    assert "Not authorized" in str(excinfo.value)
    assert excinfo.value.reason is ErrorReason.CONNECT_REFUSED


@pytest.mark.asyncio
async def test_no_connack_in_time_is_a_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _LiveFake(enter_error=MqttError("Operation timed out"))

    with pytest.raises(ShadowError, match="did not answer the connection within 1 s. Try again") as excinfo:
        await _live_client(monkeypatch, fake)

    assert excinfo.value.reason is ErrorReason.TIMEOUT


@pytest.mark.asyncio
async def test_any_other_connect_failure_is_still_a_shadow_error(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _LiveFake(enter_error=MqttError("something else"))

    with pytest.raises(ShadowError) as excinfo:
        await _live_client(monkeypatch, fake)

    assert excinfo.value.reason is ErrorReason.CONNECTION_FAILED


# --- what goes on the wire -----------------------------------------------

class TestTheConnectionIsBuiltAsBefore:
    """aiomqtt hands every setting to the same paho client 0.4.x used.
    These pin the settings, since a changed one would only show in the
    field."""

    def _kwargs(self) -> dict[str, Any]:
        client = PrimeMqttClient(token=_dummy_token("issued-id"), endpoint="e.example.com", blid="B")
        with patch("roombapy_prime._mqtt_connection.aiomqtt.Client") as factory:
            client._connection.build(8.0)
        (args, kwargs) = factory.call_args
        return {"_args": args, **kwargs}

    def test_only_the_three_confirmed_headers_are_sent(self) -> None:
        """REVERSED in a23: a User-Agent added on an untested third-party
        claim shipped to every consumer in the release that broke Prime
        setup. The app sends exactly three headers."""
        headers = self._kwargs()["websocket_headers"]
        assert set(headers) == {
            "x-amz-customauthorizer-name",
            "x-amz-customauthorizer-signature",
            "x-irobot-auth",
        }
        assert not any(k.lower() == "user-agent" for k in headers)

    def test_websocket_tls_and_the_issued_client_id(self) -> None:
        import ssl as ssl_module

        kwargs = self._kwargs()
        assert kwargs["_args"] == ("e.example.com", 443)
        assert kwargs["transport"] == "websockets"
        assert kwargs["websocket_path"] == "/mqtt"
        assert kwargs["identifier"] == "issued-id"
        assert kwargs["tls_params"].tls_version == ssl_module.PROTOCOL_TLS_CLIENT
        assert kwargs["tls_params"].ca_certs  # certifi's bundle
        assert kwargs["timeout"] == 8.0

    def test_an_idle_connection_pings_before_the_cloud_closes_it(self) -> None:
        """iRobot's cloud closes a connection idle for about 60 s. At 60,
        idle connections dropped every two minutes with code 128 (Roomba+
        #297); the app connects with 20, and two pings fit before the
        limit."""
        keepalive = self._kwargs()["keepalive"]
        assert keepalive == 20
        assert 2 * keepalive <= CLOUD_IDLE_LIMIT_SEC

    def test_the_apps_in_flight_window(self) -> None:
        assert self._kwargs()["max_inflight_messages"] == 1000

    def test_your_own_root_certificates_win(self, monkeypatch, tmp_path) -> None:
        """The error for a missing root certificate says to set SSL_CERT_FILE."""
        import certifi

        own = tmp_path / "roots.pem"
        own.write_text("", encoding="ascii")
        monkeypatch.setenv("SSL_CERT_FILE", str(own))
        assert self._kwargs()["tls_params"].ca_certs == str(own)
        monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "missing.pem"))
        assert self._kwargs()["tls_params"].ca_certs == certifi.where()

    def test_mqtt_3_1_1_with_the_header_values_and_certifis_bundle(self, monkeypatch) -> None:
        """AWS IoT speaks MQTT 3.1.1 on this endpoint; the protocol and
        the header values were unpinned (mutmut)."""
        import certifi

        monkeypatch.delenv("SSL_CERT_FILE", raising=False)
        kwargs = self._kwargs()
        assert kwargs["protocol"] is aiomqtt.ProtocolVersion.V311
        assert kwargs["tls_params"].ca_certs == certifi.where()
        assert kwargs["websocket_headers"] == {
            "x-amz-customauthorizer-name": "a",
            "x-amz-customauthorizer-signature": "s",
            "x-irobot-auth": "t",
        }


# --- review findings on the aiomqtt port (0.5.0b1) ------------------------

def _aiomqtt_connack_timeout() -> MqttError:
    """Exactly how aiomqtt reports a CONNACK that did not come: raised
    `from None` inside `except asyncio.TimeoutError`, so __context__ is a
    TimeoutError -- an OSError subclass."""
    try:
        try:
            raise TimeoutError
        except TimeoutError:
            raise MqttError("Operation timed out") from None
    except MqttError as wrapped:
        return wrapped
    raise AssertionError("unreachable")


@pytest.mark.asyncio
async def test_a_connack_timeout_as_aiomqtt_raises_it_is_a_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """Was CONNECTION_FAILED: the context is a TimeoutError, which the
    OSError branch took first. The refresh loop recognises a timeout by
    the reason, and logs a full traceback otherwise."""
    fake = _LiveFake(enter_error=_aiomqtt_connack_timeout())

    with pytest.raises(ShadowError) as excinfo:
        await _live_client(monkeypatch, fake)

    assert excinfo.value.reason is ErrorReason.TIMEOUT
    assert "did not answer the connection" in str(excinfo.value)
    assert not isinstance(excinfo.value, ShadowConnectionError)


@pytest.mark.asyncio
async def test_a_failed_connect_closes_what_it_may_have_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    """A late CONNACK completes a connection nobody owns, under the
    robot's client id."""
    fake = _LiveFake(enter_error=_aiomqtt_connack_timeout())
    fake._client = MagicMock()  # the paho client aiomqtt wraps

    with pytest.raises(ShadowError):
        await _live_client(monkeypatch, fake)

    fake._client.disconnect.assert_called_once()


@pytest.mark.asyncio
async def test_a_read_that_lost_its_connection_is_subscribed_again_next_time() -> None:
    """The drop cleared `_subscribed_topics`, and the read then added its
    topics back -- so after the reconnect no read of that shadow ever
    subscribed again, and every one timed out."""
    client, fake = _connected_client()

    async def drop_during_suback(_topic: str) -> list[int]:
        client._connection._connection_lost("dropped mid-SUBACK")
        return [1]

    fake.suback = drop_during_suback

    async def revive(**_kw: Any) -> None:
        client._connection.connected = True

    client._connection.reconnect = AsyncMock(side_effect=revive)  # type: ignore[method-assign]
    with pytest.raises(ShadowError):
        await client.get_shadow(timeout=0.05)
    assert client._subscriptions.answers == {}

    fake.suback = lambda _t: [1]
    fake.subscribed.clear()
    fake.on_publish_react = _react_with(client, "get", "accepted", {})
    await client.get_shadow(timeout=1.0)

    assert len(fake.subscribed) == 2


@pytest.mark.asyncio
async def test_connect_starts_with_nothing_subscribed(monkeypatch: pytest.MonkeyPatch) -> None:
    client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="B")
    client._subscriptions.answers["stale/get/accepted"] = None
    monkeypatch.setattr(client._connection, "build", lambda timeout: _LiveFake())

    await client.connect(timeout=1.0)

    assert client._subscriptions.answers == {}
    await client.disconnect()


@pytest.mark.asyncio
async def test_subscribes_of_a_connection_that_dropped_meanwhile_are_not_kept() -> None:
    client, _fake = _connected_client(fake=_FakeAioClient(suback=lambda _t: NEVER))

    async def drop_soon() -> None:
        await asyncio.sleep(0.005)
        client._connection._connection_lost("gone")

    dropper = asyncio.ensure_future(drop_soon())
    await client._subscriptions.request(["a/topic"], timeout=0.03)
    await dropper
    await asyncio.sleep(0)

    assert client._subscriptions.tasks == {}
    assert client.resubscribe_still_unconfirmed() == []


@pytest.mark.asyncio
async def test_a_cancelled_subscribe_is_left_to_its_connection() -> None:
    """A cancelled caller no longer cancels its SUBSCRIBE: aiomqtt then
    forgets it, and the SUBACK arriving later is logged as an error with
    a traceback (review finding). The connection cancels what is still
    waiting when it ends -- and nothing is left over after that."""
    fake = _FakeAioClient(suback=lambda _t: NEVER)
    client, _fake = _connected_client(fake=fake)
    started = asyncio.Event()
    original = fake.subscribe

    async def tracking(topic: str, qos: int = 0, timeout: float | None = None) -> Any:
        started.set()
        return await original(topic, qos, timeout)

    fake.subscribe = tracking  # type: ignore[method-assign]
    waiting = asyncio.ensure_future(client._subscriptions.request(["a/topic"], timeout=10.0))
    await started.wait()
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    await asyncio.sleep(0)

    assert len(client._subscriptions._inflight) == 1
    assert client.resubscribe_still_unconfirmed() == []  # not a watcher's topic
    client._connection._connection_lost("gone")
    await asyncio.sleep(0)

    me = asyncio.current_task()
    pending = [
        t for t in asyncio.all_tasks()
        if t is not me and "subscribe" in repr(t.get_coro()) and not t.done()
    ]
    assert pending == []


@pytest.mark.asyncio
async def test_disconnect_before_any_connect_leaves_no_deliberate_flag() -> None:
    """The flag survived into the first real connection, and its first
    real drop read as deliberate -- no reconnect."""
    client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="B")

    await client.disconnect()

    assert client._connection._deliberate_disconnect is False


@pytest.mark.asyncio
async def test_a_subscribe_during_a_token_swap_does_not_open_a_second_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """watch_live_map re-subscribes on every disconnect, including the
    token swap's own. Its lazy reconnect ran alongside the swap: two live
    connections with one client id, which AWS IoT answers by evicting one."""
    first = _LiveFake()
    client = await _live_client(monkeypatch, first)
    built: list[_LiveFake] = []

    def build(timeout: float) -> _LiveFake:
        fake = _LiveFake()
        original_enter = fake.__aenter__

        async def slow_enter() -> _LiveFake:
            await asyncio.sleep(0.02)
            return await original_enter()

        fake.__aenter__ = slow_enter  # type: ignore[method-assign]
        built.append(fake)
        return fake

    monkeypatch.setattr(client._connection, "build", build)
    swap = asyncio.ensure_future(client.replace_token(_dummy_token("new"), timeout=1.0))
    await asyncio.sleep(0.005)  # inside the swap: disconnected, not yet connected
    await client.subscribe("t/#", print)
    await swap

    assert len(built) == 1
    await client.disconnect()


@pytest.mark.asyncio
async def test_resubscribing_with_the_same_callback_does_not_duplicate_it() -> None:
    """After N drops every message arrived N+1 times, and unsubscribe()
    removed one copy -- the topic was never released."""
    client, fake = _connected_client()
    received: list[Any] = []

    def on_message(resp: ShadowResponse) -> None:
        received.append(resp.payload)

    await client.subscribe("t", on_message)
    await client.subscribe("t", on_message)
    client._subscriptions.deliver("t", b"1")
    await client.unsubscribe("t", on_message)

    assert received == [1]
    assert "t" in fake.unsubscribed


@pytest.mark.asyncio
async def test_every_waiter_hears_of_a_drop() -> None:
    """0.4.x kept one event, replaced by each wait_for_disconnect() call:
    with several watchers only the last one armed was woken."""
    client, _fake = _connected_client()
    first = asyncio.ensure_future(client.wait_for_disconnect())
    second = asyncio.ensure_future(client.wait_for_disconnect())
    await asyncio.sleep(0.01)

    client._connection._connection_lost("gone")

    assert await asyncio.wait_for(first, 1.0) == "gone"
    assert await asyncio.wait_for(second, 1.0) == "gone"
    assert client._connection._disconnect_waiters == []


@pytest.mark.asyncio
async def test_a_failed_reconnect_is_reported_to_the_watchers(monkeypatch: pytest.MonkeyPatch) -> None:
    """A token swap consumes the planned disconnect; the watchers re-arm.
    If the new connection then fails, no drop can come -- so the failure
    is reported as one, and the watchers take over with their backoff."""
    client = await _live_client(monkeypatch, _LiveFake())

    class _SlowFailure(_LiveFake):
        async def __aenter__(self) -> _LiveFake:
            await asyncio.sleep(0.05)
            raise MqttError("Operation timed out")

    monkeypatch.setattr(client._connection, "build", lambda timeout: _SlowFailure())
    generation = client.generation
    planned = asyncio.ensure_future(client.wait_for_disconnect(generation))
    await asyncio.sleep(0.01)
    swap = asyncio.ensure_future(client.replace_token(_dummy_token("new"), timeout=1.0))

    assert await asyncio.wait_for(planned, 1.0) == "deliberate: token refresh or reconnect"
    with pytest.raises(ShadowError):
        await swap

    # Nothing is up and nothing is rebuilding: asking again answers at
    # once, however late -- the watcher then rebuilds.
    assert await asyncio.wait_for(client.wait_for_disconnect(generation), 0.1)
    assert client.disconnect_reason is not None
    assert client.disconnect_reason.startswith("reconnect failed")
    assert client.last_disconnect_was_deliberate is False
    assert not client.connected


@pytest.mark.asyncio
async def test_a_waiting_reconnect_does_not_repeat_one_that_just_succeeded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = await _live_client(monkeypatch, _LiveFake())
    builds: list[int] = []

    def build(timeout: float) -> _LiveFake:
        builds.append(1)
        return _LiveFake()

    monkeypatch.setattr(client._connection, "build", build)

    await asyncio.gather(client.reconnect(timeout=1.0), client.reconnect(timeout=1.0))

    assert len(builds) == 1
    await client.disconnect()


class _Unreachable(_LiveFake):
    async def __aenter__(self) -> _LiveFake:
        await asyncio.sleep(0.02)
        raise MqttError("Operation timed out")


@pytest.mark.asyncio
@pytest.mark.parametrize("dropped", [False, True], ids=["first connect", "after a drop"])
async def test_who_waits_for_an_attempt_that_fails_does_not_repeat_it(
    monkeypatch: pytest.MonkeyPatch, dropped: bool
) -> None:
    """Five robots of a home waited 8, 16, 24, 32 and 40 seconds for a cloud that was down."""
    client = await _live_client(monkeypatch, _LiveFake())
    builds: list[int] = []

    def build(timeout: float) -> _LiveFake:
        builds.append(1)
        return _Unreachable()

    monkeypatch.setattr(client._connection, "build", build)
    if dropped:
        client._connection._connection_lost("gone")
        attempts = [client.reconnect(timeout=1.0) for _ in range(5)]
    else:
        await client.disconnect()
        attempts = [client.connect(timeout=1.0) for _ in range(5)]

    errors = await asyncio.gather(*attempts, return_exceptions=True)

    assert [type(one) for one in errors] == [ShadowError] * 5
    assert len(builds) == 1

    # Whoever comes later tries again.
    with pytest.raises(ShadowError):
        await (client.reconnect(timeout=1.0) if dropped else client.connect(timeout=1.0))
    assert len(builds) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("dropped", [False, True], ids=["first connect", "after a drop"])
async def test_who_has_more_time_does_not_fail_with_an_impatient_caller(
    monkeypatch: pytest.MonkeyPatch, dropped: bool
) -> None:
    """A stop() waits five seconds for a connection, a read of another robot eight."""
    client = await _live_client(monkeypatch, _LiveFake())
    fakes = [_Unreachable(), _LiveFake()]
    monkeypatch.setattr(client._connection, "build", lambda timeout: fakes.pop(0))
    if dropped:
        client._connection._connection_lost("gone")
    else:
        await client.disconnect()
    attempt = client.reconnect if dropped else client.connect

    impatient, patient = await asyncio.gather(
        attempt(timeout=1.0), attempt(timeout=2.0), return_exceptions=True)

    assert isinstance(impatient, ShadowError)
    assert patient is None
    assert client.connected
    await client.disconnect()


@pytest.mark.asyncio
async def test_a_shared_failure_keeps_nobody_alive_and_is_its_own_for_each(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = await _live_client(monkeypatch, _LiveFake())
    await client.disconnect()
    monkeypatch.setattr(client._connection, "build", lambda timeout: _Unreachable())

    class Caller:
        async def connect(self) -> None:
            await client.connect(timeout=1.0)

    caller = Caller()
    gone = weakref.ref(caller)
    errors = await asyncio.gather(
        *(caller.connect() for _ in range(3)), return_exceptions=True)

    assert len({id(one) for one in errors}) == 3
    assert {str(one) for one in errors} == {str(errors[0])}
    assert {one.reason for one in errors} == {ErrorReason.TIMEOUT}
    del errors, caller
    await asyncio.sleep(0)  # The event loop still holds the results.
    gc.collect()
    assert gone() is None


@pytest.mark.asyncio
async def test_a_failure_from_before_the_last_connection_is_not_shared(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One attempt fails and the next succeeds while a third caller waits; then it drops."""
    client = await _live_client(monkeypatch, _LiveFake())
    await client.disconnect()
    connection = client._connection
    fakes = [_Unreachable(), _LiveFake(), _LiveFake()]
    monkeypatch.setattr(connection, "build", lambda timeout: fakes.pop(0))
    with pytest.raises(ShadowError):
        await client.connect(timeout=1.0)
    await client.connect(timeout=1.0)
    connection._connection_lost("gone")

    connection._share_failure(since=0, timeout=1.0)

    await client.disconnect()


@pytest.mark.asyncio
async def test_a_robot_that_gives_up_leaves_the_connection_to_the_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = await _live_client(monkeypatch, _LiveFake())
    await client.disconnect()

    class Slow(_LiveFake):
        async def __aenter__(self) -> _LiveFake:
            await asyncio.sleep(0.05)
            return await super().__aenter__()

    monkeypatch.setattr(client._connection, "build", lambda timeout: Slow())
    first, second = client.channel("0123456789ABCDEF"), client.channel("FEDCBA9876543210")
    both = [asyncio.ensure_future(one.connect()) for one in (first, second)]
    await asyncio.sleep(0.01)

    await first.disconnect()
    await asyncio.gather(*both)

    assert first.closed
    assert not second.closed
    assert client.connected
    await second.disconnect()
    assert not client.connected


@pytest.mark.asyncio
async def test_a_robot_closed_while_it_connects_stays_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = await _live_client(monkeypatch, _LiveFake())
    first, second = client.channel("0123456789ABCDEF"), client.channel("FEDCBA9876543210")
    await second.connect()
    client._connection._connection_lost("gone")

    class Slow(_LiveFake):
        async def __aenter__(self) -> _LiveFake:
            await asyncio.sleep(0.05)
            return await super().__aenter__()

    monkeypatch.setattr(client._connection, "build", lambda timeout: Slow())
    connecting = asyncio.ensure_future(first.connect())
    await asyncio.sleep(0.01)
    await first.disconnect()
    await connecting

    assert first.closed
    await second.disconnect()
    assert not client.connected


@pytest.mark.asyncio
async def test_a_drop_after_a_reconnect_of_ours_is_a_drop(monkeypatch: pytest.MonkeyPatch) -> None:
    """Taken for a close of ours, nobody would reconnect."""
    client = await _live_client(monkeypatch, _LiveFake())
    await client.reconnect(timeout=1.0)

    client._connection._connection_lost("gone")

    assert client.last_disconnect_was_deliberate is False


@pytest.mark.asyncio
async def test_a_closed_connection_is_not_reconnected(monkeypatch: pytest.MonkeyPatch) -> None:
    client = await _live_client(monkeypatch, _LiveFake())
    await client.disconnect()

    with pytest.raises(ShadowError) as caught:
        await client.reconnect(timeout=1.0)

    assert caught.value.reason is ErrorReason.NOT_CONNECTED


@pytest.mark.asyncio
async def test_a_new_token_is_tried_although_the_old_one_just_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = await _live_client(monkeypatch, _LiveFake())
    await client.disconnect()
    fakes = [_Unreachable(), _LiveFake()]
    monkeypatch.setattr(client._connection, "build", lambda timeout: fakes.pop(0))

    first = asyncio.ensure_future(client.connect(timeout=1.0))
    second = asyncio.ensure_future(client.connect(timeout=1.0))
    await asyncio.sleep(0.005)
    client._connection.token = _dummy_token("new")

    with pytest.raises(ShadowError):
        await first
    await second
    assert client.connected
    await client.disconnect()


# --- second review of 0.5.0b1 ---------------------------------------------


@pytest.mark.asyncio
async def test_a_subscribe_overlapping_a_reconnect_reaches_the_new_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reconnect restored the topics registered when it started; a new
    topic registers only after its SUBACK wait. The new connection never
    heard of it, and nothing reported it as unconfirmed (review finding;
    0.4.x too)."""
    first = _LiveFake()
    first.suback = lambda _t: NEVER
    client = await _live_client(monkeypatch, first)
    client.SUBACK_TIMEOUT_SECONDS = 0.1
    second = _LiveFake()
    monkeypatch.setattr(client._connection, "build", lambda timeout: second)

    subscribing = asyncio.ensure_future(client.subscribe("t/new", print))
    await asyncio.sleep(0.02)
    await client.reconnect(timeout=1.0)
    await subscribing

    assert "t/new" in second.subscribed
    await client.disconnect()


@pytest.mark.asyncio
async def test_a_cancelled_connect_closes_the_connection_it_leaves_behind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """aiomqtt's connect runs in a worker thread that a cancel does not
    stop: the handshake completed, and the connection pinged on with
    nobody holding it (review finding, new in 0.5)."""
    class _SlowEnter(_LiveFake):
        async def __aenter__(self) -> _LiveFake:
            await asyncio.sleep(0.05)
            return self

    fake = _SlowEnter()
    client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="B")
    monkeypatch.setattr(client._connection, "build", lambda timeout: fake)

    connecting = asyncio.ensure_future(client.connect(timeout=1.0))
    await asyncio.sleep(0.01)
    connecting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await connecting
    await asyncio.sleep(0.1)

    assert fake.exited, "the late connection must be closed"
    assert not client.connected


@pytest.mark.asyncio
async def test_a_reconnect_cancelled_after_its_close_is_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only a ShadowError was reported, so a cancelled reconnect left the
    watchers asleep on a connection it had closed (review finding)."""
    client = await _live_client(monkeypatch, _LiveFake())
    generation = client.generation

    class _Slow(_LiveFake):
        async def __aenter__(self) -> _LiveFake:
            await asyncio.sleep(1.0)
            return self

    monkeypatch.setattr(client._connection, "build", lambda timeout: _Slow())
    waiter = asyncio.ensure_future(client.wait_for_disconnect(generation))
    rebuilding = asyncio.ensure_future(client.reconnect(timeout=2.0))
    await asyncio.sleep(0.02)
    rebuilding.cancel()
    await asyncio.wait({rebuilding})

    assert await asyncio.wait_for(waiter, 0.5)
    assert client.disconnect_reason == "reconnect cancelled"
    assert client.last_disconnect_was_deliberate is False


@pytest.mark.asyncio
async def test_disconnect_does_not_raise_a_cancel_it_did_not_receive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When aiomqtt gives up on its own DISCONNECT it cancels a future the
    message task waits on; the task then ends cancelled, and wait_for()
    raised that out of disconnect() as if the caller had been cancelled
    (review finding)."""
    fake = _LiveFake()
    client = await _live_client(monkeypatch, fake)

    async def aexit_that_cancels_the_pump(*_exc: Any) -> None:
        assert client._connection._pump_task is not None
        client._connection._pump_task.cancel()

    fake.__aexit__ = aexit_that_cancels_the_pump  # type: ignore[method-assign]

    await client.disconnect()  # must not raise

    assert not client.connected


@pytest.mark.asyncio
async def test_connect_on_a_connected_client_builds_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    builds: list[int] = []
    client = await _live_client(monkeypatch, _LiveFake())

    def build(timeout: float) -> _LiveFake:
        builds.append(1)
        return _LiveFake()

    monkeypatch.setattr(client._connection, "build", build)
    await client.connect(timeout=1.0)

    assert builds == []
    await client.disconnect()


@pytest.mark.asyncio
async def test_wait_for_disconnect_answers_at_once_for_a_connection_already_gone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _LiveFake()
    client = await _live_client(monkeypatch, fake)
    generation = client.generation
    fake.drop(RuntimeError("gone"))
    await asyncio.sleep(0.01)

    reason = await asyncio.wait_for(client.wait_for_disconnect(generation), 0.1)

    assert reason == "gone"
    assert client.ended(generation) == ("gone", False)


def test_paho_and_aiomqtt_log_at_debug_only(caplog: pytest.LogCaptureFixture) -> None:
    """aiomqtt switches paho's logging on: "failed to receive on socket"
    at ERROR on every connection reset, and "Unexpected message ID" with
    a traceback for a SUBACK nobody waits for. 0.4.0 logged neither
    (review finding)."""
    from roombapy_prime._mqtt_connection import _DebugOnlyLogger

    target = logging.getLogger("roombapy_prime.mqtt_client.paho")
    quiet = _DebugOnlyLogger(target)

    caplog.set_level(logging.WARNING, logger="roombapy_prime")
    quiet.log(logging.ERROR, "failed to receive on socket: %s", "reset")
    quiet.warning("There are %d pending publish calls.", 11)
    assert caplog.records == []

    caplog.set_level(logging.DEBUG, logger="roombapy_prime")
    quiet.error("Unexpected message ID %d", 7)
    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [
        (logging.DEBUG, "Unexpected message ID 7")
    ]


@pytest.mark.asyncio
async def test_a_timeout_names_the_robot_by_its_last_four_characters() -> None:
    client, _fake = _connected_client(blid="0123456789ABCDEF")
    with pytest.raises(ShadowError) as caught:
        await client.get_shadow(named="rw-settings", timeout=0.05)
    assert "0123456789ABCDEF" not in str(caught.value)
    assert "…CDEF/shadow/name/rw-settings" in str(caught.value)


def test_what_paho_logs_has_its_ids_masked(caplog: pytest.LogCaptureFixture) -> None:
    from roombapy_prime._mqtt_connection import _DebugOnlyLogger

    quiet = _DebugOnlyLogger(logging.getLogger("roombapy_prime.mqtt_client.paho"))
    caplog.set_level(logging.DEBUG, logger="roombapy_prime")
    quiet.debug("Sending PUBLISH (d%s), '%s', ... (%d bytes)", 0,
                b"$aws/things/0123456789ABCDEF/shadow/name/rw-settings/get", 2)
    quiet.debug("Sending CONNECT (c%d) client_id=%s", 1, b"app-0123456789ABCDEF-7")

    assert [r.getMessage() for r in caplog.records] == [
        "Sending PUBLISH (d0), 'b'$aws/things/…CDEF/shadow/name/rw-settings/get'', ... (2 bytes)",
        "Sending CONNECT (c1) client_id=b'…EF-7'",
    ]


@pytest.mark.asyncio
async def test_the_client_hands_aiomqtt_the_quiet_logger() -> None:
    from roombapy_prime._mqtt_connection import _DebugOnlyLogger

    client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="B")
    built = client._connection.build(1.0)

    assert isinstance(built._logger, _DebugOnlyLogger)


@pytest.mark.asyncio
async def test_an_abandoned_connect_leaves_paho_a_future_it_can_ask() -> None:
    """A CONNACK wait cancelled with its caller leaves aiomqtt's
    `_connected` cancelled; paho's disconnect callback then raised
    CancelledError inside paho, before the socket was closed (review
    finding)."""
    from roombapy_prime._mqtt_connection import _abandon

    client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="B")
    built = client._connection.build(1.0)
    built._connected.cancel()

    _abandon(built)

    built._on_disconnect(built._client, None, None, 0)  # must not raise


@pytest.mark.asyncio
async def test_the_end_of_a_connect_that_failed_is_not_reported_by_asyncio(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Home Assistant logs each "exception was never retrieved" as an error."""
    made: list[aiomqtt.Client] = []

    async def enter(client: aiomqtt.Client) -> None:
        made.append(client)
        client._disconnected.set_exception(MqttCodeError(7, "Unexpected disconnection"))
        raise MqttError("cut short")

    monkeypatch.setattr(aiomqtt.Client, "__aenter__", enter)
    reported: list[dict[str, Any]] = []
    asyncio.get_running_loop().set_exception_handler(lambda _loop, what: reported.append(what))

    with pytest.raises(ShadowError):
        await PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="B").connect(1.0)
    await asyncio.sleep(0)
    made[0]._disconnected = asyncio.Future()  # the one that failed is gone
    gc.collect()

    assert reported == []


@pytest.mark.asyncio
async def test_without_a_generation_the_wait_is_for_the_next_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A caller written for the old API loops on wait_for_disconnect()
    after a drop. Answering at once with nothing up would make that loop
    spin without ever yielding -- found re-running the review's
    reproductions."""
    fake = _LiveFake()
    client = await _live_client(monkeypatch, fake)
    fake.drop(RuntimeError("gone"))
    await asyncio.sleep(0.01)

    waiting = asyncio.ensure_future(client.wait_for_disconnect())
    await asyncio.sleep(0.05)

    assert not waiting.done()
    waiting.cancel()



class TestNoRobotIdInTheLog:
    """0.8.2: topics and robot ids as log lines show them."""

    def test_an_id_keeps_its_last_four_characters(self):
        from roombapy_prime.mqtt_client import mask_id

        assert mask_id("0123456789ABCDEF") == "…CDEF"
        assert mask_id("BLID") == "…" and mask_id("") == "…"

    def test_a_topic_loses_its_robot_id_and_keeps_the_rest(self):
        from roombapy_prime.mqtt_client import redact_topic, redact_topics

        assert redact_topic("$aws/things/0123456789ABCDEF/shadow/name/ro-stats/update/delta") == (
            "$aws/things/…CDEF/shadow/name/ro-stats/update/delta"
        )
        assert redact_topic("irbt/things/0123456789ABCDEF/livemap/update") == (
            "irbt/things/…CDEF/livemap/update"
        )
        assert redact_topics(["a/things/0123456789ABCDEF/x"]) == ["a/things/…CDEF/x"]
        assert redact_topic("no/thing/here") == "no/thing/here"


class TestARobotsChannel:
    """0.9.0 (#91): a robot's view of a shared connection names its own
    robot in every topic and request, and passes the rest through."""

    _A = "0123456789ABCDEF"
    _B = "FEDCBA9876543210"

    def _connection(self) -> PrimeMqttClient:
        token = ConnectionToken(
            client_id="cid", iot_token="t", iot_signature="s", iot_authorizer_name="a",
            expires=None, devices=[self._A, self._B],
        )
        return PrimeMqttClient(token, "e", self._A)

    def test_the_topics_are_the_robots_own(self) -> None:
        connection = self._connection()
        view = connection.channel(self._B)
        assert view.shadow_topic("get", "rw-settings") == (
            f"$aws/things/{self._B}/shadow/name/rw-settings/get"
        )
        for name in ("livemap_topic", "cmd_topic", "rejected_report_topic", "dock_report_topic",
                     "mission_timeline_topic"):
            assert f"/things/{self._B}/" in getattr(view, name)("irbt")
            assert f"/things/{self._A}/" in getattr(connection, name)("irbt")

    @pytest.mark.asyncio
    async def test_requests_name_the_robot_and_the_rest_passes_through(self) -> None:
        connection = self._connection()
        view = connection.channel(self._B)
        for name in ("get_shadow", "update_shadow", "publish_cmd", "publish_cmd_payload",
                     "request_mission_timeline", "subscribe", "unsubscribe", "reconnect",
                     "replace_token", "wait_until_settled", "wait_for_disconnect"):
            setattr(connection, name, AsyncMock(return_value=name))
        assert await view.get_shadow("rw-settings") == "get_shadow"
        connection.get_shadow.assert_awaited_once_with("rw-settings", 8.0, blid=self._B)
        await view.update_shadow({"x": 1})
        connection.update_shadow.assert_awaited_once_with({"x": 1}, None, 8.0, blid=self._B)
        await view.publish_cmd("irbt", "find")
        connection.publish_cmd.assert_awaited_once_with("irbt", "find", "localApp", blid=self._B)
        await view.publish_cmd_payload("irbt", {"command": "start"})
        connection.publish_cmd_payload.assert_awaited_once_with(
            "irbt", {"command": "start"}, confirm_timeout=5.0, blid=self._B
        )
        await view.request_mission_timeline("irbt", 3)
        connection.request_mission_timeline.assert_awaited_once_with("irbt", 3, blid=self._B)

        callback = MagicMock()
        await view.subscribe("topic", callback)
        await view.unsubscribe("topic", callback)
        connection.subscribe.assert_awaited_once_with("topic", callback)
        connection.unsubscribe.assert_awaited_once_with("topic", callback)
        await view.reconnect(if_generation=2)
        connection.reconnect.assert_awaited_once_with(10.0, force=False, if_generation=2)
        token = MagicMock()
        await view.replace_token(token)
        connection.replace_token.assert_awaited_once_with(token, 10.0)
        await view.wait_until_settled()
        await view.wait_for_disconnect(1)
        connection.wait_for_disconnect.assert_awaited_once_with(1)

        assert view.share is connection.share
        assert view._token is connection._connection.token
        assert view.client_id == "cid"
        assert view.generation == connection.generation
        assert view.connected is False
        assert view.disconnect_reason is None
        assert view.ended(1) is None
        assert view.seconds_until_token_refresh_due() is None
        assert view.resubscribe_still_unconfirmed() == []
        assert view.REFRESH_MARGIN_SECONDS == PrimeMqttClient.REFRESH_MARGIN_SECONDS

    @pytest.mark.asyncio
    async def test_a_closed_channel_waits_until_its_robot_connects_again(self) -> None:
        connection = self._connection()
        connection.connect = AsyncMock()  # type: ignore[method-assign]
        connection.disconnect = AsyncMock()  # type: ignore[method-assign]
        first, second = connection.channel(self._A), connection.channel(self._B)
        assert first.closed, "closed until its robot connects"
        await first.wait_for_state_change(0.01)  # returns at once while closed

        waiting = asyncio.ensure_future(first.wait_until_open())
        await asyncio.sleep(0)
        assert not waiting.done()
        await first.connect()
        await second.connect()
        await asyncio.wait_for(waiting, 1.0)

        await first.disconnect()
        connection.disconnect.assert_not_awaited()
        await second.disconnect()
        connection.disconnect.assert_awaited_once()
        assert connection._channels == [], "closed channels leave the registry"
        await first.connect()
        assert connection._channels == [first]

    def test_a_connection_covers_the_robots_of_its_token(self) -> None:
        connection = self._connection()
        assert connection.covers(self._A) and connection.covers(self._B)
        assert not connection.covers("0000000000000000")


class TestNoRobotIdInTheDebugLines:
    """0.9.6: the documentation promises no robot id in the log, and
    three debug lines still printed one -- the connect line (BLID and
    client id), a late SUBACK and an unconfirmed unsubscribe (topics)."""

    _BLID = "0123456789ABCDEF"

    @pytest.mark.asyncio
    async def test_the_connect_line(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
    ) -> None:
        caplog.set_level(logging.DEBUG, logger="roombapy_prime.mqtt_client")
        client = PrimeMqttClient(
            token=_dummy_token(client_id="FEDCBA9876543210"), endpoint="e", blid=self._BLID,
        )
        monkeypatch.setattr(client._connection, "build", lambda timeout: _LiveFake())
        await client.connect(timeout=1.0)

        assert "connecting blid=…CDEF with client_id=…3210" in caplog.text
        assert self._BLID not in caplog.text and "FEDCBA9876543210" not in caplog.text

    @pytest.mark.asyncio
    async def test_a_late_suback(self, caplog: pytest.LogCaptureFixture) -> None:
        caplog.set_level(logging.DEBUG, logger="roombapy_prime.mqtt_client")
        release = asyncio.Event()

        async def late(_topic: str) -> list[int]:
            await release.wait()
            return [1]

        client, _fake = _connected_client(blid=self._BLID, fake=_FakeAioClient(suback=late))
        await client._subscriptions.request([f"$aws/things/{self._BLID}/shadow/get/accepted"], timeout=0.02)
        release.set()
        await asyncio.sleep(0.01)

        assert "late SUBACK for $aws/things/…CDEF/" in caplog.text
        assert self._BLID not in caplog.text

    @pytest.mark.asyncio
    async def test_an_unconfirmed_unsubscribe(self, caplog: pytest.LogCaptureFixture) -> None:
        caplog.set_level(logging.DEBUG, logger="roombapy_prime.mqtt_client")
        client, fake = _connected_client(blid=self._BLID)
        topic = f"$aws/things/{self._BLID}/shadow/update/documents"

        async def unconfirmed(_topic: str, timeout: float | None = None) -> None:
            raise MqttError("Operation timed out")

        def callback(_r: ShadowResponse) -> None:
            return None

        await client.subscribe(topic, callback)
        fake.unsubscribe = unconfirmed  # type: ignore[method-assign]
        await client.unsubscribe(topic, callback)

        assert "unsubscribe from $aws/things/…CDEF/" in caplog.text
        assert self._BLID not in caplog.text


class TestAnAnswerAWatcherReceivesIsNotSubscribedAgain:
    """Roomba+ #279 (@rafgirao): with a watcher on
    `…/shadow/name/+/update/accepted`, every write also subscribed
    `…/name/rw-settings/update/accepted`, and AWS IoT delivers a message
    once per matching subscription: each report arrived twice."""

    WATCH = "$aws/things/A/shadow/name/+/update/accepted"
    ANSWER = "$aws/things/A/shadow/name/rw-settings/update/accepted"

    @pytest.mark.asyncio
    async def test_the_write_does_not_subscribe_what_the_watch_covers(self) -> None:
        client, fake = _connected_client(blid="A")
        fake.on_publish_react = _react_with(client, "update", "accepted", {})
        seen: list[ShadowResponse] = []
        await client.subscribe(self.WATCH, seen.append)

        response = await client.update_shadow({"suctionLevel": 2}, named="rw-settings", timeout=1.0)

        assert response.topic == self.ANSWER
        assert self.ANSWER not in fake.subscribed
        assert self.ANSWER not in client._subscriptions.answers
        # The other answers are not covered and are subscribed as before.
        assert "$aws/things/A/shadow/name/rw-settings/update/rejected" in fake.subscribed
        assert [r.topic for r in seen] == [self.ANSWER]

    @pytest.mark.asyncio
    async def test_without_a_watch_the_answer_is_subscribed_as_before(self) -> None:
        client, fake = _connected_client(blid="A")
        fake.on_publish_react = _react_with(client, "update", "accepted", {})

        await client.update_shadow({"suctionLevel": 2}, named="rw-settings", timeout=1.0)

        assert self.ANSWER in fake.subscribed

    @pytest.mark.asyncio
    async def test_a_stopped_watch_covers_nothing(self) -> None:
        client, fake = _connected_client(blid="A")
        fake.on_publish_react = _react_with(client, "update", "accepted", {})
        callback = lambda _r: None  # noqa: E731
        await client.subscribe(self.WATCH, callback)
        await client.unsubscribe(self.WATCH, callback)

        await client.update_shadow({"suctionLevel": 2}, named="rw-settings", timeout=1.0)

        assert self.ANSWER in fake.subscribed


# --- A second robot on a shared connection -----------------------------------
#
# Every topic a channel builds and every message it publishes carries its
# own robot's id, not the connection's. mutmut found the id and the prefix
# unpinned through the channel: a command meant for one robot of a
# household could have gone to the other.

_FIRST, _SECOND = "0123456789ABCDE1", "0123456789ABCDE2"


@pytest.mark.parametrize(("name", "args", "kwargs", "topic"), [
    ("livemap_topic", ("p",), {}, f"p/things/{_SECOND}/livemap/update"),
    ("cmd_topic", ("p",), {}, f"p/things/{_SECOND}/cmd"),
    ("mission_timeline_topic", ("p",), {}, f"p/things/{_SECOND}/mission/timeline/report"),
    ("mission_timeline_topic", ("p",), {"report": False}, f"p/things/{_SECOND}/mission/timeline/request"),
    ("dock_report_topic", ("p",), {}, f"p/things/{_SECOND}/dock/+/report"),
    ("dock_report_topic", ("p", "paddry"), {}, f"p/things/{_SECOND}/dock/paddry/report"),
    ("rejected_report_topic", ("p",), {}, f"p/things/{_SECOND}/rejected/report"),
])
def test_a_channel_builds_its_robots_topics(name, args, kwargs, topic) -> None:
    client, _fake = _connected_client(blid=_FIRST)
    assert getattr(client.channel(_SECOND), name)(*args, **kwargs) == topic


@pytest.mark.asyncio
async def test_a_channel_publishes_its_robots_commands() -> None:
    client, fake = _connected_client(blid=_FIRST)
    channel = client.channel(_SECOND)

    assert await channel.publish_cmd("p", "start", initiator="localApp") is True
    assert await channel.publish_cmd_payload("p", {"command": "dock"}) is True
    assert await channel.request_mission_timeline("p", 7) is True

    assert [topic for topic, _payload in fake.published] == [
        f"p/things/{_SECOND}/cmd", f"p/things/{_SECOND}/cmd",
        f"p/things/{_SECOND}/mission/timeline/request",
    ]
    assert json.loads(fake.published[0][1])["command"] == "start"
    assert json.loads(fake.published[2][1]) == {"timelineRequestId": 7}


@pytest.mark.asyncio
async def test_a_connection_publishes_for_the_robot_it_is_told() -> None:
    client, fake = _connected_client(blid=_FIRST)

    await client.publish_cmd("p", "start", blid=_SECOND)
    await client.publish_cmd_payload("p", {"command": "dock"}, blid=_SECOND)
    await client.request_mission_timeline("p", 3, blid=_SECOND)

    assert [topic for topic, _payload in fake.published] == [
        f"p/things/{_SECOND}/cmd", f"p/things/{_SECOND}/cmd",
        f"p/things/{_SECOND}/mission/timeline/request",
    ]


@pytest.mark.asyncio
async def test_a_channel_updates_its_robots_named_shadow() -> None:
    client, fake = _connected_client(blid=_FIRST)
    fake.on_publish_react = _react_with(client, "update", "accepted", {"version": 1})

    await client.channel(_SECOND).update_shadow({"binPause": False}, "rw-settings", 1.0)

    assert fake.published[0][0] == f"$aws/things/{_SECOND}/shadow/name/rw-settings/update"


@pytest.mark.asyncio
async def test_a_command_publish_waits_the_given_time_for_its_acknowledgement() -> None:
    client, _fake = _connected_client()
    seen: list[float | None] = []

    async def publish(topic, payload, timeout=5.0):
        seen.append(timeout)

    client._connection.publish = publish  # type: ignore[method-assign]
    await client.publish_cmd_payload("p", {"command": "start"}, confirm_timeout=2.5)
    await client.publish_cmd_payload("p", {"command": "start"})
    assert seen == [2.5, 5.0]


class TestTheOldestAnswersAreReleasedExactly:
    """A read makes room for its two answer topics before it subscribes them."""

    @staticmethod
    def _with(n: int) -> tuple[PrimeMqttClient, _FakeAioClient, list[str]]:
        client, fake = _connected_client()
        fake.on_publish_react = _react_with(client, "get", "accepted", {})
        topics = [f"t/{i}/get/accepted" for i in range(n)]
        client._subscriptions.answers.update(dict.fromkeys(topics, True))
        return client, fake, topics

    @pytest.mark.asyncio
    async def test_nothing_is_released_up_to_the_limit(self) -> None:
        client, fake, _topics = self._with(PrimeMqttClient.GET_SUBSCRIPTION_CACHE - 2)
        await client.get_shadow("x", timeout=1.0)
        assert fake.unsubscribed == []
        assert len(client._subscriptions.answers) == PrimeMqttClient.GET_SUBSCRIPTION_CACHE

    @pytest.mark.asyncio
    async def test_the_oldest_beyond_the_limit_go_before_the_new_ones_come(self) -> None:
        client, fake, topics = self._with(PrimeMqttClient.GET_SUBSCRIPTION_CACHE - 1)
        request, before = client._subscriptions.request, []

        async def subscribing(fresh: list[str]) -> None:
            before.append(list(fake.unsubscribed))
            await request(fresh)

        client._subscriptions.request = subscribing  # type: ignore[method-assign,assignment]
        await client.get_shadow("x", timeout=1.0)
        assert fake.unsubscribed == topics[:1]
        assert before == [topics[:1]]
        assert list(client._subscriptions.answers)[:-2] == topics[1:]

    @pytest.mark.asyncio
    async def test_a_topic_with_a_waiter_a_watcher_or_a_subscribe_in_flight_is_kept(self) -> None:
        client, fake, topics = self._with(PrimeMqttClient.GET_SUBSCRIPTION_CACHE - 1)
        client._subscriptions.waiters[topics[0]] = [lambda _r: None]
        client._subscriptions.watchers[topics[1]] = [lambda _r: None]
        never = asyncio.get_running_loop().create_future()
        client._subscriptions.tasks[topics[2]] = never  # type: ignore[assignment]
        await client.get_shadow("x", timeout=1.0)
        assert fake.unsubscribed == [topics[3]]
        never.cancel()

    @pytest.mark.asyncio
    async def test_a_refused_release_is_tried_again_by_the_next_read(self) -> None:
        """It may still count at the broker."""
        client, fake, topics = self._with(PrimeMqttClient.GET_SUBSCRIPTION_CACHE - 1)
        tried: list[tuple[str, float | None]] = []

        async def unsubscribe(topic: str, timeout: float | None = None) -> None:
            tried.append((topic, timeout))
            if len(tried) == 1:
                raise MqttError("Operation timed out")

        fake.unsubscribe = unsubscribe  # type: ignore[method-assign]
        await client.get_shadow("x", timeout=1.0)
        assert next(iter(client._subscriptions.answers)) == topics[0]
        await client.get_shadow("y", timeout=1.0)
        assert tried == [(topics[0], 3.0), *((topic, 3.0) for topic in topics[:3])]
        assert len(client._subscriptions.answers) == PrimeMqttClient.GET_SUBSCRIPTION_CACHE


@pytest.mark.asyncio
async def test_a_publish_is_qos_1_with_the_given_timeout() -> None:
    client, fake = _connected_client()
    seen: list[dict[str, Any]] = []
    original = fake.publish

    async def publish(topic, payload=None, qos=0, timeout=None):
        seen.append({"qos": qos, "timeout": timeout})
        await original(topic, payload=payload, qos=qos, timeout=timeout)

    fake.publish = publish  # type: ignore[method-assign]
    await client._connection.publish("t", "x", timeout=2.5)
    await client._connection.publish("t", "x")
    assert seen == [{"qos": 1, "timeout": 2.5}, {"qos": 1, "timeout": 5.0}]


@pytest.mark.asyncio
async def test_a_new_token_forces_a_reconnect() -> None:
    client, _fake = _connected_client()
    calls: list[dict[str, Any]] = []

    async def reconnect(**kwargs):
        calls.append(kwargs)

    client.reconnect = reconnect  # type: ignore[method-assign]
    await client.replace_token(_dummy_token("new"), timeout=4.0)
    await client.replace_token(_dummy_token("newer"))
    assert calls == [{"timeout": 4.0, "force": True}, {"timeout": 10.0, "force": True}]
    assert client._connection.token.client_id == "newer"


# --- Before a publish: connected or not, and what an unconfirmed one says ----

@pytest.mark.asyncio
@pytest.mark.parametrize("call", [
    lambda c: c.publish_cmd_payload("p", {"command": "start"}),
    lambda c: c.request_mission_timeline("p", 1),
])
async def test_a_publish_before_connect_says_so(call) -> None:
    client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="B")
    with pytest.raises(ShadowError) as caught:
        await call(client)
    assert caught.value.reason is ErrorReason.NOT_CONNECTED


@pytest.mark.asyncio
async def test_a_dropped_connection_is_reopened_before_a_command_with_its_wait(caplog) -> None:

    client, _fake = _connected_client()
    client._connection.connected = False
    seen: list[float | None] = []

    async def reconnect(timeout=None, **_kw):
        seen.append(timeout)
        client._connection.connected = True

    client._connection.reconnect = reconnect  # type: ignore[method-assign]
    assert await client.publish_cmd_payload("p", {"command": "start"}, confirm_timeout=2.0) is True
    assert seen == [2.0]


@pytest.mark.asyncio
async def test_an_unconfirmed_command_is_false_and_logged(caplog) -> None:
    import logging

    client, fake = _connected_client(blid="0123456789ABCDEF")
    fake.publish_confirmed = False
    with caplog.at_level(logging.DEBUG, logger="roombapy_prime"):
        assert await client.publish_cmd_payload("p", {"command": "start"}) is False
    assert "p/things/…CDEF/cmd" in caplog.text
    assert "0123456789ABCDEF" not in caplog.text


@pytest.mark.asyncio
async def test_a_shadow_read_publishes_an_empty_body() -> None:
    client, fake = _connected_client(blid="A")
    fake.on_publish_react = _react_with(client, "get", "accepted", {})
    await client.get_shadow(timeout=1.0)
    assert fake.published[0] == ("$aws/things/A/shadow/get", b"")


@pytest.mark.asyncio
@pytest.mark.parametrize(("connected", "closed"), [(True, False), (False, True)])
async def test_waiting_for_a_change_returns_at_once_when_settled(connected, closed) -> None:
    client, _fake = _connected_client()
    client._connection.connected, client._connection.closed = connected, closed
    await asyncio.wait_for(client.wait_for_state_change(30.0), 1.0)


@pytest.mark.asyncio
async def test_waiting_for_a_change_waits_while_neither() -> None:
    client, _fake = _connected_client()
    client._connection.connected, client._connection.closed = False, False
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(client.wait_for_state_change(30.0), 0.05)


# --- Subscribing, exactly --------------------------------------------------
#
# mutmut left the SUBSCRIBE's own arguments, the outcome of each topic in a
# batch, the warning's text and the bookkeeping of answer topics unpinned.

_SUB_TOPIC = "$aws/things/0123456789ABCDEF/shadow/get/accepted"
_SUB_SHOWN = "$aws/things/…CDEF/shadow/get/accepted"


class TestSubscribeExactly:
    @pytest.mark.asyncio
    async def test_each_subscribe_asks_for_qos_1_and_waits_on_its_own(self) -> None:
        """QoS 1 and no client-side timeout: the wait is bounded by
        `_subscribe_and_wait()`, and a SUBACK after it still counts."""
        import math

        client, fake = _connected_client()

        await client._subscriptions.request(["a/topic"], timeout=1.0)

        assert fake.subscribe_args == [("a/topic", 1, math.inf)]
        assert client._subscriptions._inflight == set()

    @pytest.mark.asyncio
    async def test_a_dead_connection_is_revived_with_the_callers_timeout(self) -> None:
        client, _fake = _connected_client()
        client._connection.connected = False

        async def revive(*, timeout: float | None = None) -> None:
            client._connection.connected = True

        client._connection.reconnect = AsyncMock(side_effect=revive)  # type: ignore[method-assign]

        await client._subscriptions.request(["a/topic"], timeout=2.5)

        assert client._connection.reconnect.await_args.kwargs == {"timeout": 2.5}

    @pytest.mark.asyncio
    async def test_a_client_left_down_after_the_revival_is_named(self) -> None:
        client, _fake = _connected_client()
        client._connection.connected = False
        client._connection.reconnect = AsyncMock()  # type: ignore[method-assign]  # stays down

        with pytest.raises(ShadowError) as excinfo:
            await client._subscriptions.request(["a/topic"], timeout=0.1)
        assert excinfo.value.reason is ErrorReason.CONNECTION_FAILED

    @pytest.mark.asyncio
    async def test_every_topic_of_a_batch_gets_its_own_outcome(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """One topic's outcome does not end the look at the others: the
        error names both topics never sent, with their codes, and the
        unanswered ones before and after them are recorded."""
        answers = {
            "n1/topic": NEVER,
            "a/topic": MqttCodeError(4, "no"),
            "b/topic": RuntimeError("boom"),
            "n2/topic": NEVER,
        }
        client, _fake = _connected_client(fake=_FakeAioClient(suback=answers.__getitem__))

        with pytest.raises(SubscriptionRejectedError) as excinfo:
            await client._subscriptions.request(list(answers), timeout=0.02)

        assert "{'a/topic': 4, 'b/topic': 'boom'}" in str(excinfo.value)
        assert client.last_subscribe_unconfirmed == ["n1/topic", "n2/topic"]

    @pytest.mark.asyncio
    async def test_a_rejection_names_its_codes(self) -> None:
        client, _fake = _connected_client(fake=_FakeAioClient(suback=lambda _t: [0x80]))

        with pytest.raises(SubscriptionRejectedError) as excinfo:
            await client._subscriptions.request([_SUB_TOPIC], timeout=1.0)

        assert f"{{'{_SUB_SHOWN}': [128]}}" in str(excinfo.value)

    @pytest.mark.asyncio
    async def test_the_unconfirmed_count_adds_up_across_subscribes(self) -> None:
        client, _fake = _connected_client(fake=_FakeAioClient(suback=lambda _t: NEVER))

        await client._subscriptions.request(["a/topic"], timeout=0.01)
        await client._subscriptions.request(["b/topic", "c/topic"], timeout=0.01)

        assert client.subscribe_unconfirmed_count == 3

    @pytest.mark.asyncio
    async def test_the_warning_says_whether_the_broker_gave_a_reason(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        client, _fake = _connected_client(fake=_FakeAioClient(suback=lambda _t: NEVER))
        caplog.set_level(logging.WARNING, logger="roombapy_prime")
        await client._subscriptions.request([_SUB_TOPIC], timeout=0.01)
        client._connection.disconnect_reason = "Normal disconnection"
        await client._subscriptions.request([_SUB_TOPIC], timeout=0.01)

        first, second = [r.getMessage() for r in caplog.records]
        assert "has not reported a disconnect" in first
        assert "Normal disconnection" in second
        for message in (first, second):
            assert _SUB_SHOWN in message and "0123456789ABCDEF" not in message

    @pytest.mark.asyncio
    async def test_a_cancelled_caller_still_hears_of_a_late_rejection(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        release = asyncio.Event()

        async def late_no(_topic: str) -> list[int]:
            await release.wait()
            return [0x80]

        client, _fake = _connected_client(fake=_FakeAioClient(suback=late_no))
        caplog.set_level(logging.WARNING, logger="roombapy_prime")
        caller = asyncio.ensure_future(client._subscriptions.request([_SUB_TOPIC], timeout=30.0))
        await asyncio.sleep(0.01)
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller

        release.set()
        for _ in range(500):
            if caplog.records:
                break
            await asyncio.sleep(0)

        (record,) = caplog.records
        assert "REJECTED" in record.getMessage()
        assert _SUB_SHOWN in record.getMessage()

    def test_a_reason_code_with_only_a_value_is_read_by_its_value(self) -> None:
        class _Value:
            value = 0x80

            def __int__(self) -> int:
                raise TypeError("not a number")

        assert _suback_is_failure(_Value()) is True

    def test_an_unreadable_reason_code_is_no_failure(self) -> None:
        assert _suback_is_failure("odd") is False


class TestReleasingAnswerTopics:
    @staticmethod
    def _client_with(topic: str) -> tuple[PrimeMqttClient, _FakeAioClient]:
        client, fake = _connected_client()
        fake.on_publish_react = _react_with(client, "get", "accepted", {})
        client.GET_SUBSCRIPTION_CACHE = 2  # type: ignore[misc]
        client._subscriptions.answers[topic] = True
        return client, fake

    @pytest.mark.asyncio
    async def test_a_released_topic_forgets_its_finished_subscribe(self) -> None:
        client, fake = self._client_with("old/topic")
        done = asyncio.get_running_loop().create_future()
        done.set_result([1])
        client._subscriptions.tasks["old/topic"] = done  # type: ignore[assignment]

        await client.get_shadow("x", timeout=1.0)

        assert fake.unsubscribed == ["old/topic"]
        assert "old/topic" not in client._subscriptions.answers
        assert "old/topic" not in client._subscriptions.tasks

    @pytest.mark.asyncio
    async def test_an_unconfirmed_release_keeps_the_topic_and_says_why(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        client, fake = self._client_with(_SUB_TOPIC)
        caplog.set_level(logging.DEBUG, logger="roombapy_prime")

        async def refuse(topic: str, timeout: float | None = None) -> None:
            raise MqttError("timed out")

        fake.unsubscribe = refuse  # type: ignore[method-assign]

        await client.get_shadow("x", timeout=1.0)

        assert _SUB_TOPIC in client._subscriptions.answers
        assert _SUB_SHOWN in caplog.text
        assert "0123456789ABCDEF" not in caplog.text

    @pytest.mark.asyncio
    async def test_a_read_after_a_cancelled_release_gets_its_answer(self) -> None:
        """The broker had released the topic already; noted as subscribed, every later
        read of it ended in a timeout."""
        client, fake = _connected_client("A")
        client.GET_SUBSCRIPTION_CACHE = 2  # type: ignore[misc]
        _as_broker(client, fake)
        await client.get_shadow("x", timeout=1.0)
        plain, sent = fake.unsubscribe, asyncio.Event()

        async def unconfirmed(topic: str, timeout: float | None = None) -> None:
            await plain(topic, timeout)
            sent.set()
            await asyncio.sleep(10)

        fake.unsubscribe = unconfirmed  # type: ignore[method-assign]
        cancelled = asyncio.ensure_future(client.get_shadow("y", timeout=1.0))
        await sent.wait()
        cancelled.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled
        fake.unsubscribe = plain  # type: ignore[method-assign]

        for name in ("x", "y"):
            assert (await client.get_shadow(name, timeout=0.2)).topic.endswith(f"{name}/get/accepted")

    @pytest.mark.asyncio
    async def test_a_read_after_a_timeout_subscribes_anew(self) -> None:
        client, fake = _connected_client("A")
        active = _as_broker(client, fake)
        await client.get_shadow("x", timeout=1.0)
        active.clear()
        with pytest.raises(ShadowError) as caught:
            await client.get_shadow("x", timeout=0.05)
        assert caught.value.reason is ErrorReason.TIMEOUT
        assert (await client.get_shadow("x", timeout=0.2)).topic.endswith("x/get/accepted")

    @pytest.mark.asyncio
    async def test_a_watcher_of_an_answer_topic_leaves_the_next_read_working(self) -> None:
        client, fake = _connected_client("A")
        _as_broker(client, fake)
        topic = "$aws/things/A/shadow/name/x/get/accepted"

        def watch(_response: ShadowResponse) -> None:
            pass

        await client.get_shadow("x", timeout=1.0)
        await client.subscribe(topic, watch)
        await client.unsubscribe(topic, watch)
        assert (await client.get_shadow("x", timeout=0.2)).topic == topic


class TestALateConnectionIsClosed:
    @pytest.mark.asyncio
    async def test_a_cancelled_handshake_closes_the_paho_client_underneath(self) -> None:
        from roombapy_prime._mqtt_connection import _discard_late_connection

        paho = MagicMock()
        client = MagicMock(spec=["_client"])
        client._client = paho
        for outcome in ("cancelled", "failed"):
            enter = asyncio.get_running_loop().create_future()
            if outcome == "cancelled":
                enter.cancel()
            else:
                enter.set_exception(OSError("handshake"))
            _discard_late_connection(client, enter, [])

        assert paho.disconnect.call_count == 2

    @pytest.mark.asyncio
    async def test_a_finished_handshake_is_closed_in_a_kept_task(self) -> None:
        from roombapy_prime._mqtt_connection import _BACKGROUND, _discard_late_connection

        fake = _FakeAioClient()
        enter = asyncio.get_running_loop().create_future()
        enter.set_result(None)
        closings: list[asyncio.Task[Any]] = []

        _discard_late_connection(fake, enter, closings)  # type: ignore[arg-type]
        (task,) = closings
        assert task in _BACKGROUND
        await task
        await asyncio.sleep(0)

        assert fake.exited
        assert task not in _BACKGROUND

    @pytest.mark.asyncio
    async def test_the_waits_are_bounded_by_the_connects_own_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, _fake = _connected_client()
        waits: list[float | None] = []
        real_wait = asyncio.wait

        async def record_wait(aws: Any, *, timeout: float | None = None, **kw: Any) -> Any:
            waits.append(timeout)
            return await real_wait(aws, timeout=0, **kw)

        enter = asyncio.get_running_loop().create_future()
        closing = asyncio.get_running_loop().create_future()
        client._connection._late = (enter, [closing], 7.0)  # type: ignore[list-item]
        monkeypatch.setattr(asyncio, "wait", record_wait)

        await client._connection._settle_late_connection()

        assert waits and all(w is not None and w <= 7.0 + 5.0 for w in waits)
        assert client._connection._late is None


class TestOpeningAndClosingExactly:
    @pytest.mark.asyncio
    async def test_closing_a_dead_connection_touches_nothing(self) -> None:
        client, fake = _connected_client()
        client._connection.connected = False

        await client._connection._close(deliberate=True)

        assert not fake.exited

    @pytest.mark.asyncio
    async def test_a_close_the_broker_already_ended_is_no_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        client, fake = _connected_client()

        async def dead(exc_type: Any, exc: Any, tb: Any) -> None:
            raise MqttError("already gone")

        fake.__aexit__ = dead  # type: ignore[method-assign]

        await client._connection._close(deliberate=True)

        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    @pytest.mark.asyncio
    async def test_a_pump_that_does_not_end_is_waited_for_five_seconds_then_cancelled(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, _fake = _connected_client()
        pump = asyncio.ensure_future(asyncio.Event().wait())
        client._connection._pump_task = pump
        waits: list[float | None] = []
        real_wait = asyncio.wait

        async def record_wait(aws: Any, *, timeout: float | None = None, **kw: Any) -> Any:
            waits.append(timeout)
            return await real_wait(aws, timeout=0, **kw)

        monkeypatch.setattr(asyncio, "wait", record_wait)

        await client._connection._close(deliberate=True)
        await asyncio.sleep(0)

        assert waits == [5.0]
        assert pump.cancelled()

    @pytest.mark.asyncio
    async def test_connect_and_reconnect_build_with_the_callers_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="B")
        built: list[float] = []

        def build(timeout: float) -> _LiveFake:
            built.append(timeout)
            return _LiveFake()

        monkeypatch.setattr(client._connection, "build", build)

        await client.connect(timeout=3.0)
        await client.reconnect(timeout=4.0, force=True)

        assert built == [3.0, 4.0]
        assert client.generation == 2

    @pytest.mark.asyncio
    async def test_the_watched_topics_are_restored_without_a_second_revival(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """connect() and reconnect() hold the lock a revival waits for."""
        client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="B")
        monkeypatch.setattr(client._connection, "build", lambda timeout: _LiveFake())
        client._subscriptions.watchers["w/topic"] = [print]
        calls: list[dict[str, Any]] = []

        async def record(topics: list[str], timeout: float | None = None, **kw: Any) -> None:
            calls.append(kw)

        monkeypatch.setattr(client._subscriptions, "request", record)

        await client.connect(timeout=1.0)
        await client.reconnect(timeout=1.0, force=True)

        assert calls == [{"revive": False}, {"revive": False}]

    @pytest.mark.asyncio
    async def test_a_reconnect_meant_for_an_older_connection_is_skipped(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="B")
        monkeypatch.setattr(client._connection, "build", lambda timeout: _LiveFake())
        await client.connect(timeout=1.0)
        await client.reconnect(timeout=1.0, force=True)

        await client.reconnect(timeout=1.0, if_generation=1)
        assert client.generation == 2

        await client.reconnect(timeout=1.0, if_generation=2)
        assert client.generation == 3

    @pytest.mark.asyncio
    async def test_a_reconnect_before_any_connect_is_not_connected(self) -> None:
        client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="B")

        with pytest.raises(ShadowError) as excinfo:
            await client.reconnect(timeout=1.0)

        assert excinfo.value.reason is ErrorReason.NOT_CONNECTED

    @pytest.mark.asyncio
    async def test_connect_on_a_connected_client_reopens_only_without_a_disconnect_meanwhile(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="B")
        monkeypatch.setattr(client._connection, "build", lambda timeout: _LiveFake())
        await client.connect(timeout=1.0)
        client._connection._set_closed(True)

        await client.connect(timeout=1.0)

        assert client.closed is False

    @pytest.mark.asyncio
    async def test_a_handshake_cancelled_midway_is_closed_once_it_completes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="B")
        release = asyncio.Event()
        fake = _LiveFake()

        entered = asyncio.Event()

        async def slow_enter() -> _LiveFake:
            entered.set()
            await release.wait()
            return fake

        fake.__aenter__ = slow_enter  # type: ignore[method-assign]
        monkeypatch.setattr(client._connection, "build", lambda timeout: fake)

        caller = asyncio.ensure_future(client.connect(timeout=4.0))
        await entered.wait()
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller
        enter, closings, timeout = client._connection._late  # type: ignore[misc]
        assert timeout == 4.0

        release.set()
        await enter
        for _ in range(100):
            if closings:
                break
            await asyncio.sleep(0)
        (closing,) = closings
        await closing

        assert fake.exited

    @pytest.mark.asyncio
    async def test_any_other_failure_of_the_handshake_closes_what_it_left(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="B")
        fake = _LiveFake(enter_error=RuntimeError("odd"))
        fake._client = MagicMock()  # type: ignore[attr-defined]
        monkeypatch.setattr(client._connection, "build", lambda timeout: fake)

        with pytest.raises(RuntimeError):
            await client.connect(timeout=1.0)

        fake._client.disconnect.assert_called_once_with()  # type: ignore[attr-defined]

    @pytest.mark.asyncio
    async def test_a_discarded_connection_that_will_not_close_is_logged_with_its_error(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        from roombapy_prime._mqtt_connection import _close_quietly

        fake = _FakeAioClient()
        caplog.set_level(logging.DEBUG, logger="roombapy_prime")

        async def stuck(exc_type: Any, exc: Any, tb: Any) -> None:
            raise OSError("socket")

        fake.__aexit__ = stuck  # type: ignore[method-assign]

        await _close_quietly(fake)  # type: ignore[arg-type]

        (record,) = caplog.records
        assert record.exc_info is not None

    def test_an_abandoned_connection_that_will_not_close_is_logged_with_its_error(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        from roombapy_prime._mqtt_connection import _abandon

        client = MagicMock(spec=["_client"])
        client._client.disconnect.side_effect = OSError("socket")
        caplog.set_level(logging.DEBUG, logger="roombapy_prime")

        _abandon(client)

        (record,) = caplog.records
        assert record.exc_info is not None


@pytest.mark.asyncio
async def test_a_robots_channel_opens_the_connection_with_its_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from roombapy_prime.mqtt_client import RobotChannel

    client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="B")
    built: list[float] = []

    def build(timeout: float) -> _LiveFake:
        built.append(timeout)
        return _LiveFake()

    monkeypatch.setattr(client._connection, "build", build)

    await RobotChannel(client, "0123456789ABCDE2").connect(3.0)

    assert built == [3.0]


class TestMessagesAndEndsExactly:
    def test_paho_lines_keep_their_details_at_debug(self) -> None:
        """Every field a caller passes reaches the record, and the record
        names the caller, not the bridge."""
        from roombapy_prime._mqtt_connection import _DebugOnlyLogger

        target = logging.getLogger("roombapy_prime.test_bridge")
        target.setLevel(logging.DEBUG)
        records: list[logging.LogRecord] = []
        handler = logging.Handler()
        handler.emit = records.append  # type: ignore[method-assign]
        target.addHandler(handler)
        try:
            bridge = _DebugOnlyLogger(target)
            try:
                raise OSError("reset")
            except OSError:
                bridge.error("failed to receive on socket: %s", "reset", exc_info=True,
                             extra={"marker": 7}, stack_info=True)
            bridge.error("plain")
        finally:
            target.removeHandler(handler)

        first, plain = records
        assert (first.levelno, first.getMessage()) == (logging.DEBUG, "failed to receive on socket: reset")
        assert first.exc_info is not None and first.marker == 7  # type: ignore[attr-defined]
        assert first.stack_info is not None
        assert first.funcName == "test_paho_lines_keep_their_details_at_debug"
        assert plain.stack_info is None
        assert plain.funcName == "test_paho_lines_keep_their_details_at_debug"

    def test_a_payload_that_is_neither_json_nor_bytes_arrives_as_its_text(self) -> None:
        client, _fake = _connected_client()
        got: list[Any] = []
        client._subscriptions.watchers["t"] = [lambda r: got.append(r.payload)]

        client._subscriptions.deliver("t", 3.5j)

        assert got == ["3.5j"]

    def test_a_raising_callback_is_logged_with_the_topic(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        client, _fake = _connected_client()

        def boom(_r: Any) -> None:
            raise ValueError("bad")

        client._subscriptions.waiters[_SUB_TOPIC] = [boom]
        client._subscriptions.watchers[_SUB_TOPIC] = [boom]

        client._subscriptions.deliver(_SUB_TOPIC, b"{}")

        assert len(caplog.records) == 2
        for record in caplog.records:
            assert _SUB_SHOWN in record.getMessage()
            assert "0123456789ABCDEF" not in record.getMessage()

    @pytest.mark.asyncio
    async def test_the_last_unsubscribe_asks_the_broker_with_a_bound_and_logs_a_refusal(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        client, fake = _connected_client()
        caplog.set_level(logging.DEBUG, logger="roombapy_prime")
        asked: list[tuple[str, float | None]] = []

        async def refuse(topic: str, timeout: float | None = None) -> None:
            asked.append((topic, timeout))
            raise MqttError("timed out")

        fake.unsubscribe = refuse  # type: ignore[method-assign]
        client._subscriptions.watchers[_SUB_TOPIC] = [print]
        client._subscriptions.tasks[_SUB_TOPIC] = asyncio.get_running_loop().create_future()  # type: ignore[assignment]

        await client.unsubscribe(_SUB_TOPIC, print)

        assert asked == [(_SUB_TOPIC, 3.0)]
        assert _SUB_TOPIC not in client._subscriptions.tasks
        assert "0123456789ABCDEF" not in caplog.text

    @pytest.mark.asyncio
    async def test_an_ended_connection_answers_with_its_own_reason_and_leaves_no_waiter(
        self,
    ) -> None:
        client, _fake = _connected_client()
        client._connection.generation = 1
        waiter = asyncio.ensure_future(client.wait_for_disconnect(1))
        anyone = asyncio.ensure_future(client.wait_for_disconnect())
        await asyncio.sleep(0)

        client._connection._connection_lost("keepalive timeout")
        client._connection.disconnect_reason = "something later"

        assert await waiter == "keepalive timeout"
        assert await anyone == "something later"
        assert client._connection._disconnect_waiters == []
        client._connection.disconnect_reason = None
        assert await client.wait_for_disconnect(5) == "unknown"

    @pytest.mark.asyncio
    async def test_the_memory_of_ends_stays_bounded(self) -> None:
        client, _fake = _connected_client()
        for generation in range(1, 101):
            client._connection.generation = generation
            client._connection.connected = True
            client._connection._connection_lost(f"drop {generation}")

        assert client.ended(100) == ("drop 100", False)
        assert client.ended(1) is None

    @pytest.mark.asyncio
    async def test_the_pump_of_a_replaced_client_does_not_end_the_new_one(self) -> None:
        client, _fake = _connected_client()
        old = _LiveFake()
        await old.queue.put(MqttError("gone"))

        await client._connection._pump(old)  # type: ignore[arg-type]

        assert client._connection.connected

    def test_a_drop_without_words_is_named_by_its_type(self) -> None:
        from roombapy_prime._mqtt_connection import _describe_disconnect

        assert _describe_disconnect(ConnectionResetError()) == "ConnectionResetError"

    @pytest.mark.asyncio
    async def test_a_subscribe_on_a_present_but_dead_client_revives_it_first(self) -> None:
        client, _fake = _connected_client()
        client._connection.connected = False

        async def revive(*_a: Any, **_k: Any) -> None:
            client._connection.connected = True

        client._connection.reconnect = AsyncMock(side_effect=revive)  # type: ignore[method-assign]

        await client.subscribe("a/topic", print)

        client._connection.reconnect.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_a_subscribe_repeats_only_when_the_connection_changed_meanwhile(self) -> None:
        client, fake = _connected_client()

        def answer(_t: str) -> list[int]:
            if len(fake.subscribed) == 1:
                client._connection.generation += 1  # a reconnect while the SUBACK was due
            return [1]

        fake.suback = answer

        await client.subscribe("a/topic", print)

        assert fake.subscribed == ["a/topic", "a/topic"]

    @pytest.mark.asyncio
    async def test_a_channel_closes_the_connection_deliberately(self) -> None:
        from roombapy_prime.mqtt_client import RobotChannel

        client, _fake = _connected_client()
        client.disconnect = AsyncMock()  # type: ignore[method-assign]
        channel = RobotChannel(client, "0123456789ABCDE1")
        client._channels.append(channel)
        channel.closed_by_robot = False

        await channel.disconnect()

        client.disconnect.assert_awaited_once_with(True)

    @pytest.mark.asyncio
    async def test_a_channel_passes_the_wait_and_the_generation_through(self) -> None:
        from roombapy_prime.mqtt_client import RobotChannel

        client, _fake = _connected_client()
        client._connection._ends[4] = ("gone", False)
        client.wait_for_state_change = AsyncMock()  # type: ignore[method-assign]
        channel = RobotChannel(client, "0123456789ABCDE1")
        channel.closed_by_robot = False

        await channel.wait_for_state_change(2.5)

        client.wait_for_state_change.assert_awaited_once_with(2.5)
        assert channel.ended(4) == ("gone", False)

    def test_a_failed_connect_says_what_failed(self) -> None:
        from roombapy_prime._mqtt_connection import _raise_connect_error

        with pytest.raises(ShadowError, match="odd") as excinfo:
            _raise_connect_error(MqttError("odd"), 1.0)
        assert excinfo.value.reason is ErrorReason.CONNECTION_FAILED

        with pytest.raises(ShadowError, match="^Could not connect to iRobot's cloud servers"):
            _raise_connect_error(_aiomqtt_style_failure(OSError("no route")), 1.0)

    @pytest.mark.asyncio
    async def test_a_failed_publish_names_the_topic_with_its_robot_id_masked(self) -> None:
        """Applications log these errors, and users paste the lines into
        public issues: the robot id is masked as in every log line."""
        client, fake = _connected_client(blid="0123456789ABCDEF")
        fake.publish_error = MqttCodeError(4, "no")

        with pytest.raises(ShadowError) as refused:
            await client._connection.publish(_SUB_TOPIC, b"{}")
        client._connection.connected = False
        with pytest.raises(ShadowError) as down:
            await client._connection.publish(_SUB_TOPIC, b"{}")

        for excinfo in (refused, down):
            assert f"PUBLISH to {_SUB_SHOWN}" in str(excinfo.value)
            assert "0123456789ABCDEF" not in str(excinfo.value)


# --- Taking a client down while it is busy ---------------------------------
#
# Home Assistant cancels the watchers and reads of a robot it unloads.
# Each case below is a fault that would show only then: a waiter left
# behind, network calls started during a cancellation, a connection
# left open under the robot's client id.


@pytest.mark.asyncio
@pytest.mark.parametrize("generation", [None, 1])
async def test_a_cancelled_wait_for_a_disconnect_leaves_no_waiter(generation) -> None:
    client, _fake = _connected_client()
    client._connection.generation = 1
    waiting = asyncio.ensure_future(client.wait_for_disconnect(generation))
    await asyncio.sleep(0)
    assert len(client._connection._disconnect_waiters) == 1

    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting

    assert client._connection._disconnect_waiters == []


@pytest.mark.asyncio
async def test_a_read_after_a_cancelled_one_gets_its_answer() -> None:
    client, fake = _connected_client("A")
    _as_broker(client, fake)
    answer, fake.on_publish_react = fake.on_publish_react, None
    read = asyncio.ensure_future(client.get_shadow(named="b", timeout=30.0))
    await asyncio.sleep(0.01)
    assert fake.published
    read.cancel()
    with pytest.raises(asyncio.CancelledError):
        await read

    fake.on_publish_react = answer
    assert (await client.get_shadow(named="b", timeout=0.2)).topic.endswith("b/get/accepted")


@pytest.mark.asyncio
async def test_a_handshake_done_when_the_cancel_arrives_is_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The connection came up in the same moment the caller was
    cancelled. Nobody holds it, and left open it would keep the robot's
    client id busy on the broker."""
    client = PrimeMqttClient(token=_dummy_token(), endpoint="e", blid="B")
    release, entered = asyncio.Event(), asyncio.Event()
    fake = _LiveFake()

    async def enter() -> _LiveFake:
        entered.set()
        await release.wait()
        return fake

    fake.__aenter__ = enter  # type: ignore[method-assign]
    monkeypatch.setattr(client._connection, "build", lambda timeout: fake)
    caller = asyncio.ensure_future(client.connect(timeout=4.0))
    await entered.wait()

    release.set()      # the handshake finishes first ...
    caller.cancel()    # ... and the cancel lands right after it
    with pytest.raises(asyncio.CancelledError):
        await caller

    entered_future, closings, _timeout = client._connection._late  # type: ignore[misc]
    assert entered_future.done()
    (closing,) = closings
    await closing
    assert fake.exited
    assert not client.connected
