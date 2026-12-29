"""roombapy-prime-obstacle-images: register a key, read photos (prototype)."""
from __future__ import annotations

import asyncio
import base64
import contextlib
import gzip
import hashlib
import io
import json
import os
import stat
import tarfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from cryptography.hazmat.primitives import padding, serialization
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from roombapy_prime import obstacle_images as oi
from roombapy_prime.models import MissionImageReview, SignedUrl
from roombapy_prime.rest_client import RestClientError
from roombapy_prime_tools import obstacle_images as tool

BLID = "0123456789ABCDEF"
APP_ID = "roombapy-prime-test"
_JPEG = b"\xff\xd8\xff\xe0jpeg body"


def _registration(key: oi.DeviceKey, app_id: str = APP_ID) -> oi.DeviceRegistration:
    return oi.DeviceRegistration(
        app_id=app_id, blid=BLID, private_key_pem=key.to_pem(),
        app_certificate="APP-CERT", registration_certificate="REG-CERT",
    )


class _Robot:
    def __init__(self, env: str | None = "prod") -> None:
        self.env = env
        self.connected: tuple[Any, ...] = ()

    async def cloud_env(self) -> str | None:
        return self.env

    async def epoch(self, message: dict[str, Any]) -> str:
        return "unused"


def _connect(robot: _Robot) -> Any:
    @contextlib.asynccontextmanager
    async def connect(host: str, blid: str, password: str) -> Any:
        robot.connected = (host, blid, password)
        yield robot
    return connect


def _account(generation: str = "classic", password: str | None = "ROBOTPW", client: Any = None) -> Any:
    return SimpleNamespace(
        robots={BLID: SimpleNamespace(sku="c975840", password=password)},
        generation=lambda _b: generation,
        login_result=SimpleNamespace(),
        classic_rest=lambda: client,
    )


class TestKeyFile:
    def test_round_trip_owner_only(self, tmp_path: Path) -> None:
        key = oi.DeviceKey.generate()
        path = tmp_path / "key.json"
        tool.save_registration(path, _registration(key))

        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        loaded = tool.load_registration(path)
        assert loaded.app_id == APP_ID and loaded.blid == BLID
        assert loaded.key().public_key_base64() == key.public_key_base64()


class TestRegister:
    def _run(self, tmp_path: Path, account: Any, robot: _Robot, register: Any, **kw: Any) -> dict[str, Any]:
        with patch.object(tool.CloudAccount, "login", AsyncMock(return_value=account)), \
             patch.object(tool.oi, "register_device", register):
            return asyncio.run(tool.register(
                "user@example.com", "pw", "DE", BLID, "192.0.2.10", tmp_path / "key.json",
                connect=_connect(robot), **kw,
            ))

    def test_registers_with_the_login_app_id_and_saves_the_key(self, tmp_path: Path) -> None:
        key = oi.DeviceKey.generate()
        register = AsyncMock(return_value=_registration(key, "chosen"))
        robot = _Robot()

        result = self._run(tmp_path, _account(), robot, register, app_id="chosen")

        assert robot.connected == ("192.0.2.10", BLID, "ROBOTPW")
        kwargs = register.await_args.kwargs
        assert (kwargs["app_id"], kwargs["cloud_env"]) == ("chosen", "prod")
        assert kwargs["fetch_epoch"] == robot.epoch
        assert result["registered"] is True and result["robot"] == "…CDEF"
        assert (result["cloud_env"], result["cloud_env_from"]) == ("prod", "robot")
        text = json.dumps(result)
        assert BLID not in text and "ROBOTPW" not in text and "CERT" not in text
        assert tool.load_registration(tmp_path / "key.json").app_id == "chosen"

    def test_a_refusal_is_reported_and_nothing_saved(self, tmp_path: Path) -> None:
        refused = AsyncMock(side_effect=RestClientError(
            "HTTP 400", 400, '{"message": "bad signature for 0123456789ABCDEF"}'))

        result = self._run(tmp_path, _account(), _Robot(), refused)

        assert result == {"robot": "…CDEF", "registered": False, "status": 400,
                          "message": "message: bad signature for <id>"}
        assert not (tmp_path / "key.json").exists()

    def test_without_a_place_for_the_key_nothing_is_registered(self, tmp_path: Path) -> None:
        """The entry in the account cannot be undone, and the key would be lost."""
        register = AsyncMock(return_value=_registration(oi.DeviceKey.generate()))
        with pytest.raises(SystemExit, match="Nothing registered"):
            self._run(tmp_path / "missing", _account(), _Robot(), register)
        register.assert_not_awaited()

    def test_refuses_what_it_cannot_do(self, tmp_path: Path) -> None:
        unused = AsyncMock()
        for account, robot in (
            (_account("prime"), _Robot()),
            (_account(password=None), _Robot()),
            (_account(), _Robot(env=None)),
        ):
            with pytest.raises(SystemExit):
                self._run(tmp_path, account, robot, unused)
            assert not (tmp_path / "key.json").exists()
        assert self._run(tmp_path, _account(), _Robot(env=None), AsyncMock(
            return_value=_registration(oi.DeviceKey.generate())),
            cloud_env="stage")["cloud_env_from"] == "--cloud-env"
        with pytest.raises(SystemExit, match="exists"):
            self._run(tmp_path, _account(), _Robot(), unused)
        unused.assert_not_awaited()


def _cbc(key: bytes, iv: bytes, plain: bytes) -> bytes:
    padder = padding.PKCS7(128).padder()
    enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return enc.update(padder.update(plain) + padder.finalize()) + enc.finalize()


def _bundle(key: oi.DeviceKey) -> bytes:
    """gzip around a tar, as iRobot serves it; the layout of
    roombapy_prime/tests/test_obstacle_images.py."""
    list_key, list_iv, dek, iv = os.urandom(32), os.urandom(16), os.urandom(32), os.urandom(16)
    rows = json.dumps([{"dek": base64.b64encode(dek).decode(),
                        "dek_iv": base64.b64encode(iv).decode(), "image_id": "i0",
                        "image_hash": base64.b64encode(hashlib.sha256(_JPEG).digest()).decode()}])
    public = serialization.load_der_public_key(base64.b64decode(key.public_key_base64()))
    files = {
        "img_0": _cbc(dek, iv, _JPEG),
        "edek_list": json.dumps({
            "encrypted_data": base64.b64encode(_cbc(list_key, list_iv, rows.encode())).decode(),
            "hash": base64.b64encode(hashlib.sha256(rows.encode()).digest()).decode(),
            "iv": base64.b64encode(list_iv).decode(),
        }).encode(),
        "kek_0": public.encrypt(list_key, asym_padding.PKCS1v15()),  # type: ignore[union-attr,call-arg]
    }
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return gzip.compress(buf.getvalue())


REVIEW = {"creation_time": 4_000_000_000, "manifest": {"files": [
    {"name": "kek_0", "type": "edek_list_kek", "edek_list_kek": {"association_id": APP_ID}},
    {"name": "img_0", "type": "image", "image": {"class_label": "shoes", "image_id": "i0"}},
]}}


class TestFetch:
    def _client(self, bundle: bytes, *, url: Any = "set", review_error: Exception | None = None) -> Any:
        client = SimpleNamespace()
        client.get_mission_image_review = AsyncMock(
            side_effect=review_error,
            return_value=MissionImageReview.from_json(REVIEW, 7),
        )
        client.get_mission_images_url = AsyncMock(return_value=(
            SignedUrl("https://bucket.example.invalid/x?X-Amz-Signature=deadbeef")
            if url == "set" else url))
        client.download_mission_images = AsyncMock(return_value=bundle)
        return client

    def _run(self, tmp_path: Path, client: Any, key: oi.DeviceKey, **kw: Any) -> dict[str, Any]:
        tool.save_registration(tmp_path / "key.json", _registration(key))
        login = AsyncMock(return_value=_account(client=client))
        with patch.object(tool.CloudAccount, "login", login):
            result = asyncio.run(tool.fetch(
                "user@example.com", "pw", "DE", tmp_path / "key.json", 7, **kw))
        assert login.await_args.kwargs["app_id"] == APP_ID
        return result

    def test_decrypts_and_reports_without_ids(self, tmp_path: Path) -> None:
        key = oi.DeviceKey.generate()
        result = self._run(tmp_path, self._client(_bundle(key)), key, save_dir=tmp_path / "out")

        assert result["review"] == {
            "status": "ready_for_review", "images": 1, "class_labels": ["shoes"],
            "file_types": {"edek_list_kek": 1, "image": 1}, "key_holders": 1,
            "this_app_id_holds_a_key": True,
        }
        assert result["decrypted"] == [{"class_label": "shoes", "media_type": "image/jpeg",
                                        "bytes": len(_JPEG)}]
        assert result["left_out"] == 0
        assert (tmp_path / "out" / "mission7_0.jpg").read_bytes() == _JPEG
        text = json.dumps(result)
        assert BLID not in text and APP_ID not in text and "deadbeef" not in text

    def test_what_stops_on_the_way_is_reported(self, tmp_path: Path) -> None:
        key = oi.DeviceKey.generate()
        assert self._run(tmp_path, self._client(b"", url=None), key)["bundle"] == "none (404)"
        refused = self._client(b"", review_error=RestClientError("HTTP 403", 403, "{}"))
        assert self._run(tmp_path, refused, key)["review"]["status"] == 403
        other = oi.DeviceKey.generate()
        failed = self._run(tmp_path, self._client(_bundle(other)), key)
        assert "error" in failed["decrypted"]
        broken = self._client(b"")
        broken.download_mission_images = AsyncMock(side_effect=RestClientError("HTTP 403", 403, ""))
        assert self._run(tmp_path, broken, key)["bundle"]["status"] == 403


class _Message:
    def __init__(self, payload: Any) -> None:
        self.payload = payload


class _Messages:
    def __init__(self, payloads: list[Any], hang: bool = False) -> None:
        self._payloads = payloads
        self._hang = hang

    def __aiter__(self) -> _Messages:
        return self

    async def __anext__(self) -> _Message:
        if self._payloads:
            return _Message(self._payloads.pop(0))
        if self._hang:
            await asyncio.sleep(10)
        raise StopAsyncIteration


class _Client:
    def __init__(self, payloads: list[Any], hang: bool = False) -> None:
        self.messages = _Messages(payloads, hang)
        self.published: list[tuple[str, str]] = []
        self.subscribed: list[str] = []

    async def publish(self, topic: str, payload: str) -> None:
        self.published.append((topic, payload))

    async def subscribe(self, topic: str) -> None:
        self.subscribed.append(topic)


def _state(**reported: Any) -> bytes:
    return json.dumps({"state": {"reported": reported}}).encode()


class TestLocalRobot:
    def test_cloud_env_and_epoch_from_the_reported_state(self) -> None:
        client = _Client([b"not json", _state(cloudEnv="prod"), _state(epochseedencr="ENC")])
        robot = tool._MqttRobot(client)  # type: ignore[arg-type]

        async def run() -> tuple[str | None, str]:
            return await robot.cloud_env(), await robot.epoch({"getEpoch": {}})

        assert asyncio.run(run()) == ("prod", "ENC")
        assert client.published == [("delta", json.dumps({"getEpoch": {}}))]

    def test_a_silent_robot(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(tool, "LOCAL_TIMEOUT", 0.05)
        client = _Client([], hang=True)
        robot = tool._MqttRobot(client)  # type: ignore[arg-type]
        assert asyncio.run(robot.cloud_env()) is None
        with pytest.raises(SystemExit, match="getEpoch"):
            asyncio.run(robot.epoch({"getEpoch": {}}))
        assert client.published == [("delta", json.dumps({"getEpoch": {}}))]

    def test_connects_like_roombapy(self) -> None:
        seen: dict[str, Any] = {}
        fake = _Client([])

        @contextlib.asynccontextmanager
        async def client(host: str, **kwargs: Any) -> Any:
            seen.update(host=host, **kwargs)
            yield fake

        async def run() -> None:
            async with tool.local_robot("192.0.2.10", BLID, "PW") as robot:
                assert isinstance(robot, tool._MqttRobot)

        with patch.object(tool.aiomqtt, "Client", client):
            asyncio.run(run())
        assert seen["host"] == "192.0.2.10" and seen["port"] == 8883
        assert (seen["username"], seen["password"], seen["identifier"]) == (BLID, "PW", BLID)
        assert seen["tls_context"].verify_mode.name == "CERT_NONE"
        assert fake.subscribed == ["#"]


    def test_a_robot_that_refuses_says_why(self) -> None:
        """It takes one local client; Home Assistant usually holds it."""
        @contextlib.asynccontextmanager
        async def client(host: str, **kwargs: Any) -> Any:
            raise tool.aiomqtt.MqttError("Connection refused")
            yield  # pragma: no cover

        async def run() -> None:
            async with tool.local_robot("192.0.2.10", BLID, "PW"):
                pass  # pragma: no cover

        with patch.object(tool.aiomqtt, "Client", client), \
                pytest.raises(SystemExit, match="one local connection at a time"):
            asyncio.run(run())


class TestCommandLine:
    def test_a_missing_blid_is_named_before_the_password(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("ROOMBAPY_PRIME_BLID", raising=False)
        monkeypatch.setattr("sys.argv", ["prog", "register", "--host", "192.0.2.10", "--key-file", "k.json"])
        monkeypatch.setattr(tool, "resolve_credentials", lambda _args: pytest.fail("asked for the password"))
        with pytest.raises(SystemExit):
            tool.main()

    def test_register_asks_first(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("builtins.input", lambda: "no")
        with pytest.raises(SystemExit, match="Nothing registered"):
            tool._confirm(False)
        monkeypatch.setattr("builtins.input", lambda: "register")
        tool._confirm(False)
        tool._confirm(True)

    @pytest.mark.parametrize("argv", [
        ["register", "--blid", BLID, "--host", "192.0.2.10", "--key-file", "k.json", "--yes"],
        ["fetch", "--key-file", "k.json", "--mission", "7"],
    ])
    def test_main_runs_the_command_and_prints(
        self, argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    ) -> None:
        def run_and_keep(job: Any) -> tuple[int, dict[str, Any]]:
            job.close()
            return 0, {"ok": argv[0]}

        monkeypatch.setattr("sys.argv", ["prog", *argv])
        monkeypatch.setenv("ROOMBAPY_PRIME_USERNAME", "user@example.com")
        monkeypatch.setenv("ROOMBAPY_PRIME_PASSWORD", "pw")
        monkeypatch.setattr(tool, "run_and_keep", run_and_keep)
        with pytest.raises(SystemExit) as exit_info:
            tool.main()
        assert exit_info.value.code == 0
        assert json.loads(capsys.readouterr().out) == {"ok": argv[0]}
