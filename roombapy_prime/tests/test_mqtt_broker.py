"""The MQTT connection against a real broker, Mosquitto.

The other tests replace aiomqtt with a stand-in, so they show what the library
does with the answers they expect. Here aiomqtt, paho, TLS and the websocket
run as they do against iRobot's cloud, and the broker decides what it answers
and when.

What Mosquitto cannot stand in for: it does not read the login headers, and it
refuses a topic with a SUBACK where the cloud may close the connection.

Skipped where `mosquitto` cannot run; with ROOMBAPY_PRIME_REQUIRE_BROKER set, as in the
CI, that is a failure.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import datetime
import functools
import getpass
import json
import os
import shutil
import socket
import subprocess
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, NoReturn
from unittest.mock import AsyncMock

import aiomqtt
import pytest

from roombapy_prime._prime_repair import ConnectionRepair
from roombapy_prime import ClassicEphemeralRobot, RobotActivity, open_home
from roombapy_prime.auth import ConnectionToken, LoginResult
from roombapy_prime.errors import ErrorReason
from roombapy_prime.mqtt_client import PrimeMqttClient, SubscriptionRejectedError
from roombapy_prime.prime_robot import PrimeRobot

BLID = "0123456789ABCDEF"
CLIENT_ID = "client-from-the-login"
STATE_TOPIC = f"$aws/things/{BLID}/shadow/update/delta"
REFUSED_TOPIC = "refused/topic"

#: aiomqtt's own client; the `broker` fixture puts another port under the library's.
AioClient = aiomqtt.Client

#: Subscribing to REFUSED_TOPIC is refused, everything else is allowed.
#: Mosquitto's plain `acl_file` cannot do that: it accepts every subscription.
ACCESS_RULES = {
    "defaultACLAccess": {
        "publishClientSend": True, "publishClientReceive": True,
        "subscribe": True, "unsubscribe": True,
    },
    "roles": [{"rolename": "robot", "acls": [
        {"acltype": "subscribePattern", "topic": REFUSED_TOPIC, "priority": 0, "allow": False},
    ]}],
    "groups": [{"groupname": "everyone", "roles": [{"rolename": "robot"}]}],
    "anonymousGroup": "everyone",
}


def _find_mosquitto() -> tuple[str, Path] | None:
    """The broker and its access plugin."""
    # Debian puts it into /usr/sbin, which is not on every user's PATH.
    search = os.pathsep.join([os.environ.get("PATH", ""), "/usr/sbin", "/usr/local/sbin"])
    program = shutil.which("mosquitto", path=search)
    name = "mosquitto_dynamic_security.so"
    plugins = [
        path for lib in ("/usr/lib", "/usr/local/lib", "/opt/homebrew/lib")
        for pattern in (name, f"*/{name}") for path in Path(lib).glob(pattern)
    ]
    return (program, plugins[0]) if program and plugins else None


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def _write_certificate(folder: Path) -> None:
    """A certificate for localhost that is its own authority."""
    x509 = pytest.importorskip("cryptography.x509")
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    (folder / "cert.pem").write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    (folder / "key.pem").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ))


def _no_broker(why: str) -> NoReturn:
    if os.environ.get("ROOMBAPY_PRIME_REQUIRE_BROKER"):
        pytest.fail(why)
    pytest.skip(why)


class _Mosquitto:
    """A broker of its own, with the cloud's kind of door (MQTT over a secure
    websocket) and a plain one for the test. `as_robot` is the door of a Classic robot,
    MQTT over TLS."""

    def __init__(
        self, program: str, plugin: Path, folder: Path, *, as_robot: bool = False
    ) -> None:
        self._program = program
        self._folder = folder
        self.cloud_port, self.plain_port = _free_port(), _free_port()
        self.certificate = folder / "cert.pem"
        self._log = folder / "broker.log"
        self._process: subprocess.Popen[bytes] | None = None
        _write_certificate(folder)
        (folder / "access.json").write_text(json.dumps(ACCESS_RULES))
        (folder / "broker.conf").write_text("\n".join([
            f"listener {self.cloud_port}",
            *([] if as_robot else ["protocol websockets"]),
            f"certfile {self.certificate}",
            f"keyfile {folder / 'key.pem'}",
            f"listener {self.plain_port} 127.0.0.1",
            "allow_anonymous true",
            *([] if as_robot else [
                f"plugin {plugin}", f"plugin_opt_config_file {folder / 'access.json'}"]),
            # Started as root it would become another user, who cannot read the folder.
            f"user {getpass.getuser()}",
            "log_dest stderr",
            "log_type all",
            "",
        ]))

    def start(self) -> None:
        with self._log.open("ab") as log:
            self._process = subprocess.Popen(
                [self._program, "-c", str(self._folder / "broker.conf")], stderr=log, stdout=log
            )
        deadline = time.monotonic() + 10
        for port in (self.cloud_port, self.plain_port):
            while True:
                try:
                    socket.create_connection(("localhost", port), timeout=1).close()
                    break
                except OSError:
                    if "Unable to open config file" in self.log():
                        # Ubuntu's AppArmor profile, see .github/install-mosquitto.sh.
                        _no_broker("mosquitto is not allowed to read the test's folder")
                    if self._process.poll() is not None or time.monotonic() > deadline:
                        pytest.fail(f"Mosquitto did not start:\n{self.log()}")
                    time.sleep(0.02)

    def kill(self) -> None:
        """End the broker without a goodbye to its clients."""
        if self._process is not None:
            self._process.kill()
            self._process.wait()
            self._process = None

    def log(self) -> str:
        return self._log.read_text(errors="replace")

    def subscriptions_confirmed(self) -> int:
        return self.log().count(f"Sending SUBACK to {CLIENT_ID}")

    def connections(self) -> int:
        return self.log().count(f" as {CLIENT_ID} (")

    async def publish(self, topic: str, payload: dict[str, Any]) -> None:
        """Send a message as the robot would."""
        async with AioClient("127.0.0.1", self.plain_port) as sender:
            await sender.publish(topic, json.dumps(payload), qos=1)


@pytest.fixture
def broker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Mosquitto]:
    found = _find_mosquitto()
    if found is None:
        _no_broker("mosquitto or its dynamic security plugin is not installed")
    mosquitto = _Mosquitto(*found, tmp_path)

    # The library always uses 443, which a test may not open. Only the port changes.
    def client_on_the_brokers_port(host: str, port: int, **kwargs: Any) -> aiomqtt.Client:
        assert port == 443
        return AioClient(host, mosquitto.cloud_port, **kwargs)

    monkeypatch.setattr(aiomqtt, "Client", client_on_the_brokers_port)
    monkeypatch.setenv("SSL_CERT_FILE", str(mosquitto.certificate))
    monkeypatch.setattr(ConnectionRepair, "_FIRST_RECONNECT_BACKOFF", 0.1)
    monkeypatch.setattr(ConnectionRepair, "_SUBACK_RECHECK_SECONDS", 0.1)
    try:
        mosquitto.start()
        yield mosquitto
    finally:
        mosquitto.kill()


def _token(expires: int | None = None) -> ConnectionToken:
    return ConnectionToken(
        client_id=CLIENT_ID, iot_token="t", iot_signature="s",
        iot_authorizer_name="a", expires=expires, devices=[BLID],
    )


def _robot(token: ConnectionToken, relogin: Any = None) -> PrimeRobot:
    return PrimeRobot(
        blid=BLID,
        mqtt_client=PrimeMqttClient(token=token, endpoint="localhost", blid=BLID),
        rest_client=AsyncMock(),
        relogin=relogin,
        irbt_topic_prefix="irbt",
    )


async def _until(predicate: Callable[[], bool], broker: _Mosquitto) -> None:
    deadline = time.monotonic() + 15
    while not predicate():
        if time.monotonic() > deadline:
            pytest.fail(f"condition not reached in time; the broker's log:\n{broker.log()}")
        await asyncio.sleep(0.02)


class _Watch:
    """A running watch_state() and the payloads it yielded."""

    def __init__(self, robot: PrimeRobot) -> None:
        self.got: list[Any] = []
        self._task = asyncio.ensure_future(self._run(robot))

    async def _run(self, robot: PrimeRobot) -> None:
        async with contextlib.aclosing(robot.watch_state()) as updates:
            async for update in updates:
                self.got.append(update.payload)

    async def stop(self) -> None:
        self._task.cancel()
        await asyncio.wait({self._task})


async def _watching(robot: PrimeRobot, broker: _Mosquitto) -> _Watch:
    """A watch that has received its first message."""
    watch = _Watch(robot)
    await _until(lambda: broker.subscriptions_confirmed() == 1, broker)
    await broker.publish(STATE_TOPIC, {"message": 1})
    await _until(lambda: watch.got == [{"message": 1}], broker)
    return watch


@pytest.mark.asyncio
async def test_a_watch_survives_an_outage_of_the_broker(
    broker: _Mosquitto, caplog: pytest.LogCaptureFixture
) -> None:
    """The broker dies, reconnects fail while it is away, and once it is back
    the watch goes on by itself."""
    # The same failure again is only a debug line.
    caplog.set_level("DEBUG", logger="roombapy_prime")
    robot = _robot(_token())
    await robot.connect()
    watch = await _watching(robot, broker)

    broker.kill()
    await _until(lambda: caplog.text.count("reconnect attempt failed") >= 2, broker)
    broker.start()
    await _until(lambda: broker.subscriptions_confirmed() == 2, broker)
    await broker.publish(STATE_TOPIC, {"message": 2})
    await _until(lambda: watch.got == [{"message": 1}, {"message": 2}], broker)

    await _until(lambda: len(robot.reconnect_log) == 1, broker)
    assert robot.reconnect_log[0]["failed_attempts"] >= 2
    await watch.stop()
    await robot.disconnect()


@pytest.mark.asyncio
async def test_a_watch_comes_back_after_another_client_took_its_place(broker: _Mosquitto) -> None:
    """A second program with the same client id, such as the iRobot app: the
    broker throws out the first connection, as AWS IoT does."""
    robot = _robot(_token())
    await robot.connect()
    watch = await _watching(robot, broker)

    # The robot's reconnect throws out this one in turn, which ends its messages.
    with pytest.raises(aiomqtt.MqttError):
        async with (
            asyncio.timeout(15),
            AioClient("127.0.0.1", broker.plain_port, identifier=CLIENT_ID) as other,
        ):
            async for _ in other.messages:
                pass
    await _until(lambda: broker.subscriptions_confirmed() == 2, broker)
    await broker.publish(STATE_TOPIC, {"message": 2})
    await _until(lambda: watch.got == [{"message": 1}, {"message": 2}], broker)

    await _until(lambda: len(robot.reconnect_log) == 1, broker)
    await watch.stop()
    await robot.disconnect()


@pytest.mark.asyncio
async def test_a_renewed_login_keeps_the_watch_and_is_no_drop(
    broker: _Mosquitto, deployment_login: Callable[..., LoginResult],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The token is due, the robot logs in and connects again with the same
    client id. It closes the old connection first; otherwise the broker would
    have to throw it out."""
    may_log_in = asyncio.Event()

    async def relogin() -> LoginResult:
        await may_log_in.wait()
        # No expiry: the renewal happens once.
        return dataclasses.replace(
            deployment_login({BLID: "v011"}), connection_tokens=[_token(expires=None)]
        )

    robot = _robot(_token(expires=int(time.time()) + 60), relogin)
    await robot.connect()
    watch = await _watching(robot, broker)

    may_log_in.set()
    await _until(lambda: broker.subscriptions_confirmed() == 2, broker)
    await broker.publish(STATE_TOPIC, {"message": 2})
    await _until(lambda: watch.got == [{"message": 1}, {"message": 2}], broker)

    assert broker.connections() == 2
    assert "already connected" not in broker.log()
    assert robot.reconnect_log == ()
    assert "connection dropped" not in caplog.text
    await watch.stop()
    await robot.disconnect()


@pytest.mark.asyncio
async def test_a_refused_subscription_is_named_and_leaves_the_connection_alone(
    broker: _Mosquitto,
) -> None:
    robot = _robot(_token())
    await robot.connect()
    watch = await _watching(robot, broker)

    with pytest.raises(SubscriptionRejectedError) as refused:
        async with asyncio.timeout(15):
            await anext(robot.watch_raw_topic(REFUSED_TOPIC))
    assert refused.value.reason is ErrorReason.SUBSCRIPTION_REJECTED

    await broker.publish(STATE_TOPIC, {"message": 2})
    await _until(lambda: watch.got == [{"message": 1}, {"message": 2}], broker)
    assert broker.connections() == 1
    await watch.stop()
    await robot.disconnect()


# --- a Classic robot, which is a broker itself ----------------------------------


@pytest.mark.asyncio
async def test_a_classic_robot_over_the_real_roombapy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """roombapy connects with TLS, and a stand-in behind the broker reports and obeys as
    the robot does. The values are SYNTHETIC. The password is not checked here."""
    roombapy = pytest.importorskip("roombapy")
    found = _find_mosquitto()
    if found is None:
        _no_broker("mosquitto or its dynamic security plugin is not installed")
    broker = _Mosquitto(*found, tmp_path, as_robot=True)
    # A robot also sends its `$aws` topics to who asks for "#", Mosquitto does not.
    monkeypatch.setattr(roombapy, "RoombaClient", functools.partial(
        roombapy.RoombaClient,
        transport=roombapy.TransportOptions(port=broker.cloud_port, topic="$aws/#")))
    commands: list[str] = []

    async def robot() -> None:
        mission = {"phase": "charge", "cycle": "none", "nMssn": 7}
        about = {"name": "Upstairs", "sku": "R980040", "batPct": 80, "softwareVer": "v2"}

        async with AioClient("127.0.0.1", broker.plain_port) as door:
            await door.subscribe("cmd")

            async def report() -> None:
                # A robot sends what it has to everyone who connects; this one repeats it.
                while True:
                    reported = {**about, "cleanMissionStatus": mission}
                    await door.publish(
                        f"$aws/things/{BLID}/shadow/update",
                        json.dumps({"state": {"reported": reported}}))
                    await asyncio.sleep(0.05)

            reporting = asyncio.ensure_future(report())
            try:
                async for message in door.messages:
                    commands.append(json.loads(message.payload)["command"])
                    mission = {"phase": "run", "cycle": "clean", "nMssn": 8}
            finally:
                reporting.cancel()

    try:
        broker.start()
        standing_in = asyncio.ensure_future(robot())
        async with asyncio.timeout(20), open_home() as home:
            upstairs = await home.add_local("localhost", blid=BLID, password="local")
            docked = await upstairs.get_current_state()
            cleaning = await upstairs.start(wait=10)
        standing_in.cancel()
    finally:
        broker.kill()

    assert type(upstairs) is ClassicEphemeralRobot
    assert (upstairs.name, docked.bat_pct, docked.activity) == (
        "Upstairs", 80, RobotActivity.DOCKED)
    assert (cleaning.activity, commands) == (RobotActivity.CLEANING, ["start"])
