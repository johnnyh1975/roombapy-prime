"""Classic robots on the home network: MQTT over TLS on port 8883, the robot is the broker.

*Seen* and *documented* point to docs/protocol/ here and docs/development/ of Roomba+."""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from ._mqtt import ACCEPTED, BAD_PASSWORD, Hello, Peer, serve
from .robots import CLEANING, Clock, Profile, Room, SimulatedRobot, _Mission

#: Seen: one of a pair alone changes nothing and gets no answer.
_PAIRS = (("noAutoPasses", "twoPass"), ("carpetBoost", "vacHigh"))
#: Seen: in these states it takes a start and drops it. It saves or loads its map.
_BUSY_WITH_THE_MAP = (39, 68)


class _StreamWire:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._reader, self._writer = reader, writer

    async def read(self, count: int) -> bytes:
        return await self._reader.readexactly(count)

    async def write(self, data: bytes) -> None:
        self._writer.write(data)
        await self._writer.drain()

    async def flush(self) -> None:
        await self._writer.drain()

    def close(self) -> None:
        self._writer.close()

#: Keeps one time for each weekday. Those with rooms keep a list.
_BY_WEEKDAY = ("600", "980")


class SimulatedClassicRobot(SimulatedRobot):
    """A Classic robot. It takes one local connection at a time: a new one throws out the
    older one (documented)."""

    def __init__(
        self, profile: Profile, *, blid: str, name: str, password: str, clock: Clock,
        rooms: list[Room] | None = None,
    ) -> None:
        super().__init__(profile, blid=blid, name=name, password=password, clock=clock, rooms=rooms)
        self.state |= {"name": name, "sku": profile.sku, "softwareVer": profile.firmware}
        if self.rooms:
            self.state |= {"pmaps": [{self.map_id: self.map_version}], "cleanSchedule2": []}
        elif profile.model in _BY_WEEKDAY:
            self.state["cleanSchedule"] = {"cycle": ["none"] * 7, "h": [9] * 7, "m": [0] * 7}
        #: How many connections it has thrown out for a newer one.
        self.evicted = 0
        self._peer: Peer | None = None
        self._server: asyncio.Server | None = None
        self.on_change = self._send

    # -- the local connection ------------------------------------------------------

    async def listen(self, context: Any) -> int:
        """Open the local door. Returns its port."""
        self._server = await asyncio.start_server(self._visitor, "127.0.0.1", 0, ssl=context)
        port: int = self._server.sockets[0].getsockname()[1]
        return port

    async def close(self) -> None:
        await super().close()
        self.hang_up()
        if self._server is not None:
            self._server.close()

    def hang_up(self) -> None:
        """End the local connection, as when the Wi-Fi is gone for a moment."""
        if self._peer is not None:
            self._peer.close()

    async def _visitor(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self.offline:
            writer.transport.abort()
            return
        await serve(_StreamWire(reader, writer), self)

    async def connecting(self, hello: Hello) -> int | None:
        known = hello.username == self.blid and hello.password == self.password
        return ACCEPTED if known else BAD_PASSWORD

    async def connected(self, peer: Peer) -> None:
        if self._peer is not None:
            self.evicted += 1
            self._peer.close()
        self._peer = peer
        self._soon(self._introduce(peer))

    async def gone(self, peer: Peer) -> None:
        if self._peer is peer:
            self._peer = None

    async def subscribing(self, peer: Peer, topics: list[tuple[str, int]]) -> list[int] | None:
        """Seen: firmware 3.5 (671, 675, 694) never answers, and sends its state all the same."""
        if str(self.profile.firmware).startswith("3.5."):
            return None
        return [min(qos, 1) for _topic, qos in topics]

    async def received(self, peer: Peer, topic: str, payload: bytes, qos: int) -> bool:
        try:
            body = json.loads(payload)
        except ValueError:
            return True
        if topic == "cmd":
            self.receive(body)
        elif topic == "delta":
            self._set(body.get("state") or {})
        elif topic == "req":
            await self._tell_position(peer, body)
        return True

    async def _introduce(self, peer: Peer) -> None:
        """Everything it knows, in several messages. Seen on a 980: its name comes 20 to 22 s
        after the connection."""
        late = {"name": self.state["name"], "sku": self.state["sku"]}
        keys = [key for key in self.state if self.profile.model != "980" or key not in late]
        for start in range(0, len(keys), 6):
            await self._tell(peer, {key: self.state[key] for key in keys[start:start + 6]})
        if self.profile.model == "980":
            await self.clock.sleep(21)
            await self._tell(peer, late)

    async def _tell(self, peer: Peer, reported: dict[str, Any]) -> None:
        # Not looked at: whether the client has subscribed, for some never learn that they did.
        await peer.publish(f"$aws/things/{self.blid}/shadow/update", {"state": {"reported": reported}})

    def _send(self, change: dict[str, Any]) -> None:
        if self.offline:
            self.hang_up()
        elif self._peer is not None and change:
            self._soon(self._tell(self._peer, change))

    # -- what it does -------------------------------------------------------------------

    def _set(self, settings: dict[str, Any]) -> None:
        taken = dict(settings)
        for pair in _PAIRS:
            if len(set(pair) & set(taken)) == 1:
                for key in pair:
                    taken.pop(key, None)
        if taken := {key: value for key, value in taken.items() if key in self.state}:
            self.say(taken)

    def _record(self, mission: _Mission, done: str) -> dict[str, Any]:
        record = super()._record(mission, done)
        if not self.rooms:
            return record
        maps = [{self.map_id: self.map_version}]
        return record | {"pmaps": maps, "pmaps_robot": maps, "pmaps_info": [
            {"pmap_id": self.map_id, "pmapv_id": self.map_version}]}

    def _accepts(self, command: dict[str, Any]) -> bool:
        # Documented: a robot that cleans has to be paused before it can be sent home.
        return not (command["command"] == "dock" and self.phase in CLEANING)

    def _refuses(self) -> bool:
        return super()._refuses() or self.status.get("notReady") in _BUSY_WITH_THE_MAP

    def _rooms_of(self, command: dict[str, Any]) -> list[Room] | None:
        regions = command.get("regions")
        if not regions:
            # Documented: no rooms means the whole home.
            return list(self.rooms)
        known = {room.id: room for room in self.rooms}
        named = [known.get(str(one.get("region_id"))) for one in regions if isinstance(one, dict)]
        version = command.get("user_pmapv_id")
        if command.get("pmap_id") != self.map_id or version not in (None, self.map_version):
            # Seen: takes the start, reports error 224 and stays on the dock.
            self.say({"lastCommand": command})
            self.say_status(error=224)
            return None
        # Not seen: what it does about a room that is not on its map. Here: nothing.
        return None if None in named else [room for room in named if room is not None]

    async def _tell_position(self, peer: Peer, request: dict[str, Any]) -> None:
        """Seen: i7, i8 and j9 answer, the Braava without a position, an i3 never."""
        if self.profile.model not in ("i7", "i8", "j7", "j9", "m6"):
            return
        data: list[dict[str, Any]] = []
        if self.profile.model != "m6" and self.phase in CLEANING:
            x, y, theta = self.position()
            data = [{"pmap_id": self.map_id, "pmapv_id": self.map_version, "coords": [
                {"type": "current", "xyt": [x, y, theta], "ts": int(time.time())}]}]
        await peer.publish("data", {
            "reportType": "current", "reqId": request.get("reqId"), "ver": "1.0.0", "data": data})
