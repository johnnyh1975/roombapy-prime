"""The statistics shadow (ro-stats) and its counter blocks.

Part of roombapy_prime.models; split out of robot_info.py (1.0)."""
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
    """CONFIRMED, REAL VALUES (this session, chairstacker's raw_shadows.json
    capture): lifetime charge-cycle counters. Real values seen: n_chg_ok=561,
    n_chg_err=0 -- plausible for a device registered roughly 10 months
    before the capture.

    THE NESTED "bbchg" KEY (raw_nested below): the real payload has a
    SECOND, same-named sub-object nested one level down
    (state.reported.bbchg.bbchg), holding its OWN nChgOk/nChgErr -- both
    0 in the one real capture seen so far. Purpose unconfirmed; kept raw
    rather than dropped, since a sibling field (BbPauseStats.raw_nested)
    shows this same nested-duplicate shape is NOT always just a zeroed-
    out artifact elsewhere in this shadow -- possibly a "since last
    reset"/session-scoped counter alongside the lifetime total, but
    that's a hypothesis, not a confirmed fact."""

    n_chg_ok: int | None = None
    n_chg_err: int | None = None
    #: SIX MORE FIELDS THE MODEL DECLARES (app 3.0.0,
    #: `model/stats/bbchg`): aborts, chgErr, nChatters, nKnockoffs,
    #: nLithF, smberr. None appears in the one real capture -- the model
    #: was built from that capture, so anything the robot did not send
    #: could not be found this way.
    #:
    #: `chgErr` alongside `nChgErr` is worth noting: a count and
    #: something else, not two spellings. Which is which is not
    #: confirmed; the names suggest the last error code beside the
    #: running total, but nothing here relies on that.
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
    """CONFIRMED, REAL VALUES (this session, chairstacker): n_avail=285,
    hours_on_dock=293109 -- units unconfirmed (if hours, an implausibly
    large number for a ~10-month-old device; more likely a different,
    finer-grained tick unit, or a counter that isn't literally "hours").

    est_capacity/avg_minutes/n_lith_chrg/n_nimh_chrg are NOT present at
    all in the one real capture seen (not null -- entirely absent keys)
    -- included here anyway per this class's own cross-reference finding
    (see StatsShadow's docstring): Classic's own "bbchg3" carries these
    same field names, and Classic's own docs note this exact field can be
    ABSENT ENTIRELY on some real robots (firmware/model-dependent). Kept
    as optional fields for whichever future capture (different firmware/
    SKU) might show them, rather than omitted and rediscovered later."""

    n_avail: int | None = None
    hours_on_dock: int | None = None
    est_capacity: int | None = None
    avg_minutes: int | None = None
    n_lith_chrg: int | None = None
    n_nimh_chrg: int | None = None
    #: ADDED (app 3.0.0, `model/stats/bbchg3`). Dock count, the seventh
    #: field this model declares and the only one that was missing
    #: outright rather than merely absent from the capture.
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
    """CONFIRMED, REAL VALUES (this session, chairstacker): lifetime
    mission-outcome counters, and a strong internal-consistency check
    that these are exactly what they appear to be: n_mssn_canceled (25)
    + n_mssn_failed (4) + n_mssn_ok (247) = 276 = n_mssn, an exact match.
    n_mssn (276) also matches ro-currentstate's cleanMissionStatus.nMssn
    from the SAME capture -- cross-shadow consistency, not just internal."""

    n_mssn: int | None = None
    n_mssn_canceled: int | None = None
    n_mssn_failed: int | None = None
    n_mssn_ok: int | None = None
    #: ADDED (app 3.0.0, `model/stats/bbmssn`). Average cycle and
    #: average mission length in minutes -- the two non-counter fields
    #: in an otherwise all-counter model, which is why the sum check
    #: above still holds without them.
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
    """CONFIRMED, REAL VALUES (this session, chairstacker): a plain list
    of ints, real value seen [1, 48, 48, 48, 48, 48, 48, 48, 48, 48] (10
    entries) -- likely a histogram/duration-bucket array (10 buckets?)
    rather than one entry per pause event; exact semantics unconfirmed.

    Unlike BbChgStats/BbChg3Stats/BbMssnStats, this one's raw_nested
    (bbpause.bbpause) is NOT all-zero in the real capture ([29, -1]) --
    the clearest evidence so far that this nested duplicate shape isn't
    simply a zeroed-out artifact everywhere in this shadow, whatever it
    actually represents."""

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
    """CONFIRMED, REAL VALUE (this session, chairstacker): n_nav_rst=22
    (navigation resets, lifetime). n_mob_rst/n_saf_rst/saf_causes are NOT
    present at all in the one real capture seen -- kept as optional
    fields on the same cross-reference basis as BbChg3Stats's absent
    fields (Classic's own "bbrstinfo" has these same names; presence may
    be firmware/model-dependent, not confirmed absent on every device)."""

    n_nav_rst: int | None = None
    n_mob_rst: int | None = None
    n_saf_rst: int | None = None
    saf_causes: Any | None = None
    #: ADDED (app 3.0.0, `model/stats/bbrstinfo`). `causes` sits beside
    #: the existing `safCauses`, and `nMapLoadRst`/`nOomRst` name two
    #: reset kinds the model had no field for: map-load failure and
    #: out-of-memory.
    #:
    #: An OOM reset counter is the interesting one -- it distinguishes
    #: "the robot rebooted" from "the robot ran out of memory and
    #: rebooted", which no other field here separates.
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
    """POWERED-ON HOURS, not time since registration. Confirmed by two
    field accounts with very different usage.

    | account      | wall-clock | reported | gap        | robot was |
    |--------------|-----------:|---------:|-----------:|-----------|
    | chairstacker |     7368 h |   7354 h |     14 h   | rarely off |
    | DaRealGuGu   |     9672 h |   4093 h |   5579 h   | off for months |

    The hypothesis came from chairstacker, who could not test it since
    his robot is rarely off; DaRealGuGu's account provided the other
    end of the range. Both gaps match what each owner recalls of their
    own downtime -- and if this counted wall-clock time, both gaps
    would have to be near zero.

    An earlier version of this note called chairstacker's 14 hours
    "close enough to be believable" and stopped there. That was lazy:
    14 hours is not rounding, it was a specific unexplained quantity,
    and treating it as noise cost the finding a round.

    PRACTICAL CONSEQUENCE: do NOT present this to users as "time since
    you got the robot". It is an operating-hours meter, and on a robot
    that has spent months unplugged the two differ by more than half.

    NO APP READS IT. The Prime app does not subscribe to ro-stats at all
    (`ShadowType.STATS` is defined and never used), and the Classic app
    has no `bbsys` in its schema (APK research, 21 Oct 2026). Everything
    known about it comes from field captures like the two above.
    """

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
    """NEW (app 3.0.0, `model/stats/bbrun`) -- sixteen lifetime fault
    and event counters, none of which this library could read before.

    The largest of the blackbox models and the one closest to a wear
    report: stalls per motor (main brush, side brush, drive, wheel),
    cliff sensor triggers front and rear, pickups, slips, overtemps,
    panics, and two dirt-detect counters (`nOpticalDD`, `nPiezoDD`)
    that distinguish the two sensor kinds.

    NOT FROM A CAPTURE. Unlike the models above, no real payload this
    project holds has ever carried `bbrun` -- this comes from the app's
    own declaration. The field names are the vendor's; what each one
    counts is read off the name and not confirmed.

    THE ONE CROSS-CHECK AVAILABLE: ha_roomba_plus reads Classic-tier
    `bbrun` already and its field vocabulary matches (see
    MISSIONSTORE_FIELD_REGISTRY.md) -- the same blackbox subsystem over
    a different transport, which is the pattern `bbchg3` and
    `bbrstinfo` already showed."""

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
    """NEW (app 3.0.0, `model/stats/bbswitch`) -- eight lifetime button
    and switch counters: Clean, Dock and Spot presses, bumper hits, lid
    openings, lifts, drops, and a generic key count.

    NOT FROM A CAPTURE; see BbRunStats. `nBumper` here and `nCBump` in
    `bbrun` both look like bumper counts and are not confirmed to mean
    the same thing -- they belong to different models, so nothing here
    treats them as interchangeable."""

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
    """NEW (app 3.0.0, `model/stats/bbnav`) -- four navigation figures:
    average camera exposure and gain, motion-track quality, and a count
    of good landmarks.

    NOT FROM A CAPTURE; see BbRunStats. These are VSLAM health
    indicators rather than user-facing counts -- `nGoodLmrks` in
    particular says whether the robot can still localise, not how much
    it has cleaned."""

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
    """NEW (app 3.0.0, `model/stats/bbpanic`) -- a single `panics`
    field.

    SHAPE DELIBERATELY PERMISSIVE. `bbpause` is the only structurally
    comparable model with a real capture behind it, and its single
    field turned out to carry a LIST, not a count -- so assuming an int
    here would be assuming the opposite of the one nearby precedent.
    `bbrun.nPanics` already provides a count if a count is wanted."""

    panics: Any | None = None
    raw_nested: dict[str, Any] | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> BbPanicStats:
        if not isinstance(data, dict):
            return cls()
        return cls(panics=data.get("panics"), raw_nested=data.get("bbpanic"))


@dataclass(frozen=True)
class MssnNavStats:
    """NEW (app 3.0.0, `model/stats/mssn_nav_stats`) -- seventeen
    per-mission navigation diagnostics, and the only model here scoped
    to a single mission rather than the robot's lifetime: it carries
    its own `missionId`.

    NOT FROM A CAPTURE; see BbRunStats. Most names do not resolve from
    the name alone -- `kdp`, `sfkdp`, `nmc`, `nmmc`, `nrmc`, `reLc`,
    `mpSt` are recorded as the vendor spells them rather than guessed
    at. `h_drift`/`l_drift` and `h_squal`/`l_squal` pair high and low
    variants of drift and signal quality; `lmk`/`gLmk` look like
    landmark counts beside `bbnav.nGoodLmrks`.

    THE CASING IS AMBIGUOUS, so both spellings are read.

    An earlier note here claimed the mix of snake_case (`h_drift`,
    `l_squal`) and camelCase (`plnErr`, `missionId`) was "not a
    transcription slip -- the vendor's own field list does". The vendor's
    field list does, but that proves less than it looks:
    `message_center_models.dart` carries 53 fields in BOTH spellings,
    camelCase for the Dart property and snake_case for the wire. Mixed
    casing in one model is that pairing maintained incompletely.

    Where the pairing means anything, SNAKE_CASE IS THE WIRE FORM. That
    would make `plnErr` a Dart name whose wire key is `pln_err`. Nothing
    here confirms it either way, and no capture contains this object at
    all -- so each field is read under both spellings. Two dict lookups
    against a permanent None."""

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
    """CONFIRMED LIVE, STRUCTURE AND REAL VALUES (this session,
    chairstacker's raw_shadows.json capture) -- complete key list AND
    real values of the named "ro-stats" shadow, the second of the four
    previously-unknown read-only shadows found via MQTTTopics.java.
    Previously only key names were confirmed (every field typed `Any`);
    see each bbX sub-class's own docstring for its specific real values
    and the cross-validation that confirms they're genuinely lifetime
    statistics, not arbitrary numbers (BbMssnStats's counters sum
    exactly; BbSysStats's hour count matches the device's registration
    age).

    The "bb" prefix (bbchg, bbchg3, bbmssn, bbpause, bbrstinfo, bbsys) is
    still unconfirmed by name, but "battery box"/blackbox-style lifetime
    telemetry is a good fit for what's actually in each one now that real
    values exist. CROSS-REFERENCE (still holds): "bbchg3" and
    "bbrstinfo" both exist with the same field vocabulary on Classic
    robots too (MISSIONSTORE_FIELD_REGISTRY.md) -- same underlying
    blackbox telemetry subsystem, relayed over a different transport.

    "unprocessedError" is a plain STRING (not an object as its name
    might suggest) -- real value seen: "picea unknown fault code:2105".
    Notable: "picea" appearing in a real backend string, consistent with
    the Shenzhen Picea Robotics acquisition (Jan 2026) already reflected
    in this project's own context notes.

    Note "runtimestats" here is ALL-LOWERCASE, unlike ro-currentstate's
    camelCase "runtimeStats" -- confirmed as two separate keys with
    different casing (not a transcription error). Reuses
    RuntimeStatsSummary (same hr/min shape, confirmed identical in the
    real capture: {"hr": 7, "min": 57})."""

    bbchg: BbChgStats | None = None
    bbchg3: BbChg3Stats | None = None
    bbmssn: BbMssnStats | None = None
    bbpause: BbPauseStats | None = None
    bbrstinfo: BbRstInfoStats | None = None
    bbsys: BbSysStats | None = None
    #: FIVE MORE THE VENDOR DECLARES AND THIS SHADOW NEVER READ.
    #:
    #: The six above were modelled from a real capture, so the list
    #: stopped where that capture stopped. App 3.0.0 declares five more
    #: under `model/stats/`: bbrun, bbswitch, bbnav, bbpanic and
    #: mssn_nav_stats.
    #:
    #: None has ever appeared in a payload this project holds, which is
    #: exactly why they were missing -- and also why nothing here claims
    #: they will appear. If a robot sends them, they are now read
    #: instead of dropped; if it does not, these stay None as before.
    bbrun: BbRunStats | None = None
    bbswitch: BbSwitchStats | None = None
    bbnav: BbNavStats | None = None
    bbpanic: BbPanicStats | None = None
    mssn_nav_stats: MssnNavStats | None = None
    runtimestats: RuntimeStatsSummary | None = None
    #: A FAULT THE ROBOT ITSELF COULD NOT NAME.
    #:
    #: @jouwdan's Max 705 reported
    #: `"picea unknown fault code:2105"` here while
    #: `cleanMissionStatus.error` read 0 -- so the mission status was
    #: clean and the stats shadow was not.
    #:
    #: Two things worth knowing. **"picea" is the app shell's own
    #: vendor name**, not iRobot's, which places this string in the
    #: platform layer rather than the robot's. And 2105 appears in
    #: neither iRobot's 112-code catalogue nor ours -- the robot is
    #: relaying a fault its own software stack could not resolve.
    #:
    #: Surfaced as the string it is. There is nothing to look up, and
    #: turning it into None would hide the one place it appears.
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
