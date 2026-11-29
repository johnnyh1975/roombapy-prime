"""Dock reports, robot status (v2) and firmware.

Part of roombapy_prime.models; split out of robot_info.py (1.0)."""
from __future__ import annotations


from dataclasses import dataclass, field
from typing import Any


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
    """NEW (this session, live capture, chairstacker) -- CONFIRMED LIVE,
    not decompiled: a push message on a completely new topic family,
    "{prefix}/things/{blid}/dock/paddry/report", fired essentially
    immediately after a mission's "start" command (well before any
    actual docking/pad-drying activity) -- plausibly a "here's the
    dock's current lifetime stats" report triggered by leaving the
    dock, not specifically by a pad-dry cycle itself.

    GENUINELY NEW LEAD for the battery/RobotStatusV2 question: the
    topic name itself ("dock/paddry/report") strongly suggests a
    topic FAMILY shaped like "dock/{reportType}/report", with
    "paddry" being only the one reportType observed so far. If other
    reportType values exist (a "charge" or "battery" one would be the
    obvious hope), they'd very plausibly arrive on sibling topics of
    the same family -- not confirmed, no other reportType has been
    seen yet in any capture, but this is a more concrete, structurally-
    grounded lead than anywhere else has pointed so far. No dedicated
    watch method added for this speculatively -- the existing
    watch_raw_topic() wildcard already covers this whole family
    without needing to know reportType values in advance.

    Two-level structure, confirmed directly from the raw payload: an
    inner "bbk" object (lifetime/aggregate counters, name unexplained --
    plausibly "black box") with values that looked STALE compared to
    the top-level ones in the one capture seen (bbk.dock_id="UNKNOWN"/
    bbk.dock_ver="UNKNOWN" vs top-level dock_id="NA"/dock_ver="20") --
    whether this staleness is a real, meaningful distinction or just
    this particular robot's own dock never having been individually
    identified is unconfirmed, only one example exists."""

    report_type: str | None = None
    robot_id: str | None = None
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
            capabilities=data.get("cap") or {},
            bbk=data.get("bbk") or {},
        )


#: The report model reads `reportType`, so it fits the whole
#: `dock/{reportType}/report` family, not just pad-dry -- which is
#: what watch_dock_reports() subscribes. The original name predates
#: knowing it was a family; `DockReport` is the name to reach for.
#: The old name stays exported so nothing importing it breaks.
DockReport = DockPadDryReport


@dataclass(frozen=True)
class DockControl:
    """NEW (session 49). CONFIRMED via DockControl$$serializer:
    control, status. Element type of RobotStatusV2.dock_controls."""

    control: Any | None = None
    status: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> DockControl:
        if not isinstance(data, dict):
            return cls()
        return cls(control=data.get("control"), status=data.get("status"))


@dataclass(frozen=True)
class RobotStatusButton:
    """NEW (session 49). CONFIRMED via RobotStatusV2$Button$$serializer:
    status, action. Element type of RobotStatusV2.buttons. Named
    RobotStatusButton (not plain Button) to avoid collision with any
    future, unrelated "Button" concept elsewhere in this library."""

    status: Any | None = None
    action: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RobotStatusButton:
        if not isinstance(data, dict):
            return cls()
        return cls(status=data.get("status"), action=data.get("action"))


@dataclass(frozen=True)
class RobotStatusError:
    """NEW (session 49). CONFIRMED via
    RobotStatusV2$RobotError$$serializer AND
    RobotStatusV2$ConditionalRobotError$$serializer -- both have the
    EXACT SAME confirmed fields (error_id, bucket, allowed_modes),
    despite being two distinct Kotlin classes. One shared dataclass
    used here for both RobotStatusV2.errors (RobotError elements) and
    RobotStatusV2.conditional_errors (ConditionalRobotError elements)
    -- the distinction between the two, if any exists beyond the
    identical field shape, isn't confirmed."""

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
    """See the module section comment above for the full evidence trail
    and the unresolved data-source caveat. All 11 fields below are
    bytecode-confirmed wire keys, but this class itself is NOT confirmed
    to be part of get_state()'s response -- treat any successful parse
    as a data point to report back, not an assumption to build on.

    Full evidence trail, correction history and open questions:
    docs/internal/EVIDENCE_TRAIL.md#robot_inforobotstatusv2
    """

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
            dock_controls=[DockControl.from_json(d) for d in (data.get("dock_controls") or [])],
            errors=[RobotStatusError.from_json(e) for e in (data.get("errors") or [])],
            conditional_errors=[RobotStatusError.from_json(e) for e in (data.get("conditional_errors") or [])],
            buttons=[RobotStatusButton.from_json(b) for b in (data.get("buttons") or [])],
            localization_args=data.get("localization_args") or {},
        )

    @classmethod
    def any_field_present(cls, data: dict[str, Any]) -> bool:
        """Helper for callers deciding whether a parse attempt found
        anything real, as opposed to an all-None/empty result from a
        dict that simply doesn't contain this structure at all (see the
        unresolved data-source caveat above -- most real dicts handed to
        this class will legitimately not contain it)."""
        keys = (
            "robot_state", "battery_level", "is_charging", "is_robot_on_dock",
            "p2mapId", "p2mapvId", "dock_controls", "errors",
            "conditional_errors", "buttons", "localization_args",
        )
        return any(k in data for k in keys)


def parse_robot_status_v2(data: dict[str, Any] | None) -> RobotStatusV2 | None:
    """NEW (session 40). Attempts to parse RobotStatusV2 out of a dict --
    typically get_state()'s `state.reported` (or `state.desired`)
    sub-object, though where this structure actually lives is itself
    unconfirmed, see the module section comment above. Returns None if
    the dict is empty/missing or none of the 11 known keys are present
    (RobotStatusV2.any_field_present()), rather than returning an
    all-None object that would misleadingly look like a successful,
    empty parse."""
    if not data or not RobotStatusV2.any_field_present(data):
        return None
    return RobotStatusV2.from_json(data)




@dataclass(frozen=True)
class FirmwareItem:
    """A firmware release for a robot, from `GET /v2/firmware`.

    THIS ANSWERS A QUESTION THE SHADOW CANNOT. `softwareVer` says what
    is installed; nothing says what is available, what it changes, or
    how long installing it takes. The app shows all three.

    `expected_installation_time` is the one that matters in a home:
    somebody deciding whether to start an update at nine in the evening
    can be told rather than left to find out.

    Wire keys verified from `FirmwareItemDto`'s `$$serializer` in app
    3.0.0 (build 3000008), and CONFIRMED against a live response
    (SKU W155040, August 2026). The response is `{"firmware": [item,
    ...]}`; the item shape below matches. Two things the live dump
    corrected: `fused` is an int, not a bool, and `target_software_ver`
    is a list -- both were guessed from key names alone before.
    """

    version: str | None = None
    sku: str | None = None
    #: A LIST, NOT A STRING. `FirmwareItemDto` types it
    #: `List<String>` -- one release can target several installed
    #: versions, which is what an upgrade path looks like.
    #:
    #: Modelled as a string when this class was written today, from the
    #: wire-key list alone. The key names said nothing about types; the
    #: model dump does.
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
    #: AN INT, NOT A BOOL. A live response (SKU W155040, Aug 2026)
    #: carried `"fused": 3`. It is an eFuse level -- physical,
    #: write-once bits in the SoC that back secure boot -- not a
    #: yes/no. Modelled as bool when this class was built from the
    #: `$$serializer` alone, where the key name gave no type. A real
    #: dump did.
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
                # A single string is accepted rather than dropped: no
                # response has been seen, and a firmware entry that
                # names one target is not obviously wrong.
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
    """A dock firmware release. Five fields where the robot has fifteen
    -- no notes, no download url, no sku. `DockFirmwareDto`.
    """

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
