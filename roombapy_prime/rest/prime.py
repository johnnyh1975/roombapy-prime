"""The cloud calls of Prime robots: maps, favorites, missions, schedules.

Get the client from `CloudAccount.prime_rest()`. Requests are signed with AWS
SigV4; a 403 causes one new login and one more try.
"""
from __future__ import annotations

import asyncio
import json
import math
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, time
from typing import Any

import aiohttp

from ..auth import DEFAULT_REQUEST_TIMEOUT, CloudCredentials
from ..errors import InvalidArgumentError
from ..models import (
    CleanScoreResponse,
    DNDDailySchedule,
    DNDStatusResponse,
    FavoriteV1,
    FirmwareItem,
    FloorPlan,
    Household,
    HouseholdSchedule,
    LiveMapStreamInit,
    MapEditCommandV1,
    MapEditResult,
    MapLink,
    MissionCommandType,
    MissionHistoryEntry,
    P2MapData,
    P2MapVersion,
    RobotSerialInfo,
    RoutineCommand,
    RoutinesDefaultsResponse,
    Schedule,
    ScheduleOptions,
    SchedulesResponse,
    SignedUrl,
    TimeEstimates,
    parse_active_map_versions,
    parse_map_bundle,
    parse_map_version_region_ids,
    parse_map_version_regions,
    parse_mission_history,
    parse_user_households,
)
from ..models.enums_common import _enum_or_none
from ..models.p2map_info import RoomMetadataEntry, rooms_of_map
from ..models.schedules_dnd import read_schedules
from ._schedules import change_entry, edited_options, remove_entry
from ._transport import _LOGGER, _page, _path_segment
from .errors import RestError
from .._redact import mask_id
from .cloud import (
    MISSION_HISTORY_DONE_CODES,
    MISSION_HISTORY_FILTER,
    CloudRestClient,
    Relogin,
    _either,
)
from .content import _get_content


def _flag(value: Any) -> bool | None:
    """A yes or no, None when it was not sent."""
    return None if value is None else bool(value)


class PrimeRestClient(CloudRestClient):
    """The cloud calls of Prime robots.

    Get it from `CloudAccount.prime_rest()`. What can be done with it:
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/README.md"""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        http_base_auth: str,
        credentials: CloudCredentials,
        relogin: Relogin | None = None,
        *,
        request_timeout: float | None = DEFAULT_REQUEST_TIMEOUT,
    ) -> None:
        super().__init__(
            session, http_base_auth, credentials, relogin, request_timeout=request_timeout)
        #: One change of a group of schedules at a time. The clients of an account
        #: share it.
        self._schedule_lock = asyncio.Lock()

    async def get_map_metadata(self, p2map_id: str) -> P2MapData:
        """One map with its rooms. Use its `current_map_version` for the other calls.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#list-maps-and-rooms"""
        url = f"{self._http_base_auth}/v1/p2maps/{_path_segment(p2map_id)}"
        data = await self._request("GET", url)
        return P2MapData.from_json(data)

    async def get_active_map_versions(self, blid: str) -> list[dict[str, Any]]:
        """The maps of a robot as they were sent; `list_maps()` has them as objects.
        An empty list when the answer is no list."""
        url = f"{self._http_base_auth}/v1/p2maps"
        data = await self._request("GET", url, query={"robotId": blid, "visible": "true"})
        return data if isinstance(data, list) else []

    async def get_map_version(self, map_id: str, map_version: str) -> dict[str, Any]:
        """The document of a map version as it was sent, with the names of rooms and
        zones; `get_map_region_names()` reads them. Raises RestError when the answer
        is no object."""
        url = (
            f"{self._http_base_auth}/v1/p2maps/{_path_segment(map_id)}"
            f"/versions/{_path_segment(map_version)}"
        )
        data = await self._request("GET", url)
        # So that callers only need to catch RestError.
        if not isinstance(data, dict):
            raise RestError(
                f"map version {map_version} of map {mask_id(map_id)} is not an object "
                f"({type(data).__name__})",
                raw_response=str(data)[:300],
            )
        return data

    async def get_map_region_names(self, map_id: str, map_version: str) -> dict[str, str]:
        """{id: name} of the rooms and zones of a map version. Those without a name
        are left out.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#list-maps-and-rooms"""
        return parse_map_version_regions(await self.get_map_version(map_id, map_version))

    async def get_map_region_ids(self, map_id: str, map_version: str) -> list[str]:
        """The id of every room and zone of a map version, named or not."""
        return parse_map_version_region_ids(await self.get_map_version(map_id, map_version))

    async def get_map_geojson_link(self, map_id: str, map_version: str) -> dict[str, Any]:
        """The link to the floor plan as it was sent, under `map_url`;
        `get_map_link()` has it as an object."""
        url = f"{self._http_base_auth}/v1/p2maps/{_path_segment(map_id)}/versions/{_path_segment(map_version)}/geojson"
        return await self._request_object("GET", url, query={"response_type": "link"})

    async def get_map_link(self, map_id: str, map_version: str) -> MapLink:
        """The link to the floor plan, for `download_map_bundle()`. `url` prints
        without its signature, and is None when there was none.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#read-the-floor-plan"""
        return MapLink.from_json(await self.get_map_geojson_link(map_id, map_version))

    async def get_floor_plan(self, map_id: str, map_version: str) -> FloorPlan:
        """The outlines of the rooms of a map version, in metres. Two requests. Raises RestError
        also when there is no floor plan or it cannot be read.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#read-the-floor-plan"""
        link = await self.get_map_link(map_id, map_version)
        if link.url is None:
            raise RestError(f"The cloud has no floor plan for map {mask_id(map_id)}")
        try:
            return FloorPlan.from_layers(parse_map_bundle(await self.download_map_bundle(link.url)))
        except ValueError as err:
            raise RestError(f"The floor plan of map {mask_id(map_id)} cannot be read: {err}") from err

    async def list_maps(self, blid: str) -> list[P2MapVersion]:
        """The maps of a robot.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#list-maps-and-rooms"""
        return parse_active_map_versions(await self.get_active_map_versions(blid))

    async def list_rooms(self, map_id: str) -> list[RoomMetadataEntry]:
        """The rooms and zones a map has now, by the names of the app. Two requests: the
        list on the map alone can miss rooms, and keep some that were merged.

        When the second cannot be read, that list alone, with a warning in the log.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#list-maps-and-rooms"""
        return (await self._map_and_rooms(map_id))[1]

    async def _map_and_rooms(self, map_id: str) -> tuple[P2MapData, list[RoomMetadataEntry]]:
        details = await self.get_map_metadata(map_id)
        try:
            return details, await self._rooms_now(map_id, details)
        except RestError as err:
            _LOGGER.warning(
                "roombapy-prime: could not read the current version of map %s (%s); its rooms "
                "may be out of date", mask_id(map_id), err,
            )
            return details, list(details.rooms_metadata)

    async def _rooms_now(self, map_id: str, details: P2MapData) -> list[RoomMetadataEntry]:
        version = details.current_map_version
        if not version:
            return list(details.rooms_metadata)
        return rooms_of_map(details, await self.get_map_version(map_id, version))

    async def _rooms_to_clean(self, map_id: str) -> list[RoomMetadataEntry]:
        """`list_rooms()` for a command: an id from a list that is out of date can be
        another room by now, so this raises RestError instead."""
        return await self._rooms_now(map_id, await self.get_map_metadata(map_id))

    async def get_map_raw_link(
        self, map_id: str, map_version: str, response_type: str | None = "link"
    ) -> dict[str, Any]:
        """The link to a map version in iRobot's own format. Nobody has read one yet,
        so what it holds is not known."""
        url = (
            f"{self._http_base_auth}/v1/p2maps/{_path_segment(map_id)}"
            f"/versions/{_path_segment(map_version)}/raw"
        )
        query = {"response_type": response_type} if response_type else {}
        return await self._request_object("GET", url, query=query)

    async def download_map_bundle(self, url: str | SignedUrl) -> bytes:
        """The floor plan behind a link, as bytes for `parse_map_bundle()`.

        The address is signed already, so it is fetched without the account's
        signature."""
        return await self._download_unsigned(url, "map bundle")

    async def set_map_name(self, p2map_id: str, name: str) -> dict[str, Any]:
        """Renames a map."""
        return await self._post_settings(p2map_id, {"name": name})

    async def set_map_orientation(self, p2map_id: str, orientation_rad: float) -> dict[str, Any]:
        """Turns a map in the app. The angle is brought into the range -pi to pi."""
        two_pi = 6.283185307179586
        pi = 3.141592653589793
        clamped = orientation_rad - (math.ceil((orientation_rad + pi) / two_pi) - 1) * 2 * pi
        return await self._post_settings(p2map_id, {"user_orientation_rad": clamped})

    async def delete_map(self, p2map_id: str) -> dict[str, Any]:
        """Hides a map: it sets `visible` to false, as the app does to delete one."""
        return await self._post_settings(p2map_id, {"visible": False})

    async def _post_settings(self, p2map_id: str, body: dict[str, Any]) -> dict[str, Any]:
        url = f"{self._http_base_auth}/v1/p2maps/{_path_segment(p2map_id)}/settings"
        return await self._request_object("POST", url, query={"trigger_fast_updates": "true"}, body=body)

    async def edit_map(
        self, p2map_id: str, command: MapEditCommandV1,
        response_type: str | None = "link",
    ) -> dict[str, Any]:
        """Changes a map and returns the answer as it was sent; `edit_map_checked()`
        reads it.

        `response_type` "link" asks for the address of the new floor plan; None leaves
        it out.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#edit-commands"""
        url = f"{self._http_base_auth}/v1/p2maps/{_path_segment(p2map_id)}/versions"
        body: dict[str, Any] = {"edit_cmd": command.to_v1_command_body()}
        if response_type is not None:
            body["response_type"] = response_type
        return await self._request_object("POST", url, body=body)

    async def edit_map_checked(
        self, p2map_id: str, command: MapEditCommandV1, response_type: str | None = "link"
    ) -> MapEditResult:
        """Changes a map. Check `is_error` of the answer: a refusal can come without
        an exception.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#answer-to-an-edit"""
        return MapEditResult.from_json(await self.edit_map(p2map_id, command, response_type=response_type))

    async def get_live_map_stream(self, blid: str) -> LiveMapStreamInit:
        """Asks the robot to send its live map for about another minute.
        `PrimeRobot.watch_live_map()` does this by itself."""
        url = f"{self._http_base_auth}/v1/p2maps/livemap"
        data = await self._request("GET", url, query={"robotId": blid})
        return LiveMapStreamInit.from_json(data)

    # --- Favorites (FavoriteV1) -------------------------------------------

    #: The app sends `app_edition=1`. What another value gives on Prime is not known;
    #: Classic accounts get nothing with it.
    _FAVORITES_QUERY = {"app_edition": "1"}

    async def get_favorites(
        self, app_edition: str | None = "1"
    ) -> list[FavoriteV1]:
        """The favorites of the account.

        A favorite that cannot be read is left out, with a warning that names it.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md#list-favorites"""
        url = f"{self._http_base_auth}/v1/user/favorites"
        query = {"app_edition": app_edition} if app_edition else {}
        data = await self._request("GET", url, query=query)
        # The list comes plain or inside an object.
        if isinstance(data, dict):
            raw_list = data.get("favorites") or []
            if not isinstance(raw_list, list):
                raw_list = []
            if not raw_list:
                _LOGGER.debug(
                    "roombapy-prime: favorites response was an object with "
                    "no 'favorites' key -- keys were %s",
                    sorted(data),
                )
        elif isinstance(data, list):
            raw_list = data
        else:
            _LOGGER.warning(
                "roombapy-prime: /v1/user/favorites returned %s -- neither a "
                "list nor an object, treating as no favorites",
                type(data).__name__,
            )
            raw_list = []
        parsed: list[FavoriteV1] = []
        for item in raw_list:
            try:
                parsed.append(self._favorite_from_json(item))
            # One odd favorite must not hide the others.
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning(
                    "roombapy-prime: skipping a favorite that failed to "
                    "parse (id=%s): %s",
                    (item or {}).get("favorite_id") if isinstance(item, dict) else None,
                    err,
                )
        if raw_list and not parsed:
            _LOGGER.warning(
                "roombapy-prime: the server returned %d favorite(s) and none "
                "could be parsed -- this looks like an empty account and is not",
                len(raw_list),
            )
        return parsed

    async def list_favorites(self) -> list[FavoriteV1]:
        """The favorites of the account, for all its Prime robots. The same as
        `get_favorites()`, by the name that the Classic client has for it, too.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md#list-favorites"""
        return await self.get_favorites()

    async def create_favorite(self, favorite: FavoriteV1) -> dict[str, Any]:
        """Create a favorite; `answer["favorite_id"]` is its id.

        Give it a command: the app does not show a favorite without one.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md#create-a-favorite"""
        url = f"{self._http_base_auth}/v1/user/favorites"
        return await self._request_object(
            "POST", url, query=self._FAVORITES_QUERY, body=favorite.to_json()
        )

    async def update_favorite(self, favorite_id: str, favorite: FavoriteV1) -> dict[str, Any]:
        """Replace a favorite. Start from one of `get_favorites()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md#change-a-favorite"""
        url = f"{self._http_base_auth}/v1/user/favorites/{_path_segment(favorite_id)}"
        return await self._request_object(
            "PUT", url, query=self._FAVORITES_QUERY, body=favorite.to_json()
        )

    async def delete_favorite(self, favorite_id: str) -> dict[str, Any]:
        """Delete a favorite."""
        url = f"{self._http_base_auth}/v1/user/favorites/{_path_segment(favorite_id)}"
        return await self._request_object("DELETE", url, query=self._FAVORITES_QUERY)

    async def order_favorite(
        self,
        favorite_id: str,
        *,
        insert_at: int | None = None,
        insert_before: str | None = None,
        insert_after: str | None = None,
    ) -> dict[str, Any]:
        """Move a favorite in the list. Give one of the three places; whether the
        cloud takes several was not tried."""
        url = f"{self._http_base_auth}/v1/user/favorites/{_path_segment(favorite_id)}/order"
        query = dict(self._FAVORITES_QUERY)
        if insert_at is not None:
            query["insert_at"] = str(insert_at)
        if insert_before is not None:
            query["insert_before"] = insert_before
        if insert_after is not None:
            query["insert_after"] = insert_after
        return await self._request_object("PUT", url, query=query)

    async def list_missions(
        self, blid: str, *, limit: int | None = None, before: datetime | int | None = None,
        include_cancelled: bool = False,
    ) -> list[MissionHistoryEntry]:
        """The missions of a Prime robot as objects, in the order of the answer.

        `limit` is how many. `before` is the `started_at` of a mission: only
        older ones come back.

        Missions cancelled right after the start are left out, as in the app,
        unless a schedule started them. `include_cancelled=True` asks for them too.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md#read-the-history"""
        limit, start = _page(limit, before)
        return parse_mission_history(
            await self.get_mission_history(
                blid, max_reports=limit, exclusive_start_timestamp=start,
                filter_type=None if include_cancelled else MISSION_HISTORY_FILTER,
                supported_done_codes=list(MISSION_HISTORY_DONE_CODES),
            ),
            from_classic=False,
        )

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
        max_reports: int | None = None,
        max_age: int | None = None,
        filter_type: str | None = None,
        exclusive_start_timestamp: int | None = None,
        supported_done_codes: list[str] | None = None,
    ) -> Any:
        """The missions of a Prime robot, as the list iRobot sends.
        `list_missions()` has them as objects.

        `max_reports` limits the number of missions,
        `exclusive_start_timestamp` returns only those that started before it
        (seconds since 1970). `filter_type` and `supported_done_codes` are
        what the app sends: "omit_quickly_canceled_not_scheduled" and
        ["dndEnd", "returnHomeEnd"]. `max_age` is known from the app only.

        For a Classic robot use `ClassicRestClient`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md"""
        url = f"{self._http_base_auth}/v1/{_path_segment(blid)}/missionhistory"
        query: dict[str, str] = {}
        if max_reports is not None:
            query["maxReports"] = str(max_reports)
        if max_age is not None:
            query["maxAge"] = str(max_age)
        if filter_type is not None:
            query["filterType"] = filter_type
        if exclusive_start_timestamp is not None:
            query["exclusiveStartTimestamp"] = str(exclusive_start_timestamp)
        if supported_done_codes:
            query["supportedDoneCodes"] = ",".join(supported_done_codes)
        return await self._request("GET", url, query=query)

    async def _household(self, household_id: str | None) -> str:
        """The household that is meant: this one, or the only one there is."""
        if household_id is not None:
            return household_id
        known = [one.household_id for one in await self.get_households() if one.household_id]
        if len(known) != 1:
            raise InvalidArgumentError(
                f"The account has {len(known)} households. Pass household_id=; "
                "get_households() lists them."
            )
        return known[0]

    async def list_schedules(self, household_id: str | None = None) -> list[Schedule]:
        """The schedules of a household: of the only one on the account, or of
        `household_id`. They are for all its robots; `robot_id` says for which.

        Raises InvalidArgumentError when the account has several households and none was
        given.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#read-the-schedule"""
        household = await self._household(household_id)
        return read_schedules(household, await self.get_schedules(household))

    async def set_schedule_enabled(self, schedule: Schedule, enabled: bool) -> None:
        """Turns a schedule of `list_schedules()` on or off. Nothing else changes, also
        for the others of its group.

        The cloud takes a group only as a whole. So this reads it again first, and two
        changes at once through one account wait for each other; a change in the app at
        the same moment can be lost.

        Raises InvalidArgumentError and sends nothing when the schedule is gone.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#turn-a-schedule-on-or-off"""
        await change_entry(self, schedule, lambda options: {**options, "enabled": enabled})

    async def edit_schedule(
        self, schedule: Schedule, edit: Callable[[ScheduleOptions], ScheduleOptions]
    ) -> Schedule:
        """Changes what `robot.change_schedule()` has no argument for, such as the frequency:
        `edit` gets the schedule as the cloud has it now and returns the new one, made with
        `replace()`. Only what differs is changed. Returns the schedule as it was sent.

        Reads, waits and raises as `set_schedule_enabled()`. Nothing is sent when `edit` raises.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#change-a-schedule"""
        return await change_entry(self, schedule, lambda options: edited_options(options, edit))

    async def remove_schedule(self, schedule: Schedule) -> None:
        """Deletes one schedule of `list_schedules()`. The others of its group stay, which
        `delete_schedule()` deletes too. Reads, waits and raises as `set_schedule_enabled()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#add-or-delete-a-schedule"""
        await remove_entry(self, schedule)

    async def _put_schedules(
        self, household_id: str, household_schedule_id: str, schedules: list[dict[str, Any]]
    ) -> dict[str, Any]:
        url = f"{self._http_base_auth}/v1/households/{_path_segment(household_id)}/settings/schedule/{_path_segment(household_schedule_id)}"
        return await self._request_object("PUT", url, body={"schedules": schedules})

    async def get_schedules(self, household_id: str) -> SchedulesResponse:
        """The schedules of a household, in groups. `list_schedules()` has them as
        objects.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#read-the-schedule"""
        url = f"{self._http_base_auth}/v1/households/{_path_segment(household_id)}/settings/schedule"
        data = await self._request("GET", url)
        return SchedulesResponse.from_json(data)

    async def get_schedules_raw(self, household_id: str) -> Any:
        """The answer behind `get_schedules()`, unread. Use it when the app shows
        schedules and `get_schedules()` none."""
        url = f"{self._http_base_auth}/v1/households/{_path_segment(household_id)}/settings/schedule"
        return await self._request("GET", url)

    async def delete_schedule(self, household_id: str, household_schedule_id: str) -> dict[str, Any]:
        """Deletes a group of schedules by its `household_schedule_id`. The
        `schedule_id` inside looks alike and gives HTTP 500.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#add-or-delete-a-schedule"""
        url = f"{self._http_base_auth}/v1/households/{_path_segment(household_id)}/settings/schedule/{_path_segment(household_schedule_id)}"
        return await self._request_object("DELETE", url)

    async def create_schedules(self, household_id: str, schedules: list[ScheduleOptions]) -> dict[str, Any]:
        """Adds a schedule. ONE PER CALL: of several the server keeps only the last,
        without an error. Build it from an existing one.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#add-or-delete-a-schedule"""
        if len(schedules) > 1:
            _LOGGER.warning(
                "create_schedules(): %d schedules in one call. The server "
                "returns 200 and keeps only the last -- send one per call, "
                "or the earlier ones are lost without an error",
                len(schedules),
            )
        url = f"{self._http_base_auth}/v1/households/{_path_segment(household_id)}/settings/schedule"
        body = {"schedules": [{"options": s.to_json()} for s in schedules]}
        return await self._request_object("POST", url, body=body)

    async def update_schedules(
        self, household_id: str, household_schedule_id: str, schedules: list[HouseholdSchedule]
    ) -> dict[str, Any]:
        """Replaces the entries of a group. Send ALL of them, changed or not.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#change-a-schedule"""
        return await self._put_schedules(
            household_id, household_schedule_id, [s.to_json() for s in schedules])

    async def get_households(self) -> list[Household]:
        """The households of the account, with their robots and users.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#read-the-schedule"""
        return parse_user_households(await self.get_user_households())

    async def get_user_households(self) -> dict[str, Any]:
        """The household as it was sent; `get_households()` has it as an object.
        `PrimeRobot.get_household_id()` gives the id that schedules and quiet
        times need."""
        url = f"{self._http_base_auth}/v1/user/households"
        return await self._request_object("GET", url)

    async def get_dnd_settings(self, household_id: str) -> DNDStatusResponse:
        """The quiet times of a household.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#set-quiet-times"""
        url = f"{self._http_base_auth}/v1/households/{_path_segment(household_id)}/settings/dnd"
        data = await self._request("GET", url)
        return DNDStatusResponse.from_json(data)

    async def set_quiet_times(
        self, start: time, end: time, household_id: str | None = None
    ) -> None:
        """Keeps the robots of a household quiet every day from `start` to `end`:
        `set_quiet_times(time(22), time(7, 30))`. The household as in
        `list_schedules()`. Raises InvalidArgumentError for anything but a time of day.

        Provisional: nobody has done it successfully yet, so a minor release may change this
        call. `get_dnd_settings()` says whether it took.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#set-quiet-times"""
        for name, value in (("start", start), ("end", end)):
            if not isinstance(value, time) or value.tzinfo is not None:
                raise InvalidArgumentError(
                    f"{name} is a datetime.time on the robots' clock, without a time zone; not {value!r}")
        quiet = DNDDailySchedule.from_clock(start.hour, start.minute, end.hour, end.minute)
        await self.set_dnd_settings(await self._household(household_id), quiet.to_json())

    async def get_dnd_settings_raw(self, household_id: str) -> Any:
        """The answer behind `get_dnd_settings()`, unread."""
        url = f"{self._http_base_auth}/v1/households/{_path_segment(household_id)}/settings/dnd"
        return await self._request("GET", url)

    async def set_dnd_settings(self, household_id: str, settings: dict[str, Any]) -> dict[str, Any]:
        """Sets the quiet times. `settings` is `DNDDailySchedule(...).to_json()` or
        `DNDEndsAt(...).to_json()`, never both. The form is from the app; nobody has
        done it successfully yet.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#set-quiet-times"""
        url = f"{self._http_base_auth}/v1/households/{_path_segment(household_id)}/settings/dnd"
        return await self._request_object("PUT", url, body=settings)

    async def get_cleaning_profiles(self, asset_id: str, p2map_id: str | None = None) -> dict[str, Any]:
        """What the levels of cleaning mean on a robot, as the cloud sent it.

        `asset_id` is the id of the robot. Without a map there is no "smart" in
        the answer. `CleaningProfile.from_json()` reads one entry.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md#cleaning-profiles"""
        url = f"{self._http_base_auth}/v1/profiles"
        query = {"robotId": asset_id}
        if p2map_id:
            query["includeSmart"] = "true"
            query["p2map_id"] = p2map_id
        else:
            query["includeSmart"] = "false"
        return await self._request_object("GET", url, query=query)

    async def get_default_routines(self, p2map_id: str) -> RoutinesDefaultsResponse:
        """iRobot's suggestions for a map, and the usual settings of its rooms.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md#read-the-suggestions"""
        url = f"{self._http_base_auth}/v1/p2maps/{_path_segment(p2map_id)}/routines/defaults"
        data = await self._request("GET", url)
        return RoutinesDefaultsResponse.from_json(data)

    async def get_firmware_raw(
        self,
        sku: str | None = None,
        software_ver: str | None = None,
        track: str | None = None,
        dock_fw_ver: str | None = None,
        dock_fw_ver_sec: str | None = None,
        dock_hw_rev: str | None = None,
    ) -> Any:
        """The firmware catalogue as it was sent. `get_firmware()` reads it.

        The catalogue is public: the request carries no login.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#look-for-new-firmware"""
        from urllib.parse import urlencode  # noqa: PLC0415

        # The same for every account; the login answer does not name this host.
        base = "https://content-prod.iot.irobotapi.com/v2/firmware"

        params: dict[str, str] = {}
        if sku:
            params["sku"] = sku
        if software_ver:
            params["softwareVer"] = software_ver
        for key, value in (
            ("track", track),
            ("dockFwVer", dock_fw_ver),
            ("dockFwVerSec", dock_fw_ver_sec),
            ("dockHwRev", dock_hw_rev),
        ):
            if value is not None:
                params[key] = value

        return await _get_content(
            self._session, f"{base}?{urlencode(params)}", self._request_timeout
        )


    async def get_firmware(self, sku: str | None = None) -> list[FirmwareItem]:
        """Firmware releases for a model; an empty list when the catalogue has
        none.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#look-for-new-firmware"""
        raw = await self.get_firmware_raw(sku)
        items = raw.get("firmware") if isinstance(raw, dict) else None
        if not isinstance(items, list):
            return []
        return [FirmwareItem.from_json(item) for item in items if isinstance(item, dict)]
    async def reset_robot_parts(
        self,
        blid: str,
        part_ids: Sequence[str],
        counters: Mapping[str, int] | None = None,
    ) -> dict[str, Any]:
        """Set the counters of these parts to new, or to what `counters` says, in
        percent used. There is no way back.

        Raises InvalidArgumentError when no part is named. For a Classic robot
        use `ClassicRestClient.set_robot_part_counter()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/parts.md#reset-a-counter"""
        ids = [str(part_id) for part_id in part_ids]
        if not ids or not all(ids):
            raise InvalidArgumentError("reset_robot_parts() needs at least one part id")
        url = f"{self._http_base_auth}/v1/robots/{_path_segment(blid)}/parts"
        # So that {35: 5} and {"35": 5} mean the same.
        values = {str(k): v for k, v in (counters or {}).items()}
        body = {
            "parts": [
                {"part_id": part_id, "counter": int(values.get(part_id, 0))}
                for part_id in ids
            ]
        }
        return await self._request_object("POST", url, body=body)

    async def get_serial_number_data(self, blid: str) -> RobotSerialInfo:
        """Serial number, model and name of a robot. Do not log the answer.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/parts.md#read-the-serial-number"""
        url = f"{self._http_base_auth}/v1/robots"
        data = await self._request("GET", url, query={"robot_id": blid})
        return RobotSerialInfo.from_json(data)

    async def poll_echo_value(self, blid: str) -> dict[str, Any]:
        """Does not make the robot chime, despite its name. Use
        `PrimeRobot.send_simple_command("find")`."""
        url = f"{self._http_base_auth}/v1/robots/{_path_segment(blid)}/echo"
        return await self._request_object("POST", url)

    async def get_room_times(self, blid: str) -> TimeEstimates:
        """How long each room of a robot takes, for each combination of settings.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md#ask-how-long-a-room-takes"""
        return TimeEstimates.from_json(await self.get_time_estimates(blid))

    async def get_time_estimates(
        self,
        blid: str,
        smart_map_id: str | None = None,
        region_id: str | None = None,
        zone_id: str | None = None,
    ) -> dict[str, Any]:
        """How long each room takes, for each combination of settings, as the
        cloud sent it. `get_room_times()` has it as an object.

        Without a map, room or zone the answer holds all of them; only that
        form was seen to work.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md#ask-how-long-a-room-takes"""
        url = f"{self._http_base_auth}/v1/time-estimates"
        body: dict[str, Any] = {"robot_id": blid}
        if smart_map_id is not None:
            body["smart_map_id"] = smart_map_id
        if region_id is not None:
            body["region_id"] = region_id
        if zone_id is not None:
            body["zone_id"] = zone_id
        return await self._request_object("POST", url, body=body)

    async def get_clean_score(self, p2map_id: str) -> CleanScoreResponse:
        """How dirty each room of a map is. A high value means dirty.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#find-dirty-rooms"""
        return CleanScoreResponse.from_json(await self.get_clean_score_raw(p2map_id))

    async def get_clean_score_raw(self, p2map_id: str) -> Any:
        """How dirty each room of a map is, as it was sent;
        `get_clean_score()` has it as an object. A high value means dirty.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#find-dirty-rooms"""
        url = f"{self._http_base_auth}/v1/p2maps/clean-score"
        return await self._request("GET", url, query={"p2map_id": p2map_id})

    async def reset_robot(
        self,
        blid: str,
        robot_password: str | None = None,
        synchronous: bool | None = None,
        send_wipe: bool | None = None,
    ) -> dict[str, Any]:
        """Reset the robot. NOBODY HAS TRIED THIS, and it may erase the robot.

        `send_wipe` decides whether it is erased, `synchronous` whether the answer
        waits for the end. Without arguments the cloud decides. `robot_password`
        is only for older versions of the app.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/parts.md#other-calls"""
        url = f"{self._http_base_auth}/v1/{_path_segment(blid)}/reset"
        body: dict[str, Any] = {}
        if robot_password is not None:
            body["robot_password"] = robot_password
        if synchronous is not None:
            body["synchronous"] = synchronous
        if send_wipe is not None:
            body["send_wipe"] = send_wipe
        if not body:
            return await self._request_object("POST", url)
        return await self._request_object("POST", url, body=body)

    async def get_notifications(self, blid: str, app_version: str = "2.2.4") -> dict[str, Any]:
        """The messages of the app about a robot, as the cloud sent them: mostly
        surveys and advertising. What the robot does comes from
        `PrimeRobot.watch_mission_timeline()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/parts.md#other-calls"""
        url = f"{self._http_base_auth}/v1/robots/{_path_segment(blid)}/timeline"
        return await self._request_object(
            "GET",
            url,
            query={
                "event_type": "HKC",
                "details_type_filter": "all",
                "app_version": app_version,
                "limit": "50",
            },
        )

    @staticmethod
    def _favorite_from_json(data: dict[str, Any]) -> FavoriteV1:
        """A favorite from its JSON. A command comes as an object or as JSON in a
        text; one that is neither is left out."""
        command_defs_raw = _either(data, "commanddefs", "command_defs") or []
        decoded: list[Any] = []
        for entry in command_defs_raw:
            if not isinstance(entry, str):
                decoded.append(entry)
                continue
            try:
                decoded.append(json.loads(entry))
            except ValueError:
                _LOGGER.warning(
                    "roombapy-prime: skipping a command def that is not "
                    "valid JSON on favorite %s",
                    _either(data, "favoriteid", "favorite_id", "id"),
                )
        readable = [c for c in decoded if isinstance(c, dict)]
        unreadable = len(command_defs_raw) - len(readable)
        return FavoriteV1(
            favorite_id=_either(data, "favoriteid", "favorite_id", "id"),
            name=data.get("name"),
            color=data.get("color"),
            icon=data.get("icon"),
            order=data.get("order"),
            display_order=_either(data, "display_order", "displayorder"),
            is_default=_flag(data.get("default")),
            is_deleted=_flag(data.get("deleted")),
            is_hidden=_flag(data.get("hidden")),
            modification_secs=_either(
                data, "modification_secs", "modificationsecs"
            ),
            version=data.get("version"),
            command_defs=[
                RoutineCommand(
                    # A command this library does not know must not cost the favorite.
                    command_type=_enum_or_none(
                        MissionCommandType, c.get("command")
                    ),
                    asset_id=c.get("robot_id", ""),
                    map_id=c.get("p2map_id"),
                    ordered=c.get("ordered", 0),
                    id_multipolys=c.get("id_multipolys"),
                    params=c.get("params"),
                    regions=c.get("regions"),
                    pmap_version_id=c.get("user_p2mapv_id"),
                    clean_all=bool(c.get("select_all", False)),
                    spot_geometry=c.get("geom"),
                    favorite_id=c.get("favorite_id"),
                    # Without `initiator` a robot ignores a command.
                    initiator=c.get("initiator") or "localApp",
                    command_id=c.get("id"),
                )
                for c in readable
            ],
            creation_timestamp=data.get("creation_timestamp"),
            last_user_modified=data.get("last_user_modified"),
            last_modified=data.get("last_modified"),
            time_estimates=None,
            unreadable_commands=unreadable,
        )
