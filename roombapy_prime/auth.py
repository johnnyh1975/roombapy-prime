"""The login: iRobot's discovery, Gigya, then iRobot's cloud.

Prime and Classic accounts log in the same way. A login lasts about an hour
and can only be replaced by a new one. Applications use `CloudAccount`, which
does that.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import sys
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime
from json.decoder import JSONDecodeError
from typing import Any, NamedTuple, NoReturn

import aiohttp

from ._redact import mask_id, redact_secrets
from .errors import RoombaError, ErrorReason, reason_for_status, retry_after_seconds

_LOGGER = logging.getLogger(__name__)

_USER_AGENT_APP = "iRobot/7.16.2.140449 CFNetwork/1568.100.1.2.1 Darwin/24.0.0"
_APP_ID = "roombapy-prime"

#: Seconds one HTTP request may take until its answer is read. A login makes
#: three. aiohttp itself sets no limit.
DEFAULT_REQUEST_TIMEOUT: float = 30.0

# By country. An hour, so that a change on iRobot's side is noticed without
# a restart.
_DISCOVERY_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_DISCOVERY_CACHE_TTL_SECONDS = 3600.0


async def _get_discovery(
    session: aiohttp.ClientSession,
    country_code: str,
    *,
    request_timeout: float | None = DEFAULT_REQUEST_TIMEOUT,
) -> dict[str, Any]:
    """The discovery answer for this country, from the cache when it is
    younger than an hour. Neither request nor answer holds user data."""
    cached = _DISCOVERY_CACHE.get(country_code)
    if cached is not None:
        fetched_at, response = cached
        if time.monotonic() - fetched_at < _DISCOVERY_CACHE_TTL_SECONDS:
            return response

    try:
        async with asyncio.timeout(request_timeout):
            async with session.get(_discovery_url(country_code)) as resp:
                if resp.status != 200:
                    raise AuthError(
                        f"Endpoint discovery failed: HTTP {resp.status}",
                        reason=reason_for_status(resp.status),
                        retry_after=_retry_after(resp),
                    )
                disc = await resp.json()
    except aiohttp.ContentTypeError as exc:
        raise AuthError(f"Endpoint discovery answered with {exc.message!r}, not JSON") from exc
    except JSONDecodeError as exc:
        raise AuthError("Endpoint discovery answered with invalid JSON") from exc
    except (aiohttp.ClientError, TimeoutError, RuntimeError) as exc:
        _raise_transport_error(exc)

    # Checked before it is cached, or a bad answer would fail every login of
    # the next hour.
    if not isinstance(disc, dict):
        raise AuthError(f"Endpoint discovery answered with {type(disc).__name__}, not an object", disc)
    _DISCOVERY_CACHE[country_code] = (time.monotonic(), disc)
    return disc


class AuthError(RoombaError):
    """The login failed. `reason` says why; the subclasses name the causes an
    application usually treats differently.

    A plain AuthError means that an answer had an unexpected shape.
    `raw_response` is that answer, with passwords and tokens removed. `retry_after` is the
    wait in seconds, None if the server named none."""

    reason: ErrorReason = ErrorReason.RESPONSE_MALFORMED

    def __init__(
        self, message: str, raw_response: Any = None, *, reason: ErrorReason | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message, reason=reason)
        self.raw_response = redact_secrets(raw_response)
        self.retry_after = retry_after


class AuthCredentialsError(AuthError):
    """The login was refused: wrong user name or password, or, with the
    reason ACCOUNT_LOCKED, a locked account. Do not retry on your own."""

    reason: ErrorReason = ErrorReason.CREDENTIALS_REJECTED


class AuthRateLimitedError(AuthError):
    """Too many programs use this account. Closing the iRobot app helps, a
    new password does not."""

    reason: ErrorReason = ErrorReason.TOO_MANY_SESSIONS


class AuthSSLError(AuthError):
    """iRobot's certificate could not be checked. `reason` tells a problem of
    this computer from an expired certificate."""

    reason: ErrorReason = ErrorReason.SSL_UNVERIFIED


class AuthConnectionError(AuthError):
    """No connection (reason CONNECTION_FAILED), or it broke off before the
    answer was complete (CONNECTION_BROKEN). The cause may be iRobot's side or the
    local network."""

    reason: ErrorReason = ErrorReason.CONNECTION_FAILED


class AuthTimeoutError(AuthError):
    """iRobot's cloud did not answer in time."""

    reason: ErrorReason = ErrorReason.TIMEOUT


def _raise_transport_error(exc: BaseException) -> NoReturn:
    """Raise the AuthError for any failure of a login request.

    The order matters: ClientSSLError is a ClientConnectorError, and aiohttp's
    ServerTimeoutError is a TimeoutError."""
    if type(exc) is RuntimeError:
        # What aiohttp raises for a session that its owner has closed.
        if "closed" not in str(exc):
            raise exc
        raise AuthConnectionError(
            "The aiohttp session was closed; log in again with an open one.",
            reason=ErrorReason.NOT_CONNECTED) from None
    if isinstance(exc, aiohttp.ClientSSLError):
        _raise_clear_ssl_error(exc)
    if isinstance(exc, TimeoutError):
        _raise_clear_timeout_error(exc)
    if isinstance(exc, aiohttp.ClientConnectorError):
        _raise_clear_connection_error(exc)
    if isinstance(exc, aiohttp.ClientResponseError):
        raise AuthError(
            f"iRobot's cloud answered unexpectedly: {exc.status} {exc.message}",
            reason=reason_for_status(exc.status),
        ) from exc
    raise AuthConnectionError(
        "The connection to iRobot's cloud broke off during login "
        f"({type(exc).__name__}). This is usually temporary -- please try "
        "again in a few minutes.",
        reason=ErrorReason.CONNECTION_BROKEN,
    ) from exc


def _ssl_diagnosis(exc: BaseException) -> tuple[ErrorReason, str]:
    """The reason for a certificate problem, and a text saying what to do.
    Login, REST and MQTT all use it.

    There is no option to skip the check: it would open every connection to an
    attacker in between."""
    reason = _ssl_verify_reason(exc)
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    # Python does not read certifi on its own, so installing it is not
    # enough: SSL_CERT_FILE has to point at it.
    certifi_fix = (
        "  pip install --upgrade certifi\n"
        '  export SSL_CERT_FILE="$(python -m certifi)"'
    )
    hint = (
        "\n\nOpenSSL reported: " + reason if reason else ""
    )

    if reason and ("local issuer" in reason or "self signed" in reason or "self-signed" in reason or "unable to get" in reason):
        return ErrorReason.SSL_LOCAL_TRUST_STORE, (
            "Could not verify iRobot's cloud server certificate, because this machine "
            "has no trusted root certificate to check it against. This is a LOCAL setup "
            "problem, not an iRobot outage -- waiting will not fix it.\n\n"
            "On macOS with Python from python.org, this is almost always the missing "
            "one-time certificate install. Run:\n"
            f"  /Applications/Python\\ {version}/Install\\ Certificates.command\n\n"
            "Otherwise, point Python at the certifi bundle:\n"
            f"{certifi_fix}\n\n"
            "A corporate proxy or VPN that re-signs TLS traffic can produce the same "
            "error." + hint
        )

    if reason and "expired" in reason:
        return ErrorReason.SSL_CERTIFICATE_EXPIRED, (
            "iRobot's cloud server certificate has expired. This is on their end, not "
            "yours -- nothing to fix locally; it usually resolves within a few hours "
            "once they renew it." + hint
        )

    return ErrorReason.SSL_UNVERIFIED, (
        "Could not verify iRobot's cloud server certificate. Two causes are roughly "
        "equally likely and this error alone cannot tell them apart:\n"
        "  1. This machine's trusted-root store -- on macOS with Python from "
        f"python.org, run '/Applications/Python {version}/Install Certificates.command' "
        "once; otherwise point Python at the certifi bundle "
        '(pip install certifi, then export SSL_CERT_FILE="$(python -m certifi)").\n'
        "  2. A genuinely expired certificate on iRobot's servers, which resolves on "
        "its own.\n"
        "If it fails repeatedly across hours or versions, cause 1 is far likelier." + hint
    )


def _raise_clear_ssl_error(exc: aiohttp.ClientSSLError) -> NoReturn:
    """Raise the AuthSSLError for a certificate failure."""
    reason, message = _ssl_diagnosis(exc)
    raise AuthSSLError(message, reason=reason) from exc


def _ssl_verify_reason(exc: BaseException) -> str | None:
    """OpenSSL's own message from the chain of exceptions, or None."""
    import ssl  # noqa: PLC0415

    # Never str() the aiohttp exception itself: ClientSSLError.__str__ raises
    # when it has no connection key. Only its arguments and causes are read.
    seen: set[int] = set()
    stack: list[BaseException | None] = [exc]
    texts: list[str] = []
    while stack:
        current = stack.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, ssl.SSLCertVerificationError):
            message = getattr(current, "verify_message", None)
            if isinstance(message, str) and message:
                return message
        for arg in getattr(current, "args", ()):
            if isinstance(arg, str):
                texts.append(arg)
            elif isinstance(arg, BaseException):
                stack.append(arg)
        stack.append(current.__cause__)
        stack.append(current.__context__)
    return "; ".join(texts) or None


def _raise_clear_connection_error(exc: aiohttp.ClientConnectorError) -> NoReturn:
    """Raise the AuthConnectionError for a connection that was not made."""
    raise AuthConnectionError(
        "Could not connect to iRobot's cloud servers. This could be a "
        "temporary problem with iRobot's servers, or with your own "
        "internet connection -- check that other internet-dependent "
        "services are working, and try again in a few minutes."
    ) from exc


def _raise_clear_timeout_error(exc: BaseException) -> NoReturn:
    """Raise the AuthTimeoutError for a request without an answer."""
    raise AuthTimeoutError(
        "iRobot's cloud servers took too long to respond. This is "
        "usually temporary -- please try again in a few minutes."
    ) from exc


@dataclass(frozen=True)
class CloudCredentials:
    """AWS keys from the login that sign the REST requests of both generations.
    MQTT uses ConnectionToken instead."""

    access_key_id: str
    secret_key: str = field(repr=False)
    session_token: str = field(repr=False)
    cognito_id: str = field(repr=False)
    expiration: datetime | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CloudCredentials:
        expiration_raw = data.get("Expiration")
        expiration = None
        if expiration_raw:
            try:
                expiration = datetime.fromisoformat(expiration_raw)
            except (TypeError, ValueError):
                expiration = None
        return cls(
            access_key_id=data["AccessKeyId"],
            secret_key=data["SecretKey"],
            session_token=data["SessionToken"],
            cognito_id=data["CognitoId"],
            expiration=expiration,
        )

    @property
    def region(self) -> str:
        """The AWS region, the part of `cognito_id` before the colon."""
        return self.cognito_id.split(":")[0]


@dataclass(frozen=True)
class ConnectionToken:
    """What opens an MQTT connection, for the robots in `devices`.

    `expires` is in epoch seconds, None when the login did not say.
    `client_id` is given by the cloud and has to be used as it is."""

    client_id: str
    iot_token: str = field(repr=False)
    iot_signature: str = field(repr=False)
    iot_authorizer_name: str
    expires: int | None
    devices: list[str] = field(repr=False)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ConnectionToken:
        expires, devices = data.get("expires"), data.get("devices")
        # The login is still good without them, so a strange value is unknown.
        if isinstance(expires, bool) or not isinstance(expires, (int, float)) or not math.isfinite(expires):
            expires = None
        return cls(
            client_id=data["client_id"],
            iot_token=data["iot_token"],
            iot_signature=data["iot_signature"],
            iot_authorizer_name=data["iot_authorizer_name"],
            expires=None if expires is None else int(expires),
            devices=[d for d in devices if isinstance(d, str)] if isinstance(devices, list) else [],
        )

    def seconds_until_expiry(self, now: float | None = None) -> float | None:
        """Seconds left, negative once expired. None means unknown, not "never"."""
        if self.expires is None:
            return None
        current = now if now is not None else time.time()
        return self.expires - current


@dataclass(frozen=True)
class RobotCapabilities:
    """What the robot's hardware and firmware can do (`cap`)."""

    bin_full_detect: Any | None = None
    add_on_hw: Any | None = None
    o_mode: Any | None = None
    pose: Any | None = None
    ota: Any | None = None
    multi_pass: Any | None = None
    #: Wire key `pmaps`: a Classic robot that keeps maps of rooms says a number here, also
    #: before it has one. Seen on the i and j series and the Braava m6; a 980, a 600
    #: and a Combo Essential do not have it.
    room_maps: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RobotCapabilities:
        return cls(
            bin_full_detect=data.get("binFullDetect"),
            add_on_hw=data.get("addOnHw"),
            o_mode=data.get("oMode"),
            pose=data.get("pose"),
            ota=data.get("ota"),
            multi_pass=data.get("multiPass"),
            room_maps=data.get("pmaps"),
        )


@dataclass(frozen=True)
class RobotDigitalCapabilities:
    """What the app offers for this robot (`digiCap`). Depends on the model,
    not on the firmware. None when the login does not say."""

    smart_clean: Any | None = None
    app_ver: int | None = None
    cleaning_profiles: int | None = None
    #: Wire key `cte`: whether time estimates are worth asking for.
    cleaning_time_estimates: bool | None = None
    #: Wire key `cwia`: cleaning when nobody is at home.
    clean_while_away: bool | None = None
    #: Wire key `ddAutomation`.
    dirt_detective_automation: bool | None = None
    digital_spot: bool | None = None
    #: Suggested keep-out zones.
    koz_recommendations: bool | None = None
    matter: bool | None = None
    perspective_3d_map: bool | None = None
    pet_furniture: bool | None = None
    #: Doorway thresholds in the map editor.
    thresholds: bool | None = None
    timeline: bool | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RobotDigitalCapabilities:
        return cls(
            smart_clean=data.get("smartClean"),
            app_ver=data.get("appVer"),
            cleaning_profiles=data.get("cleaningProfiles"),
            cleaning_time_estimates=data.get("cte"),
            clean_while_away=data.get("cwia"),
            dirt_detective_automation=data.get("ddAutomation"),
            digital_spot=data.get("digiSpot"),
            koz_recommendations=data.get("kozRecommendations"),
            matter=data.get("matter"),
            perspective_3d_map=data.get("perspective3DMap"),
            pet_furniture=data.get("petFurniture"),
            thresholds=data.get("thresholds"),
            timeline=data.get("timeline"),
        )


#: Models known to be Prime. Compared by the first two characters: "R" alone
#: is used by both generations, and three characters miss variants that are
#: sold. The entries keep the length of their source.
PRIME_SKU_PREFIXES: frozenset[str] = frozenset(
    "G18 G28 N18 N28 Q35 Y35 Y41 L12 K15 R28 W15 X18 X28 F15 "
    "U10 V10 W20 Z10 Q4 Q5 F2 W3 Z2".split()
)


@dataclass(frozen=True)
class PrimeProductMode:
    """One model of the Prime app 3.2.0.

    `mode` is the app's internal name, `sku_prefix` the two characters it
    looks for, `model_name` the text of its About page and `product_name` the
    short name. The two names are iRobot's and do not always agree: the
    About page of `robot_875` says "Max 810 Series".

    `robot_615_combo` has no names here because it stands for two products;
    `prime_product_mode()` tells them apart."""

    mode: str
    sku_prefix: str
    model_name: str | None
    product_name: str | None


#: The model table of the Prime app 3.2.0, in the app's order; the first match
#: counts.
PRIME_PRODUCT_MODES: tuple[PrimeProductMode, ...] = (
    PrimeProductMode("robot_105_vac", "Q3", "Roomba® 105 Series Vac Robot", "Roomba® 105"),
    PrimeProductMode("robot_105_combo", "Y3", "Roomba® 105 Series Combo Robot", "Roomba® 105"),
    PrimeProductMode("robot_115_combo", "Y4", "Roomba® 110 Series Combo Robot", "Roomba® 115"),
    PrimeProductMode("robot_115_vac", "Q4", "Roomba® 110 Series Combo Robot", "Roomba® 115"),
    PrimeProductMode("robot_125_vac", "Q5", "Roomba® 125 Series Robot", "Roomba® 125v"),
    PrimeProductMode(
        "robot_205_vac", "U1", "Roomba® 200 DustCompactor Series Vac Robot", "Roomba® 205"
    ),
    PrimeProductMode(
        "robot_205_combo", "L1", "Roomba® 200 DustCompactor Series Combo Robot", "Roomba® 205"
    ),
    PrimeProductMode("robot_mini", "F1", "Roomba® Mini Series Cradle Robot", "Roomba® Mini"),
    PrimeProductMode("robot_mini2", "F2", "Roomba® Mini Series Cradle Robot", "Roomba® Mini"),
    PrimeProductMode("robot_405_combo", "G1", "Roomba® Plus 400 Series Combo Robot", "Roomba® 405"),
    PrimeProductMode("robot_415_combo", "G2", "Roomba® Plus 410 Series Combo Robot", "Roomba® 415"),
    PrimeProductMode("robot_504_vac", "K1", "Roomba® Max 700 Series Vac Robot", "Roomba® Max 705"),
    PrimeProductMode("robot_505_combo", "N1", "Roomba® Plus 500 Series Combo Robot", "Roomba® 500"),
    PrimeProductMode("robot_515_combo", "N2", "Roomba® Plus 510 Series Combo Robot", "Roomba® 515"),
    PrimeProductMode("robot_575_combo", "R2", "Roomba® Plus 570 Series Combo Robot", "Roomba® 575"),
    PrimeProductMode(
        "robot_725_combo", "W3", "Roomba® 725 Series Robot", "Roomba® ProClean Max 725"
    ),
    PrimeProductMode("robot_615_combo", "V1", None, None),
    PrimeProductMode("robot_705_vac", "W1", "Roomba® Max 700 Series Vac Robot", "Roomba® Max 705"),
    PrimeProductMode("robot_715_vac", "W2", "Roomba® Max 715 Series Robot", "Roomba® Max 715"),
    PrimeProductMode("robot_705_combo", "X1", "Roomba® Max 700 series Robot", "Roomba® Max 705"),
    PrimeProductMode(
        "robot_775_combo", "X2", "Roomba® Max 770 Series Combo Robot", "Roomba® Max 775"
    ),
    PrimeProductMode("robot_875", "Z1", "Roomba® Max 810 Series Combo Robot", "Roomba® 875"),
    PrimeProductMode("robot_925", "Z2", "Roomba® 925 Series Robot", "Roomba® Elite 925"),
)

#: How the app tells the two products behind `robot_615_combo` apart.
_PRIME_615_PREFIXES: tuple[str, ...] = ("V16", "V184")
_PRIME_675_PREFIXES: tuple[str, ...] = ("V10", "V185", "V186", "V187")


def prime_product_mode(sku: str | None) -> PrimeProductMode | None:
    """The app's entry for a SKU, or None for a model it does not know.

    For `robot_615_combo` the product name is that of the 615 or the 675 when
    the SKU tells, else None."""
    if not sku:
        return None
    upper = sku.upper()
    for entry in PRIME_PRODUCT_MODES:
        if upper.startswith(entry.sku_prefix):
            if entry.mode != "robot_615_combo":
                return entry
            if upper.startswith(_PRIME_615_PREFIXES):
                return PrimeProductMode(entry.mode, entry.sku_prefix, None, "Roomba® 615")
            if upper.startswith(_PRIME_675_PREFIXES):
                return PrimeProductMode(entry.mode, entry.sku_prefix, None, "Roomba® 675")
            return entry
    return None


#: Models known to be Classic, compared by the first two characters. "Platform"
#: is the name in the table of the Classic app, which lists one SKU for each; the others
#: were added from models that are sold. A match is reliable, a missing one
#: proves nothing.
CLASSIC_SKU_PREFIXES: frozenset[str] = frozenset(
    (
        "R98 "   # 980, seen
        "R11 "   # platform Atlantis
        "i11 "   # platform Eva
        "i31 "   # i3, platform Daredevil
        "i71 "   # i7, platform Lewis
        "j71 "   # j7, platform Sapphire
        "j91 "   # j9, platform Ruby
        "m61 "   # m6, platform SanMarino
        "s91 "   # s9, platform Soho
        "x01 "   # platform Stingray
        "a21 "   # platform AirbenderLite
        "p11 "   # platform AirbenderPro
        "i45 "   # i4
        "i55 "   # i5
        "i65 "   # i6+
        "i85 "   # i8, seen (i857640)
        "j55 "   # j5
        "j65 "   # j6
        "e51 "   # e5
        "e61 "   # e6
        "c75 "   # Combo j7+, seen (c755020)
        "c97 "   # Combo j9+, seen (c975860)
        "R69 "   # 600 series, seen (R694020, R671020)
        "j85 "   # j8, seen (j855020)
        "q01 "   # Vac Essential
        "y01"    # Combo Essential, seen (y014020)
    ).split()
)

#: Docks, so that one is not taken for an unknown robot.
DOCK_SKU_PREFIXES: frozenset[str] = frozenset("481 482 483".split())


_PRIME_PREFIXES_2: frozenset[str] = frozenset(p[:2].upper() for p in PRIME_SKU_PREFIXES)
_CLASSIC_PREFIXES_2: frozenset[str] = frozenset(c[:2].upper() for c in CLASSIC_SKU_PREFIXES)

if _PRIME_PREFIXES_2 & _CLASSIC_PREFIXES_2:  # pragma: no cover - guarded by a test
    raise AssertionError(
        "Prime and Classic two-character prefixes overlap: "
        f"{sorted(_PRIME_PREFIXES_2 & _CLASSIC_PREFIXES_2)}. Two characters is no longer "
        "enough to tell the generations apart."
    )

# A model the app knows must count as Prime.
if {m.sku_prefix for m in PRIME_PRODUCT_MODES} - _PRIME_PREFIXES_2:  # pragma: no cover
    raise AssertionError(
        "ProductMode prefixes missing from PRIME_SKU_PREFIXES: "
        f"{sorted({m.sku_prefix for m in PRIME_PRODUCT_MODES} - _PRIME_PREFIXES_2)}"
    )


def is_prime_sku(sku: str | None) -> bool:
    """Whether this is known to be a Prime robot. False also means "unknown";
    `sku_generation()` tells the two apart."""
    return sku is not None and sku[:2].upper() in _PRIME_PREFIXES_2


def is_classic_sku(sku: str | None) -> bool:
    """Whether this is known to be a Classic robot. False also means
    "unknown"; `sku_generation()` tells the two apart."""
    return sku is not None and sku[:2].upper() in _CLASSIC_PREFIXES_2


def sku_generation(sku: str | None) -> str:
    """"prime", "classic", "dock" or "unknown".

    Handle "unknown" as its own case: the tables do not hold every model.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#prime-classic-or-unknown"""
    if not sku:
        return "unknown"
    prefix = sku[:2].upper()
    if prefix in _PRIME_PREFIXES_2:
        return "prime"
    if prefix in _CLASSIC_PREFIXES_2:
        return "classic"
    if sku[:3] in DOCK_SKU_PREFIXES:
        return "dock"
    return "unknown"


@dataclass(frozen=True)
class RobotLoginEntry:
    """One robot of the account, from `LoginResult.robots`.

    `password` and `user_cert` are secrets of this robot. They are left out of
    the repr; keep them out of logs as well. A Classic robot's `password` is the
    one for its local connection."""

    robot_id: str | None = field(default=None, repr=False)
    password: str | None = field(default=None, repr=False)
    sku: str | None = None
    software_version: str | None = None
    name: str | None = None
    cap: RobotCapabilities | None = None
    digi_cap: RobotDigitalCapabilities | None = None
    svc_deployment_id: str | None = None
    user_cert: str | None = field(default=None, repr=False)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RobotLoginEntry:
        cap_raw = data.get("cap")
        digi_cap_raw = data.get("digiCap")
        sku, name = data.get("sku"), data.get("name")
        return cls(
            robot_id=data.get("id"),
            password=data.get("password"),
            sku=sku if isinstance(sku, str) else None,
            software_version=data.get("softwareVer"),
            name=name if isinstance(name, str) else None,
            cap=RobotCapabilities.from_json(cap_raw) if isinstance(cap_raw, dict) else None,
            digi_cap=RobotDigitalCapabilities.from_json(digi_cap_raw) if isinstance(digi_cap_raw, dict) else None,
            svc_deployment_id=data.get("svcDeplId"),
            user_cert=data.get("user_cert"),
        )


@dataclass(frozen=True)
class GigyaSession:
    """The Gigya login behind the iRobot login.

    Not part of the stable API: it exists for `obstacle_images`, which has not run
    against a robot. Its values prove the login and are left out of the repr."""

    uid: str = field(repr=False)
    signature: str = field(repr=False)
    timestamp: str = field(repr=False)
    data_center: str = ""


@dataclass(frozen=True)
class LoginResult:
    """What a login returned: the robots, their MQTT tokens, the keys for REST
    and the addresses.

    `raw` is the whole answer and holds every secret of the account. It is left
    out of the repr; do not log it.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#the-login"""

    mqtt_endpoint: str
    http_base: str
    http_base_auth: str
    credentials: CloudCredentials
    robots: dict[str, RobotLoginEntry] = field(repr=False)
    connection_tokens: list[ConnectionToken]
    #: The whole answer, with every secret in it.
    raw: dict[str, Any] = field(repr=False)
    #: The current deployment of the discovery answer: addresses and prefixes.
    deployment: dict[str, Any] = field(default_factory=dict)
    #: The account's prefix. A robot may have another one:
    #: `irbt_topic_prefix_for()`.
    irbt_topic_prefix: str | None = None
    iot_topic_prefix: str | None = None
    #: Every deployment of the discovery answer, by id such as `v011`.
    deployments: dict[str, Any] = field(default_factory=dict, repr=False)
    #: Not part of the stable API, see GigyaSession.
    gigya: GigyaSession | None = field(default=None, repr=False)
    #: Ids of robots that belong to another account. Known from the Classic app,
    #: not seen in an answer. Report their number, not the ids.
    conflicted_robots: tuple[str, ...] = field(default=(), repr=False)
    #: How many other accounts are involved, None when not said.
    conflicted_user_count: int | None = None

    def has_ownership_conflict(self) -> bool:
        """Whether the login names robots owned by another account."""
        return bool(self.conflicted_robots) or (self.conflicted_user_count or 0) > 0

    def primary_token(self) -> ConnectionToken:
        """The first MQTT token. Raises AuthError when there is none."""
        if not self.connection_tokens:
            raise AuthError("Login succeeded but no connection_tokens were returned", self.raw)
        return self.connection_tokens[0]

    def token_for_blid(self, blid: str) -> ConnectionToken:
        """The MQTT token that covers this robot, else the first one."""
        for token in self.connection_tokens:
            if blid in token.devices:
                return token
        return self.primary_token()

    def irbt_topic_prefix_for(self, blid: str) -> str | None:
        """The topic prefix for this robot, or None when the login gave none.

        It comes from the robot's own deployment. When the discovery does not list
        that one, the account's prefix is returned and a warning logged: under a
        wrong prefix commands are confirmed and ignored."""
        prefix = self.irbt_topic_prefix
        entry = self.robots.get(blid)
        robot_depl = getattr(entry, "svc_deployment_id", None)
        if not isinstance(robot_depl, str) or not robot_depl:
            return prefix
        own = self.deployments.get(robot_depl)
        own_prefix = own.get("irbtTopics") if isinstance(own, dict) else None
        if isinstance(own_prefix, str) and own_prefix:
            if own_prefix != prefix:
                _LOGGER.info(
                    "roombapy-prime: robot …%s is on deployment %s; topic prefix %s "
                    "instead of the account's %s",
                    str(blid)[-4:], robot_depl, own_prefix, prefix,
                )
            return own_prefix
        if prefix is not None and not prefix.startswith(f"{robot_depl}-"):
            _LOGGER.warning(
                "roombapy-prime: robot …%s is on deployment %s, which the discovery "
                "response does not list; using the account's topic prefix %s, which "
                "may be wrong for it (commands acknowledged and ignored)",
                str(blid)[-4:], robot_depl, prefix,
            )
        return prefix

    def primary_blid(self) -> str:
        """The id of the account's only robot.

        Raises AuthError when there are none (NO_ROBOTS) or several
        (ROBOT_AMBIGUOUS), and names them in the message."""
        if not self.robots:
            raise AuthError(
                "Login succeeded but no robots were returned"
                + _ownership_hint(self.conflicted_robots, self.conflicted_user_count),
                self.raw,
                reason=ErrorReason.NO_ROBOTS,
            )
        if len(self.robots) > 1:
            listed = "\n".join(
                f"  {mask_id(blid)}   {getattr(entry, 'name', None) or '(unnamed)'}"
                f"  (sku {getattr(entry, 'sku', None) or '?'})"
                for blid, entry in self.robots.items()
            )
            raise AuthError(
                f"This account has {len(self.robots)} robots, so there is no single obvious "
                f"target -- please name one explicitly:\n{listed}\n"
                "The full ids are the keys of `robots`.",
                self.raw,
                reason=ErrorReason.ROBOT_AMBIGUOUS,
            )
        return next(iter(self.robots.keys()))


def _parse_conflicted_robots(value: Any) -> tuple[str, ...]:
    """The ids in a list of strings, else empty: a login must not fail over
    a hint."""
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, str) and item)


def _parse_conflicted_user_count(value: Any) -> int | None:
    """A whole number from zero up, else None. A bool is not a count."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _ownership_hint(conflicted_robots: tuple[str, ...], conflicted_user_count: int | None) -> str:
    """The sentence for an error or a log line, empty without a conflict.
    Counts only, because these texts end up in public issues."""
    if not conflicted_robots and not (conflicted_user_count or 0) > 0:
        return ""
    parts = []
    if conflicted_robots:
        parts.append(f"{len(conflicted_robots)} robot(s) listed as owned by another account")
    if conflicted_user_count:
        parts.append(f"{conflicted_user_count} other account(s) involved")
    return (
        " -- the login reports an ownership conflict: " + ", ".join(parts)
        + ". Remove the robot from the other account in the iRobot app, "
        "then add it to this one."
    )


def _discovery_url(country_code: str) -> str:
    return f"https://disc-prod.iot.irobotapi.com/v1/discover/endpoints?country_code={country_code}"


#: Asked when the discovery has no login settings for a country. Accounts of
#: served countries work with those of the US.
_FALLBACK_DISCOVERY_COUNTRY = "US"


def _normalised_country(country_code: str) -> str:
    """The country code in capitals; the discovery knows no others."""
    return str(country_code or "").strip().upper()


async def _discover(
    session: aiohttp.ClientSession, country_code: str, request_timeout: float | None
) -> dict[str, Any]:
    """The endpoints for a country, or those of the fallback country when it has no
    login settings."""
    disc = await _get_discovery(session, country_code, request_timeout=request_timeout)
    if "gigya" not in disc and country_code != _FALLBACK_DISCOVERY_COUNTRY:
        _LOGGER.info(
            "iRobot's endpoint discovery has no login settings for country %r; "
            "using those of %s",
            country_code, _FALLBACK_DISCOVERY_COUNTRY,
        )
        disc = await _get_discovery(
            session, _FALLBACK_DISCOVERY_COUNTRY, request_timeout=request_timeout
        )
    if "gigya" not in disc:
        raise AuthError(
            f"iRobot's endpoint discovery has no login settings for country {country_code!r}",
            disc,
        )
    return disc


class _Endpoints(NamedTuple):
    deployment: dict[str, Any]
    gigya: dict[str, Any]
    http_base: str
    http_base_auth: str
    mqtt: str


def _read_endpoints(disc: dict[str, Any]) -> _Endpoints:
    """What the login needs from the discovery answer; AuthError when it is missing."""
    try:
        deployment = disc["deployments"][disc["current_deployment"]]
        gigya_cfg = disc["gigya"]
    except (KeyError, IndexError, TypeError) as exc:
        raise AuthError(f"Unexpected discovery response shape, missing {exc}", disc) from exc
    if not isinstance(deployment, dict) or not isinstance(gigya_cfg, dict):
        raise AuthError("Unexpected discovery response shape: deployment or gigya is not an object", disc)
    for key in ("datacenter_domain", "api_key"):
        if not gigya_cfg.get(key):
            raise AuthError(f"No gigya {key} found in discovery response", disc)
    http_base = deployment.get("httpBase")
    if not http_base:
        raise AuthError("No httpBase field found in discovery response", disc)

    mqtt_endpoint = deployment.get("mqtt") or deployment.get("mqttApp") or deployment.get("mqttAts")
    if not mqtt_endpoint:
        raise AuthError("No mqtt endpoint field found in discovery response", disc)

    http_base_auth = deployment.get("httpBaseAuth")
    if not http_base_auth:
        raise AuthError("No httpBaseAuth field found in discovery response", disc)
    return _Endpoints(deployment, gigya_cfg, http_base, http_base_auth, mqtt_endpoint)


def _read_tokens(login_result: dict[str, Any]) -> list[ConnectionToken]:
    tokens_raw = login_result.get("connection_tokens") or []
    if not isinstance(tokens_raw, list) or not all(isinstance(t, dict) for t in tokens_raw):
        raise AuthError("connection_tokens in iRobot login response is not a list of objects", login_result)
    for token in tokens_raw:
        for key in ("client_id", "iot_token", "iot_signature", "iot_authorizer_name"):
            if key not in token:
                raise AuthError(f"Missing '{key}' in an iRobot connection token", login_result)
            if not isinstance(token[key], str):
                raise AuthError(f"'{key}' in an iRobot connection token is not a text", login_result)
    return [ConnectionToken.from_json(t) for t in tokens_raw]


def _read_credentials(login_result: dict[str, Any]) -> CloudCredentials:
    creds_raw = login_result.get("credentials")
    if not creds_raw or not isinstance(creds_raw, dict):
        raise AuthError("No credentials in iRobot login response", login_result)
    # Checked here, so that a missing key fails the login and not a REST call
    # later on.
    for key in ("CognitoId", "AccessKeyId", "SecretKey", "SessionToken"):
        if key not in creds_raw:
            raise AuthError(f"Missing '{key}' in iRobot credentials response", login_result)
        if not isinstance(creds_raw[key], str):
            raise AuthError(f"'{key}' in iRobot credentials response is not a text", login_result)
    return CloudCredentials.from_json(creds_raw)


def _read_robots(login_result: dict[str, Any]) -> dict[str, RobotLoginEntry]:
    raw_robots = login_result.get("robots") or {}
    if not isinstance(raw_robots, dict) or not all(isinstance(v, dict) for v in raw_robots.values()):
        raise AuthError("robots in iRobot login response is not an object of objects", login_result)
    return {blid: RobotLoginEntry.from_json(v) for blid, v in raw_robots.items()}


async def login(
    session: aiohttp.ClientSession,
    username: str,
    password: str,
    country_code: str,
    app_id: str = _APP_ID,
    *,
    request_timeout: float | None = DEFAULT_REQUEST_TIMEOUT,
) -> LoginResult:
    """Log in and return what the cloud says about the account.

    Use `CloudAccount.login()`: it renews the login and shares it between robots.
    Raises AuthError or a subclass. `request_timeout` is in seconds for each of
    the three requests, None for no limit.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#log-in"""
    country_code = _normalised_country(country_code)
    disc = await _discover(session, country_code, request_timeout)
    endpoints = _read_endpoints(disc)
    deployment, gigya_cfg = endpoints.deployment, endpoints.gigya

    gigya_result = await _login_gigya(
        session, gigya_cfg, username, password, request_timeout=request_timeout
    )
    login_result = await _login_irobot(
        session, endpoints.http_base, gigya_result, app_id, request_timeout=request_timeout
    )

    # In this order, so that the first missing part names the error.
    connection_tokens = _read_tokens(login_result)
    credentials = _read_credentials(login_result)
    result = LoginResult(
        mqtt_endpoint=endpoints.mqtt,
        http_base=endpoints.http_base,
        http_base_auth=endpoints.http_base_auth,
        credentials=credentials,
        robots=_read_robots(login_result),
        connection_tokens=connection_tokens,
        raw=login_result,
        deployment=deployment,
        # May be missing. Shadows work without it; commands, live map and
        # mission timeline then raise RobotNotReadyError.
        irbt_topic_prefix=deployment.get("irbtTopics"),
        iot_topic_prefix=deployment.get("iotTopics"),
        deployments=(
            {k: v for k, v in disc["deployments"].items() if isinstance(v, dict)}
            if isinstance(disc.get("deployments"), dict) else {}
        ),
        gigya=GigyaSession(
            uid=str(gigya_result["uid"]),
            signature=str(gigya_result["signature"]),
            timestamp=str(gigya_result["timestamp"]),
            data_center=str(gigya_cfg["datacenter_domain"]),
        ),
        conflicted_robots=_parse_conflicted_robots(login_result.get("conflicted_robots")),
        conflicted_user_count=_parse_conflicted_user_count(login_result.get("conflicted_user_count")),
    )
    _LOGGER.info(
        "roombapy-prime: authenticated, %d robot(s) found%s",
        len(result.robots),
        _ownership_hint(result.conflicted_robots, result.conflicted_user_count),
    )
    return result


#: The login service's code for a locked account. The phrases are for answers
#: without it; the code comes first because the text is translated.
_GIGYA_LOCKOUT_CODE = 403041
_GIGYA_LOCKOUT_PHRASES = ("temporarily locked", "locked out")
#: Its code for a wrong user name or password.
_GIGYA_WRONG_LOGIN_CODE = 403042


def _is_temporary_lockout(result: dict[str, object], message: str) -> bool:
    """Whether the login service refused because the account is locked."""
    if result.get("errorCode") == _GIGYA_LOCKOUT_CODE:
        return True
    lowered = message.lower()
    return any(phrase in lowered for phrase in _GIGYA_LOCKOUT_PHRASES)


async def _login_gigya(
    session: aiohttp.ClientSession,
    gigya_cfg: dict[str, Any],
    username: str,
    password: str,
    *,
    request_timeout: float | None = DEFAULT_REQUEST_TIMEOUT,
) -> dict[str, str]:
    base = f"https://accounts.{gigya_cfg['datacenter_domain']}/accounts."
    payload = {
        "loginMode": "standard",
        "loginID": username,
        "password": password,
        "include": "profile,data,emails,subscriptions,preferences,",
        "includeUserInfo": "true",
        "targetEnv": "mobile",
        "source": "showScreenSet",
        "sdk": "ios_swift_1.3.0",
        "sessionExpiration": "-2",
        "apikey": gigya_cfg["api_key"],
    }
    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "User-Agent": _USER_AGENT_APP,
    }
    try:
        async with asyncio.timeout(request_timeout):
            async with session.post(
                f"{base}login", headers=headers, data=urllib.parse.urlencode(payload),
                # The password goes to this host and to no other.
                allow_redirects=False,
            ) as resp:
                text, status = await resp.text(), resp.status
                retry_after = _retry_after(resp)
    except (aiohttp.ClientError, TimeoutError, RuntimeError) as exc:
        _raise_transport_error(exc)

    _raise_for_status(status, text, retry_after)
    try:
        result = json.loads(text)
    except (JSONDecodeError, RecursionError) as exc:
        raise AuthError(f"Invalid Gigya response (not JSON, {len(text)} characters)") from exc
    if not isinstance(result, dict):
        raise AuthError(f"Invalid Gigya response (a {type(result).__name__}, not an object)")

    if result.get("errorCode", 0) != 0:
        message = _refusal(result)

        # Not AuthRateLimitedError, although it clears by itself: an application
        # retries that one, and every attempt can extend the lock. The text
        # starts with what to do, because log lines get cut.
        if _is_temporary_lockout(result, message):
            raise AuthCredentialsError(
                "Do not re-enter your password: this account is "
                "temporarily locked after too many login attempts, and "
                "it clears by itself, usually within minutes. Trying "
                "again now can extend it. Wait ten minutes without any "
                f"attempt, then log in once. ({message})",
                result,
                reason=ErrorReason.ACCOUNT_LOCKED,
            )

        if result.get("errorCode") == _GIGYA_WRONG_LOGIN_CODE:
            raise AuthCredentialsError(
                "The e-mail address or the password of the iRobot account is wrong. Try both "
                "in the iRobot app, and check that the country code is the one of the "
                f"account. ({message})",
                result,
            )
        raise AuthCredentialsError(f"Gigya login failed: {message}", result)

    try:
        return {
            "uid": result["UID"],
            "signature": result["UIDSignature"],
            "timestamp": result["signatureTimestamp"],
        }
    except KeyError as exc:
        raise AuthError(f"Gigya login response is missing {exc}", result) from exc


def _retry_after(resp: aiohttp.ClientResponse) -> float | None:
    # Test doubles may have none.
    return retry_after_seconds((getattr(resp, "headers", None) or {}).get("Retry-After"))


def _raise_for_status(status: int, text: str, retry_after: float | None) -> None:
    """Raise AuthError for HTTP 400 and above: that says nothing about the user name and the
    password. An answer with an `errorCode` does, whatever its status."""
    if status < 400 or '"errorCode"' in text:
        return
    reason = reason_for_status(status)
    why, then = {
        ErrorReason.RATE_LIMITED: ("asks for fewer requests", "Try again in a few minutes."),
        ErrorReason.SERVER_ERROR: ("has a problem of its own", "Try again in a few minutes."),
    }.get(reason, ("refused the request itself", "Trying again does not help; a newer version "
                   "of roombapy-prime may."))
    raise AuthError(
        f"iRobot's login service {why} (HTTP {status}). The user name and the password were not "
        f"refused. {then}", reason=reason, retry_after=retry_after)


def _refusal(result: dict[str, Any]) -> str:
    """Why a login was refused, for the error text. Without a message of the server only
    the code and the names of the fields: their values can be passwords and tokens."""
    message = result.get("errorMessage")
    if message:
        return str(message)
    return f"errorCode {result.get('errorCode')}, no message; fields: {', '.join(sorted(result))}"


async def _login_irobot(
    session: aiohttp.ClientSession,
    http_base: str,
    gigya: dict[str, str],
    app_id: str,
    *,
    request_timeout: float | None = DEFAULT_REQUEST_TIMEOUT,
) -> dict[str, Any]:
    payload = {
        "app_id": app_id,
        "app_info": {
            "device_id": app_id,
            "device_name": "python",
            "language": "en_US",
            "version": "7.16.2",
        },
        "assume_robot_ownership": "0",
        "authorizer_params": {"devices_per_token": 5},
        "gigya": {
            "signature": gigya["signature"],
            "timestamp": gigya["timestamp"],
            "uid": gigya["uid"],
        },
        # Without this the answer holds no connection tokens.
        "multiple_authorizer_token_support": True,
        "push_info": {
            "platform": "APNS",
            "push_token": "0" * 64,
            "supported_push_types": ["cr", "cse", "bf", "ae", "pm", "te", "dt"],
        },
        "skip_ownership_check": "0",
    }
    try:
        async with asyncio.timeout(request_timeout):
            async with session.post(
                f"{http_base}/v2/login",
                headers={"Content-Type": "application/json"},
                json=payload,
                allow_redirects=False,
            ) as resp:
                text, status = await resp.text(), resp.status
                retry_after = _retry_after(resp)
    except (aiohttp.ClientError, TimeoutError, RuntimeError) as exc:
        _raise_transport_error(exc)

    _raise_for_status(status, text, retry_after)
    try:
        result = json.loads(text)
    except (JSONDecodeError, RecursionError) as exc:
        raise AuthError(f"Invalid iRobot login response (not JSON, {len(text)} characters)") from exc
    if not isinstance(result, dict):
        raise AuthError(f"Invalid iRobot login response (a {type(result).__name__}, not an object)")

    if result.get("errorCode"):
        msg = _refusal(result)
        if "mqtt slot" in msg.lower():
            raise AuthRateLimitedError(
                f"Cloud auth rate-limited. Close the iRobot app and try again. ({msg})", result
            )
        raise AuthCredentialsError(f"iRobot cloud login failed: {msg}", result)

    return result
