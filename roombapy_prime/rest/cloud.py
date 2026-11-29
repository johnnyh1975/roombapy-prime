"""CloudRestClient: what both robot generations share -- SigV4 on the
API gateway, the relogin after a 403, the unsigned downloads."""
from __future__ import annotations

import json
import urllib.parse
from collections.abc import Awaitable, Callable
from typing import Any, cast

import aiohttp

from ..auth import DEFAULT_REQUEST_TIMEOUT, CloudCredentials, LoginResult
from .._redact import redact_url
from ..aws_sigv4 import AwsSigV4Signer
from ..models import (
    SignedUrl,
    PartsCatalog,
    RobotPartsInfo,
)

from ._transport import (
    _LOGGER,
    _parse_response,
    _path_segment,
    send,
)
from .content import fetch_parts_catalog_raw
from .errors import _http_error


#: What the signed request's reader answers for a 403 it may log in
#: again for, so the login runs after the timeout block.
_RELOGIN = object()

Relogin = Callable[[], Awaitable[LoginResult]]


def _either(data: dict[str, Any], *names: str) -> Any:
    """The first of several spellings that is present.

    THE MODEL'S OWN `to_json` DISAGREES WITH THE FAVOURITE PARSER. It
    writes `default`, `deleted`, `hidden` and `commanddefs`; the parser
    read `favorite_id`, `display_order` and `modification_secs`. Both
    were written from the app's source, and the parser's own docstring
    admits nobody had seen a real response.

    A favourite whose id does not parse is dropped by the caller -- so a
    mismatch here does not produce an error, it produces an account with
    no favourites. @chairstacker has seven and saw no buttons.

    Accepting both spellings costs one lookup and cannot be wrong in the
    way a choice between them can.
    """
    for name in names:
        if name in data:
            return data[name]
    # CASE-INSENSITIVE SECOND PASS, because the first one missed the
    # spelling that matters most.
    #
    # This helper was written to accept `favoriteid` beside
    # `favorite_id`. The vendor's own favourite model carries
    # `favoriteId` -- capital I -- alongside the snake form, and an
    # exact-match loop over lowercase candidates never sees it.
    #
    # A favourite whose id does not parse is dropped by the caller
    # without an error, so one capital letter is the difference between
    # seven favourites and an account that looks empty.
    lowered = {k.lower(): v for k, v in data.items()}
    for name in names:
        if name.lower() in lowered:
            return lowered[name.lower()]
    return None


#: Keys an object answer of get_associated_robots_raw() may hold its
#: list under. Guesses from the app's naming (`AssetListRequest`,
#: `fetchAssets`), checked in this order; no answer has been seen yet.
_ASSOCIATION_LIST_KEYS = ("robots", "assets", "associations")


def count_associated_robots(data: Any) -> int | None:
    """How many robots an answer of get_associated_robots_raw() lists,
    or None when its shape does not say. NEW in 0.7.1.

    A list counts its entries. An object counts the first list under
    one of _ASSOCIATION_LIST_KEYS, or -- the shape of the login's own
    `robots` -- its entries when every value is an object. Anything else
    is None, never a guess of zero: "the account has no robots" and "this
    answer is not understood" lead to different advice."""
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        for key in _ASSOCIATION_LIST_KEYS:
            listed = data.get(key)
            if isinstance(listed, list):
                return len(listed)
            if isinstance(listed, dict) and all(isinstance(v, dict) for v in listed.values()):
                return len(listed)
        if data and all(isinstance(v, dict) for v in data.values()):
            return len(data)
    return None


class CloudRestClient:
    """The signed REST surface of iRobot's cloud, shared by both robot
    generations -- the base of PrimeRestClient and ClassicRestClient.

    NEW IN 0.4.0, and only a new name for what was already here: the
    SigV4 signing, the request/response handling and the one-shot
    relogin on HTTP 403 moved out of PrimeRestClient unchanged, together
    with the three calls both generations make identically --
    get_robot_parts(), get_favorites_raw() and get_automations_raw().

    Takes an existing aiohttp.ClientSession (same one used for
    auth.login(), so cookies/connection pooling are shared) rather than
    owning its own.

    credentials: AWS Cognito credentials (see auth.CloudCredentials) --
    every request is SigV4-signed with these.

    relogin: optional async callback that's called exactly once on an
    HTTP 403, to fetch new credentials and retry the call. None
    (default) -- no automatic retry, a 403 is passed through as a
    RestError.

    request_timeout: seconds one request may take, sending to reading
    the whole answer (auth.DEFAULT_REQUEST_TIMEOUT, 30 s, unless given;
    None for no limit). A 403 relogin runs outside it, and the retried
    request gets a fresh one."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        http_base_auth: str,
        credentials: CloudCredentials,
        relogin: Relogin | None = None,
        *,
        request_timeout: float | None = DEFAULT_REQUEST_TIMEOUT,
    ) -> None:
        self._session = session
        self._http_base_auth = http_base_auth.rstrip("/")
        self._credentials = credentials
        self._relogin = relogin
        self._request_timeout = request_timeout

    async def get_robot_parts(self, blid: str) -> RobotPartsInfo:
        """GET /v1/robots/{blid}/parts -- NEW (session 15). CONFIRMED
        from the actual APK configuration file
        (res/raw/base_roomba_config.json, commandId "GetRobotParts":
        httpMethod=GET, urlPath="/v1/robots/%s/parts",
        networkList=["awsApiGateway"]) -- a primary source, not
        bytecode interpretation.

        Response shape confirmed (session 27, real live response from
        chairstacker): robot_id, num_parts, parts (list with part_id,
        counter, minutes_remaining, count_type e.g.
        "combo_missions"/"pad_washes_used"/"minutes"/"evacs",
        count_remaining, count_used, counter_category, reset_by).

        CORRECTED (session 53): actually parsed into RobotPartsInfo
        now, rather than returning raw JSON with a docstring pointing
        at a parser that was never called -- a genuine architectural
        gap found during a broader review, not new field-level
        information."""
        return RobotPartsInfo.from_json(await self.get_robot_parts_raw(blid))

    async def get_robot_parts_raw(self, blid: str) -> Any:
        """GET /v1/robots/{blid}/parts, unparsed -- the object the server
        sent, every key of it. NEW (0.4.0) for callers that keep the
        answer as it came, as ha_roomba_plus has for Classic robots:
        RobotPartsInfo carries the fields known today and drops any
        other, and converting back would lose them."""
        url = f"{self._http_base_auth}/v1/robots/{_path_segment(blid)}/parts"
        return await self._request("GET", url)

    async def _download_unsigned(self, url: str | SignedUrl, what: str) -> bytes:
        """GET a presigned URL without SigV4: the URL carries its own
        authentication, and signing it again would break it."""
        target = url.reveal() if isinstance(url, SignedUrl) else url

        async def read(resp: aiohttp.ClientResponse) -> bytes:
            if resp.status >= 400:
                raise _http_error(
                    resp.status,
                    f"HTTP {resp.status} downloading {what} from {redact_url(url)}",
                    await resp.text(),
                    getattr(resp, "headers", None),
                )
            body: bytes = await resp.read()
            return body

        return await send(self._session, "GET", target, read, timeout=self._request_timeout)

    async def get_parts_catalog(
        self, sku: str, language: str = "en-US", country: str = "US"
    ) -> PartsCatalog:
        """The parts catalogue for a model: names, care guides, shop
        links, joined to get_robot_parts()'s counters on `part_id`.
        NEW in 0.6.0; see get_parts_catalog_raw() for the request."""
        return PartsCatalog.from_json(
            await self.get_parts_catalog_raw(sku, language, country)
        )

    async def get_parts_catalog_raw(
        self, sku: str, language: str = "en-US", country: str = "US"
    ) -> Any:
        """GET content-prod.iot.irobotapi.com/v2/{language}/{country}/{sku}/parts,
        unparsed. NEW in 0.6.0.

        UNAUTHENTICATED, AND THEREFORE NOT SIGNED. The app's
        `AssetPartsRequest` goes to `ContentStackHost`, which implements
        `UnauthenticatedAPIHost`, with a Content-Type header and nothing
        else. The catalogue has answered that request live for six
        models; a SigV4 signature for another host would at best be
        ignored, so none is sent -- the same reasoning as
        download_map_bundle().

        ON BOTH CLIENTS. The Classic app's native code carries the same
        `%s/%s/%s/parts` template, and the six models that answered
        include Classic ones.

        `language` and `country` are the app's form, `de-DE` and `DE`.
        `sku` is the robot's own (`RobotSerialInfo.sku`): part ids are
        numbered per model, so a catalogue fetched for another model
        joins to the wrong parts. The catalogue does not change between
        refreshes; fetch it once per robot."""
        return await fetch_parts_catalog_raw(
            self._session, sku, language, country, request_timeout=self._request_timeout,
        )

    async def get_favorites_raw(
        self, app_edition: str | None = "1"
    ) -> list[dict[str, Any]]:
        """Same endpoint as get_favorites(), but returns the UNPARSED
        response. Added (this session) for a round-trip fidelity check:
        if a stored favorite carries fields our own models don't know
        about, parsing and re-serializing it would silently DROP them,
        and we would resend a command that is subtly less complete than
        what the app itself sends -- a failure mode that looks exactly
        like this project's central symptom (structurally valid,
        no effect, no error). Diagnostic use only; nothing in the
        library's normal path should need this."""
        url = f"{self._http_base_auth}/v1/user/favorites"
        query = {"app_edition": app_edition} if app_edition else {}
        data = await self._request("GET", url, query=query)
        # THE DIAGNOSTIC HAD THE BUG IT EXISTS TO DIAGNOSE.
        #
        # This returned `data if isinstance(data, list) else []`, so a
        # wrapped `{"favorites": [...]}` response captured as an empty
        # list -- the same shape that made get_favorites() report an
        # empty account, in the one place built to reveal it.
        #
        # A diagnostics download taken to answer "does the server return
        # anything?" therefore answered "no" whether or not it did.
        return self._unwrap_favorites_payload(data)

    @staticmethod
    def _unwrap_favorites_payload(data: Any) -> list[dict[str, Any]]:
        """The favourites list out of whatever wraps it.

        THE OUTER KEYS ARE THE FINDING when there is no list, so an
        object with no `favorites` key is handed back whole rather than
        discarded -- that is precisely the case a download is taken to
        investigate."""
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            wrapped = data.get("favorites")
            if isinstance(wrapped, list):
                return wrapped
            return [data]
        return []

    async def get_automations_raw(self) -> Any:
        """GET /v1/user/automations -- third-party triggers and
        geofencing. NOT the schedule endpoint.

        WHAT THIS SUBSYSTEM IS (APK, 2 August 2026). RoutineConstants
        holds 66 entries, and they settle the purpose: hard-coded
        service ids for August Home, Ecobee, Leviton, MyQ and Wyze;
        geofencing keys (kLatitude, kLongitude, kRadius,
        kEnterRegionLocationTriggerId); and behaviour options
        (kContinueCleaning, kPauseAndNotify, kEndJob). So: "when I leave
        the house, run favourite X", or "when Ecobee goes to Away".

        `favorite_id` and `robot_commands` in the payload show it drives
        the same command structures as favourites do.

        A DIFFERENT DATA MODEL FROM SCHEDULES, not an alternative to
        them -- automation_id vs schedule_id, time_window{hour,minute}
        vs start/end, plus service_id/trigger_id, which schedules have
        no counterpart for. Schedule management stays on
        /v1/households/{id}/settings/schedule, the only path active in
        the app's Kotlin.

        THE ENDPOINT MAY NOT BE LIVE, and that is the open question this
        method exists to settle. In liblegacyCore.so the string has
        exactly ONE reference -- a static initialiser, recognisable by
        the __cxa_atexit pattern, sitting between two IFTTT URLs. No
        reader. Same signature as `sec_message` and `koz-v1.0.0`, both
        of which turned out to be dead; actively used URLs show two or
        three real consumers.

        The app reaches the data through
        AutomationDataUseCaseImpl::fetchAllAutomations() and on across
        the Djinni boundary, so its real path is not resolvable
        statically. A second Home Assistant integration
        (a-mavrides/roomba_v4) calls this URL -- but reading its code,
        that is NOT evidence the endpoint answers. It swallows any
        exception into a debug log, defaults the result to {}, writes it
        to a debug file, and no entity ever reads it. A 404 would look
        identical to an empty response there, and nobody would notice.

        So there is currently NO evidence for or against, only an
        untested call in someone else's integration and a dead constant
        here.

        One read attempt on an account with automations configured
        settles it either way, and costs nothing if the answer is no.
        """
        url = f"{self._http_base_auth}/v1/user/automations"
        return await self._request("GET", url)

    async def get_associated_robots_raw(self) -> Any:
        """GET /v1/user/associations/robots -- the robots associated with
        the account, unparsed. NEW in 0.7.1, READ ONLY.

        WHY. This is where the Prime app 3.2.0 takes its device list
        from (`AssetListRequest`, called from the device list's
        `_fetchAssetsWithRetry`); the login answer's `robots` serves it
        only for deployments and passwords. A login that returns no
        robots is therefore not proof that the account has none, and
        this call is how to tell the two apart (ha_roomba_plus #218).

        HOST AND SIGNING [inferred]: `AssetListRequest` goes to the
        app's `BaseAuthenticatedHost`, the host of
        `AssetHealthRequest` -- which is `GET /v1/robots/{id}/parts`,
        answered on `http_base_auth` with SigV4 since session 27. Not yet
        called live.

        THE ANSWER'S SHAPE IS UNKNOWN; count_associated_robots() counts
        it without assuming one. A robot that appears only here has no
        login entry, so no deployment and no password, and cannot be
        connected from this login -- this call explains, it does not
        replace the login's list.

        The Classic app 7.18.0 has the path as a constant
        (`kGetAssociatedRobots`) and no reader; Classic accounts are
        reported by `robots` and `conflicted_robots` in the login."""
        url = f"{self._http_base_auth}/v1/user/associations/robots"
        return await self._request("GET", url)

    def _signer(self) -> AwsSigV4Signer:
        return AwsSigV4Signer(
            self._credentials.access_key_id,
            self._credentials.secret_key,
            self._credentials.session_token,
        )

    async def _request(
        self,
        method: str,
        url: str,
        query: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
        _retry: bool = True,
        compact_body: bool = False,
    ) -> Any:
        parsed = urllib.parse.urlparse(url)
        # compact_body: the Classic calls send JSON without spaces, as
        # the integration did. Every Prime call keeps json.dumps()'s
        # default -- those bytes are what the Prime field tests sent.
        separators = (",", ":") if compact_body else None
        body_str = json.dumps(body, separators=separators) if body is not None else ""
        headers = self._signer().signed_headers(
            method=method,
            service="execute-api",
            region=self._credentials.region,
            host=parsed.netloc,
            path=parsed.path,
            query_params=query or {},
            body=body_str,
        )

        request_kwargs: dict[str, Any] = {"params": query, "headers": headers}
        if body is not None:
            # NOTE: must send the EXACT same bytes we hashed for the
            # signature -- aiohttp's json= would re-serialize
            # independently (possibly different key order/whitespace)
            # and invalidate the signature. data= sends our own string
            # verbatim.
            request_kwargs["data"] = body_str.encode()

        relogin_first = _retry and self._relogin is not None

        async def read(resp: aiohttp.ClientResponse) -> Any:
            if resp.status == 403 and relogin_first:
                return _RELOGIN
            return await self._parse_response(resp)

        answer = await send(
            self._session, method, url, read, timeout=self._request_timeout, **request_kwargs
        )
        if answer is not _RELOGIN:
            return answer

        # Only a 403 with a relogin gets here -- AFTER the timeout block,
        # so a slow login does not eat the request's time, and the retry
        # below gets a timeout of its own.
        _LOGGER.debug("roombapy-prime REST: 403 -- reauthenticating")
        assert self._relogin is not None
        login_result = await self._relogin()
        self._credentials = login_result.credentials
        return await self._request(
            method, url, query, body, _retry=False, compact_body=compact_body
        )

    async def _request_object(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        """_request() for endpoints documented to answer with an object.

        THE TYPE IS A PROMISE, NOT A CHECK. The answer is returned
        unchanged, whatever it is, exactly as these methods always did;
        this only states in one place what their `-> dict[str, Any]`
        annotations claim, so `mypy --strict` can hold the rest of the
        library to it. A method that has to rely on the shape checks it
        itself (see get_pmap_umf()). The arguments pass through exactly as
        given, so every call reaches _request() in the form it always had."""
        return cast("dict[str, Any]", await self._request(method, url, **kwargs))

    async def _parse_response(self, resp: aiohttp.ClientResponse) -> Any:
        return await _parse_response(resp)
