"""What all simulated robots have in common: a state, a mission and its end.

A mission runs as a real robot reported it, from `profiles/` (made by
scripts/build_simulator_profiles.py). What a robot does when it is paused, stopped or sent
home in the middle is taken from the recordings where one shows it; the comments say where
none does."""
from __future__ import annotations

import asyncio
import copy
import json
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from roombapy_prime.models.shadow_state import OPEN_CYCLES

_PROFILES = Path(__file__).parent / "profiles"

#: The phases in which a robot drives and cleans.
CLEANING = ("run",)
#: Seconds from any place in the home to the dock, as in the recordings.
WAY_HOME = 60.0
#: The error of a robot that somebody lifted, and the `notReady` beside it (recorded).
LIFTED, LIFTED_NOT_READY = 1, 22
#: Square feet in a minute. Made up; the recordings lie between 3 and 15.
PACE = 8


@dataclass
class Clock:
    """Time in the simulated home. With `speed=60` an hour takes a minute."""

    speed: float = 1.0

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds / self.speed)


@dataclass(frozen=True)
class Room:
    """A room on the map of a robot."""

    id: str
    name: str
    type: str = "living_room"


@dataclass(frozen=True)
class Profile:
    """What one model reported."""

    model: str
    title: str
    sku: str
    kind: str
    firmware: str | None
    recording: str
    rooms: list[dict[str, str]]
    initial: dict[str, Any]
    course: list[tuple[float, dict[str, Any]]]

    @classmethod
    def load(cls, model: str) -> Profile:
        """One of `models()`. Raises KeyError for another."""
        if model not in models():
            raise KeyError(f"No simulated robot {model!r}. There are: {', '.join(models())}")
        data = json.loads((_PROFILES / f"{model}.json").read_text(encoding="utf-8"))
        return cls(**{**data, "course": [(at, change) for at, change in data["course"]]})


def models() -> list[str]:
    """The robots that can be simulated."""
    return sorted(path.stem for path in _PROFILES.glob("*.json"))


@dataclass
class _Mission:
    number: int
    id: str
    command: dict[str, Any]
    began: int
    rooms: list[Room]
    task: asyncio.Task[None] | None = None
    #: The phase it had when it was paused or got stuck.
    interrupted: str | None = None
    going: asyncio.Event = field(default_factory=asyncio.Event)
    cleaned_seconds: float = 0.0
    #: How much of it the robot has told.
    told_seconds: float = 0.0
    #: Pauses, errors and commands of its timeline, newest first. An open one has no `ets`.
    events: list[dict[str, Any]] = field(default_factory=list)

    def note(self, kind: str, **values: Any) -> None:
        self.events.insert(0, {"ts": int(time.time()), "type": kind, **values})

    def close(self, *kinds: str) -> None:
        """End what is open of these kinds."""
        for event in self.events:
            if event["type"] in kinds:
                event.setdefault("ets", int(time.time()))


class SimulatedRobot:
    """One robot in the simulated home. Change what it does next with the attributes and
    `get_stuck()`, and see what it got in `commands`."""

    #: Seconds of cleaning until it tells the cleaned area again.
    area_every = 30.0

    def __init__(
        self, profile: Profile, *, blid: str, name: str, password: str, clock: Clock,
        rooms: list[Room] | None = None,
    ) -> None:
        self.profile = profile
        self.blid = blid
        self.name = name
        self.password = password
        self.clock = clock
        self.rooms = rooms if rooms is not None else [
            Room(one["id"], one["type"].replace("_", " ").title(), one["type"])
            for one in profile.rooms
        ]
        #: The id and the committed version of its map.
        self.map_id = f"map-{blid[-4:].lower()}"
        self.map_version = "261206T080635"
        initial = copy.deepcopy(profile.initial)
        self.state: dict[str, Any] = (
            initial["shadows"]["ro-currentstate"] if "shadows" in initial else initial)
        #: Every command that arrived, the newest last.
        self.commands: list[dict[str, Any]] = []
        #: How often it chimed.
        self.chimes = 0
        #: The missions that are over, as its cloud lists them, newest first.
        self.history: list[dict[str, Any]] = []
        self._offline = False
        #: Seen: hangs in an old mission and ignores every command until it is switched off.
        self.hangs = False
        #: A number for which it refuses to start, for example 15 (battery) or 16 (bin).
        self.refuses_with = 0
        self.mission: _Mission | None = None
        #: Called with every change of the state.
        self.on_change: Callable[[dict[str, Any]], None] = lambda change: None
        self._tasks: set[asyncio.Task[None]] = set()
        self._way_home: asyncio.Task[None] | None = None

    def __repr__(self) -> str:
        return f"<{self.profile.title} {self.name!r}: {self.phase}>"

    @property
    def offline(self) -> bool:
        """Switched off or without Wi-Fi. Its connections end when it is set."""
        return self._offline

    @offline.setter
    def offline(self, offline: bool) -> None:
        if offline != self._offline:
            self._offline = offline
            self.on_change({})

    # -- its state ---------------------------------------------------------

    @property
    def status(self) -> dict[str, Any]:
        """The block `cleanMissionStatus`."""
        status: dict[str, Any] = self.state["cleanMissionStatus"]
        return status

    @property
    def phase(self) -> str:
        return str(self.status["phase"])

    def say(self, change: dict[str, Any]) -> None:
        """Report something. A block is replaced as a whole, as on a real robot."""
        self.state.update(copy.deepcopy(change))
        self.on_change(copy.deepcopy(change))

    def say_status(self, **values: Any) -> None:
        """Report the mission block with these values changed."""
        self.say({"cleanMissionStatus": {**self.status, **values}})

    # -- commands ------------------------------------------------------------

    def receive(self, command: dict[str, Any]) -> None:
        """A command arrived. What it does is seen in the state, or nothing is."""
        if self.offline:
            return
        self.commands.append(command)
        if self.hangs:
            return
        name = command.get("command")
        act = {
            "start": self._start, "clean": self._start, "pause": self._pause,
            "resume": self._resume, "stop": self._stop, "dock": self._dock,
            "find": self._find, "reset": self._reset, "evac": self._evac,
        }.get(str(name))
        if act is not None and self._accepts(command):
            act(command)

    def _accepts(self, command: dict[str, Any]) -> bool:
        """Whether it does anything about a command of this form."""
        return True

    def _rooms_of(self, command: dict[str, Any]) -> list[Room] | None:
        """The rooms a command names, all for none, None when it does nothing about it."""
        return list(self.rooms)

    def _find(self, _command: dict[str, Any]) -> None:
        self.chimes += 1

    def _reset(self, _command: dict[str, Any]) -> None:
        """Documented: offline for about a minute."""
        self._soon(self.restart())

    async def restart(self, seconds: float = 60.0) -> None:
        """Switched off and on again: whatever it did is over."""
        self._end_task()
        self.hangs, self.offline = False, True
        await self.clock.sleep(seconds)
        self.offline = False
        self.say_status(cycle="none", phase="charge", error=0)

    def _evac(self, _command: dict[str, Any]) -> None:
        if self.mission is None and self.phase == "charge" and self._dock_empties():
            self._soon(self._empty_the_bin())

    def _dock_empties(self) -> bool:
        dock = self.state.get("dock") or {}
        return bool((dock.get("cap") or {}).get("evac") or dock.get("fwVer"))

    async def _empty_the_bin(self) -> None:
        """Recorded: about 15 seconds."""
        self.say_status(cycle="evac", phase="evac")
        await self.clock.sleep(15)
        self.say_status(cycle="none", phase="charge")

    def _start(self, command: dict[str, Any]) -> None:
        rooms = self._rooms_of(command)
        if rooms is None or self._refuses():
            return
        if self.mission is not None and not self._starts_anew():
            return
        if self.mission is not None:
            self._over("cncl")
        number = int(self.status.get("nMssn") or 0) + 1
        self.mission = _Mission(
            number=number, id=f"01M{number:023d}", command=command,
            began=int(time.time()), rooms=rooms)
        self.mission.going.set()
        self.mission.task = self._soon(self._run(self.mission))

    def _refuses(self) -> bool:
        """Seen: without a word, the number stands in the state."""
        if self.refuses_with:
            self.say_status(notReady=self.refuses_with)
        return bool(self.refuses_with)

    def _starts_anew(self) -> bool:
        """Whether a start in an open mission begins a new one."""
        return False

    def _pause(self, command: dict[str, Any]) -> None:
        if self.mission and self.status["cycle"] in OPEN_CYCLES and self.phase != "stop":
            self._interrupt(self.mission)
            self.mission.note("cmd", cmd=command)
            self.say_status(phase="stop")

    def _interrupt(self, mission: _Mission) -> None:
        if mission.interrupted is None:
            mission.interrupted = self.phase
            mission.going.clear()
            mission.note("pause")

    def _resume(self, command: dict[str, Any]) -> None:
        if self.mission and self.mission.interrupted:
            phase, self.mission.interrupted = self.mission.interrupted, None
            self.mission.close("pause", "error", "kidnap")
            self.mission.note("cmd", cmd=command)
            self.say_status(phase=phase, error=0, notReady=0)
            self.mission.going.set()

    def _stop(self, _command: dict[str, Any]) -> None:
        if self.mission:
            self._over("cncl")
            self.say_status(cycle="none", phase="stop", error=0, notReady=0)
        elif self._way_home is not None and not self._way_home.done():
            # Assumed: no recording shows it.
            self._way_home.cancel()
            self.say_status(cycle="none", phase="stop")

    def _dock(self, _command: dict[str, Any]) -> None:
        if self.phase in ("charge", "hmUsrDock", "evac"):
            return
        self._over("cncl")
        self._way_home = self._soon(self._drive_home())

    async def _drive_home(self) -> None:
        """Recorded on a Roomba Mini."""
        self.say_status(cycle="dock", phase="hmUsrDock", error=0, notReady=0)
        await self.clock.sleep(WAY_HOME)
        if self.phase == "hmUsrDock":
            self.say_status(cycle="none", phase="stop")
            self.say_status(cycle="none", phase="charge")

    def get_stuck(self, error: int = 9) -> None:
        """It hangs somewhere, with one of iRobot's error numbers, until it is told to
        resume, stop or go home. Recorded: the number can change meanwhile. Somebody who
        lifts it gets 1, and the one before when it stands again."""
        if self.mission:
            self._interrupt(self.mission)
            self.mission.close("kidnap")
            if error == LIFTED:
                self.mission.note("kidnap")
            elif not any(one["type"] == "error" and "ets" not in one for one in self.mission.events):
                self.mission.note("error", error={"value": error})
            self._count_pause(error)
            self.say_status(
                phase="stuck", error=error, notReady=LIFTED_NOT_READY if error == LIFTED else 0)

    def _count_pause(self, error: int) -> None:
        """Recorded on both kinds: the last ten reasons for a pause, newest first."""
        if isinstance(pauses := self.state.get("bbpause"), dict):
            self.say({"bbpause": {"pauses": [error, *pauses.get("pauses", [])][:10]}})

    # -- a mission ---------------------------------------------------------------

    async def _run(self, mission: _Mission) -> None:
        """The recorded course, with this mission's ids."""
        ids = {
            "initiator": mission.command.get("initiator", "localApp"),
            "missionId": mission.id,
        }
        self._note(mission.command)
        before = 0.0
        for at, change in self.profile.course:
            await self._pass_time(mission, at - before)
            before = at
            change = copy.deepcopy(change)
            if (status := change.get("cleanMissionStatus")) is not None:
                # Recorded: number and start come with `run`, not with the first message.
                begun = status["phase"] != "charge" or at > 1
                change["cleanMissionStatus"] = {
                    **self.status, **status, **ids,
                    "nMssn": mission.number if begun else self.status["nMssn"],
                    "mssnStrtTm": mission.began if begun else 0,
                }
                if "sqft" in self.status:
                    change["cleanMissionStatus"]["sqft"] = self._area(mission)
                if status["cycle"] == "none" and self.mission is mission:
                    self._over("ok")
            self.say(change)

    def _note(self, command: dict[str, Any]) -> None:
        """Say which command it took."""
        self.say({"lastCommand": command})

    async def _pass_time(self, mission: _Mission, seconds: float) -> None:
        """Wait, in steps, so that a pause takes effect and the area grows."""
        while seconds > 0:
            await mission.going.wait()
            step = min(seconds, 30.0)
            await self.clock.sleep(step)
            await mission.going.wait()
            if self.phase in CLEANING:
                mission.cleaned_seconds += step
                if ("sqft" in self.status
                        and mission.cleaned_seconds - mission.told_seconds >= self.area_every):
                    mission.told_seconds = mission.cleaned_seconds
                    self.say_status(sqft=self._area(mission))
            seconds -= step

    @staticmethod
    def _area(mission: _Mission) -> int:
        return round(mission.cleaned_seconds / 60 * PACE)

    def _over(self, done: str) -> None:
        """The mission is over: it goes into the history and the counters."""
        mission, self.mission = self.mission, None
        if mission is None:
            return
        # A mission that ended by itself goes on saving its map, in the recorded course.
        if done != "ok" and mission.task is not None:
            mission.task.cancel()
        self.history.insert(0, self._record(mission, done))
        self._count(mission.number, {"ok": "nMssnOk", "cncl": "nMssnC"}.get(done, "nMssnF"))

    def _count(self, number: int, key: str) -> None:
        counters = self.state.get("bbmssn")
        if isinstance(counters, dict):
            self.say({"bbmssn": {**self._one_more(counters, key), "nMssn": number}})

    @staticmethod
    def _one_more(counters: dict[str, Any], key: str) -> dict[str, Any]:
        """Recorded: a Combo Essential has no counter of its finished missions, and a Mini
        leaves it at 0."""
        if key not in counters or (key == "nMssnOk" and not counters[key]):
            return counters
        return {**counters, key: counters[key] + 1}

    def _end_task(self) -> None:
        if self.mission is not None and self.mission.task is not None:
            self.mission.task.cancel()
        self.mission = None

    def _record(self, mission: _Mission, done: str) -> dict[str, Any]:
        """A mission in the history. The keys are those of a recorded one."""
        now = max(int(time.time()), mission.began + 1)
        minutes = round(mission.cleaned_seconds / 60)
        return {
            "missionId": mission.id, "nMssn": mission.number, "startTime": mission.began,
            "timestamp": now, "durationM": minutes, "runM": minutes, "pauseM": 0, "chrgM": 0,
            "doneM": 0, "sqft": self._area(mission), "done": done, "done_raw": done,
            "initiator": mission.command.get("initiator", "localApp"), "cmd": mission.command,
            "evacs": int(self._dock_empties()), "eDock": 1, "dockedAtStart": True,
            "chrgs": 0, "saves": 0, "flags": 0, "pauseId": int(self.status.get("error") or 0),
            "softwareVer": self.profile.firmware, "robot_id": self.blid,
            "wlBars": [100, 0, 0, 0, 0], "startEndWlBars": [4, 4], "wifiChannel": 1,
            "timeline": self._timeline(mission, now, done),
        }

    def _timeline(self, mission: _Mission, now: int, done: str) -> dict[str, Any]:
        """What happened, newest first. One visit for each room, of the same length."""
        events: list[dict[str, Any]] = [{"ts": mission.began, "type": "start"}]
        rooms = mission.rooms
        for index, room in enumerate(rooms):
            length = (now - mission.began) / len(rooms)
            begin = mission.began + math.floor(index * length)
            events.insert(0, {
                "ts": begin, "ets": mission.began + math.floor((index + 1) * length),
                "type": "room", "room": self._visit(room, mission, done, index == len(rooms) - 1),
            })
        if not done:
            del events[0]["ets"]
        events = [*map(dict, mission.events), *events]
        still_open = [one for one in events if one["type"] in ("pause", "error", "kidnap", "room")
                      and "ets" not in one]
        return {
            "cmd": mission.command,
            "event": [{"ts": now, "type": "fin"}] if done else still_open,
            "finEvents": [one for one in events if done or one not in still_open],
            "mission_id": mission.id, "nMssn": mission.number, "ver": "2.13",
        }

    def _visit(self, room: Room, mission: _Mission, done: str, last: bool) -> dict[str, Any]:
        area = round(self._area(mission) / max(len(mission.rooms), 1))
        # Recorded: 0 is finished, 5 stopped by the user.
        status = 5 if last and done == "cncl" else 0
        return {"rid": room.id, "area": area, "totalArea": area, "passCount": 0, "status": status}

    def position(self) -> tuple[float, float, float]:
        """Where it is, in metres from the dock: up and down a room of four by five."""
        seconds = self.mission.cleaned_seconds if self.mission else 0.0
        lane, along = divmod(seconds * 0.3, 5.0)
        up = int(lane) % 2 == 0
        return round(along if up else 5.0 - along, 3), round(lane * 0.3 % 4, 3), 0.0 if up else math.pi

    # -- housekeeping ----------------------------------------------------------------

    def _soon(self, work: Awaitable[None]) -> asyncio.Task[None]:
        task: asyncio.Task[None] = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def close(self) -> None:
        """Stop whatever it does."""
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
