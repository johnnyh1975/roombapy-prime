"""Registering an app key for obstacle images, and reading the images.

NEW IN 1.0. Classic robots with a camera only (the Classic app 7.18.0;
the Prime app 3.2.0 has no image review). Needs the optional
`cryptography` package: `pip install "roombapy-prime[images]"`.

WHY A KEY. The review's metadata (categories, boxes, rooms, state) is
plain JSON; ClassicRestClient.get_mission_image_review() reads it with
nothing more than the login. The images are not: each is AES-256-CBC
encrypted, the image keys sit in an encrypted list (`edek_list`), and
the key of that list is encrypted with RSA once for every app
installation that registered a public key (`edek_list_kek`, one per
`association_id`). An installation reads only what was encrypted for
its own key. So a program that wants the images registers a key of its
own, as a phone does, and can then read the images of missions after
that -- never the ones encrypted for the phones.

THE REGISTRATION (Classic app 7.18.0, `CloudCertificateManager`,
`CloudCertificateRequestFactory`, `CryptographyHandlerImpl`):

1. `getEpoch` to the robot over its LOCAL connection: the app sends a
   fresh AES-256 key, the robot answers `epochseedencr`, the app
   decrypts it (AES/ECB/NoPadding). This library has no local
   connection, so the caller sends it (see register_device()).
2. `POST {httpProdSecBaseAuth}/CreateAppCertificate`: app id, Gigya
   uid, epoch and the public key, signed with the new private key.
   The answer carries the app certificate.
3. `POST {httpProdSecBaseAuth}/AssociateUserToRobot`: robot id, Gigya
   uid and epoch, with the app certificate, signed again.

Both are plain HTTPS with the Gigya login in the body, not SigV4. Their
body is `CCARequest`; its layout and the signed string are in
build_cca_request(). No app attestation was found in the APK.

THERE IS NO UNREGISTER. The APK has no call that revokes an app
certificate; the app only forgets it locally. A registration stays on
the account like the entry of a phone the app was uninstalled from --
harmless once its private key is gone. Delete the key to end it.

WHAT IS NOT CONFIRMED. Nothing here has run against the live service
yet. Read from the APK and marked as inference where it is one:

- the wire names `token` and `dataCenter`, and that `dataCenter` is the
  discovery's Gigya `datacenter_domain`;
- whether `key` goes with its PEM frame (assumed) or as bare Base64;
- how the epoch is Base64-encoded before it is signed (no line break
  assumed; see decrypt_epoch());
- how the list key (KEK) unwraps to a key and IV for `edek_list`, and
  how `edek_list` lists its entries -- see decrypt_mission_images(),
  which raises ImageBundleError naming what it found rather than
  guessing on.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import tarfile
import types
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import aiohttp

from .auth import DEFAULT_REQUEST_TIMEOUT, GigyaSession, LoginResult
from .errors import CloudError, CloudErrorReason, InvalidArgumentError
from .models.obstacle_review import MissionImageReview, ObstacleImage

if TYPE_CHECKING:
    from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

__all__ = [
    "ALGORITHM_INFO",
    "DecryptedImage",
    "DeviceKey",
    "DeviceRegistration",
    "ImageBundleError",
    "aes_cbc_decrypt",
    "android_base64",
    "app_certificate_request",
    "build_cca_request",
    "certificate_from_reply",
    "decrypt_epoch",
    "decrypt_mission_images",
    "epoch_request",
    "new_epoch_secret",
    "read_bundle",
    "register_device",
    "robot_association_request",
    "signed_string",
]

#: `certification.algorithmInfo`: the DER AlgorithmIdentifier of
#: sha256WithRSAEncryption (OID 1.2.840.113549.1.1.11, NULL), Base64 --
#: the app's constant, read from libcore_jni.so.
ALGORITHM_INFO = "MA0GCSqGSIb3DQEBCwUA"

CREATE_APP_CERTIFICATE_PATH = "/CreateAppCertificate"
ASSOCIATE_USER_TO_ROBOT_PATH = "/AssociateUserToRobot"

#: Upper bounds for a downloaded bundle, against an archive that unpacks
#: to more than any mission's few photos.
MAX_BUNDLE_FILES = 256
MAX_BUNDLE_BYTES = 64 * 1024 * 1024


class ImageBundleError(CloudError, ValueError):
    """A bundle that cannot be read or decrypted as expected -- including
    a layout this library has not seen. The message names what was
    found (sizes, keys), never key material."""

    reason = CloudErrorReason.RESPONSE_MALFORMED


def _crypto() -> Any:
    try:
        from cryptography.hazmat.primitives import hashes, padding, serialization
        from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except ImportError as exc:  # pragma: no cover - depends on the install
        raise ImportError(
            "Obstacle images need the cryptography package: "
            'pip install "roombapy-prime[images]"'
        ) from exc

    return types.SimpleNamespace(
        hashes=hashes, padding=padding, serialization=serialization,
        asym_padding=asym_padding, rsa=rsa,
        Cipher=Cipher, algorithms=algorithms, modes=modes,
    )


def android_base64(data: bytes) -> str:
    """Base64 as Android's `Base64.encodeToString(data, Base64.DEFAULT)`:
    lines of 76 characters, each ended by a newline, the last one too.

    The app sends its signatures this way (flag 0), and the newlines are
    part of what the server sees."""
    text = base64.b64encode(data).decode("ascii")
    return "".join(text[i:i + 76] + "\n" for i in range(0, len(text), 76))


def _b64decode(value: str | bytes) -> bytes:
    """Base64 with or without line breaks."""
    if isinstance(value, str):
        value = value.encode("ascii")
    return base64.b64decode(b"".join(value.split()), validate=True)


class DeviceKey:
    """An RSA-2048 key pair that stands for one registered installation.

    Keep the private key as safe as the account password: with it and
    the account, every image uploaded after the registration can be
    read. repr shows nothing of it."""

    def __init__(self, private_key: RSAPrivateKey) -> None:
        self._key = private_key

    @classmethod
    def generate(cls) -> DeviceKey:
        c = _crypto()
        return cls(c.rsa.generate_private_key(public_exponent=65537, key_size=2048))

    @classmethod
    def from_pem(cls, pem: bytes, password: bytes | None = None) -> DeviceKey:
        c = _crypto()
        key = c.serialization.load_pem_private_key(pem, password=password)
        if not isinstance(key, c.rsa.RSAPrivateKey):
            raise InvalidArgumentError("Not an RSA private key")
        return cls(key)

    def to_pem(self, password: bytes | None = None) -> bytes:
        """PKCS#8 PEM, encrypted with `password` when one is given."""
        c = _crypto()
        encryption = (
            c.serialization.BestAvailableEncryption(password)
            if password else c.serialization.NoEncryption()
        )
        return bytes(self._key.private_bytes(
            c.serialization.Encoding.PEM,
            c.serialization.PrivateFormat.PKCS8,
            encryption,
        ))

    def public_key_pem(self) -> str:
        """X.509 SubjectPublicKeyInfo, PEM -- what the app sends as `key`
        (`X509EncodedKeySpec`, framed "PUBLIC KEY")."""
        c = _crypto()
        return str(self._key.public_key().public_bytes(
            c.serialization.Encoding.PEM,
            c.serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode("ascii"))

    def sign(self, text: str) -> str:
        """SHA256withRSA (PKCS#1 v1.5) over `text`, as android_base64()."""
        c = _crypto()
        signature = self._key.sign(
            text.encode("utf-8"), c.asym_padding.PKCS1v15(), c.hashes.SHA256()
        )
        return android_base64(signature)

    def decrypt(self, data: bytes) -> bytes:
        """RSA/ECB/PKCS1Padding, as the app unwraps `edek_list_kek`."""
        c = _crypto()
        try:
            return bytes(self._key.decrypt(data, c.asym_padding.PKCS1v15()))
        except ValueError as exc:
            raise ImageBundleError(
                "The image key is not encrypted for this device key"
            ) from exc

    def __repr__(self) -> str:
        return "DeviceKey(<private>)"


def new_epoch_secret() -> bytes:
    """The fresh AES-256 key a `getEpoch` request carries."""
    return os.urandom(32)


def epoch_request(secret: bytes) -> dict[str, Any]:
    """The `getEpoch` message for the robot's local `delta` topic.

    `{"getEpoch": {"params": {"key": <Base64 of the 32-byte key>}}}`, as
    read from the app (keys seen, nesting inferred). The robot answers
    on `wifistat` with `state.reported.epochseedencr`."""
    if len(secret) != 32:
        raise InvalidArgumentError("The epoch key is 32 bytes (AES-256)")
    return {"getEpoch": {"params": {"key": base64.b64encode(secret).decode("ascii")}}}


def decrypt_epoch(secret: bytes, epochseedencr: str, *, android_default: bool = False) -> str:
    """The robot's epoch, Base64, from its `epochseedencr` answer.

    AES/ECB/NoPadding with the key sent in epoch_request(), no IV, as
    `CryptographyHandlerImpl.decryptRobotEpoch`. The app returns the
    result Base64-encoded and signs that text; whether with Android's
    line break (`android_default=True`) or without is not read from the
    APK -- without is the default here."""
    c = _crypto()
    data = _b64decode(epochseedencr)
    if not data or len(data) % 16:
        raise InvalidArgumentError(
            f"epochseedencr is {len(data)} bytes, not a whole number of AES blocks"
        )
    decryptor = c.Cipher(c.algorithms.AES(secret), c.modes.ECB()).decryptor()
    plain = decryptor.update(data) + decryptor.finalize()
    return android_base64(plain) if android_default else base64.b64encode(plain).decode("ascii")


def signed_string(parameters: Sequence[tuple[str, str]], signed: Sequence[str]) -> str:
    """What the app signs: for each name in `signed`, in that order, the
    name and its value, all run together with no separator
    (`CertificationData::mergeSignedPairs`)."""
    values = dict(parameters)
    missing = [name for name in signed if name not in values]
    if missing:
        raise InvalidArgumentError(f"Signed parameters without a value: {missing}")
    return "".join(name + values[name] for name in signed)


def build_cca_request(
    parameters: Sequence[tuple[str, str]],
    reply_keys: Sequence[str],
    key: DeviceKey,
    gigya: GigyaSession,
    cloud_env: str,
    *,
    certificate: str | None = None,
) -> dict[str, Any]:
    """The `CCARequest` body, keys in the app's serializer order.

    ```
    {"certification": {"parameters": [{"token", "value"}...],
                       "algorithmInfo", "signedParameters", "signature",
                       "replyKeys", "certificate"?},
     "cloudEnv": ...,
     "gigya": {"uid", "signature", "timestamp", "dataCenter"}}
    ```

    `signedParameters` are the parameters' own names in their order, as
    the app fills them; `replyKeys` the names the server echoes back."""
    signed = [token for token, _ in parameters]
    certification: dict[str, Any] = {
        "parameters": [{"token": token, "value": value} for token, value in parameters],
        "algorithmInfo": ALGORITHM_INFO,
        "signedParameters": signed,
        "signature": key.sign(signed_string(parameters, signed)),
        "replyKeys": list(reply_keys),
    }
    if certificate is not None:
        certification["certificate"] = certificate
    return {
        "certification": certification,
        "cloudEnv": cloud_env,
        "gigya": {
            "uid": gigya.uid,
            "signature": gigya.signature,
            "timestamp": gigya.timestamp,
            "dataCenter": gigya.data_center,
        },
    }


def app_certificate_request(
    app_id: str, gigya: GigyaSession, epoch: str, key: DeviceKey, cloud_env: str,
) -> dict[str, Any]:
    """`CreateAppCertificate`: appId, userId, epoch, key; replies userId,
    appId."""
    return build_cca_request(
        [
            ("appId", app_id),
            ("userId", gigya.uid),
            ("epoch", epoch),
            ("key", key.public_key_pem()),
        ],
        ["userId", "appId"],
        key, gigya, cloud_env,
    )


def robot_association_request(
    blid: str, gigya: GigyaSession, epoch: str, key: DeviceKey,
    app_certificate: str, cloud_env: str,
) -> dict[str, Any]:
    """`AssociateUserToRobot`: robotId, userId, epoch, with the app
    certificate; replies robotId, userId."""
    return build_cca_request(
        [("robotId", blid), ("userId", gigya.uid), ("epoch", epoch)],
        ["robotId", "userId"],
        key, gigya, cloud_env,
        certificate=app_certificate,
    )


def certificate_from_reply(data: Any) -> str:
    """The certificate of a `CCACertificateReply`
    (`certification.certificate`)."""
    certification = data.get("certification") if isinstance(data, Mapping) else None
    certificate = (
        certification.get("certificate") if isinstance(certification, Mapping) else None
    )
    if not isinstance(certificate, str) or not certificate:
        keys = sorted(data) if isinstance(data, Mapping) else type(data).__name__
        raise CloudError(
            f"The certificate answer has no certification.certificate (keys: {keys})",
            reason=CloudErrorReason.RESPONSE_MALFORMED,
        )
    return certificate


async def _post_cca(
    session: aiohttp.ClientSession,
    url: str,
    body: dict[str, Any],
    request_timeout: float | None,
) -> Any:
    # Imported here: rest_client imports the models this module uses.
    from .rest_client import _http_error, _raise_transport_error  # noqa: PLC0415

    try:
        async with asyncio.timeout(request_timeout):
            async with session.post(
                url, data=json.dumps(body), headers={"Content-Type": "application/json"},
            ) as resp:
                text = await resp.text()
                if resp.status >= 400:
                    raise _http_error(
                        resp.status,
                        f"HTTP {resp.status} from {url.rsplit('/', 1)[-1]}",
                        text,
                        getattr(resp, "headers", None),
                    )
    except (aiohttp.ClientError, TimeoutError) as exc:
        _raise_transport_error(exc)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise CloudError(
            f"{url.rsplit('/', 1)[-1]} answered no JSON ({len(text)} characters)",
            reason=CloudErrorReason.RESPONSE_MALFORMED,
        ) from exc


@dataclass(frozen=True)
class DeviceRegistration:
    """What a registration leaves the caller: the app id it was made
    for, the robot, the key and both certificates. Store all of it
    together, as safely as the password; repr shows only the ids."""

    app_id: str
    blid: str = field(repr=False)
    private_key_pem: bytes = field(repr=False)
    app_certificate: str = field(repr=False)
    registration_certificate: str = field(repr=False)

    def key(self, password: bytes | None = None) -> DeviceKey:
        return DeviceKey.from_pem(self.private_key_pem, password)


async def register_device(
    session: aiohttp.ClientSession,
    login: LoginResult,
    blid: str,
    *,
    app_id: str,
    fetch_epoch: Callable[[dict[str, Any]], Awaitable[str]],
    cloud_env: str,
    key: DeviceKey | None = None,
    android_epoch: bool = False,
    request_timeout: float | None = DEFAULT_REQUEST_TIMEOUT,
) -> DeviceRegistration:
    """Register an app key for one robot, as the Classic app does.

    THIS WRITES TO THE ACCOUNT: it adds an app certificate and associates
    it with the robot, and there is no call to take that back. Ask the
    owner first.

    `app_id` must be the app id the account logs in with when it later
    asks for the review: it is the `association_id` the image key is
    encrypted for. `fetch_epoch` sends the given `getEpoch` message to
    the robot's local `delta` topic and returns the `epochseedencr` it
    answers. `cloud_env` is the robot's `cloudEnv` (its reported state
    carries it). `login` must be recent: its Gigya signature goes into
    both requests."""
    if login.gigya is None:
        raise InvalidArgumentError("The login carries no Gigya session (GigyaSession)")
    base = login.deployment.get("httpProdSecBaseAuth")
    if not isinstance(base, str) or not base:
        raise CloudError(
            "The discovery has no httpProdSecBaseAuth for the certificate service",
            reason=CloudErrorReason.RESPONSE_MALFORMED,
        )
    base = base.rstrip("/")
    key = key or DeviceKey.generate()
    secret = new_epoch_secret()
    epoch = decrypt_epoch(secret, await fetch_epoch(epoch_request(secret)),
                          android_default=android_epoch)
    app_certificate = certificate_from_reply(await _post_cca(
        session, base + CREATE_APP_CERTIFICATE_PATH,
        app_certificate_request(app_id, login.gigya, epoch, key, cloud_env),
        request_timeout,
    ))
    registration_certificate = certificate_from_reply(await _post_cca(
        session, base + ASSOCIATE_USER_TO_ROBOT_PATH,
        robot_association_request(blid, login.gigya, epoch, key, app_certificate, cloud_env),
        request_timeout,
    ))
    return DeviceRegistration(
        app_id=app_id,
        blid=blid,
        private_key_pem=key.to_pem(),
        app_certificate=app_certificate,
        registration_certificate=registration_certificate,
    )


def read_bundle(data: bytes) -> dict[str, bytes]:
    """The files of a downloaded image bundle (`application/x-gtar`,
    compressed or not), by their base name.

    Only regular files; at most MAX_BUNDLE_FILES of them and
    MAX_BUNDLE_BYTES in all."""
    files: dict[str, bytes] = {}
    total = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as archive:
            for member in archive:
                if not member.isfile():
                    continue
                if len(files) >= MAX_BUNDLE_FILES:
                    raise ImageBundleError(f"The bundle holds more than {MAX_BUNDLE_FILES} files")
                total += member.size
                if total > MAX_BUNDLE_BYTES:
                    raise ImageBundleError("The bundle unpacks to more than 64 MiB")
                handle = archive.extractfile(member)
                if handle is None:
                    continue
                files[os.path.basename(member.name)] = handle.read()
    except tarfile.TarError as exc:
        raise ImageBundleError(f"The bundle is not a tar archive ({len(data)} bytes)") from exc
    return files


def aes_cbc_decrypt(
    key: bytes, iv: bytes, data: bytes, expected_hash: str | None = None,
) -> bytes:
    """AES-256-CBC with PKCS#7, checked as the app checks
    (`decryptDataAESWithValidation`): Base64 of the SHA-256 of the plain
    text against `expected_hash`."""
    c = _crypto()
    if len(key) != 32 or len(iv) != 16:
        raise ImageBundleError(f"Key {len(key)} and IV {len(iv)} bytes; expected 32 and 16")
    if not data or len(data) % 16:
        raise ImageBundleError(f"{len(data)} bytes are not whole AES blocks")
    decryptor = c.Cipher(c.algorithms.AES(key), c.modes.CBC(iv)).decryptor()
    padded = decryptor.update(data) + decryptor.finalize()
    unpadder = c.padding.PKCS7(128).unpadder()
    try:
        plain = bytes(unpadder.update(padded) + unpadder.finalize())
    except ValueError as exc:
        raise ImageBundleError("Wrong key or IV: the padding does not check out") from exc
    if expected_hash is not None:
        actual = base64.b64encode(hashlib.sha256(plain).digest()).decode("ascii")
        if actual != expected_hash.strip():
            raise ImageBundleError("The decrypted data does not match its hash")
    return plain


def _media_type(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


@dataclass(frozen=True)
class DecryptedImage:
    """One decrypted obstacle photo with its metadata. A photo from the
    owner's home: never log `data`, which repr leaves out."""

    image: ObstacleImage
    data: bytes = field(repr=False)
    media_type: str | None = None


def _unwrap_kek(plain: bytes) -> tuple[bytes, bytes, str | None]:
    """Key, IV and hash of `edek_list` from the unwrapped KEK.

    NOT CONFIRMED. The app gives `decryptDataAESWithValidation` a key, a
    separate 16-byte IV and a hash; where the IV and hash of the list
    come from is not read from the APK. Two layouts are accepted: a JSON
    object with key and IV fields, or 48 raw bytes (key, then IV).
    Anything else raises with its size and, for JSON, its keys."""
    try:
        data = json.loads(plain)
    except (ValueError, UnicodeDecodeError):
        data = None
    if isinstance(data, dict):
        key = data.get("kek") or data.get("key") or data.get("dek")
        iv = data.get("kek_iv") or data.get("iv") or data.get("dek_iv")
        digest = data.get("edek_list_hash") or data.get("hash") or data.get("image_hash")
        if isinstance(key, str) and isinstance(iv, str):
            return _b64decode(key), _b64decode(iv), digest if isinstance(digest, str) else None
        raise ImageBundleError(f"Unknown KEK layout: a JSON object with keys {sorted(data)}")
    if len(plain) == 48:
        return plain[:32], plain[32:], None
    raise ImageBundleError(f"Unknown KEK layout: {len(plain)} bytes")


def _dek_entries(plain: bytes) -> list[dict[str, Any]]:
    try:
        data = json.loads(plain)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ImageBundleError("edek_list is not JSON after decryption") from exc
    if isinstance(data, dict):
        for value in data.values():
            if isinstance(value, list):
                data = value
                break
        else:
            data = [dict(v, name=k) for k, v in data.items() if isinstance(v, dict)]
    if not isinstance(data, list):
        raise ImageBundleError(f"Unknown edek_list layout: {type(data).__name__}")
    entries = [e for e in data if isinstance(e, dict) and "dek" in e and "dek_iv" in e]
    if not entries:
        keys = sorted({k for e in data if isinstance(e, dict) for k in e})
        raise ImageBundleError(f"edek_list has no dek/dek_iv entries (keys: {keys})")
    return entries


def decrypt_mission_images(
    files: Mapping[str, bytes],
    review: MissionImageReview,
    key: DeviceKey,
    association_id: str,
) -> list[DecryptedImage]:
    """The decrypted photos of a bundle read with read_bundle().

    The chain is the app's: the KEK for `association_id` (RSA), then
    `edek_list` (AES-256-CBC), then each image with its own `dek` and
    `dek_iv`, checked against `image_hash`. Without a KEK for this app
    id the bundle was made before the registration, or for other
    devices only: ImageBundleError, nothing to guess.

    Entries are matched to images by `name` or `image_id` where the list
    carries one, else by position; which the list does is not confirmed.
    """
    wrapped = files.get(association_id)
    if wrapped is None:
        raise ImageBundleError("The bundle holds no image key for this app id")
    try:
        wrapped = _b64decode(wrapped)
    except ValueError:
        pass
    kek, kek_iv, kek_hash = _unwrap_kek(key.decrypt(wrapped))
    list_name = next(
        (name for name in ("edek_list.json", "edek_list") if name in files), None
    )
    if list_name is None:
        raise ImageBundleError(f"The bundle holds no edek_list (files: {len(files)})")
    entries = _dek_entries(aes_cbc_decrypt(kek, kek_iv, files[list_name], kek_hash))
    result: list[DecryptedImage] = []
    for index, image in enumerate(review.images):
        entry = next(
            (e for e in entries
             if (image.name and e.get("name") == image.name)
             or (image.image_id and e.get("image_id") == image.image_id)),
            entries[index] if index < len(entries) else None,
        )
        if entry is None or image.name not in files:
            continue
        digest = entry.get("image_hash")
        plain = aes_cbc_decrypt(
            _b64decode(entry["dek"]), _b64decode(entry["dek_iv"]),
            files[image.name] if image.name else b"",
            digest if isinstance(digest, str) else None,
        )
        result.append(DecryptedImage(image=image, data=plain, media_type=_media_type(plain)))
    return result
