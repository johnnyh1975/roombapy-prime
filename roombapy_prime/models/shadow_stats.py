"""Lifetime counters of a robot (shadow `ro-stats`).

In every block `raw_nested` is a second block of the same name inside it, as
sent; its meaning is not known.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#counters"""
from __future__ import annotations


from dataclasses import dataclass, field
from typing import Any

from .shadow_state import RuntimeStatsSummary

__all__ = [
    "BbChg3Stats",
    "BbChgStats",
    "BbMssnStats",
    "BbNavStats",
    "BbPanicStats",
    "BbPauseStats",
    "BbRstInfoStats",
    "BbRunStats",
    "BbSwitchStats",
    "BbSysStats",
    "MssnNavStats",
    "StatsShadow",
]

@dataclass(frozen=True)
class BbChgStats:
    """Charges (`bbchg`)."""

    n_chg_ok: int | None = None
    n_chg_err: int | None = None
    aborts: int | None = None
    chg_err: int | None = None
    n_chatters: int | None = None
    n_knockoffs: int | None = None
    n_lith_f: int | None = None
    smberr: int | None = None
    raw_nested: dict[str, Any] | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> BbChgStats:
        if not isinstance(data, dict):
            return cls()
        return cls(
            n_chg_ok=data.get("nChgOk"),
            n_chg_err=data.get("nChgErr"),
            aborts=data.get("aborts"),
            chg_err=data.get("chgErr"),
            n_chatters=data.get("nChatters"),
            n_knockoffs=data.get("nKnockoffs"),
            n_lith_f=data.get("nLithF"),
            smberr=data.get("smberr"),
            raw_nested=data.get("bbchg"),
        )


@dataclass(frozen=True)
class BbChg3Stats:
    """Charging and battery (`bbchg3`). On a Prime robot `hours_on_dock` does not
    hold hours; it rises while the robot cleans."""

    n_avail: int | None = None
    hours_on_dock: int | None = None
    est_capacity: int | None = None
    avg_minutes: int | None = None
    n_lith_chrg: int | None = None
    n_nimh_chrg: int | None = None
    n_docks: int | None = None
    raw_nested: dict[str, Any] | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> BbChg3Stats:
        if not isinstance(data, dict):
            return cls()
        return cls(
            n_avail=data.get("nAvail"),
            hours_on_dock=data.get("hOnDock"),
            est_capacity=data.get("estCap"),
            avg_minutes=data.get("avgMin"),
            n_lith_chrg=data.get("nLithChrg"),
            n_nimh_chrg=data.get("nNimhChrg"),
            n_docks=data.get("nDocks"),
            raw_nested=data.get("bbchg3"),
        )


@dataclass(frozen=True)
class BbMssnStats:
    """Missions (`bbmssn`): all, cancelled, failed, finished. A Roomba Mini does
    not count the finished ones."""

    n_mssn: int | None = None
    n_mssn_canceled: int | None = None
    n_mssn_failed: int | None = None
    n_mssn_ok: int | None = None
    avg_cycle_minutes: int | None = None
    avg_mission_minutes: int | None = None
    raw_nested: dict[str, Any] | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> BbMssnStats:
        if not isinstance(data, dict):
            return cls()
        return cls(
            n_mssn=data.get("nMssn"),
            n_mssn_canceled=data.get("nMssnC"),
            n_mssn_failed=data.get("nMssnF"),
            n_mssn_ok=data.get("nMssnOk"),
            avg_cycle_minutes=data.get("aCycleM"),
            avg_mission_minutes=data.get("aMssnM"),
            raw_nested=data.get("bbmssn"),
        )


@dataclass(frozen=True)
class BbPauseStats:
    """The last ten reasons for a pause (`bbpause`)."""

    pauses: list[int] = field(default_factory=list)
    raw_nested: dict[str, Any] | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> BbPauseStats:
        if not isinstance(data, dict):
            return cls()
        pauses = data.get("pauses")
        return cls(
            pauses=list(pauses) if isinstance(pauses, list) else [],
            raw_nested=data.get("bbpause"),
        )


@dataclass(frozen=True)
class BbRstInfoStats:
    """Restarts (`bbrstinfo`); `n_oom_rst` for lack of memory."""

    n_nav_rst: int | None = None
    n_mob_rst: int | None = None
    n_saf_rst: int | None = None
    saf_causes: Any | None = None
    causes: Any | None = None
    n_map_load_rst: int | None = None
    n_oom_rst: int | None = None
    raw_nested: dict[str, Any] | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> BbRstInfoStats:
        if not isinstance(data, dict):
            return cls()
        return cls(
            n_nav_rst=data.get("nNavRst"),
            n_mob_rst=data.get("nMobRst"),
            n_saf_rst=data.get("nSafRst"),
            saf_causes=data.get("safCauses"),
            causes=data.get("causes"),
            n_map_load_rst=data.get("nMapLoadRst"),
            n_oom_rst=data.get("nOomRst"),
            raw_nested=data.get("bbrstinfo"),
        )


@dataclass(frozen=True)
class BbSysStats:
    """How long the robot was switched on (`bbsys`). Not its age, and not the time
    it cleaned."""

    hours: int | None = None
    minutes: int | None = None
    raw_nested: dict[str, Any] | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> BbSysStats:
        if not isinstance(data, dict):
            return cls()
        return cls(hours=data.get("hr"), minutes=data.get("min"), raw_nested=data.get("bbsys"))


@dataclass(frozen=True)
class BbRunStats:
    """Events while cleaning (`bbrun`): lifted, stuck, cliffs, blocked motors.
    Seen on Classic robots only."""

    n_c_bump: int | None = None
    n_cliffs_f: int | None = None
    n_cliffs_r: int | None = None
    n_d_stll: int | None = None
    n_lb_stll: int | None = None
    n_mb_stll: int | None = None
    n_optical_dd: int | None = None
    n_overtemps: int | None = None
    n_panics: int | None = None
    n_picks: int | None = None
    n_piezo_dd: int | None = None
    n_rb_stll: int | None = None
    n_scrubs: int | None = None
    n_slips: int | None = None
    n_stuck: int | None = None
    n_w_stll: int | None = None
    raw_nested: dict[str, Any] | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> BbRunStats:
        if not isinstance(data, dict):
            return cls()
        return cls(
            n_c_bump=data.get("nCBump"),
            n_cliffs_f=data.get("nCliffsF"),
            n_cliffs_r=data.get("nCliffsR"),
            n_d_stll=data.get("nDStll"),
            n_lb_stll=data.get("nLBStll"),
            n_mb_stll=data.get("nMBStll"),
            n_optical_dd=data.get("nOpticalDD"),
            n_overtemps=data.get("nOvertemps"),
            n_panics=data.get("nPanics"),
            n_picks=data.get("nPicks"),
            n_piezo_dd=data.get("nPiezoDD"),
            n_rb_stll=data.get("nRBStll"),
            n_scrubs=data.get("nScrubs"),
            n_slips=data.get("nSlips"),
            n_stuck=data.get("nStuck"),
            n_w_stll=data.get("nWStll"),
            raw_nested=data.get("bbrun"),
        )


@dataclass(frozen=True)
class BbSwitchStats:
    """Presses of the buttons and switches (`bbswitch`). Known from the app; not seen."""

    n_bumper: int | None = None
    n_clean: int | None = None
    n_dock: int | None = None
    n_drops: int | None = None
    n_key: int | None = None
    n_lid: int | None = None
    n_lifts: int | None = None
    n_spot: int | None = None
    raw_nested: dict[str, Any] | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> BbSwitchStats:
        if not isinstance(data, dict):
            return cls()
        return cls(
            n_bumper=data.get("nBumper"),
            n_clean=data.get("nClean"),
            n_dock=data.get("nDock"),
            n_drops=data.get("nDrops"),
            n_key=data.get("nKey"),
            n_lid=data.get("nLid"),
            n_lifts=data.get("nLifts"),
            n_spot=data.get("nSpot"),
            raw_nested=data.get("bbswitch"),
        )


@dataclass(frozen=True)
class BbNavStats:
    """Quality of the camera navigation (`bbnav`). Seen on Classic robots only."""

    a_expo: int | None = None
    a_gain: int | None = None
    a_mtrack: int | None = None
    n_good_lmrks: int | None = None
    raw_nested: dict[str, Any] | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> BbNavStats:
        if not isinstance(data, dict):
            return cls()
        return cls(
            a_expo=data.get("aExpo"),
            a_gain=data.get("aGain"),
            a_mtrack=data.get("aMtrack"),
            n_good_lmrks=data.get("nGoodLmrks"),
            raw_nested=data.get("bbnav"),
        )


@dataclass(frozen=True)
class BbPanicStats:
    """The block `bbpanic`. Known from the app; kept as sent."""

    panics: Any | None = None
    raw_nested: dict[str, Any] | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> BbPanicStats:
        if not isinstance(data, dict):
            return cls()
        return cls(panics=data.get("panics"), raw_nested=data.get("bbpanic"))


@dataclass(frozen=True)
class MssnNavStats:
    """Navigation during one mission (`mssnNavStats`). Seen on Classic robots only,
    with keys in both spellings (`plnErr`, `l_drift`), so each is read in both."""

    mission_id: str | None = None
    n_mssn: int | None = None
    g_lmk: Any | None = None
    lmk: Any | None = None
    h_drift: Any | None = None
    l_drift: Any | None = None
    h_squal: Any | None = None
    l_squal: Any | None = None
    kdp: Any | None = None
    sfkdp: Any | None = None
    m_trk: Any | None = None
    mp_st: Any | None = None
    nmc: Any | None = None
    nmmc: Any | None = None
    nrmc: Any | None = None
    pln_err: Any | None = None
    re_lc: Any | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> MssnNavStats:
        if not isinstance(data, dict):
            return cls()

        def either(camel: str, snake: str) -> Any:
            value = data.get(camel)
            return data.get(snake) if value is None else value

        return cls(
            mission_id=either("missionId", "mission_id"),
            n_mssn=either("nMssn", "n_mssn"),
            g_lmk=either("gLmk", "g_lmk"),
            lmk=data.get("lmk"),
            h_drift=either("hDrift", "h_drift"),
            l_drift=either("lDrift", "l_drift"),
            h_squal=either("hSqual", "h_squal"),
            l_squal=either("lSqual", "l_squal"),
            kdp=data.get("kdp"),
            sfkdp=data.get("sfkdp"),
            m_trk=either("mTrk", "m_trk"),
            mp_st=either("mpSt", "mp_st"),
            nmc=data.get("nmc"),
            nmmc=data.get("nmmc"),
            nrmc=data.get("nrmc"),
            pln_err=either("plnErr", "pln_err"),
            re_lc=either("reLc", "re_lc"),
        )


@dataclass(frozen=True)
class StatsShadow:
    """Lifetime counters (shadow `ro-stats`).
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#counters"""

    bbchg: BbChgStats | None = None
    bbchg3: BbChg3Stats | None = None
    bbmssn: BbMssnStats | None = None
    bbpause: BbPauseStats | None = None
    bbrstinfo: BbRstInfoStats | None = None
    bbsys: BbSysStats | None = None
    bbrun: BbRunStats | None = None
    bbswitch: BbSwitchStats | None = None
    bbnav: BbNavStats | None = None
    bbpanic: BbPanicStats | None = None
    mssn_nav_stats: MssnNavStats | None = None
    #: The key is in small letters here, unlike in `ro-currentstate`.
    runtimestats: RuntimeStatsSummary | None = None
    #: A text of the robot about a fault it cannot name. There is no list for it.
    unprocessed_error: str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> StatsShadow:
        if not isinstance(data, dict):
            return cls()
        return cls(
            bbchg=BbChgStats.from_json(data["bbchg"]) if isinstance(data.get("bbchg"), dict) else None,
            bbchg3=BbChg3Stats.from_json(data["bbchg3"]) if isinstance(data.get("bbchg3"), dict) else None,
            bbmssn=BbMssnStats.from_json(data["bbmssn"]) if isinstance(data.get("bbmssn"), dict) else None,
            bbpause=BbPauseStats.from_json(data["bbpause"]) if isinstance(data.get("bbpause"), dict) else None,
            bbrstinfo=BbRstInfoStats.from_json(data["bbrstinfo"]) if isinstance(data.get("bbrstinfo"), dict) else None,
            bbsys=BbSysStats.from_json(data["bbsys"]) if isinstance(data.get("bbsys"), dict) else None,
            bbrun=BbRunStats.from_json(data["bbrun"]) if isinstance(data.get("bbrun"), dict) else None,
            bbswitch=(
                BbSwitchStats.from_json(data["bbswitch"])
                if isinstance(data.get("bbswitch"), dict)
                else None
            ),
            bbnav=BbNavStats.from_json(data["bbnav"]) if isinstance(data.get("bbnav"), dict) else None,
            bbpanic=(
                BbPanicStats.from_json(data["bbpanic"])
                if isinstance(data.get("bbpanic"), dict)
                else None
            ),
            mssn_nav_stats=(
                MssnNavStats.from_json(data["mssnNavStats"])
                if isinstance(data.get("mssnNavStats"), dict)
                else None
            ),
            runtimestats=(
                RuntimeStatsSummary.from_json(data["runtimestats"])
                if isinstance(data.get("runtimestats"), dict)
                else None
            ),
            unprocessed_error=data.get("unprocessedError"),
        )
