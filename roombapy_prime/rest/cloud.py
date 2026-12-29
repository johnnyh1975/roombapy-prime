"""What the REST clients of both kinds of robots share: signing, new login, downloads."""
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
    """The value under the first of these names, or under one of them in other
    capitals: the app writes `favoriteId`, `favorite_id` and `favoriteid`."""
    for name in names:
        if name in data:
            return data[name]
    lowered = {k.lower(): v for k, v in data.items()}
    for name in names:
        if name.lower() in lowered:
            return lowered[name.lower()]
    return None


#: Where the list may be in an answer that is an object. Guessed from names in
#: the app; no answer has been seen.
_ASSOCIATION_LIST_KEYS = ("robots", "assets", "associations")


def count_associated_robots(data: Any) -> int | None:
    """How many robots an answer of `get_associated_robots_raw()` lists.

    None when its form does not say, never a guessed 0: "no robots" and "not
    understood" call for different advice."""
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
    """What the clients of both kinds of robots share.

    `session` is yours; it is not closed here. `relogin` is called once on
    HTTP 403, and the request is sent again with the new credentials; without
    it the 403 is raised. `request_timeout` is in seconds for one request,
    None for no limit; the new login does not count."""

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
        """How worn the parts of a robot are.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/parts.md#read-the-counters"""
        return RobotPartsInfo.from_json(await self.get_robot_parts_raw(blid))

    async def get_robot_parts_raw(self, blid: str) -> Any:
        """The counters of the parts as the cloud sent them."""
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
        """The names, order numbers and instructions of the parts of a model.

        `sku` must be the robot's own model: part ids belong to a model.
        `language` and `country` as in "de-DE" and "DE".
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/parts.md#name-the-parts"""
        return PartsCatalog.from_json(
            await self.get_parts_catalog_raw(sku, language, country)
        )

    async def get_parts_catalog_raw(
        self, sku: str, language: str = "en-US", country: str = "US"
    ) -> Any:
        """The parts catalogue as it was sent. It is public: the request carries no
        login."""
        return await fetch_parts_catalog_raw(
            self._session, sku, language, country, request_timeout=self._request_timeout,
        )

    async def get_favorites_raw(
        self, app_edition: str | None = "1"
    ) -> list[dict[str, Any]]:
        """The favorites as the cloud sent them."""
        url = f"{self._http_base_auth}/v1/user/favorites"
        query = {"app_edition": app_edition} if app_edition else {}
        data = await self._request("GET", url, query=query)
        return self._unwrap_favorites_payload(data)

    @staticmethod
    def _unwrap_favorites_payload(data: Any) -> list[dict[str, Any]]:
        """The list of favorites. An object without one comes back whole, so that it
        can be looked at."""
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            wrapped = data.get("favorites")
            if isinstance(wrapped, list):
                return wrapped
            return [data]
        return []

    async def get_automations_raw(self) -> Any:
        """Rules of other services and places ("when I leave, start"), no schedules.
        An empty list on every account seen; what a rule looks like is from the app.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#automations"""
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
        answered on `http_base_auth` with SigV4 since. Not yet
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
