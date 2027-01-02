"""Hardware, battery and optional features.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#hardware-features-and-connection"""
from __future__ import annotations


from dataclasses import dataclass, field
from typing import Any


__all__ = [
    "BatInfo",
    "ConfigInfoShadow",
    "HwPartsRev",
    "MiraSwVersion",
    "ServicesShadow",
]

@dataclass(frozen=True)
class ServicesShadow:
    """Optional features (shadow `ro-services`). `opt_feats` is as sent."""

    opt_feats: dict[str, Any] | None = None
    home_monitoring_allowed: bool | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ServicesShadow:
        if not isinstance(data, dict):
            return cls()
        opt_feats = data.get("optFeats")
        smart_home = data.get("smartHome")
        return cls(
            opt_feats=opt_feats if isinstance(opt_feats, dict) else None,
            home_monitoring_allowed=(
                smart_home.get("homeMonitoringAllowed")
                if isinstance(smart_home, dict)
                else None
            ),
        )


@dataclass(frozen=True)
class HwPartsRev:
    """Parts of the robot (`hwPartsRev`); most fields come empty. `nav_serial_no`
    is a serial number and `mob_blid` an id: do not log them."""

    aoa_serial_no: str | None = field(default=None, repr=False)
    cssc_id: str | None = None
    fan: str | None = None
    imu_part_no: str | None = None
    lr_drv: str | None = None
    mob_blid: str | None = field(default=None, repr=False)
    mob_board: int | None = None
    nav_serial_no: str | None = field(default=None, repr=False)
    ui: str | None = None
    wlan0_hw_addr: str | None = field(default=None, repr=False)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> HwPartsRev:
        if not isinstance(data, dict):
            return cls()
        return cls(
            aoa_serial_no=data.get("aoaSerialNo"),
            cssc_id=data.get("csscID"),
            fan=data.get("fan"),
            imu_part_no=data.get("imuPartNo"),
            lr_drv=data.get("lrDrv"),
            mob_blid=data.get("mobBlid"),
            mob_board=data.get("mobBrd"),
            nav_serial_no=data.get("navSerialNo"),
            ui=data.get("ui"),
            wlan0_hw_addr=data.get("wlan0HwAddr"),
        )


@dataclass(frozen=True)
class MiraSwVersion:
    """The object `miraSwVer`. Known from the app; meaning not known."""

    release: Any | None = None
    spec: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> MiraSwVersion:
        if not isinstance(data, dict):
            return cls()
        return cls(release=data.get("release"), spec=data.get("spec"))


@dataclass(frozen=True)
class BatInfo:
    """The battery (`batInfo`): `c_count` counts charging cycles, `m_date` is the day
    it was made, a text on Classic robots. Not seen on a Prime robot."""

    m_name: Any | None = None
    m_date: Any | None = None
    m_day_serial: Any | None = field(default=None, repr=False)
    m_data: Any | None = None
    m_life: Any | None = None
    c_count: int | None = None
    af_count: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> BatInfo:
        if not isinstance(data, dict):
            return cls()
        return cls(
            m_name=data.get("mName"),
            m_date=data.get("mDate"),
            m_day_serial=data.get("mDaySerial"),
            m_data=data.get("mData"),
            m_life=data.get("mLife"),
            c_count=data.get("cCount"),
            af_count=data.get("afCount"),
        )


@dataclass(frozen=True)
class ConfigInfoShadow:
    """Hardware and battery (shadow `ro-configinfo`).

    Do not log this shadow: it holds a password hash and serial numbers.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#hardware-features-and-connection"""

    hw_parts_rev: HwPartsRev | None = None
    password_hash: str | None = field(default=None, repr=False)
    bat_info: BatInfo | None = None
    mira_sw_version: MiraSwVersion | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ConfigInfoShadow:
        if not isinstance(data, dict):
            return cls()
        hw_parts_rev = data.get("hwPartsRev")
        return cls(
            hw_parts_rev=HwPartsRev.from_json(hw_parts_rev) if isinstance(hw_parts_rev, dict) else None,
            password_hash=data.get("passwordHash"),
            bat_info=BatInfo.from_json(data["batInfo"]) if isinstance(data.get("batInfo"), dict) else None,
            mira_sw_version=(
                MiraSwVersion.from_json(data["miraSwVer"])
                if isinstance(data.get("miraSwVer"), dict)
                else None
            ),
        )
