"""Prime robots: everything goes over iRobot's cloud.

*Seen* points to docs/protocol/. What a Prime robot says about itself beyond its state comes
from the tables there; the values are made up."""
from __future__ import annotations

import copy
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from .aws_iot import AwsIot
from .robots import CLEANING, Clock, Profile, Room, SimulatedRobot, _Mission

#: How long a robot sends its position after somebody asked (seen: about a minute).
LIVE_MAP_SECONDS = 60
#: Seen: a position every 1 to 10 seconds.
POSITION_EVERY = 3.0

_SETTINGS: dict[str, Any] = {
    "audio": {"volume": 60}, "binPause": True, "carpetBoost": True, "childLock": False,
    "cloudEnv": "prod", "country": "DE", "ecoCharge": False, "evacAllowed": True,
    "langs2": {"sVer": "1.0", "sLang": "en-US", "dLangs": {"ver": "1", "langs": ["de-DE", "en-US"]}},
    "mapUploadAllowed": True, "noAutoPasses": False, "schedHold": False, "suctionLevel": 2,
    "timezone": "Europe/Berlin", "twoPass": False, "vacHigh": False, "autoevacFreq": 0,
}
_WITH_MOP: dict[str, Any] = {
    "padDryDur": 3, "padWashAllowed": True, "padDryAllowed": True, "pwReturn": 2,
    "pwAreaInterval": 10, "pwTimeInterval": 15, "swScrub": 0,
    "padWetness": {"disposable": 1, "reusable": 1, "padPlate": 2},
}
_CAPABILITIES: dict[str, Any] = {
    "p2maps": 1, "maps": 3, "mapMax": 10, "pose": 2, "multiPass": 2, "sched": 2, "ota": 2,
    "lang": 2, "dnd": 1, "matter": 1, "dSpot": 1, "suctionLvl": 4, "carpetBoost": 3,
    "floorTypeDetect": 4, "binFullDetect": 2, "5ghz": 1, "p2maps_editv2_feats": 3423,
}
_BEDROOM_FLAT = [
    Room("2", "Kitchen", "kitchen"), Room("4", "Hall", "hallway"),
    Room("7", "Living room", "living_room"), Room("11", "Bedroom", "bedroom"),
]


class SimulatedPrimeRobot(SimulatedRobot):
    """A Prime robot behind iRobot's cloud."""

    #: Recorded: about every two minutes.
    area_every = 120.0

    def __init__(
        self, profile: Profile, *, blid: str, name: str, password: str, clock: Clock,
        aws: AwsIot, prefix: str, rooms: list[Room] | None = None,
    ) -> None:
        super().__init__(
            profile, blid=blid, name=name, password=password, clock=clock,
            rooms=rooms if rooms is not None else list(_BEDROOM_FLAT))
        self._aws = aws
        #: The start of its topics. Another one means another part of iRobot's cloud.
        self.prefix = prefix
        self.map_version = "261224T090918.341"
        self.mops = "detectedPad" in self.state and self.state["detectedPad"] != "noPad"
        self.settings = copy.deepcopy(_SETTINGS) | (copy.deepcopy(_WITH_MOP) if self.mops else {})
        self.settings |= {"name": name}
        self.capabilities = _CAPABILITIES | {
            "oMode": 550 if self.mops else 2, "pw": int(self.mops),
            "autoevac": int(self._dock_empties()),
        }
        self._stats = copy.deepcopy(profile.initial["shadows"].get("ro-stats") or {})
        self._live_until = 0.0
        self._points = 0
        self._told_doing = (self.status["phase"], self.status["error"])
        self.on_change = self._tell
        self._publish_everything()

    def _publish_everything(self) -> None:
        shadows: dict[str | None, dict[str, Any]] = {
            None: {"cap": self.capabilities, "digiCap": {"appVer": 2, "timeline": 2},
                   "sku": self.profile.sku, "softwareVer": self.profile.firmware,
                   "svcEndpoints": {"svcDeplId": self.prefix.partition("-")[0]}},
            "ro-currentstate": self.state,
            "ro-stats": self._stats,
            "ro-services": {"optFeats": {"carpetBoost": 0}},
            "ro-configinfo": {"hwPartsRev": {}},
            "rw-settings": self.settings,
            "rw-constatus": {"connected": True},
            "rw-software": {"softwareVer": self.profile.firmware},
        }
        for name, reported in shadows.items():
            self._aws.report(self.blid, name, reported)

    # -- what it says ------------------------------------------------------------------

    def _tell(self, change: dict[str, Any]) -> None:
        if change and not self.offline:
            self._aws.report(self.blid, "ro-currentstate", change)
            doing = (self.status["phase"], self.status["error"])
            if doing != self._told_doing:
                # Recorded: a report of the timeline with everything that begins or ends.
                self._told_doing = doing
                self.report_timeline()
        connected = {"connected": not self.offline}
        # Seen: an offline robot leaves its last state behind; the cloud notes that it is gone.
        if self._aws.shadows.document(self.blid, "rw-constatus").reported != connected:
            self._aws.report(self.blid, "rw-constatus", connected)

    def _note(self, _command: dict[str, Any]) -> None:
        """A Prime robot has no `lastCommand` in its state."""

    def _count(self, _number: int, key: str) -> None:
        """Recorded: a mission counts when it begins, and its result when it ends. Seen: the
        counter of `ro-stats` is another one than that of the missions."""
        if counters := self._stats.get("bbmssn"):
            self._stats["bbmssn"] = self._one_more(counters, key)
            self._aws.report(self.blid, "ro-stats", {"bbmssn": self._stats["bbmssn"]})

    def _count_pause(self, error: int) -> None:
        pauses = self._stats.setdefault("bbpause", {}).get("pauses", [])
        self._stats["bbpause"]["pauses"] = [error, *pauses][:10]
        self._aws.report(self.blid, "ro-stats", {"bbpause": self._stats["bbpause"]})

    def report_timeline(self, request_id: Any = None) -> None:
        """What happened in this mission so far. Seen: an idle robot does not answer."""
        if self.mission is None or self.offline:
            return
        timeline = self._timeline(self.mission, int(time.time()), "")
        if request_id is not None:
            timeline["timelineRequestId"] = request_id
        self._send("mission/timeline/report", timeline)

    def _send(self, topic: str, payload: dict[str, Any]) -> None:
        self._aws.send(f"{self.prefix}/things/{self.blid}/{topic}", payload)

    async def _run(self, mission: _Mission) -> None:
        self._count(mission.number, "nMssn")
        await super()._run(mission)

    def _over(self, done: str) -> None:
        if self.mission is not None:
            self._send("mission/timeline/report",
                       self._timeline(self.mission, int(time.time()), done))
        super()._over(done)

    def _visit(self, room: Room, mission: _Mission, done: str, last: bool) -> dict[str, Any]:
        visit = super()._visit(room, mission, done, last) | {
            "p2mapId": self.map_id, "p2mapvId": self.map_version}
        if not done and last:  # Still open.
            del visit["status"], visit["totalArea"]
        return visit

    def _record(self, mission: _Mission, done: str) -> dict[str, Any]:
        record = super()._record(mission, done)
        minutes = record["runM"]
        return record | {
            "wifiChannel": 0, "p2maps": [{self.map_id: self.map_version}],
            "oModeStats": {"vacmop" if self.mops else "vac": {"nMin": minutes, "sqft": record["sqft"]}},
        }

    # -- what it is told ----------------------------------------------------------------

    def message(self, topic: str, body: dict[str, Any]) -> None:
        """Something for it under `{prefix}/things/{blid}/`."""
        if topic == "cmd":
            self.receive(body)
        elif topic == "mission/timeline/request":
            self.report_timeline(body.get("timelineRequestId"))

    def take_settings(self, wanted: dict[str, Any]) -> None:
        """What somebody wrote into `rw-settings`. Seen: an unknown key is ignored."""
        if self.offline:
            return
        taken = {}
        for key, value in wanted.items():
            block, _dot, below = key.partition(".")
            if block not in self.settings:
                continue
            old = self.settings[block]
            taken[block] = {**old, **({below: value} if below else value)} if isinstance(old, dict) else value
        if taken:
            self.settings |= taken
            self._soon(self._report_settings(taken))

    async def _report_settings(self, taken: dict[str, Any]) -> None:
        await self.clock.sleep(0.5)
        self._aws.report(self.blid, "rw-settings", taken)

    def _accepts(self, command: dict[str, Any]) -> bool:
        # Seen: nothing moves without it.
        return bool(command.get("initiator"))

    def _starts_anew(self) -> bool:
        """Seen: a start while the mission is paused begins a new one."""
        return self.phase == "stop"

    def _rooms_of(self, command: dict[str, Any]) -> list[Room] | None:
        regions = command.get("regions")
        map_id = command.get("p2map_id") or command.get("pmap_id")
        if not regions:
            # Seen: `select_all` is ignored, and so is the command.
            return None if command.get("select_all") else list(self.rooms)
        if not map_id:
            # Seen: rooms without their map mean the whole home.
            return list(self.rooms)
        known = {room.id: room for room in self.rooms}
        named = [known.get(str(one.get("region_id"))) for one in regions if isinstance(one, dict)]
        # Seen: nothing moves for `id` instead of `region_id`, and for a room of another map.
        # An old version of the map is accepted.
        if map_id != self.map_id or None in named:
            return None
        return [room for room in named if room is not None]

    # -- its live map ----------------------------------------------------------------------

    @property
    def live_map_topic(self) -> str:
        return f"{self.prefix}/things/{self.blid}/livemap/update"

    def asked_for_live_map(self) -> None:
        """Somebody wants to see where it is. It sends for about a minute."""
        running, self._live_until = self._live_until > time.monotonic(), time.monotonic() + LIVE_MAP_SECONDS
        if not running:
            self._soon(self._send_positions())

    async def _send_positions(self) -> None:
        while time.monotonic() < self._live_until:
            # Seen: a robot that stands still sends nothing.
            if self.phase in CLEANING and self.mission and not self.offline:
                x, y, theta = self.position()
                now = datetime.now(tz=UTC)
                expires = now + timedelta(seconds=self._live_until - time.monotonic())
                self._send("livemap/update", {
                    "timestamp": f"{now:%Y-%m-%dT%H:%M:%SZ}",
                    "update_expire_ts": f"{expires:%Y-%m-%dT%H:%M:%SZ}",
                    "pos_update": {"cur_path": [self._points, x, y, theta, 1, int(now.timestamp())]},
                })
                self._points += 1
            await self.clock.sleep(POSITION_EVERY)
