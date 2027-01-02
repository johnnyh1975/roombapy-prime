"""The REST calls `PrimeRobot` had before 1.0, all deprecated.

They live on the REST client, `account.prime_rest()`. Each one here warns, names
its replacement and passes the call on. This module goes with 2.0; nothing is
added to it."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ._deprecation import warn_deprecated
from .models import (
    DNDStatusResponse,
    FavoriteV1,
    HouseholdSchedule,
    P2MapData,
    RobotPartsInfo,
    RobotSerialInfo,
    ScheduleOptions,
    SchedulesResponse,
    SignedUrl,
    parse_map_version_regions,
)
from .rest import PrimeRestClient


class DeprecatedRestCalls:
    """The base of `PrimeRobot` that holds its deprecated REST calls."""

    blid: str
    _rest: PrimeRestClient

    async def get_active_map_versions(self) -> list[dict[str, Any]]:
        """Deprecated: use `robot.list_maps()`, or `account.prime_rest().get_active_map_versions()`."""
        warn_deprecated(
            "PrimeRobot.get_active_map_versions()",
            "use robot.list_maps(), or account.prime_rest().get_active_map_versions(blid); REST calls live on the REST client",
        )
        return await self._rest.get_active_map_versions(self.blid)

    async def get_map_metadata(self, p2map_id: str) -> P2MapData:
        """Deprecated: use `robot.list_maps()`, or `account.prime_rest().get_map_metadata()`."""
        warn_deprecated(
            "PrimeRobot.get_map_metadata()",
            "use robot.list_maps(), or account.prime_rest().get_map_metadata(...); REST calls live on the REST client",
        )
        return await self._rest.get_map_metadata(p2map_id)

    async def get_map_region_names(
        self, map_id: str, map_version: str
    ) -> dict[str, str]:
        """Deprecated: use `robot.list_rooms()`, or `account.prime_rest().get_map_region_names()`."""
        warn_deprecated(
            "PrimeRobot.get_map_region_names()",
            "use robot.list_rooms(), or account.prime_rest().get_map_region_names(map_id, map_version); REST calls live on the REST client",
        )
        return parse_map_version_regions(
            await self._rest.get_map_version(map_id, map_version)
        )

    async def get_map_geojson_link(self, map_id: str, map_version: str) -> dict[str, Any]:
        """Deprecated: use `robot.get_floor_plan(robot_map)`, or `account.prime_rest().get_map_link()`."""
        warn_deprecated(
            "PrimeRobot.get_map_geojson_link()",
            "use robot.get_floor_plan(robot_map), or account.prime_rest().get_map_link(map_id, map_version), which returns a MapLink; REST calls live on the REST client",
        )
        return await self._rest.get_map_geojson_link(map_id, map_version)

    async def download_map_bundle(self, url: str | SignedUrl) -> bytes:
        """Deprecated: use `account.prime_rest().download_map_bundle()`."""
        warn_deprecated(
            "PrimeRobot.download_map_bundle()",
            "use account.prime_rest().download_map_bundle(url); REST calls live on the REST client",
        )
        return await self._rest.download_map_bundle(url)

    async def get_favorites(
        self, app_edition: str | None = "1"
    ) -> list[FavoriteV1]:
        """Deprecated: use `robot.list_favorites()`, or `account.prime_rest().get_favorites()`."""
        warn_deprecated(
            "PrimeRobot.get_favorites()",
            "use robot.list_favorites(), or account.prime_rest().get_favorites(); REST calls live on the REST client",
        )
        # Only forwarded when it differs from the client's own default,
        # so the plain call stays a plain call.
        if app_edition == "1":
            return await self._rest.get_favorites()
        return await self._rest.get_favorites(app_edition)

    async def get_favorites_raw(
        self, app_edition: str | None = "1"
    ) -> list[dict[str, Any]]:
        """Deprecated: use `account.prime_rest().get_favorites_raw()`."""
        warn_deprecated(
            "PrimeRobot.get_favorites_raw()",
            "use account.prime_rest().get_favorites_raw(); REST calls live on the REST client",
        )
        if app_edition == "1":
            return await self._rest.get_favorites_raw()
        return await self._rest.get_favorites_raw(app_edition)

    async def get_mission_history(
        self,
        blid: str | None = None,
        *,
        max_reports: int | None = None,
        max_age: int | None = None,
        filter_type: str | None = None,
        exclusive_start_timestamp: int | None = None,
        supported_done_codes: list[str] | None = None,
    ) -> Any:
        """Deprecated: use `robot.list_missions()`, or `account.prime_rest().get_mission_history()`."""
        warn_deprecated(
            "PrimeRobot.get_mission_history()",
            "use robot.list_missions(), or account.prime_rest().get_mission_history(blid, ...); REST calls live on the REST client",
        )
        return await self._rest.get_mission_history(
            blid or self.blid,
            max_reports=max_reports,
            max_age=max_age,
            filter_type=filter_type,
            exclusive_start_timestamp=exclusive_start_timestamp,
            supported_done_codes=supported_done_codes,
        )

    async def get_schedules(self, household_id: str) -> SchedulesResponse:
        """Deprecated: use `robot.list_schedules()`, or `account.prime_rest().get_schedules()`."""
        warn_deprecated(
            "PrimeRobot.get_schedules()",
            "use robot.list_schedules(), or account.prime_rest().get_schedules(household_id); REST calls live on the REST client",
        )
        return await self._rest.get_schedules(household_id)

    async def get_clean_score_raw(self, p2map_id: str) -> Any:
        """Deprecated: use `account.prime_rest().get_clean_score_raw()`."""
        warn_deprecated(
            "PrimeRobot.get_clean_score_raw()",
            "use account.prime_rest().get_clean_score_raw(p2map_id); REST calls live on the REST client",
        )
        return await self._rest.get_clean_score_raw(p2map_id)

    async def get_schedules_raw(self, household_id: str) -> Any:
        """Deprecated: use `account.prime_rest().get_schedules_raw()`."""
        warn_deprecated(
            "PrimeRobot.get_schedules_raw()",
            "use account.prime_rest().get_schedules_raw(household_id); REST calls live on the REST client",
        )
        return await self._rest.get_schedules_raw(household_id)

    async def create_schedules(self, household_id: str, schedules: list[ScheduleOptions]) -> dict[str, Any]:
        """Deprecated: use `robot.add_schedule(...)`, or `account.prime_rest().create_schedules()`."""
        warn_deprecated(
            "PrimeRobot.create_schedules()",
            "use robot.add_schedule(...), or account.prime_rest().create_schedules(...); REST calls live on the REST client",
        )
        return await self._rest.create_schedules(household_id, schedules)

    async def update_schedules(
        self, household_id: str, household_schedule_id: str, schedules: list[HouseholdSchedule]
    ) -> dict[str, Any]:
        """Deprecated: use `robot.change_schedule(...)`, or `account.prime_rest().update_schedules()`."""
        warn_deprecated(
            "PrimeRobot.update_schedules()",
            "use robot.change_schedule(...), or account.prime_rest().update_schedules(...); REST calls live on the REST client",
        )
        return await self._rest.update_schedules(household_id, household_schedule_id, schedules)

    async def delete_schedule(self, household_id: str, household_schedule_id: str) -> dict[str, Any]:
        """Deprecated: use `robot.remove_schedule(schedule)`, or `account.prime_rest().delete_schedule()`."""
        warn_deprecated(
            "PrimeRobot.delete_schedule()",
            "use robot.remove_schedule(schedule), or account.prime_rest().delete_schedule(...); REST calls live on the REST client",
        )
        return await self._rest.delete_schedule(household_id, household_schedule_id)

    async def get_dnd_settings(self, household_id: str) -> DNDStatusResponse:
        """Deprecated: use `robot.get_quiet_times()`, or `account.prime_rest().get_dnd_settings()`."""
        warn_deprecated(
            "PrimeRobot.get_dnd_settings()",
            "use robot.get_quiet_times(), or account.prime_rest().get_dnd_settings(household_id); REST calls live on the REST client",
        )
        return await self._rest.get_dnd_settings(household_id)

    async def set_dnd_settings(self, household_id: str, settings: dict[str, Any]) -> dict[str, Any]:
        """Deprecated: use `robot.set_quiet_times(start, end)`, or `account.prime_rest().set_dnd_settings()`."""
        warn_deprecated(
            "PrimeRobot.set_dnd_settings()",
            "use robot.set_quiet_times(start, end), or account.prime_rest().set_dnd_settings(...); REST calls live on the REST client",
        )
        return await self._rest.set_dnd_settings(household_id, settings)

    async def get_robot_parts(self) -> RobotPartsInfo:
        """Deprecated: use `robot.get_parts()`, or `account.prime_rest().get_robot_parts()`."""
        warn_deprecated(
            "PrimeRobot.get_robot_parts()",
            "use robot.get_parts(), or account.prime_rest().get_robot_parts(blid); REST calls live on the REST client",
        )
        return await self._rest.get_robot_parts(self.blid)

    async def reset_robot_parts(
        self,
        part_ids: Sequence[str],
        counters: Mapping[str, int] | None = None,
    ) -> dict[str, Any]:
        """Deprecated: use `account.prime_rest().reset_robot_parts()`."""
        warn_deprecated(
            "PrimeRobot.reset_robot_parts()",
            "use account.prime_rest().reset_robot_parts(blid, part_ids); REST calls live on the REST client",
        )
        return await self._rest.reset_robot_parts(self.blid, part_ids, counters)

    async def get_serial_number_data(self) -> RobotSerialInfo:
        """Deprecated: use `account.prime_rest().get_serial_number_data()`."""
        warn_deprecated(
            "PrimeRobot.get_serial_number_data()",
            "use account.prime_rest().get_serial_number_data(blid); REST calls live on the REST client",
        )
        return await self._rest.get_serial_number_data(self.blid)

    async def get_time_estimates(
        self,
        smart_map_id: str | None = None,
        region_id: str | None = None,
        zone_id: str | None = None,
    ) -> dict[str, Any]:
        """Deprecated: use `account.prime_rest().get_time_estimates()`."""
        warn_deprecated(
            "PrimeRobot.get_time_estimates()",
            "use account.prime_rest().get_time_estimates(blid, ...); REST calls live on the REST client",
        )
        # Only what was asked for is forwarded, so the plain call stays
        # a plain call -- a caller that names nothing produces exactly
        # the request this library has field-confirmed.
        narrowing = {
            k: v for k, v in (
                ("smart_map_id", smart_map_id),
                ("region_id", region_id),
                ("zone_id", zone_id),
            ) if v is not None
        }
        return await self._rest.get_time_estimates(self.blid, **narrowing)
