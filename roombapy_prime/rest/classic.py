"""ClassicRestClient: the cloud calls of Classic robots."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

import aiohttp

from ..auth import DEFAULT_REQUEST_TIMEOUT, CloudCredentials
from ..errors import InvalidArgumentError
from ..models import (
    ClassicFavorite,
    ClassicMap,
    FloorPlan,
    MissionHistoryEntry,
    MissionImageReview,
    SignedUrl,
    parse_mission_history,
)

from .._redact import mask_id
from ._transport import _page, _path_segment
from . import cloud
from .cloud import CloudRestClient, Relogin
from .errors import RestError, RestHTTPError


class ClassicRestClient(CloudRestClient):
    """The cloud calls of Classic robots (900, i, s and j series).

    Get it from `CloudAccount.classic_rest()`. Commands to a Classic robot go
    over the local network with roombapy, not through this library.

    The requests are those of the Classic app. For history, favorites and
    counters they differ from the ones of `PrimeRestClient`. `app_id` is the
    app id of the login; the mission history needs it."""

    #: What the app asks the mission history for.
    MISSION_HISTORY_FILTER = cloud.MISSION_HISTORY_FILTER
    MISSION_HISTORY_DONE_CODES = cloud.MISSION_HISTORY_DONE_CODES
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

    async def list_missions(
        self, blid: str, *, limit: int | None = None, before: datetime | int | None = None,
        include_cancelled: bool = False,
    ) -> list[MissionHistoryEntry]:
        """The missions of a Classic robot as objects, newest first.

        Without `limit` and `before` all recent ones. `limit` is how many.
        `before` is the `started_at` of a mission: only older ones come back,
        100 at most unless `limit` says otherwise. Treat an error with
        `before` as "no more missions".

        Missions cancelled right after the start are left out, as in the app,
        unless a schedule started them. `include_cancelled=True` asks for them too.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md#read-the-history"""
        filter_type = None if include_cancelled else self.MISSION_HISTORY_FILTER
        limit, start = _page(limit, before)
        if limit is None and start is None:
            answer = await self.get_mission_history(blid, filter_type=filter_type)
        else:
            answer = await self.get_mission_history_page(
                blid, before=start,
                page_size=self.MISSION_HISTORY_COUNT if limit is None else limit,
                filter_type=filter_type,
            )
        return parse_mission_history(answer, from_classic=True)

    async def get_missions(
        self, blid: str, *, limit: int | None = None, before: int | None = None,
        include_canceled: bool = False,
    ) -> list[MissionHistoryEntry]:
        """The same as `list_missions()`, by its name in 1.2."""
        return await self.list_missions(
            blid, limit=limit, before=before, include_cancelled=include_canceled)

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
        """The recent missions of a Classic robot, as the list iRobot sends.
        `list_missions()` has them as objects.

        The defaults are the request of the Classic app. None leaves a key
        out; `app_id` is this client's own unless another is passed.

        The server ignores `count` and `before`: it always returns all recent
        missions. To go further back use `get_mission_history_page()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md#read-the-history-of-a-classic-robot"""
        url = f"{self._http_base_auth}/v1/{_path_segment(blid)}/missionhistory"
        # In the Classic app's own order, so that the request is the same.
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
        """One page of the missions of a Classic robot, newest first, as the
        list iRobot sends. `list_missions()` has them as objects.

        `before` is a mission's start time (seconds since 1970): only older
        missions come back. `page_size` was tried with 10 only. Treat an
        error on a later page as "no more missions".
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md#read-the-history-of-a-classic-robot"""
        url = f"{self._http_base_auth}/v1/{_path_segment(blid)}/missionhistory"
        # In the order of PrimeRestClient.get_mission_history(): the request
        # that was measured on Classic robots.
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
        """The query of both requests, in the order of the app."""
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
        return {"association_id": association_id, "mission_num": str(mission_number)}

    async def get_mission_image_review_raw(
        self, blid: str, mission_number: int, *, association_id: str | None = None,
    ) -> Any:
        """The photos of a mission as the cloud sent them. Raises RestHTTPError with
        `status` 404 when there is no review."""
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
        """What a Classic robot with a camera photographed in a mission.

        `mission_number` is `MissionHistoryEntry.mission_number`,
        `association_id` the app id, by default that of this login. A mission
        without a review gives `ReviewStatus.NO_IMAGES`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/obstacle-images.md#list-the-photos-of-a-mission"""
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
        """The address of the encrypted photos, or None.

        None can also mean that this app id has no registered key.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/obstacle-images.md#read-the-photos"""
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
        """The encrypted photos. `obstacle_images.read_bundle()` opens them.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/obstacle-images.md#read-the-photos"""
        return await self._download_unsigned(url, "image bundle")

    async def get_favorites_raw(self, app_edition: str | None = None) -> list[dict[str, Any]]:
        """The favorites as the cloud sent them. With `app_edition="1"`, the form
        for Prime, a Classic account gets nothing."""
        return await super().get_favorites_raw(app_edition=app_edition)

    async def get_favorites(self) -> list[dict[str, Any]]:
        """The favorites of a Classic account, as the cloud sent each.
        `list_favorites()` has them as objects. An answer without a list gives an
        empty list.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md#list-favorites"""
        url = f"{self._http_base_auth}/v1/user/favorites"
        data = await self._request("GET", url)
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and isinstance(data.get("favorites"), list):
            return list(data["favorites"])
        return []

    async def list_favorites(self) -> list[ClassicFavorite]:
        """The favorites of a Classic account, for all its robots.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md#favorites-of-a-classic-account"""
        return [
            ClassicFavorite.from_json(entry)
            for entry in await self.get_favorites()
            if isinstance(entry, dict)
        ]

    async def get_automations(self) -> dict[str, Any]:
        """The automations of the account as an object; `{}` for any other answer.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#automations"""
        data = await self.get_automations_raw()
        return data if isinstance(data, dict) else {}

    async def list_maps(self, blid: str) -> list[ClassicMap]:
        """The maps of a Classic robot, with their rooms and zones.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#read-the-maps-of-a-classic-robot"""
        return [
            ClassicMap.from_json(entry)
            for entry in await self.get_pmaps(blid)
            if isinstance(entry, dict)
        ]

    async def get_pmaps(self, blid: str) -> list[dict[str, Any]]:
        """The maps of a Classic robot as they were sent; `list_maps()` has them as
        objects. An empty list when the answer is no list.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#read-the-maps-of-a-classic-robot"""
        url = f"{self._http_base_auth}/v1/{_path_segment(blid)}/pmaps"
        data = await self._request(
            "GET", url, query={"visible": "true", "activeDetails": "2"}
        )
        return data if isinstance(data, list) else []

    async def get_pmap_umf(
        self, blid: str, pmap_id: str, version_id: str
    ) -> dict[str, Any]:
        """A map version of a Classic robot with the shapes of its rooms.

        Raises RestError for an empty answer too: it would be drawn as an empty map.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#read-the-maps-of-a-classic-robot"""
        url = (
            f"{self._http_base_auth}/v1/{_path_segment(blid)}"
            f"/pmaps/{_path_segment(pmap_id)}"
            f"/versions/{_path_segment(version_id)}/umf"
        )
        data = await self._request("GET", url, query={"activeDetails": "2"})
        if not isinstance(data, dict) or not data:
            raise RestError(
                f"UMF for pmap {mask_id(pmap_id)} version {version_id} is not a non-empty object "
                f"({type(data).__name__}, {len(data) if isinstance(data, (dict, list)) else '-'} entries)",
                raw_response=str(data)[:300],
            )
        return data

    async def get_floor_plan(self, blid: str, map_id: str, map_version: str) -> FloorPlan:
        """The outlines of the rooms of a map version, in metres. Raises as `get_pmap_umf()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#read-the-floor-plan"""
        return FloorPlan.from_umf(await self.get_pmap_umf(blid, map_id, map_version))

    async def set_robot_part_counter(
        self, blid: str, part_id: str, counter: int
    ) -> dict[str, Any]:
        """Set the counter of a part, in percent used: 0 is new. There is no way
        back. For a Prime robot use `PrimeRestClient.reset_robot_parts()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/parts.md#reset-a-counter"""
        url = f"{self._http_base_auth}/v1/robots/{_path_segment(blid)}/parts"
        body = {"parts": [{"part_id": str(part_id), "counter": int(counter)}]}
        data = await self._request("POST", url, body=body, compact_body=True)
        return data if isinstance(data, dict) else {}
