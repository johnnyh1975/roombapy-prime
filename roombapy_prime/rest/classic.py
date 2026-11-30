"""ClassicRestClient: the cloud calls of Classic robots."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import aiohttp

from ..auth import DEFAULT_REQUEST_TIMEOUT, CloudCredentials
from ..errors import InvalidArgumentError
from ..models import (
    MissionImageReview,
    SignedUrl,
)

from ._transport import _path_segment
from .cloud import CloudRestClient, Relogin
from .errors import RestError, RestHTTPError


class ClassicRestClient(CloudRestClient):
    """The cloud calls of Classic robots (900 series, i/s/j series).

    NEW IN 0.4.0. These are the requests ha_roomba_plus sent for Classic
    robots through its own cloud_api.py up to 4.2.12, moved here
    unchanged so both generations use one library. "Unchanged" is
    literal and tested: the query and its order, the body bytes and so
    the SigV4 signature match what 4.2.12 sent (tests/test_rest_client.py,
    "Classic parity"). All of them are confirmed on Classic hardware in
    the integration's field use.

    Controlling a Classic robot is not part of this library -- that
    stays local, over roombapy. Only its cloud calls live here.

    Classic robots use pmaps; Prime robots use a different map system
    (p2maps, PrimeRestClient.get_active_map_versions()). Where both
    generations share an endpoint but the apps send it differently --
    mission history, favorites, the part-counter write -- each client
    sends its own generation's form. Whether the Prime forms also work
    on a Classic robot is what `roombapy-prime-verify-classic-cloud`
    (tools package) measures.

    `app_id` is the id the account logged in with. The Classic app sends
    it again with every mission-history request, so the client keeps it
    and adds it by default (CloudAccount passes it in)."""

    #: What the Classic app asks mission history for by default -- the
    #: values ha_roomba_plus sent with every request up to 4.2.12.
    MISSION_HISTORY_FILTER = "omit_quickly_canceled_not_scheduled"
    MISSION_HISTORY_DONE_CODES = ("dndEnd", "returnHomeEnd")
    MISSION_HISTORY_COUNT = 100

    def __init__(
        self,
        session: aiohttp.ClientSession,
        http_base_auth: str,
        credentials: CloudCredentials,
        relogin: Relogin | None = None,
        app_id: str | None = None,
        *,
        request_timeout: float | None = DEFAULT_REQUEST_TIMEOUT,
    ) -> None:
        super().__init__(
            session, http_base_auth, credentials, relogin, request_timeout=request_timeout
        )
        self.app_id = app_id

    async def get_mission_history(
        self,
        blid: str,
        *,
        app_id: str | None = None,
        filter_type: str | None = MISSION_HISTORY_FILTER,
        supported_done_codes: Sequence[str] | None = MISSION_HISTORY_DONE_CODES,
        count: int | None = MISSION_HISTORY_COUNT,
        before: int | None = None,
    ) -> Any:
        """GET /v1/{blid}/missionhistory with the Classic parameters --
        `count` and `before` (a start time, for paging), where the Prime
        app sends `maxReports` and `exclusiveStartTimestamp`.

        The query is built in Classic's own order -- app_id, filterType,
        supportedDoneCodes, count, before -- so the request is the same
        on the wire, not merely the same set of keys.

        THE DEFAULTS ARE THE CLASSIC APP'S, so `get_mission_history(blid)`
        is the request ha_roomba_plus sent: its filter, its two done
        codes, 100 records, and the account's `app_id` (this client's
        own, unless another is passed). Pass None to leave a key out.

        `count` AND `before` DO NOTHING. Measured on a Roomba 980
        (R980040) and an i7 (i755840): 10 asked, every mission of the
        cloud's recent window returned (33 and 67); `before` answered
        with that same window again. The request is kept as it is
        because it is the one ha_roomba_plus has always sent for its
        regular refresh. To page, use get_mission_history_page().

        Returns a LIST of mission records (see
        tests/fixtures/classic_missionhistory_i3plus.json), as-is."""
        url = f"{self._http_base_auth}/v1/{_path_segment(blid)}/missionhistory"
        query: dict[str, str] = {}
        app_id = app_id if app_id is not None else self.app_id
        if app_id is not None:
            query["app_id"] = app_id
        if filter_type is not None:
            query["filterType"] = filter_type
        if supported_done_codes:
            query["supportedDoneCodes"] = ",".join(supported_done_codes)
        if count is not None:
            query["count"] = str(count)
        if before is not None:
            query["before"] = str(before)
        return await self._request("GET", url, query=query)

    async def get_mission_history_page(
        self,
        blid: str,
        *,
        before: int | None = None,
        page_size: int | None = MISSION_HISTORY_COUNT,
        filter_type: str | None = MISSION_HISTORY_FILTER,
        supported_done_codes: Sequence[str] | None = MISSION_HISTORY_DONE_CODES,
    ) -> Any:
        """GET /v1/{blid}/missionhistory with the parameters that page on
        a Classic robot. NEW IN 0.4.0b3.

        `page_size` is sent as `maxReports`, `before` (a mission start
        time; only older missions come back) as `exclusiveStartTimestamp`
        -- the names from `FetchMissionHistoryRequest`, as
        PrimeRestClient.get_mission_history() sends them. No `app_id`:
        the measurements below sent none. (The Roomba Home app 3.0.0 does
        not page at all: it asks with `app_id` and `maxAge=10`.)

        MEASURED ON TWO CLASSIC GENERATIONS with
        `roombapy-prime-verify-classic-cloud`: a Roomba 980 (R980040) and
        an i7 (i755840). Both returned exactly 10 records for 10 asked,
        then, from the oldest start time, 10 older ones with none
        repeated -- and the same fields as get_mission_history(). The
        Classic parameters did neither (see get_mission_history()).

        NOT MEASURED: a page size other than 10. The default is 100, the
        Classic app's own count. A caller that pages should treat an
        error as "no further pages" rather than as a failed refresh.

        Returns a LIST of mission records, as-is."""
        url = f"{self._http_base_auth}/v1/{_path_segment(blid)}/missionhistory"
        # PrimeRestClient.get_mission_history()'s order: maxReports,
        # filterType, exclusiveStartTimestamp, supportedDoneCodes -- the
        # request the measurements made, not merely the same keys.
        query: dict[str, str] = {}
        if page_size is not None:
            query["maxReports"] = str(page_size)
        if filter_type is not None:
            query["filterType"] = filter_type
        if before is not None:
            query["exclusiveStartTimestamp"] = str(before)
        if supported_done_codes:
            query["supportedDoneCodes"] = ",".join(supported_done_codes)
        return await self._request("GET", url, query=query)

    def _image_review_query(
        self, mission_number: int, association_id: str | None,
    ) -> dict[str, str]:
        association_id = association_id if association_id is not None else self.app_id
        if not association_id:
            raise InvalidArgumentError(
                "The obstacle image review needs the app id the account "
                "logged in with (association_id); this client has none."
            )
        if isinstance(mission_number, bool) or not isinstance(mission_number, int):
            raise InvalidArgumentError(
                f"mission_number must be a whole number (nMssn), got {mission_number!r}"
            )
        # The Classic app's order: association_id, then mission_num.
        return {"association_id": association_id, "mission_num": str(mission_number)}

    async def get_mission_image_review_raw(
        self, blid: str, mission_number: int, *, association_id: str | None = None,
    ) -> Any:
        """GET /v1/robots/{blid}/imageupload/metadata, unparsed. NEW IN 1.0.

        The query is the Classic app 7.18.0's
        (`/v1/robots/%s/imageupload/metadata?association_id=%s&mission_num=%s`,
        libcore_jni.so): `association_id` is the app id of the login
        (this client's `app_id` unless given), `mission_num` the
        mission's `nMssn` (MissionHistoryEntry.mission_number). SigV4 on
        the authenticated host, like every call here.

        Raises RestClientError with status 404 when the mission has no
        review -- get_mission_image_review() turns that into NO_IMAGES,
        as the app does."""
        url = (
            f"{self._http_base_auth}/v1/robots/{_path_segment(blid)}"
            "/imageupload/metadata"
        )
        return await self._request(
            "GET", url, query=self._image_review_query(mission_number, association_id)
        )

    async def get_mission_image_review(
        self, blid: str, mission_number: int, *, association_id: str | None = None,
    ) -> MissionImageReview:
        """The obstacle image review of one mission. NEW IN 1.0.

        A 404 is the Classic app's "no images" (ObstacleReviewStatus
        NoImages), so it returns MissionImageReview.no_images() rather
        than raising. Any other refusal raises as usual. Classic only:
        the Prime app 3.2.0 has no such review."""
        try:
            data = await self.get_mission_image_review_raw(
                blid, mission_number, association_id=association_id
            )
        except RestHTTPError as exc:
            if exc.status == 404:
                return MissionImageReview.no_images(mission_number)
            raise
        return MissionImageReview.from_json(data, mission_number)

    async def get_mission_images_url(
        self, blid: str, mission_number: int, *, association_id: str | None = None,
    ) -> SignedUrl | None:
        """Where the mission's encrypted image bundle lies, or None (404).
        NEW IN 1.0.

        GET /v1/robots/{blid}/imageupload/imagesurl with the metadata
        query; the app reads `images_url` from the answer. The bundle is
        encrypted for each registered app installation
        (obstacle_images.py). None does not mean the mission has no
        images: for an app id without a key this answered 404 while
        `get_mission_image_review()` listed one (j9+, 30 Nov 2026)."""
        url = (
            f"{self._http_base_auth}/v1/robots/{_path_segment(blid)}"
            "/imageupload/imagesurl"
        )
        try:
            data = await self._request(
                "GET", url, query=self._image_review_query(mission_number, association_id)
            )
        except RestHTTPError as exc:
            if exc.status == 404:
                return None
            raise
        value = data.get("images_url") if isinstance(data, dict) else None
        return SignedUrl(value) if isinstance(value, str) and value else None

    async def download_mission_images(self, url: str | SignedUrl) -> bytes:
        """The encrypted image bundle (`application/x-gtar`), unsigned as
        the app fetches it (`performUnauthenticatedRequest`). NEW IN 1.0.

        Decrypting it needs a registered app key: obstacle_images.py."""
        return await self._download_unsigned(url, "image bundle")

    async def get_favorites_raw(self, app_edition: str | None = None) -> list[dict[str, Any]]:
        """The Classic request: no `app_edition`. The base default,
        `app_edition=1`, is the Prime app's. Raw as in the base: an
        object with no `favorites` key comes back whole, because that
        is the case a diagnostics download is taken for."""
        return await super().get_favorites_raw(app_edition=app_edition)

    async def get_favorites(self) -> list[dict[str, Any]]:
        """The favourites as a list, and ONLY favourites: an answer with
        no list in it is no favourites, not one favourite made of the
        whole answer. That is what ha_roomba_plus built its favourite
        buttons from -- a button per entry, so an object passed through
        whole became a button with no name and no id.

        Use get_favorites_raw() to see what the server actually sent."""
        url = f"{self._http_base_auth}/v1/user/favorites"
        data = await self._request("GET", url)
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and isinstance(data.get("favorites"), list):
            return list(data["favorites"])
        return []

    async def get_automations(self) -> dict[str, Any]:
        """GET /v1/user/automations as an object; anything else comes
        back as `{}`, as it did in ha_roomba_plus. The raw answer is
        get_automations_raw()."""
        data = await self.get_automations_raw()
        return data if isinstance(data, dict) else {}

    async def get_pmaps(self, blid: str) -> list[dict[str, Any]]:
        """GET /v1/{blid}/pmaps?visible=true&activeDetails=2 -- the
        Classic persistent-map list. Each entry carries `pmap_id`,
        `active_pmapv_id` and `active_pmapv_details` (regions, zones,
        the UMF header). Anything other than a list comes back empty,
        as it did in the integration."""
        url = f"{self._http_base_auth}/v1/{_path_segment(blid)}/pmaps"
        data = await self._request(
            "GET", url, query={"visible": "true", "activeDetails": "2"}
        )
        return data if isinstance(data, list) else []

    async def get_pmap_umf(
        self, blid: str, pmap_id: str, version_id: str
    ) -> dict[str, Any]:
        """GET /v1/{blid}/pmaps/{pmap_id}/versions/{version_id}/umf
        ?activeDetails=2 -- one Classic map version in Unified Map
        Format, with room polygons (get_pmaps() regions carry metadata
        only).

        AN ANSWER THAT IS NOT A NON-EMPTY OBJECT RAISES RestError --
        including an empty body, which the request layer turns into `{}`.
        An empty dict would be read as a map with nothing on it:
        ha_roomba_plus shows a mission map from this, and a server
        answering oddly would then draw a blank map instead of saying
        the map is unavailable, which is what it said until 4.2.12."""
        url = (
            f"{self._http_base_auth}/v1/{_path_segment(blid)}"
            f"/pmaps/{_path_segment(pmap_id)}"
            f"/versions/{_path_segment(version_id)}/umf"
        )
        data = await self._request("GET", url, query={"activeDetails": "2"})
        if not isinstance(data, dict) or not data:
            raise RestError(
                f"UMF for pmap {pmap_id} version {version_id} is not a non-empty object "
                f"({type(data).__name__}, {len(data) if isinstance(data, (dict, list)) else '-'} entries)",
                raw_response=str(data)[:300],
            )
        return data

    async def set_robot_part_counter(
        self, blid: str, part_id: str, counter: int
    ) -> dict[str, Any]:
        """POST /v1/robots/{blid}/parts with the body Classic robots
        accept: `{"parts": [{"part_id": ..., "counter": ...}]}`, sent
        compact, byte for byte what the integration sent.

        `counter` is PERCENT USED, the field get_robot_parts() returns,
        so 0 means "this part is new". Measured on Classic, where two
        other bodies fail without saying so: a flat
        `{"part_id": "35"}` is answered 200 with `num_parts: 0` and
        changes nothing, and PUT/PATCH come back 403 as if the
        credentials were wrong.

        The Prime client's reset_robot_parts() sends the same body
        since 0.6.0 -- in 0.5.0 it added `robot_id` and `num_parts`,
        modelled on the response -- with json.dumps()'s spacing. The two
        stay apart because each client keeps to its own generation."""
        url = f"{self._http_base_auth}/v1/robots/{_path_segment(blid)}/parts"
        body = {"parts": [{"part_id": str(part_id), "counter": int(counter)}]}
        data = await self._request("POST", url, body=body, compact_body=True)
        return data if isinstance(data, dict) else {}
