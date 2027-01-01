"""AWS IoT Core as iRobot uses it: MQTT over a websocket, with the limits of AWS.

Where a limit comes from stands beside it. *Documented* means the pages of AWS:
https://docs.aws.amazon.com/general/latest/gr/iot-core.html and
https://docs.aws.amazon.com/iot/latest/developerguide/mqtt.html . *Seen* means in iRobot's
cloud: docs/protocol/connection.md. *Assumed* is a guess at what AWS does then."""
from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from aiohttp import WSMsgType, web

from ._mqtt import ACCEPTED, NOT_AUTHORIZED, REFUSED, Closed, Hello, Peer, serve
from .shadows import Shadows


@dataclass
class AwsLimits:
    """What AWS IoT allows one connection. Change a value to reach a limit sooner."""

    #: Documented, and seen: the next one is refused.
    subscriptions: int = 50
    #: Documented. Assumed: those beyond it are refused.
    topics_per_subscribe: int = 8
    #: Documented. Assumed: what is over it is dropped without an answer.
    publishes_per_second: int = 100
    #: Documented. Assumed: the connection is closed.
    message_bytes: int = 128 * 1024
    topic_bytes: int = 256
    topic_slashes: int = 7
    client_id_bytes: int = 128
    #: Documented: connects of one client id. Assumed: the connection is closed.
    connects_per_second: int = 1
    #: Seen: silence after which the cloud hangs up, whatever keepalive was agreed.
    idle_seconds: float = 60.0


@dataclass(frozen=True)
class Grant:
    """What a connection token allows: these robots, each with its topic prefix."""

    prefixes: Mapping[str, str]
    expires: float
    #: Seen: shadows that are refused although the robot belongs to the account, as
    #: `{blid}/shadow/` for all of a Combo Essential or `{blid}/shadow/name/rw-schedule/`.
    closed: tuple[str, ...] = ()


#: Headers and client id of a new connection; None refuses it.
Authorizer = Callable[[Hello], Grant | None]

_SHADOW = re.compile(r"\$aws/things/([^/]+)/shadow/(?:name/([^/]+)/)?(get|update)$")


@dataclass
class Faults:
    """What goes wrong on request. Each was seen in iRobot's cloud, or is what a network does."""

    #: Seconds until an answer arrives.
    latency: float = 0.0
    #: Seen: some sessions never get an answer to a subscription and still receive.
    silent_subacks: bool = False
    #: Every new connection is closed before it stands.
    unreachable: bool = False
    #: So many of the next requests to a shadow get no answer.
    lost_answers: int = 0


@dataclass
class Counts:
    """What happened on the broker, for a test to look at."""

    connects: int = 0
    evicted: int = 0
    refused_connects: int = 0
    throttled_connects: int = 0
    refused_subscriptions: int = 0
    throttled_publishes: int = 0
    closed_for: list[str] = field(default_factory=list)
    most_subscriptions: int = 0


class _WebSocketWire:
    """The bytes inside a websocket. An answer can take its time without holding up the next."""

    def __init__(self, socket: web.WebSocketResponse, faults: Faults) -> None:
        self._socket = socket
        self._faults = faults
        self._kept = b""
        self._tasks: set[asyncio.Future[None]] = set()
        self._last: asyncio.Future[None] | None = None

    async def read(self, count: int) -> bytes:
        while len(self._kept) < count:
            message = await self._socket.receive()
            if message.type is not WSMsgType.BINARY:
                raise Closed("the websocket ended")
            self._kept += message.data
        data, self._kept = self._kept[:count], self._kept[count:]
        return data

    async def write(self, data: bytes) -> None:
        if self._faults.latency or (self._last and not self._last.done()):
            self._last = asyncio.ensure_future(self._later(data, self._faults.latency, self._last))
            self._tasks.add(self._last)
            self._last.add_done_callback(self._tasks.discard)
        else:
            await self._socket.send_bytes(data)

    async def _later(self, data: bytes, pause: float, before: asyncio.Future[None] | None) -> None:
        await asyncio.sleep(pause)
        if before is not None:
            await asyncio.wait({before})
        with contextlib.suppress(ConnectionError, RuntimeError):
            await self._socket.send_bytes(data)

    async def flush(self) -> None:
        if self._last is not None:
            await asyncio.wait({self._last})

    def close(self) -> None:
        transport = self._socket._req.transport if self._socket._req is not None else None
        if transport is not None:
            transport.close()


class AwsIot:
    """The broker. Robots talk to it directly with `report()` and `send()`; `on_message` gets
    what a client publishes: robot, the topic after its name, and the payload."""

    def __init__(self, authorize: Authorizer, limits: AwsLimits | None = None) -> None:
        self.limits = limits or AwsLimits()
        self.faults = Faults()
        self.counts = Counts()
        self.shadows = Shadows()
        self.on_message: Callable[[str, str, str, dict[str, Any]], None] = lambda *_: None
        self._authorize = authorize
        self._grants: dict[Peer, Grant] = {}
        self._connecting: dict[str, Grant] = {}
        self._peers: dict[str, Peer] = {}
        self._last_connects: dict[str, deque[float]] = {}
        self._published: dict[Peer, deque[float]] = {}
        self._in_flight: dict[tuple[Peer, str], int] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    # -- for the robots and the tests ----------------------------------

    @property
    def peers(self) -> list[Peer]:
        """The connections that stand."""
        return list(self._peers.values())

    def drop_all(self) -> None:
        """Every connection ends at once, as when iRobot restarts something."""
        for peer in self.peers:
            peer.close()

    def send(self, topic: str, payload: dict[str, Any]) -> None:
        """A message to everybody who listens."""
        if self._peers:
            self._soon(self._deliver(topic, payload))

    def report(self, thing: str, name: str | None, reported: dict[str, Any]) -> None:
        """A robot says something in one of its shadows."""
        self._answer(thing, name, self.shadows.report(thing, name, reported))

    async def handle(self, request: web.BaseRequest) -> web.WebSocketResponse:
        """The address `/mqtt`."""
        socket = web.WebSocketResponse(protocols=("mqtt",), max_msg_size=4 * 1024 * 1024)
        await socket.prepare(request)
        await serve(
            _WebSocketWire(socket, self.faults), self, request.headers,
            idle=lambda hello: min(1.5 * hello.keepalive, self.limits.idle_seconds)
            if hello.keepalive else self.limits.idle_seconds,
        )
        return socket

    # -- what the broker decides ----------------------------------------

    async def connecting(self, hello: Hello) -> int | None:
        if self.faults.unreachable:
            return None
        if not hello.client_id or len(hello.client_id.encode()) > self.limits.client_id_bytes:
            return NOT_AUTHORIZED
        now, last = time.monotonic(), self._last_connects.setdefault(hello.client_id, deque())
        while last and now - last[0] >= 1:
            last.popleft()
        if len(last) >= self.limits.connects_per_second:
            self.counts.throttled_connects += 1
            return None
        last.append(now)
        grant = self._authorize(hello)
        if grant is None:
            self.counts.refused_connects += 1
            return NOT_AUTHORIZED
        self._connecting[hello.client_id] = grant
        return ACCEPTED

    async def connected(self, peer: Peer) -> None:
        self.counts.connects += 1
        client_id = peer.hello.client_id
        if (older := self._peers.get(client_id)) is not None:
            # Documented: the new connection is accepted and the older one ended.
            self.counts.evicted += 1
            older.close()
        self._grants[peer] = self._connecting.pop(client_id)
        self._peers[client_id] = peer

    async def gone(self, peer: Peer) -> None:
        self._grants.pop(peer, None)
        self._published.pop(peer, None)
        if self._peers.get(peer.hello.client_id) is peer:
            del self._peers[peer.hello.client_id]

    def _hang_up(self, peer: Peer, why: str) -> None:
        self.counts.closed_for.append(why)
        peer.close()

    def _malformed(self, topic: str) -> bool:
        return (len(topic.encode()) > self.limits.topic_bytes
                or topic.count("/") > self.limits.topic_slashes)

    def _may(self, peer: Peer, topic: str) -> bool:
        """Whether the token covers a topic: those of its robots, under their prefix."""
        if any(closed in topic for closed in self._grants[peer].closed):
            return False
        for blid, prefix in self._grants[peer].prefixes.items():
            if topic.startswith((f"$aws/things/{blid}/shadow/", f"{prefix}/things/{blid}/")):
                return True
        return False

    async def subscribing(self, peer: Peer, topics: list[tuple[str, int]]) -> list[int] | None:
        answers = []
        new: set[str] = set()
        for index, (topic, qos) in enumerate(topics):
            if topic.startswith("$aws/") and topic.endswith("#"):
                # Seen: the connection breaks.
                self._hang_up(peer, "a subscription to # below $aws")
                return None
            over = (topic not in peer.subscriptions
                    and len(peer.subscriptions) + len(new - {topic}) >= self.limits.subscriptions)
            if (over or index >= self.limits.topics_per_subscribe or self._malformed(topic)
                    or not self._may(peer, topic)):
                self.counts.refused_subscriptions += 1
                answers.append(REFUSED)
                continue
            new |= {topic} - set(peer.subscriptions)
            answers.append(min(qos, 1))
        self.counts.most_subscriptions = max(
            self.counts.most_subscriptions, len(peer.subscriptions) + len(new))
        # Documented: nothing comes back for quality of service 2.
        silent = self.faults.silent_subacks or any(qos == 2 for _topic, qos in topics)
        return None if silent else answers

    def _too_many(self, peer: Peer) -> bool:
        now, recent = time.monotonic(), self._published.setdefault(peer, deque())
        while recent and now - recent[0] >= 1:
            recent.popleft()
        if len(recent) >= self.limits.publishes_per_second:
            self.counts.throttled_publishes += 1
            return True
        recent.append(now)
        return False

    async def received(self, peer: Peer, topic: str, payload: bytes, qos: int) -> bool:
        if len(payload) > self.limits.message_bytes or self._malformed(topic):
            self._hang_up(peer, "a message over the limit")
            return False
        # A message under the prefix of another part of iRobot's cloud is taken and goes
        # nowhere (seen); one for a robot the token does not cover ends the connection.
        ours = any(f"/things/{blid}/" in topic for blid in self._grants[peer].prefixes)
        if not ours:
            self._hang_up(peer, "a message to a topic that is not allowed")
            return False
        if qos == 2 or self._too_many(peer):
            return False
        if shadow := _SHADOW.match(topic):
            self._shadow_request(peer, shadow[1], shadow[2], shadow[3], payload)
        elif topic.startswith("$aws/") or self._may(peer, topic):
            prefix, _things, blid, rest = (*topic.split("/", 3), "")[:4]
            with contextlib.suppress(ValueError):
                body = json.loads(payload)
                if isinstance(body, dict):
                    self.on_message(prefix, blid, rest, body)
            self._soon(self._deliver(topic, payload))
        return True

    def _shadow_request(
        self, peer: Peer, thing: str, name: str | None, request: str, payload: bytes,
    ) -> None:
        if self.faults.lost_answers > 0:
            self.faults.lost_answers -= 1
            return
        if request == "update" and (name or "").startswith("ro-"):
            refused = {"code": 403, "message": "Forbidden", "timestamp": int(time.time())}
            self._answer(thing, name, [("update/rejected", refused)])
            return
        key = (peer, thing)
        if self._in_flight.get(key, 0) >= self.shadows.limits.in_flight:
            refused = {"code": 429, "message": "Too many requests", "timestamp": int(time.time())}
            self._answer(thing, name, [(f"{request}/rejected", refused)])
            return
        self._in_flight[key] = self._in_flight.get(key, 0) + 1
        self._soon(self._work(key, thing, name, request, payload))

    async def _work(
        self, key: tuple[Peer, str], thing: str, name: str | None, request: str, payload: bytes,
    ) -> None:
        try:
            await asyncio.sleep(self.faults.latency / 2)
            for end, document in self.shadows.ask(thing, name, request, payload):
                await self._deliver(self._topic(thing, name, end), document)
        finally:
            self._in_flight[key] -= 1
            if not self._in_flight[key]:
                del self._in_flight[key]

    # -- sending ----------------------------------------------------------

    @staticmethod
    def _topic(thing: str, name: str | None, end: str) -> str:
        return f"$aws/things/{thing}/shadow/{f'name/{name}/' if name else ''}{end}"

    def _answer(self, thing: str, name: str | None, answers: list[tuple[str, dict[str, Any]]]) -> None:
        if not self._peers:  # Nobody listens, and before the start there is no event loop.
            return

        async def deliver() -> None:
            for end, document in answers:
                await self._deliver(self._topic(thing, name, end), document)
        self._soon(deliver())

    async def _deliver(self, topic: str, payload: Any) -> None:
        for peer in self.peers:
            await peer.deliver(topic, payload)

    def _soon(self, work: Any) -> None:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
