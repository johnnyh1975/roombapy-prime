"""The services and config-info shadows: hardware, software, battery.

Part of roombapy_prime.models; split out of robot_info.py (1.0)."""
from __future__ import annotations


from dataclasses import dataclass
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
    """CONFIRMED LIVE, STRUCTURE AND REAL VALUE (this session,
    chairstacker) -- complete key list AND real value of the named
    "ro-services" shadow, the third of the four previously-unknown
    read-only shadows found via MQTTTopics.java.

    "optFeats" is an OBJECT (a prior working assumption that it might be
    a plain list was WRONG), mapping feature name -> int. Real value
    seen: {"carpetBoost": 0} -- exactly one entry in this capture,
    unclear whether 0 means "not an optional/paid feature for this
    device" or "feature disabled"/some other flag meaning. Kept as a
    raw dict rather than a specific dataclass since only one key has
    ever been seen -- not enough evidence yet for a typed shape."""

    opt_feats: dict[str, Any] | None = None
    #: ADDED (app 3.0.0, `model/services/smart_home`, which names this
    #: shadow). One field: `homeMonitoringAllowed`.
    #:
    #: A permission flag, and the only one of the nine third-party
    #: control properties (`alexaControl`, `siriControl`,
    #: `iftttControl`, `privacy` and the rest) whose shadow the vendor
    #: states. The other eight stay unread rather than filed here by
    #: association.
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
    """CONFIRMED LIVE, STRUCTURE AND REAL VALUES (this session,
    chairstacker) -- the actual content of ro-configinfo's "hwPartsRev"
    object. Real capture: every string field empty ("") except
    nav_serial_no, which holds a real serial number
    ("G185020H250311N105749" -- matches the device's own SKU prefix,
    G185020). mob_board is an int, =0 in the real capture."""

    aoa_serial_no: str | None = None
    #: ADDED (app 3.0.0, `model/configinfo/hw_parts_rev`, the tenth field
    #: this model declares). Absent from the one real capture, like most
    #: of its neighbours, which is why it was never noticed missing.
    cssc_id: str | None = None
    fan: str | None = None
    imu_part_no: str | None = None
    lr_drv: str | None = None
    mob_blid: str | None = None
    mob_board: int | None = None
    nav_serial_no: str | None = None
    ui: str | None = None
    wlan0_hw_addr: str | None = None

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
    """NEW (app 3.0.0, `model/configinfo/mira_sw_ver`) -- a two-part
    software version: `release` and `spec`."""

    release: Any | None = None
    spec: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> MiraSwVersion:
        if not isinstance(data, dict):
            return cls()
        return cls(release=data.get("release"), spec=data.get("spec"))


@dataclass(frozen=True)
class BatInfo:
    """NEW (app 3.0.0, `model/configinfo/bat_info`) -- the battery's
    manufacturer details and wear counters.

        mName        manufacturer name
        mDate        manufacture date
        mDaySerial   day serial from the same batch
        mData        manufacturer data blob
        mLife        rated life
        cCount       charge cycles
        afCount      unexplained; the vendor's name, kept as it is

    Types are deliberately permissive: no capture this project holds
    contains this object, so whether `mDate` is a string, a timestamp or
    something else is unknown. Typing it `str` because the name says
    "date" would be guessing at the very thing that is unverified."""

    m_name: Any | None = None
    m_date: Any | None = None
    m_day_serial: Any | None = None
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
    """CONFIRMED LIVE, STRUCTURE AND REAL VALUES (this session,
    chairstacker) -- complete key list AND real values of the named
    "ro-configinfo" shadow, the last of the four previously-unknown
    read-only shadows found via MQTTTopics.java.

    "passwordHash" -- PRIVACY NOTE: confirmed as a plain STRING in the
    real capture (correctly shown as "[REDACTED]" by diagnostics.py's
    own redaction layer before the capture was ever shared with this
    project -- redaction confirmed working as intended, not just
    theoretical). Sensitive regardless of being a hash rather than
    plaintext; this model itself still does no redaction of its own
    (that stays diagnostics.py's job, see Report.redact()) -- flagged
    here so anyone handling this shadow's real content directly is
    aware, not just relying on downstream redaction to catch it."""

    hw_parts_rev: HwPartsRev | None = None
    password_hash: str | None = None
    #: NEW: the battery's own identity and wear record.
    #:
    #: PLACEMENT IS CONFIRMED, not guessed -- the vendor's model path is
    #: `model/configinfo/bat_info`, which names this shadow. That
    #: mattered: this library has one field elsewhere marked "PLACEMENT
    #: UNCONFIRMED", and a field parsed from the wrong shadow stays None
    #: forever without any error to notice.
    #:
    #: `cCount` is the charge-cycle count and `mLife` the manufacturer's
    #: rated life, which together are the closest thing here to a battery
    #: health figure -- relevant to any robot old enough to have had its
    #: battery replaced, aftermarket or otherwise.
    bat_info: BatInfo | None = None
    #: ADDED (app 3.0.0, `model/configinfo/mira_sw_ver`, which names this
    #: shadow). Two fields, `release` and `spec` -- a version pair rather
    #: than a single string, so a caller comparing firmware versions has
    #: two things to compare.
    #:
    #: `mira` is unexplained. One of nine `*Ver`/`*SwVer` properties in
    #: the registry (`navSwVer`, `uiSwVer`, `wifiSwVer`, `umiVer`,
    #: `mobilityVer` and the rest); this is the only one whose shadow the
    #: vendor states, so it is the only one added.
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
