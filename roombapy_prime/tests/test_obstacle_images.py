"""obstacle_images: the app key registration and the image decryption (1.0).

Built from the Classic app 7.18.0. The names in the requests, the epoch
of an app certificate, the form of the answer and the names in
`edek_list` are what @BookCatKid saw on a j7 (#145); no recording of it is
here, so every body and bundle in this file is SYNTHETIC.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import io
import json
import os
import tarfile
from typing import Any

import pytest
from cryptography.hazmat.primitives import hashes, padding, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from roombapy_prime import obstacle_images as oi
from roombapy_prime.auth import GigyaSession, LoginResult, RobotLoginEntry
from roombapy_prime.errors import CloudError, CloudErrorReason, InvalidArgumentError
from roombapy_prime.models import MissionImageReview
from roombapy_prime.rest_client import RestHTTPError

GIGYA = GigyaSession(uid="UID-1", signature="GSIG", timestamp="1234567890", data_center="eu1.gigya.com")
APP_ID = "roombapy-prime-test"
BLID = "0123456789ABCDEF"


@pytest.fixture(scope="module")
def key() -> oi.DeviceKey:
    return oi.DeviceKey.generate()


def _public(key: oi.DeviceKey) -> Any:
    return serialization.load_der_public_key(base64.b64decode(key.public_key_base64()))


def _verify(key: oi.DeviceKey, signature: str, text: str) -> None:
    public = _public(key)
    public.verify(  # type: ignore[union-attr,call-arg]
        base64.b64decode("".join(signature.split())), text.encode(),
        asym_padding.PKCS1v15(), hashes.SHA256(),  # type: ignore[arg-type]
    )


def _ecb(secret: bytes, plain: bytes) -> str:
    enc = Cipher(algorithms.AES(secret), modes.ECB()).encryptor()
    return base64.b64encode(enc.update(plain) + enc.finalize()).decode()


def _cbc(key: bytes, iv: bytes, plain: bytes) -> bytes:
    padder = padding.PKCS7(128).padder()
    data = padder.update(plain) + padder.finalize()
    enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return enc.update(data) + enc.finalize()


def _rsa(key: oi.DeviceKey, plain: bytes) -> bytes:
    return _public(key).encrypt(plain, asym_padding.PKCS1v15())  # type: ignore[union-attr,call-arg]


def _digest(data: bytes) -> str:
    return base64.b64encode(hashlib.sha256(data).digest()).decode()


class TestDeviceKey:
    def test_signature_is_sha256_with_rsa_over_the_text(self, key: oi.DeviceKey) -> None:
        signature = key.sign("appIdAuserIdB")
        assert "\n" not in signature
        _verify(key, signature, "appIdAuserIdB")

    def test_the_public_key_is_base64_spki_without_line_breaks_or_pem_frame(
        self, key: oi.DeviceKey,
    ) -> None:
        text = key.public_key_base64()
        assert "BEGIN" not in text and "\n" not in text
        assert _public(key).key_size == 2048

    def test_pem_round_trip_with_and_without_a_password(self, key: oi.DeviceKey) -> None:
        plain = oi.DeviceKey.from_pem(key.to_pem())
        assert plain.public_key_base64() == key.public_key_base64()
        locked = key.to_pem(b"secret")
        assert b"ENCRYPTED" in locked
        assert oi.DeviceKey.from_pem(locked, b"secret").public_key_base64() == key.public_key_base64()

    def test_repr_shows_nothing(self, key: oi.DeviceKey) -> None:
        assert repr(key) == "DeviceKey(<private>)"

    def test_a_non_rsa_key_is_refused(self) -> None:
        pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        with pytest.raises(InvalidArgumentError):
            oi.DeviceKey.from_pem(pem)

    def test_a_key_for_another_device_does_not_read_the_bundle(self, key: oi.DeviceKey) -> None:
        """OpenSSL 3.2+ answers a PKCS#1 v1.5 decryption with the wrong key
        with random bytes rather than an error (implicit rejection), so
        the refusal comes from what follows, not from decrypt()."""
        other = oi.DeviceKey.generate()
        files, _ = _bundle(other)
        with pytest.raises(oi.ImageBundleError):
            oi.decrypt_mission_images(
                files, MissionImageReview.from_json(REVIEW_JSON), key, APP_ID
            )


class TestEpoch:
    def test_the_request_carries_the_key_in_base64(self) -> None:
        secret = bytes(range(32))
        assert oi.epoch_request(secret) == {
            "getEpoch": {"params": {"key": base64.b64encode(secret).decode()}},
        }
        with pytest.raises(InvalidArgumentError):
            oi.epoch_request(b"short")

    def test_the_answer_decrypts_with_ecb_and_no_iv(self) -> None:
        secret, epoch = os.urandom(32), os.urandom(32)
        answer = _ecb(secret, epoch)
        assert oi.decrypt_epoch(secret, answer) == base64.b64encode(epoch).decode()
        assert "\n" not in oi.decrypt_epoch(secret, _ecb(secret, bytes(64)))  # 88 characters

    def test_an_answer_that_is_not_whole_blocks_is_refused(self) -> None:
        with pytest.raises(InvalidArgumentError):
            oi.decrypt_epoch(bytes(32), base64.b64encode(b"abc").decode())


class TestRequests:
    def test_the_signed_string_runs_names_and_values_together(self) -> None:
        pairs = [("appId", "A"), ("userId", "U"), ("epoch", "E")]
        assert oi.signed_string(pairs, ["appId", "userId", "epoch"]) == "appIdAuserIdUepochE"
        with pytest.raises(InvalidArgumentError):
            oi.signed_string(pairs, ["key"])

    def test_create_app_certificate_body(self, key: oi.DeviceKey) -> None:
        body = oi.app_certificate_request(APP_ID, GIGYA, key, "prod")

        assert list(body) == ["certification", "cloudEnv", "gigya"]
        cert = body["certification"]
        assert list(cert) == [
            "parameters", "algInfo", "signedParameters", "signature", "replyKeys",
        ]
        assert [p["token"] for p in cert["parameters"]] == ["appId", "userId", "epoch", "key"]
        assert cert["signedParameters"] == ["appId", "userId", "epoch", "key"]
        assert cert["replyKeys"] == ["userId", "appId"]
        assert cert["algInfo"] == "MA0GCSqGSIb3DQEBCwUA"
        assert body["cloudEnv"] == "prod"
        assert body["gigya"] == {
            "uid": "UID-1", "signature": "GSIG", "timestamp": "1234567890",
            "dc": "eu1.gigya.com",
        }
        _verify(key, cert["signature"],
                f"appId{APP_ID}userIdUID-1epoch1key{key.public_key_base64()}")

    def test_associate_user_to_robot_body(self, key: oi.DeviceKey) -> None:
        body = oi.robot_association_request(BLID, GIGYA, "EPOCH", key, "CERT", "prod")
        cert = body["certification"]

        assert [(p["token"], p["value"]) for p in cert["parameters"]] == [
            ("robotId", BLID), ("userId", "UID-1"), ("epoch", "EPOCH"),
        ]
        assert cert["replyKeys"] == ["robotId", "userId"]
        assert list(cert)[-1] == "certificate" and cert["certificate"] == "CERT"
        _verify(key, cert["signature"], f"robotId{BLID}userIdUID-1epochEPOCH")

    def test_the_certificate_is_read_from_the_reply(self) -> None:
        assert oi.certificate_from_reply({"certification": "PEM"}) == "PEM"
        for bad in ({}, {"certification": {}}, [], {"certification": ""}):
            with pytest.raises(CloudError):
                oi.certificate_from_reply(bad)


class _Resp:
    def __init__(self, status: int, body: Any) -> None:
        self.status = status
        self._text = body if isinstance(body, str) else json.dumps(body)
        self.headers: dict[str, str] = {}

    async def text(self) -> str:
        return self._text

    async def __aenter__(self) -> _Resp:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


class _Session:
    def __init__(self, *responses: _Resp) -> None:
        self.responses = list(responses)
        self.posts: list[tuple[str, dict[str, Any], dict[str, str]]] = []

    def post(self, url: str, data: str, headers: dict[str, str], allow_redirects: bool = True) -> _Resp:
        assert not allow_redirects, "the login signature goes to one host only"
        self.posts.append((url, json.loads(data), headers))
        return self.responses.pop(0)


def _login(*, user_cert: Any = False, **deployment: Any) -> LoginResult:
    return LoginResult(
        mqtt_endpoint="", http_base="", http_base_auth="", credentials=None,  # type: ignore[arg-type]
        robots={BLID: RobotLoginEntry(robot_id=BLID, user_cert=user_cert)},
        connection_tokens=[], raw={},
        deployment={"httpProdSecBaseAuth": "https://cert.example.invalid/", **deployment},
        gigya=GIGYA,
    )


class TestRegisterDevice:
    @pytest.mark.asyncio
    async def test_epoch_then_app_certificate_then_robot(self, key: oi.DeviceKey) -> None:
        epoch = os.urandom(32)
        sent: list[dict[str, Any]] = []

        async def fetch_epoch(message: dict[str, Any]) -> str:
            sent.append(message)
            secret = base64.b64decode(message["getEpoch"]["params"]["key"])
            return _ecb(secret, epoch)

        session = _Session(
            _Resp(200, {"certification": "APP-CERT"}),
            _Resp(200, {"certification": "REG-CERT"}),
        )
        registration = await oi.register_device(
            session, _login(), BLID, app_id=APP_ID,  # type: ignore[arg-type]
            fetch_epoch=fetch_epoch, cloud_env="prod", key=key,
        )

        assert len(sent) == 1
        assert [p[0] for p in session.posts] == [
            "https://cert.example.invalid/CreateAppCertificate",
            "https://cert.example.invalid/AssociateUserToRobot",
        ]
        assert all(p[2] == {"Content-Type": "application/json"} for p in session.posts)
        assert session.posts[1][1]["certification"]["certificate"] == "APP-CERT"
        assert registration.app_certificate == "APP-CERT"
        assert registration.registration_certificate == "REG-CERT"
        # What reaches the service and the registration (mutmut): the
        # environment in both bodies, the app id in the first, the robot
        # in the second, and the registration's own ids.
        assert [p[1]["cloudEnv"] for p in session.posts] == ["prod", "prod"]
        first = {p["token"]: p["value"] for p in session.posts[0][1]["certification"]["parameters"]}
        second = {p["token"]: p["value"] for p in session.posts[1][1]["certification"]["parameters"]}
        assert first["appId"] == APP_ID and second["robotId"] == BLID
        assert (first["epoch"], second["epoch"]) == ("1", base64.b64encode(epoch).decode())
        assert (registration.app_id, registration.blid) == (APP_ID, BLID)
        assert registration.key().public_key_base64() == key.public_key_base64()
        assert "CERT" not in repr(registration) and BLID not in repr(registration)

    @pytest.mark.asyncio
    async def test_a_registered_robot_needs_the_app_certificate_only(self, key: oi.DeviceKey) -> None:
        """j7, #145: with `user_cert` true the app asks the robot for nothing."""
        async def never(message: dict[str, Any]) -> str:
            raise AssertionError("the robot is not asked")

        for fetch_epoch in (never, None):
            session = _Session(_Resp(200, {"certification": "APP-CERT"}))
            registration = await oi.register_device(
                session, _login(user_cert=True), BLID, app_id=APP_ID,  # type: ignore[arg-type]
                fetch_epoch=fetch_epoch, cloud_env="prod", key=key,
            )
            assert [p[0] for p in session.posts] == ["https://cert.example.invalid/CreateAppCertificate"]
            assert registration.app_certificate == "APP-CERT"
            assert registration.registration_certificate is None

    @pytest.mark.asyncio
    async def test_without_the_epoch_an_unregistered_robot_writes_nothing(self, key: oi.DeviceKey) -> None:
        session = _Session()
        with pytest.raises(InvalidArgumentError, match="fetch_epoch"):
            await oi.register_device(
                session, _login(), BLID, app_id=APP_ID, cloud_env="prod", key=key,  # type: ignore[arg-type]
            )
        assert session.posts == []

    @pytest.mark.asyncio
    async def test_a_refusal_raises_and_stops(self, key: oi.DeviceKey) -> None:
        async def fetch_epoch(message: dict[str, Any]) -> str:
            secret = base64.b64decode(message["getEpoch"]["params"]["key"])
            return _ecb(secret, bytes(32))

        session = _Session(_Resp(400, {"message": "bad signature"}))
        with pytest.raises(RestHTTPError) as err:
            await oi.register_device(
                session, _login(), BLID, app_id=APP_ID,  # type: ignore[arg-type]
                fetch_epoch=fetch_epoch, cloud_env="prod", key=key,
            )
        assert err.value.status == 400 and len(session.posts) == 1

    @pytest.mark.asyncio
    async def test_no_json_answer_is_an_error(self, key: oi.DeviceKey) -> None:
        async def fetch_epoch(message: dict[str, Any]) -> str:
            secret = base64.b64decode(message["getEpoch"]["params"]["key"])
            return _ecb(secret, bytes(32))

        with pytest.raises(CloudError, match="no JSON"):
            await oi.register_device(
                _Session(_Resp(200, "<html>")), _login(), BLID,  # type: ignore[arg-type]
                app_id=APP_ID, fetch_epoch=fetch_epoch, cloud_env="prod", key=key,
            )

    @pytest.mark.asyncio
    async def test_it_needs_the_gigya_session_and_the_certificate_host(self) -> None:
        async def never(message: dict[str, Any]) -> str:
            raise AssertionError("no epoch without the prerequisites")

        no_gigya = LoginResult(
            mqtt_endpoint="", http_base="", http_base_auth="", credentials=None,  # type: ignore[arg-type]
            robots={}, connection_tokens=[], raw={},
        )
        with pytest.raises(InvalidArgumentError):
            await oi.register_device(_Session(), no_gigya, BLID, app_id=APP_ID,  # type: ignore[arg-type]
                                     fetch_epoch=never, cloud_env="prod")
        with pytest.raises(CloudError, match="httpProdSecBaseAuth"):
            await oi.register_device(_Session(), _login(httpProdSecBaseAuth=""), BLID,  # type: ignore[arg-type]
                                     app_id=APP_ID, fetch_epoch=never, cloud_env="prod")


def _tar(files: dict[str, bytes], *, gz: bool = False, with_dir: bool = False) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz" if gz else "w") as archive:
        if with_dir:
            info = tarfile.TarInfo("sub")
            info.type = tarfile.DIRTYPE
            archive.addfile(info)
        for name, data in files.items():
            info = tarfile.TarInfo(f"mission/{name}")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class TestBundle:
    def test_the_download_is_gunzipped_then_read_as_a_tar(self) -> None:
        download = gzip.compress(_tar({"a": b"1", "b": b"22"}, with_dir=True))
        assert oi.read_bundle(download) == {"a": b"1", "b": b"22"}

    def test_a_plain_tar_and_a_tar_holding_package_tar(self) -> None:
        assert oi.read_bundle(_tar({"a": b"1"})) == {"a": b"1"}
        outer = gzip.compress(_tar({"package.tar": _tar({"a": b"1", "b": b"2"})}))
        assert oi.read_bundle(outer) == {"a": b"1", "b": b"2"}

    def test_broken_gzip_is_refused(self) -> None:
        whole = gzip.compress(_tar({"a": b"1"}))
        with pytest.raises(oi.ImageBundleError, match="cut short"):
            oi.read_bundle(whole[:20])
        with pytest.raises(oi.ImageBundleError, match="not valid gzip"):
            oi.read_bundle(b"\x1f\x8b" + bytes(30))

    def test_gzip_that_inflates_past_the_limit_is_refused(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(oi, "MAX_BUNDLE_BYTES", 1000)
        with pytest.raises(oi.ImageBundleError, match="64 MiB"):
            oi.read_bundle(gzip.compress(bytes(5000)))

    def test_a_second_compression_does_not_get_past_the_limit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import bz2

        monkeypatch.setattr(oi, "MAX_BUNDLE_BYTES", 1000)
        for packed in (bz2.compress(bytes(5000)), gzip.compress(gzip.compress(bytes(5000)))):
            with pytest.raises(oi.ImageBundleError, match="unpacks to more"):
                oi.read_bundle(packed)

    def test_not_a_tar_and_too_large_are_refused(self, monkeypatch: pytest.MonkeyPatch) -> None:
        with pytest.raises(oi.ImageBundleError):
            oi.read_bundle(b"not a tar")
        monkeypatch.setattr(oi, "MAX_BUNDLE_FILES", 1)
        with pytest.raises(oi.ImageBundleError, match="more than 1 files"):
            oi.read_bundle(_tar({"a": b"1", "b": b"2"}))
        monkeypatch.setattr(oi, "MAX_BUNDLE_FILES", 256)
        monkeypatch.setattr(oi, "MAX_BUNDLE_BYTES", 2)
        with pytest.raises(oi.ImageBundleError, match="64 MiB"):
            oi.read_bundle(_tar({"a": b"123"}))

    def test_aes_cbc_checks_lengths_padding_and_hash(self) -> None:
        k, iv = os.urandom(32), os.urandom(16)
        data = _cbc(k, iv, b"plain")
        assert oi.aes_cbc_decrypt(k, iv, data, _digest(b"plain")) == b"plain"
        with pytest.raises(oi.ImageBundleError, match="hash"):
            oi.aes_cbc_decrypt(k, iv, data, _digest(b"other"))
        with pytest.raises(oi.ImageBundleError, match="Key"):
            oi.aes_cbc_decrypt(k[:16], iv, data)
        with pytest.raises(oi.ImageBundleError, match="whole AES blocks"):
            oi.aes_cbc_decrypt(k, iv, b"123")
        # A block that ends in 0 has no valid padding. A random wrong key would give
        # a valid one by chance, once in 256 times.
        with pytest.raises(oi.ImageBundleError, match="padding"):
            oi.aes_cbc_decrypt(k, iv, _cbc(k, iv, bytes(16))[:16])


_JPEG = b"\xff\xd8\xff\xe0" + b"jpeg body"
_PNG = b"\x89PNG\r\n\x1a\n" + b"png body"

#: The KEK file is named in the manifest, not after the app id.
KEK_FILE = "edek_list_kek_3"

REVIEW_JSON = {
    "creation_time": 1,
    "manifest": {"files": [
        {"name": "edek_list", "type": "edek_list"},
        {"name": "edek_list_kek_0", "type": "edek_list_kek",
         "edek_list_kek": {"association_id": "ANDROID-00000000-0000-0000-0000-000000000001"}},
        {"name": KEK_FILE, "type": "edek_list_kek", "edek_list_kek": {"association_id": APP_ID}},
        {"name": "img_0", "type": "image", "image": {"image_id": "i0", "class_label": "shoes"}},
        {"name": "img_1", "type": "image", "image": {"image_id": "i1", "class_label": "cables"}},
    ]},
}


def _bundle(
    key: oi.DeviceKey, *, kek: bytes | None = None, entries: Any = None,
    names: tuple[str, str, str] = ("edek_list", "edek_list_hash", "edek_list_iv"),
    edit: Any = None,
) -> tuple[dict[str, bytes], list[dict[str, str]]]:
    """A bundle laid out as the APK reads it: the KEK file raw RSA, the
    `edek_list` file JSON with the encrypted list, its hash and IV, the
    DEK entries by `image_id` (here in reverse order), bare images."""
    list_key, list_iv = os.urandom(32), os.urandom(16)
    files: dict[str, bytes] = {}
    rows = []
    for name, image_id, plain in (("img_0", "i0", _JPEG), ("img_1", "i1", _PNG)):
        dek, iv = os.urandom(32), os.urandom(16)
        files[name] = _cbc(dek, iv, plain)
        rows.append({"dek": base64.b64encode(dek).decode(), "dek_iv": base64.b64encode(iv).decode(),
                     "image_id": image_id, "image_hash": _digest(plain)})
    rows.reverse()
    if edit is not None:
        rows = edit(rows)
    listing = json.dumps(entries if entries is not None else rows).encode()
    data_name, hash_name, iv_name = names
    files["edek_list"] = json.dumps({
        data_name: base64.b64encode(_cbc(list_key, list_iv, listing)).decode(),
        hash_name: _digest(listing),
        iv_name: base64.b64encode(list_iv).decode(),
    }).encode()
    files[KEK_FILE] = _rsa(key, list_key if kek is None else kek)
    return files, rows


def _decrypt(files: dict[str, bytes], key: oi.DeviceKey, review: Any = None) -> list[oi.DecryptedImage]:
    return oi.decrypt_mission_images(
        files, MissionImageReview.from_json(review or REVIEW_JSON, 1), key, APP_ID
    )


class TestDecryptMissionImages:
    def test_the_whole_chain(self, key: oi.DeviceKey) -> None:
        """The KEK is the list's AES key itself; IV and hash come from the
        edek_list file; entries go to images by image_id, not by order."""
        files, _ = _bundle(key)

        images = _decrypt(files, key)

        assert [(i.image.class_label, i.media_type, i.data) for i in images] == [
            ("shoes", "image/jpeg", _JPEG), ("cables", "image/png", _PNG),
        ]
        assert "jpeg body" not in repr(images[0])

    def test_unknown_field_names_are_told_apart_by_size(self, key: oi.DeviceKey) -> None:
        files, _ = _bundle(key, names=("a", "b", "c"))
        assert [i.data for i in _decrypt(files, key)] == [_JPEG, _PNG]

    def test_the_manifest_in_the_bundle_comes_first(self, key: oi.DeviceKey) -> None:
        files, _ = _bundle(key)
        files["other_kek"] = files.pop(KEK_FILE)
        manifest = json.loads(json.dumps(REVIEW_JSON["manifest"]))
        manifest["files"][2]["name"] = "other_kek"
        files["manifest.json"] = json.dumps(manifest).encode()
        assert len(_decrypt(files, key)) == 2
        files["manifest.json"] = b"not json"
        with pytest.raises(oi.ImageBundleError, match="no image key"):
            _decrypt(files, key)

    def test_a_list_under_a_key_and_iv_hash_from_the_manifest_entry(
        self, key: oi.DeviceKey,
    ) -> None:
        files, rows = _bundle(key, entries=None)
        plain = json.dumps({"images": rows}).encode()
        list_key, list_iv = os.urandom(32), os.urandom(16)
        files[KEK_FILE] = _rsa(key, list_key)
        files["edek_list"] = json.dumps(
            {"encryptedData": base64.b64encode(_cbc(list_key, list_iv, plain)).decode()}
        ).encode()
        review = json.loads(json.dumps(REVIEW_JSON))
        review["manifest"]["files"][0]["edek_list"] = {
            "iv": base64.b64encode(list_iv).decode(), "hash": _digest(plain),
        }
        assert len(_decrypt(files, key, review)) == 2

    def test_a_bundle_without_a_manifest_entry_falls_back_to_the_app_id(
        self, key: oi.DeviceKey,
    ) -> None:
        files, _ = _bundle(key)
        files[APP_ID] = files.pop(KEK_FILE)
        review = json.loads(json.dumps(REVIEW_JSON))
        del review["manifest"]["files"][2]
        assert len(_decrypt(files, key, review)) == 2

    def test_what_cannot_be_read_says_what_it_found(self, key: oi.DeviceKey) -> None:
        review = MissionImageReview.from_json(REVIEW_JSON)
        files, _ = _bundle(key)

        with pytest.raises(oi.ImageBundleError, match="no image key for this app id"):
            oi.decrypt_mission_images(files, review, key, "another-app")
        with pytest.raises(oi.ImageBundleError, match="not encrypted for this device key"):
            _decrypt(_bundle(key, kek=bytes(48))[0], key)
        no_list = dict(files)
        del no_list["edek_list"]
        with pytest.raises(oi.ImageBundleError, match="no edek_list"):
            _decrypt(no_list, key)
        with pytest.raises(oi.ImageBundleError, match="no image_id/dek/dek_iv"):
            _decrypt(_bundle(key, entries=[{"dek": "x"}])[0], key)
        with pytest.raises(oi.ImageBundleError, match="Unknown edek_list layout: a int"):
            _decrypt(_bundle(key, entries=5)[0], key)

    def test_an_edek_list_file_it_cannot_place_names_its_keys(self, key: oi.DeviceKey) -> None:
        files, _ = _bundle(key)
        files["edek_list"] = json.dumps({"p": "AAAA", "q": 1}).encode()
        with pytest.raises(oi.ImageBundleError, match=r"keys \['p', 'q'\]"):
            _decrypt(files, key)
        files["edek_list"] = b"\x00binary"
        with pytest.raises(oi.ImageBundleError, match="edek_list file is not JSON"):
            _decrypt(files, key)
        files["edek_list"] = b"[]"
        with pytest.raises(oi.ImageBundleError, match="JSON list, not an object"):
            _decrypt(files, key)

    def test_a_list_that_is_not_json_is_refused(self, key: oi.DeviceKey) -> None:
        files, _ = _bundle(key)
        list_key, list_iv = os.urandom(32), os.urandom(16)
        files[KEK_FILE] = _rsa(key, list_key)
        files["edek_list"] = json.dumps({
            "encrypted_data": base64.b64encode(_cbc(list_key, list_iv, b"not json")).decode(),
            "hash": _digest(b"not json"), "iv": base64.b64encode(list_iv).decode(),
        }).encode()
        with pytest.raises(oi.ImageBundleError, match="not JSON after decryption"):
            _decrypt(files, key)

    def test_an_image_without_a_file_or_an_entry_is_left_out(self, key: oi.DeviceKey) -> None:
        files, _ = _bundle(key)
        del files["img_1"]
        assert [i.image.class_label for i in _decrypt(files, key)] == ["shoes"]
        files, rows = _bundle(key, entries=[])
        assert _decrypt(files, key) == []


# --- The bundle's limits, at their boundaries --------------------------------
#
# A downloaded bundle is unpacked in memory: the limits are what stops a
# compression bomb. mutmut found the sum over members and both
# boundaries unpinned; the limit is lowered here so a test need not
# allocate 64 MiB.

def _members_tar(*members: tuple[str, bytes], directory: str | None = None) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        if directory:
            info = tarfile.TarInfo(directory)
            info.type = tarfile.DIRTYPE
            archive.addfile(info)
        for name, body in members:
            info = tarfile.TarInfo(name)
            info.size = len(body)
            archive.addfile(info, io.BytesIO(body))
    return buffer.getvalue()


class TestTheBundleLimits:
    def test_the_members_count_together(self, monkeypatch) -> None:
        monkeypatch.setattr(oi, "MAX_BUNDLE_BYTES", 1000)
        assert len(oi._read_tar(_members_tar(("a", b"x" * 500), ("b", b"y" * 500)))) == 2
        with pytest.raises(oi.ImageBundleError, match="more than 64 MiB"):
            oi._read_tar(_members_tar(("a", b"x" * 600), ("b", b"y" * 401)))

    def test_a_directory_is_skipped_and_the_rest_read(self) -> None:
        files = oi._read_tar(_members_tar(("d/a.jpg", b"1"), ("d/b.jpg", b"2"), directory="d"))
        assert files == {"a.jpg": b"1", "b.jpg": b"2"}

    def test_bytes_that_are_no_tar_say_how_many(self) -> None:
        with pytest.raises(oi.ImageBundleError):
            oi._read_tar(b"hello")

    def test_gunzip_up_to_the_limit_and_not_one_byte_more(self, monkeypatch) -> None:
        monkeypatch.setattr(oi, "MAX_BUNDLE_BYTES", 1000)
        assert oi._gunzip(gzip.compress(b"z" * 1000)) == b"z" * 1000
        with pytest.raises(oi.ImageBundleError, match="more than 64 MiB"):
            oi._gunzip(gzip.compress(b"z" * 1001))

    def test_gunzip_reads_gzip_only(self) -> None:
        import zlib

        with pytest.raises(oi.ImageBundleError, match="not valid gzip"):
            oi._gunzip(zlib.compress(b"raw zlib, no gzip header"))


@pytest.mark.parametrize(("data", "media"), [
    (b"\xff\xd8\xff\xe0rest", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\nrest", "image/png"),
    (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "image/webp"),
    (b"RIFF\x00\x00\x00\x00WAVEfmt ", None),
    (b"RIFX\x00\x00\x00\x00WEBPVP8 ", None),
    (b"RIFF\x00\x00\x00\x00XWEBP", None),
    (b"\x00\x00\x00\x00", None),
])
def test_an_images_type_by_its_first_bytes(data, media) -> None:
    assert oi._media_type(data) == media


@pytest.mark.parametrize(("text", "decoded"), [("QUJD", b"ABC"), ("QU\nJD ", b"ABC"), (b"QUJD", b"ABC")])
def test_base64_with_whitespace(text, decoded) -> None:
    assert oi._b64decode(text) == decoded


@pytest.mark.parametrize("text", ["QUJD!", "Q-JD", "QUJ"])
def test_base64_that_is_not_strictly_base64_raises(text) -> None:
    with pytest.raises(ValueError):
        oi._b64decode(text)


@pytest.mark.parametrize(("answer", "keys"), [
    ({"other": 1, "certification": {}}, "['certification', 'other']"),
    ({"certification": ""}, "['certification']"),
    ({"certification": 5}, "['certification']"),
    (["x"], "list"),
])
def test_a_certificate_answer_without_one_names_what_came(answer, keys) -> None:
    from roombapy_prime.errors import CloudErrorReason

    with pytest.raises(CloudError) as caught:
        oi.certificate_from_reply(answer)
    assert keys in str(caught.value)
    assert caught.value.reason is CloudErrorReason.RESPONSE_MALFORMED


# --- How the edek_list and the manifest are found ----------------------------

def _b64(n: int) -> str:
    return base64.b64encode(bytes(range(n))).decode()


class TestTheEdekListLayouts:
    def test_the_manifest_names_the_file(self) -> None:
        files = {"custom.json": json.dumps({"encrypted_data": _b64(48), "hash": "h", "iv": _b64(16)}).encode()}
        data, iv, digest = oi._edek_list(files, [{"type": "edek_list", "name": "custom.json"}])
        assert (data, iv, digest) == (bytes(range(48)), bytes(range(16)), "h")

    def test_the_manifest_entry_adds_what_the_file_lacks(self) -> None:
        files = {"edek_list": json.dumps({"encrypted_data": _b64(48), "hash": "h"}).encode()}
        entry = {"type": "edek_list", "edek_list": {"iv": _b64(16)}}
        assert oi._edek_list(files, [entry])[1] == bytes(range(16))

    def test_unknown_names_are_told_apart_by_size(self) -> None:
        fields = {"odd": "not base64!", "x": _b64(48), "y": _b64(16), "z": _b64(32), "n": 5}
        files = {"edek_list.json": json.dumps(fields).encode()}
        data, iv, digest = oi._edek_list(files, [])
        assert (data, iv, digest) == (bytes(range(48)), bytes(range(16)), _b64(32))

    @pytest.mark.parametrize("fields", [
        {"x": _b64(32), "y": _b64(16), "z": _b64(32)},      # two of hash size, no list
        {"x": _b64(48), "y": _b64(16)},                       # no hash
        {"encrypted_data": _b64(48), "iv": _b64(16)},         # named, but no hash
        {"x": _b64(48), "w": _b64(64), "y": _b64(16), "z": _b64(32)},  # two lists
    ])
    def test_an_ambiguous_layout_is_an_error(self, fields) -> None:
        files = {"edek_list": json.dumps(fields).encode()}
        with pytest.raises(oi.ImageBundleError, match="^Unknown edek_list layout"):
            oi._edek_list(files, [])

    def test_a_named_part_that_is_no_text_is_not_taken(self) -> None:
        fields = {"encrypted_data": 5, "data": _b64(48), "hash": "h", "iv": _b64(16)}
        files = {"edek_list": json.dumps(fields).encode()}
        assert oi._edek_list(files, [])[0] == bytes(range(48))


class TestTheManifest:
    def _review(self, raw: dict) -> MissionImageReview:
        return MissionImageReview.from_json(raw, 1)

    def test_a_nested_manifest_in_the_bundle(self) -> None:
        files = {"manifest.json": json.dumps({"manifest": {"files": [{"name": "a"}, 3]}}).encode()}
        assert oi._manifest_files(files, self._review({})) == [{"name": "a"}]

    @pytest.mark.parametrize("content", [b"\xff\xfe not utf-8", b"not json", b'{"files": 3}'])
    def test_an_unreadable_bundle_manifest_falls_back_to_the_review(self, content) -> None:
        review = self._review({"manifest": {"files": [{"name": "from review"}]}})
        assert oi._manifest_files({"manifest.json": content}, review) == [{"name": "from review"}]

    def test_no_manifest_anywhere_is_no_files(self) -> None:
        assert oi._manifest_files({}, self._review({})) == []


def test_a_kek_entry_whose_details_are_no_object_goes_by_its_name() -> None:
    files = {"APP": b"kek-by-name", "other": b"x"}
    manifest = [{"type": "edek_list_kek", "edek_list_kek": "not an object", "name": "APP"}]
    assert oi._kek_file(files, manifest, "APP") == b"kek-by-name"


def test_a_generated_device_key_is_rsa_2048(key: oi.DeviceKey) -> None:
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    assert load_pem_private_key(key.to_pem(), password=None).key_size == 2048


def test_a_registration_opens_a_key_saved_with_a_password(key: oi.DeviceKey) -> None:
    registration = oi.DeviceRegistration(
        app_id=APP_ID, blid=BLID, private_key_pem=key.to_pem(b"pw"),
        app_certificate="A", registration_certificate="R",
    )
    assert registration.key(b"pw").public_key_base64() == key.public_key_base64()
    with pytest.raises((TypeError, ValueError)):
        registration.key()


# --- Exactly, a mutmut round ---------------------------------------------------


class TestTheCertificateServiceExactly:
    @pytest.mark.asyncio
    async def test_a_refusal_names_the_call_and_keeps_the_answer_and_its_wait(self) -> None:
        from roombapy_prime.rest.errors import RestRateLimitedError

        busy = _Resp(429, "slow down")
        busy.headers = {"Retry-After": "30"}

        with pytest.raises(RestRateLimitedError) as excinfo:
            await oi._post_cca(_Session(busy), "https://cert.example.invalid/CreateAppCertificate", {}, 5.0)  # type: ignore[arg-type]

        assert str(excinfo.value).startswith("HTTP 429 from CreateAppCertificate")
        assert excinfo.value.raw_response == "slow down"
        assert excinfo.value.retry_after == 30

    @pytest.mark.asyncio
    async def test_an_answer_that_is_not_json_is_malformed(self) -> None:
        with pytest.raises(CloudError) as excinfo:
            await oi._post_cca(_Session(_Resp(200, "<html>")), "https://c.example.invalid/X", {}, 5.0)  # type: ignore[arg-type]

        assert excinfo.value.reason is CloudErrorReason.RESPONSE_MALFORMED

    @pytest.mark.asyncio
    async def test_both_requests_keep_the_callers_timeout(
        self, key: oi.DeviceKey, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        timeouts: list[float | None] = []
        real_send = oi.send

        async def record(*args: Any, timeout: float | None = None, **kwargs: Any) -> Any:
            timeouts.append(timeout)
            return await real_send(*args, timeout=timeout, **kwargs)

        monkeypatch.setattr(oi, "send", record)
        epoch = os.urandom(32)

        async def fetch_epoch(message: dict[str, Any]) -> str:
            return _ecb(base64.b64decode(message["getEpoch"]["params"]["key"]), epoch)

        session = _Session(
            _Resp(200, {"certification": "A"}),
            _Resp(200, {"certification": "R"}),
        )
        await oi.register_device(
            session, _login(), BLID, app_id=APP_ID,  # type: ignore[arg-type]
            fetch_epoch=fetch_epoch, cloud_env="prod", key=key, request_timeout=12.0,
        )

        assert timeouts == [12.0, 12.0]

    @pytest.mark.asyncio
    async def test_what_a_registration_cannot_start_without(self, key: oi.DeviceKey) -> None:
        import dataclasses

        no_gigya = dataclasses.replace(_login(), gigya=None)

        async def never(_m: Any) -> str:
            raise AssertionError

        with pytest.raises(InvalidArgumentError):
            await oi.register_device(  # type: ignore[arg-type]
                _Session(), no_gigya, BLID, app_id=APP_ID, fetch_epoch=never, cloud_env="prod", key=key,
            )
        with pytest.raises(CloudError) as excinfo:
            await oi.register_device(
                _Session(), _login(httpProdSecBaseAuth=""), BLID, app_id=APP_ID,  # type: ignore[arg-type]
                fetch_epoch=never, cloud_env="prod", key=key,
            )
        assert excinfo.value.reason is CloudErrorReason.RESPONSE_MALFORMED


class TestTheImagesExactly:
    def test_an_image_whose_hash_does_not_match_is_refused(self, key: oi.DeviceKey) -> None:
        def wrong_hash(rows: list[dict[str, str]]) -> list[dict[str, str]]:
            rows[0]["image_hash"] = _digest(b"something else")
            return rows

        files, _ = _bundle(key, edit=wrong_hash)

        with pytest.raises(oi.ImageBundleError, match="hash"):
            _decrypt(files, key)

    def test_a_list_whose_hash_does_not_match_is_refused(self, key: oi.DeviceKey) -> None:
        files, _ = _bundle(key)
        listing = json.loads(files["edek_list"])
        listing["edek_list_hash"] = _digest(b"something else")
        files["edek_list"] = json.dumps(listing).encode()

        with pytest.raises(oi.ImageBundleError, match="hash"):
            _decrypt(files, key)

    def test_an_image_without_an_entry_does_not_stop_the_next(self, key: oi.DeviceKey) -> None:
        files, _ = _bundle(key, edit=lambda rows: [r for r in rows if r["image_id"] == "i1"])

        assert [i.image.class_label for i in _decrypt(files, key)] == ["cables"]


class TestTheDekListExactly:
    def test_a_list_wrapped_in_an_object_is_found_among_its_values(self) -> None:
        row = {"image_id": "i", "dek": "d", "dek_iv": "v"}
        assert oi._dek_entries(json.dumps({"n": 1, "rows": [row]}).encode()) == {"i": row}

    def test_an_object_without_a_list_is_an_unknown_layout(self) -> None:
        with pytest.raises(oi.ImageBundleError, match="Unknown edek_list layout"):
            oi._dek_entries(b'{"n": 1}')

    def test_an_entry_needs_all_three_parts_and_the_error_names_what_came(self) -> None:
        with pytest.raises(oi.ImageBundleError) as excinfo:
            oi._dek_entries(json.dumps([{"image_id": "i", "dek": "d"}, {"dek": "d", "dek_iv": "v"}]).encode())

        assert "keys:" in str(excinfo.value)


def _ec_pem() -> bytes:
    return ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


@pytest.mark.parametrize(("call", "kind"), [
    (lambda: oi.DeviceKey.from_pem(_ec_pem()), InvalidArgumentError),
    (lambda: oi.epoch_request(b"short"), InvalidArgumentError),
    (lambda: oi.decrypt_epoch(bytes(32), base64.b64encode(b"abc").decode()), InvalidArgumentError),
    (lambda: oi.signed_string([("a", "1")], ["key"]), InvalidArgumentError),
    (lambda: oi.aes_cbc_decrypt(bytes(32), bytes(16), bytes(16)), oi.ImageBundleError),
], ids=["not-rsa", "epoch-key", "epoch-blocks", "signed-missing", "padding"])
def test_each_refusal_has_its_own_kind(call, kind) -> None:
    """A caller tells a wrong argument from a bundle that cannot be read
    by the exception's type."""
    with pytest.raises(kind) as excinfo:
        call()
    assert type(excinfo.value) is kind
