"""Dock reports, firmware, and the app's own status object.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md"""
from __future__ import annotations


from dataclasses import dataclass, field
from typing import Any
from ._shape import _as_list, _as_dict


__all__ = [
    "DockControl",
    "DockFirmware",
    "DockPadDryReport",
    "DockReport",
    "FirmwareItem",
    "RobotStatusButton",
    "RobotStatusError",
    "RobotStatusV2",
    "parse_robot_status_v2",
]

@dataclass(frozen=True)
class DockPadDryReport:
    """A report of the dock, from `PrimeRobot.watch_dock_reports()`. `bbk` holds
    lifetime numbers, as sent. `robot_id` is the robot id: do not log it.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#dock-reports"""

    report_type: str | None = None
    robot_id: str | None = field(default=None, repr=False)
    dock_id: str | None = None
    dock_pn: str | None = None
    dock_ver: str | None = None
    error: int | None = None
    hw_rev: int | None = None
    pd_state: int | None = None
    var_id: int | None = None
    start_time: int | None = None
    end_time: int | None = None
    report_time: int | None = None
    capabilities: dict[str, Any] = field(default_factory=dict)
    bbk: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> DockPadDryReport:
        if not isinstance(data, dict):
            return cls()
        return cls(
            report_type=data.get("reportType"),
            robot_id=data.get("robotId"),
            dock_id=data.get("dockId"),
            dock_pn=data.get("dockPn"),
            dock_ver=data.get("dockVer"),
            error=data.get("error"),
            hw_rev=data.get("hwRev"),
            pd_state=data.get("pdState"),
            var_id=data.get("varId"),
            start_time=data.get("startTime"),
            end_time=data.get("endTime"),
            report_time=data.get("reportTime"),
            capabilities=_as_dict(data.get("cap")),
            bbk=_as_dict(data.get("bbk")),
        )


#: All kinds of dock reports have this shape, not only drying.
DockReport = DockPadDryReport


@dataclass(frozen=True)
class DockControl:
    """Part of `RobotStatusV2`."""

    control: Any | None = None
    status: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> DockControl:
        if not isinstance(data, dict):
            return cls()
        return cls(control=data.get("control"), status=data.get("status"))


@dataclass(frozen=True)
class RobotStatusButton:
    """Part of `RobotStatusV2`."""

    status: Any | None = None
    action: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RobotStatusButton:
        if not isinstance(data, dict):
            return cls()
        return cls(status=data.get("status"), action=data.get("action"))


@dataclass(frozen=True)
class RobotStatusError:
    """Part of `RobotStatusV2`, for `errors` and `conditional_errors`."""

    error_id: Any | None = None
    bucket: Any | None = None
    allowed_modes: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RobotStatusError:
        if not isinstance(data, dict):
            return cls()
        return cls(
            error_id=data.get("error_id"),
            bucket=data.get("bucket"),
            allowed_modes=data.get("allowed_modes"),
        )


@dataclass(frozen=True)
class RobotStatusV2:
    """The object the app builds for its own screen. No robot sends it; use
    `CurrentStateShadow` for battery, dock and mission."""

    robot_state: int | None = None
    battery_level: int | None = None
    is_charging: bool | None = None
    is_robot_on_dock: bool | None = None
    current_p2map_id: str | None = None
    current_p2map_version_id: str | None = None
    dock_controls: list[DockControl] = field(default_factory=list)
    errors: list[RobotStatusError] = field(default_factory=list)
    conditional_errors: list[RobotStatusError] = field(default_factory=list)
    buttons: list[RobotStatusButton] = field(default_factory=list)
    localization_args: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RobotStatusV2:
        if not isinstance(data, dict):
            return cls()
        return cls(
            robot_state=data.get("robot_state"),
            battery_level=data.get("battery_level"),
            is_charging=data.get("is_charging"),
            is_robot_on_dock=data.get("is_robot_on_dock"),
            current_p2map_id=data.get("p2mapId"),
            current_p2map_version_id=data.get("p2mapvId"),
            dock_controls=[DockControl.from_json(d) for d in _as_list(data.get("dock_controls"))],
            errors=[RobotStatusError.from_json(e) for e in _as_list(data.get("errors"))],
            conditional_errors=[RobotStatusError.from_json(e) for e in _as_list(data.get("conditional_errors"))],
            buttons=[RobotStatusButton.from_json(b) for b in _as_list(data.get("buttons"))],
            localization_args=_as_dict(data.get("localization_args")),
        )

    @classmethod
    def any_field_present(cls, data: dict[str, Any]) -> bool:
        """Whether the object has any key of this class."""
        keys = (
            "robot_state", "battery_level", "is_charging", "is_robot_on_dock",
            "p2mapId", "p2mapvId", "dock_controls", "errors",
            "conditional_errors", "buttons", "localization_args",
        )
        return isinstance(data, dict) and any(k in data for k in keys)


def parse_robot_status_v2(data: dict[str, Any] | None) -> RobotStatusV2 | None:
    """A `RobotStatusV2`, or None if the object has none of its keys."""
    if not data or not RobotStatusV2.any_field_present(data):
        return None
    return RobotStatusV2.from_json(data)


@dataclass(frozen=True)
class FirmwareItem:
    """A firmware release, from `PrimeRestClient.get_firmware()`.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#software"""

    version: str | None = None
    sku: str | None = None
    #: The versions it can be installed on.
    target_software_ver: list[str] | None = None
    notes: str | None = None
    release_date: str | None = None
    download_url: str | None = None
    metapackage_url: str | None = None
    deployment_mpkg: str | None = None
    track: str | None = None
    provisioning_priority: int | None = None
    ota_priority: int | None = None
    signing: str | None = None
    #: The level of the secure boot, not a yes or no.
    fused: int | None = None
    expected_download_time: int | None = None
    expected_installation_time: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> FirmwareItem:
        if not isinstance(data, dict):
            return cls()
        return cls(
            version=data.get("version"),
            sku=data.get("sku"),
            target_software_ver=(
                list(raw)
                if isinstance(raw := data.get("targetSoftwareVer"), list)
                # One version as a text counts as a list of one.
                else [raw] if isinstance(raw, str)
                else None
            ),
            notes=data.get("notes"),
            release_date=data.get("releaseDate"),
            download_url=data.get("downloadUrl"),
            metapackage_url=data.get("metapackageUrl"),
            deployment_mpkg=data.get("deploymentMpkg"),
            track=data.get("track"),
            provisioning_priority=data.get("provisioningPriority"),
            ota_priority=data.get("otaPriority"),
            signing=data.get("signing"),
            fused=data.get("fused"),
            expected_download_time=data.get("expectedDownloadTime"),
            expected_installation_time=data.get("expectedInstallationTime"),
        )


@dataclass(frozen=True)
class DockFirmware:
    """A firmware release for a dock. Known from the app; no answer seen."""

    version: str | None = None
    provisioning_priority: int | None = None
    ota_priority: int | None = None
    track: str | None = None
    expected_installation_time: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> DockFirmware:
        if not isinstance(data, dict):
            return cls()
        return cls(
            version=data.get("version"),
            provisioning_priority=data.get("provisioningPriority"),
            ota_priority=data.get("otaPriority"),
            track=data.get("track"),
            expected_installation_time=data.get("expectedInstallationTime"),
        )
