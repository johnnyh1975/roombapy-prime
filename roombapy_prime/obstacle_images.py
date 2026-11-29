"""Registering an app key for obstacle images, and reading the images.

NEW IN 1.0, NOT YET PART OF THE STABLE API: this module is outside
`roombapy_prime.__all__` and may change in any release until it has run
against a robot. Classic robots with a camera only (the Classic app 7.18.0;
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
yet. Read from the APK (Classic 7.18.0), but not seen on the wire:

- the wire names `token` and `dataCenter`, and that `dataCenter` is the
  discovery's Gigya `datacenter_domain`;
- the value of `cloudEnv`: the app sends its own (account) environment
  and only compares the robot's; this library takes the caller's value,
  and the robot's reported `cloudEnv` is the best stand-in known;
- the field names of the `edek_list` file (its encrypted list, the list's
  hash and IV) and whether the decrypted list is an array or an object
  holding one. decrypt_mission_images() finds the fields by name or by
  their size and raises ImageBundleError naming the keys it saw when
  neither works.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import io
import json
import os
import tarfile
import types
import zlib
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

    def public_key_base64(self) -> str:
        """What the app sends as `key`: the X.509 SubjectPublicKeyInfo
        (DER) as android_base64(), with line breaks and no PEM frame
        (`Base64.encodeToString(getPublic().getEncoded(), 0)`)."""
        c = _crypto()
        return android_base64(bytes(self._key.public_key().public_bytes(
            c.serialization.Encoding.DER,
            c.serialization.PublicFormat.SubjectPublicKeyInfo,
        )))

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

    `{"getEpoch": {"params": {"key": <Base64 of the 32-byte key>}}}`, flat,
    with no `state` around it, and the key without line breaks
    (`Base64.NO_WRAP`), as `postGetEpochCommand` and
    `createRobotEpochSecretKey` build it. The robot answers on `wifistat`
    with `state.reported.epochseedencr`."""
    if len(secret) != 32:
        raise InvalidArgumentError("The epoch key is 32 bytes (AES-256)")
    return {"getEpoch": {"params": {"key": base64.b64encode(secret).decode("ascii")}}}


def decrypt_epoch(secret: bytes, epochseedencr: str) -> str:
    """The robot's epoch, Base64, from its `epochseedencr` answer.

    AES/ECB/NoPadding with the key sent in epoch_request(), no IV, as
    `CryptographyHandlerImpl.decryptRobotEpoch`. In and out without line
    breaks (`Base64.NO_WRAP`), and that text is what gets signed."""
    c = _crypto()
    data = _b64decode(epochseedencr)
    if not data or len(data) % 16:
        raise InvalidArgumentError(
            f"epochseedencr is {len(data)} bytes, not a whole number of AES blocks"
        )
    decryptor = c.Cipher(c.algorithms.AES(secret), c.modes.ECB()).decryptor()
    plain = decryptor.update(data) + decryptor.finalize()
    return base64.b64encode(plain).decode("ascii")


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
            ("key", key.public_key_base64()),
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
    answers. `cloud_env` is the environment the app runs in; which values
    the app uses is not read from the APK, and the robot's reported
    `cloudEnv`, which the app compares with its own, is the best stand-in
    known. `login` must be recent: its Gigya signature goes into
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
    epoch = decrypt_epoch(secret, await fetch_epoch(epoch_request(secret)))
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


#: The tar the app unpacks from the gunzipped download.
PACKAGE_TAR = "package.tar"


def _gunzip(data: bytes) -> bytes:
    """Gunzip with the bundle's size limit, against a small download that
    inflates without end."""
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        plain = inflater.decompress(data, MAX_BUNDLE_BYTES + 1)
    except zlib.error as exc:
        raise ImageBundleError(f"The bundle is not valid gzip ({len(data)} bytes)") from exc
    if len(plain) > MAX_BUNDLE_BYTES or inflater.unconsumed_tail:
        raise ImageBundleError("The bundle unpacks to more than 64 MiB")
    if not inflater.eof:
        raise ImageBundleError(f"The bundle's gzip stream is cut short ({len(data)} bytes)")
    return plain


def _read_tar(data: bytes) -> dict[str, bytes]:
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


def read_bundle(data: bytes) -> dict[str, bytes]:
    """The files of a downloaded image bundle, by their base name.

    The download is gzip around a tar (`package.tar`), which the app
    gunzips before it unpacks; a plain tar, and a tar that holds
    `package.tar`, are read too. Only regular files; at most
    MAX_BUNDLE_FILES of them and MAX_BUNDLE_BYTES in all."""
    if data.startswith(b"\x1f\x8b"):
        data = _gunzip(data)
    files = _read_tar(data)
    inner = files.pop(PACKAGE_TAR, None)
    if inner is not None:
        files.update(_read_tar(inner))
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


#: The file of the bundle that describes it, as in the review's metadata.
MANIFEST_FILE = "manifest.json"

#: Names tried for the parts of the `edek_list` file (`EDekListFile`):
#: the encrypted list, the Base64 SHA-256 of the plain list, its IV. The
#: APK shows the three parts but not their JSON names.
_EDEK_DATA_NAMES = ("encrypted_data", "encryptedData", "data", "edek_list", "edek")
_EDEK_HASH_NAMES = ("hash", "edek_list_hash", "data_hash", "hashString")
_EDEK_IV_NAMES = ("iv", "edek_list_iv", "data_iv")


def _manifest_files(files: Mapping[str, bytes], review: MissionImageReview) -> list[dict[str, Any]]:
    """The file entries of the bundle's own manifest, else the review's."""
    manifest: Any = None
    if MANIFEST_FILE in files:
        with contextlib.suppress(ValueError, UnicodeDecodeError):
            manifest = json.loads(files[MANIFEST_FILE])
    if isinstance(manifest, dict) and isinstance(manifest.get("manifest"), dict):
        manifest = manifest["manifest"]
    if not (isinstance(manifest, dict) and isinstance(manifest.get("files"), list)):
        manifest = review.raw.get("manifest")
    entries = manifest.get("files") if isinstance(manifest, dict) else None
    return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []


def _kek_file(
    files: Mapping[str, bytes], manifest: Sequence[Mapping[str, Any]], association_id: str,
) -> bytes | None:
    """The KEK for `association_id`: the manifest's `edek_list_kek`
    entry for it names the file (`SecureDataManifest::kekFile`), which
    is read raw. A bundle without a manifest entry: the file named like
    the id."""
    for entry in manifest:
        if entry.get("type") != "edek_list_kek":
            continue
        inner = entry.get("edek_list_kek")
        holder = inner.get("association_id") if isinstance(inner, Mapping) else None
        name = entry.get("name")
        if association_id in (holder, name) and isinstance(name, str) and name in files:
            return files[name]
    return files.get(association_id)


def _pick(data: Mapping[str, Any], names: Sequence[str]) -> str | None:
    for name in names:
        value = data.get(name)
        if isinstance(value, str) and value:
            return value
    return None


def _edek_list(
    files: Mapping[str, bytes], manifest: Sequence[Mapping[str, Any]],
) -> tuple[bytes, bytes, str]:
    """Encrypted list, IV and hash from the `edek_list` file.

    The file is JSON with three strings (`EDekListFile`): the encrypted
    list and its IV in Base64, and the hash. Their names are not read
    from the APK, so known names are tried first, then the sizes: the IV
    decodes to 16 bytes, the hash to 32, the list to more. Fields the
    manifest's `edek_list` entry carries count as well."""
    entry = next((e for e in manifest if e.get("type") == "edek_list"), None)
    named = entry.get("name") if entry else None
    name = next(
        (n for n in (named, "edek_list", "edek_list.json")
         if isinstance(n, str) and n in files), None,
    )
    if name is None:
        raise ImageBundleError(f"The bundle holds no edek_list (files: {len(files)})")
    try:
        data = json.loads(files[name])
    except (ValueError, UnicodeDecodeError) as exc:
        raise ImageBundleError(
            f"The edek_list file is not JSON ({len(files[name])} bytes)"
        ) from exc
    if not isinstance(data, dict):
        raise ImageBundleError(f"The edek_list file is a JSON {type(data).__name__}, not an object")
    inner = entry.get("edek_list") if entry else None
    fields = {**(inner if isinstance(inner, dict) else {}), **data}
    encrypted = _pick(fields, _EDEK_DATA_NAMES)
    digest = _pick(fields, _EDEK_HASH_NAMES)
    iv = _pick(fields, _EDEK_IV_NAMES)
    if not (encrypted and digest and iv):
        sizes: dict[str, int] = {}
        for key, value in fields.items():
            if isinstance(value, str):
                try:
                    sizes[key] = len(_b64decode(value))
                except ValueError:
                    continue
        ivs = [k for k, n in sizes.items() if n == 16]
        hashes = [k for k, n in sizes.items() if n == 32]
        lists = [k for k, n in sizes.items() if n > 32 and n % 16 == 0]
        if len(ivs) == 1 and len(hashes) == 1 and len(lists) == 1:
            iv, digest, encrypted = fields[ivs[0]], fields[hashes[0]], fields[lists[0]]
        else:
            raise ImageBundleError(
                f"Unknown edek_list layout: keys {sorted(fields)}, Base64 sizes {sizes}"
            )
    return _b64decode(encrypted), _b64decode(iv), digest


def _dek_entries(plain: bytes) -> dict[str, dict[str, Any]]:
    """The decrypted list (`DekImageList`) by `image_id`."""
    try:
        data = json.loads(plain)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ImageBundleError("edek_list is not JSON after decryption") from exc
    if isinstance(data, dict):
        data = next((v for v in data.values() if isinstance(v, list)), data)
    if not isinstance(data, list):
        raise ImageBundleError(f"Unknown edek_list layout: a {type(data).__name__}")
    entries = {
        e["image_id"]: e for e in data
        if isinstance(e, dict) and isinstance(e.get("image_id"), str)
        and isinstance(e.get("dek"), str) and isinstance(e.get("dek_iv"), str)
    }
    if data and not entries:
        keys = sorted({k for e in data if isinstance(e, dict) for k in e})
        raise ImageBundleError(f"edek_list has no image_id/dek/dek_iv entries (keys: {keys})")
    return entries


def decrypt_mission_images(
    files: Mapping[str, bytes],
    review: MissionImageReview,
    key: DeviceKey,
    association_id: str,
) -> list[DecryptedImage]:
    """The decrypted photos of a bundle read with read_bundle().

    The chain is the app's (`ObstacleDataFileManager`): the KEK file for
    `association_id`, raw, decrypted with RSA -- the result is the AES
    key of `edek_list` itself; then `edek_list` with the IV and hash its
    file carries; then each image, a file of bare cipher text, with the
    `dek` and `dek_iv` of the entry with its `image_id`, checked against
    `image_hash`. Without a KEK for this app id the bundle was made
    before the registration, or for other devices only: ImageBundleError.

    An image without an entry or a file is left out; compare the count
    with `review.images`."""
    manifest = _manifest_files(files, review)
    wrapped = _kek_file(files, manifest, association_id)
    if wrapped is None:
        raise ImageBundleError("The bundle holds no image key for this app id")
    kek = key.decrypt(wrapped)
    if len(kek) != 32:
        # OpenSSL answers a wrong key with random bytes rather than an
        # error (implicit rejection); an AES-256 key is 32 bytes.
        raise ImageBundleError("The image key is not encrypted for this device key")
    encrypted, iv, digest = _edek_list(files, manifest)
    entries = _dek_entries(aes_cbc_decrypt(kek, iv, encrypted, digest))
    result: list[DecryptedImage] = []
    for image in review.images:
        entry = entries.get(image.image_id) if image.image_id else None
        if entry is None or not image.name or image.name not in files:
            continue
        expected = entry.get("image_hash")
        plain = aes_cbc_decrypt(
            _b64decode(entry["dek"]), _b64decode(entry["dek_iv"]),
            files[image.name], expected if isinstance(expected, str) else None,
        )
        result.append(DecryptedImage(image=image, data=plain, media_type=_media_type(plain)))
    return result
