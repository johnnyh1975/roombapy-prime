"""As much MQTT 3.1.1 as a robot and AWS IoT need: one client on the other end of a
connection. What is allowed, the two decide themselves."""
from __future__ import annotations

import asyncio
import contextlib
import json
import struct
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from paho.mqtt.client import topic_matches_sub

CONNECT, CONNACK, PUBLISH, PUBACK = 1, 2, 3, 4
SUBSCRIBE, SUBACK, UNSUBSCRIBE, UNSUBACK = 8, 9, 10, 11
PINGREQ, PINGRESP, DISCONNECT = 12, 13, 14

#: Answers to CONNECT.
ACCEPTED, BAD_PASSWORD, NOT_AUTHORIZED = 0, 4, 5
#: Answer to a subscription that is refused.
REFUSED = 0x80


class Wire(Protocol):
    """The bytes of one connection, over TLS or a websocket."""

    async def read(self, count: int) -> bytes: ...
    async def write(self, data: bytes) -> None: ...
    async def flush(self) -> None:
        """Wait until everything written is sent."""

    def close(self) -> None: ...


class Closed(Exception):
    """The connection has ended."""


@dataclass(frozen=True)
class Hello:
    """The CONNECT of a client. `headers` are those of the websocket."""

    client_id: str
    username: str | None
    password: str | None
    keepalive: int
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)


def _text(value: str) -> bytes:
    data = value.encode()
    return struct.pack("!H", len(data)) + data


class _Reader:
    """Reads the fields of a packet one after the other."""

    def __init__(self, body: bytes) -> None:
        self.rest = body

    def take(self, count: int) -> bytes:
        if len(self.rest) < count:
            raise Closed("a packet is too short")
        data, self.rest = self.rest[:count], self.rest[count:]
        return data

    def number(self) -> int:
        return int(struct.unpack("!H", self.take(2))[0])

    def text(self) -> str:
        return self.take(self.number()).decode()


def _packet(kind: int, body: bytes = b"", flags: int = 0) -> bytes:
    size, length = b"", len(body)
    while True:
        length, digit = divmod(length, 128)
        size += bytes([digit | (0x80 if length else 0)])
        if not length:
            return bytes([kind << 4 | flags]) + size + body


class Peer:
    """A connected client. `deliver()` sends it a message once for each of its
    subscriptions that match, as AWS IoT does."""

    def __init__(self, wire: Wire, hello: Hello) -> None:
        self._wire = wire
        self.hello = hello
        #: Topic filter and its quality of service.
        self.subscriptions: dict[str, int] = {}
        self.closed = asyncio.Event()
        self._next_id = 0
        self._sending = asyncio.Lock()

    def close(self) -> None:
        """Hang up without a word, as a broker does."""
        self.closed.set()
        self._wire.close()

    async def send(self, packet: bytes) -> None:
        if self.closed.is_set():
            return
        try:
            async with self._sending:
                await self._wire.write(packet)
        except (OSError, RuntimeError, Closed):
            self.close()

    async def publish(self, topic: str, payload: Any, qos: int = 0) -> None:
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        mark = b""
        if qos:
            self._next_id = self._next_id % 65535 + 1
            mark = struct.pack("!H", self._next_id)
        await self.send(_packet(PUBLISH, _text(topic) + mark + data, qos << 1))

    async def deliver(self, topic: str, payload: Any) -> None:
        for wanted, qos in list(self.subscriptions.items()):
            if topic_matches_sub(wanted, topic):
                await self.publish(topic, payload, min(qos, 1))


class Door(Protocol):
    """What a broker decides about a client."""

    async def connecting(self, hello: Hello) -> int | None:
        """The answer to CONNECT, None to hang up."""

    async def connected(self, peer: Peer) -> None: ...
    async def subscribing(self, peer: Peer, topics: list[tuple[str, int]]) -> list[int] | None:
        """One answer for each topic, None for no SUBACK at all. Closing the peer is allowed."""

    async def received(self, peer: Peer, topic: str, payload: bytes, qos: int) -> bool:
        """Whether it is acknowledged."""

    async def gone(self, peer: Peer) -> None: ...


async def _read(wire: Wire) -> tuple[int, int, _Reader]:
    first = (await wire.read(1))[0]
    length, shift = 0, 0
    while True:
        digit = (await wire.read(1))[0]
        length |= (digit & 0x7F) << shift
        shift += 7
        if not digit & 0x80:
            break
        if shift > 21:
            raise Closed("a length of more than four bytes")
    return first >> 4, first & 0x0F, _Reader(await wire.read(length) if length else b"")


def _hello(body: _Reader, headers: Mapping[str, str]) -> Hello:
    if body.text() != "MQTT" or body.take(1) != b"\x04":
        raise Closed("not MQTT 3.1.1")
    flags = body.take(1)[0]
    keepalive, client_id = body.number(), body.text()
    if flags & 0x04:  # A last will, which nobody here looks at.
        body.text()
        body.take(body.number())
    username = body.text() if flags & 0x80 else None
    password = body.text() if flags & 0x40 else None
    return Hello(client_id, username, password, keepalive, headers)


async def _published(door: Door, peer: Peer, flags: int, body: _Reader) -> None:
    qos = flags >> 1 & 3
    topic = body.text()
    mark = body.take(2) if qos else b""
    if await door.received(peer, topic, body.rest, qos) and qos == 1:
        await peer.send(_packet(PUBACK, mark))


async def _subscribed(door: Door, peer: Peer, body: _Reader) -> None:
    mark, topics = body.take(2), []
    while body.rest:
        topics.append((body.text(), body.take(1)[0]))
    answer = await door.subscribing(peer, topics)
    for (topic, qos), granted in zip(topics, answer or [0] * len(topics), strict=False):
        if granted != REFUSED and not peer.closed.is_set():
            peer.subscriptions[topic] = min(qos, 1)
    if answer is not None:
        await peer.send(_packet(SUBACK, mark + bytes(answer)))


async def _handle(door: Door, peer: Peer, kind: int, flags: int, body: _Reader) -> None:
    if kind == PUBLISH:
        await _published(door, peer, flags, body)
    elif kind == SUBSCRIBE:
        await _subscribed(door, peer, body)
    elif kind == UNSUBSCRIBE:
        mark = body.take(2)
        while body.rest:
            peer.subscriptions.pop(body.text(), None)
        await peer.send(_packet(UNSUBACK, mark))
    elif kind == PINGREQ:
        await peer.send(_packet(PINGRESP))
    elif kind == DISCONNECT:
        raise Closed("the client said goodbye")


async def serve(
    wire: Wire, door: Door, headers: Mapping[str, str] | None = None,
    idle: Callable[[Hello], float] = lambda hello: 1.5 * hello.keepalive or float("inf"),
) -> None:
    """Talk to one client until either side hangs up. A client that sends nothing for
    `idle` seconds is thrown out."""
    peer: Peer | None = None
    with contextlib.suppress(Closed, OSError, asyncio.IncompleteReadError, UnicodeDecodeError, TimeoutError):
        try:
            kind, _flags, body = await asyncio.wait_for(_read(wire), 10)
            if kind != CONNECT:
                raise Closed("the first packet was not CONNECT")
            hello = _hello(body, headers or {})
            answer = await door.connecting(hello)
            if answer is None:
                raise Closed("hung up")
            await wire.write(_packet(CONNACK, bytes([0, answer])))
            if answer != ACCEPTED:
                await wire.flush()
                raise Closed("refused")
            peer = Peer(wire, hello)
            await door.connected(peer)
            most = idle(hello)
            while not peer.closed.is_set():
                kind, flags, body = await asyncio.wait_for(
                    _read(wire), None if most == float("inf") else most)
                await _handle(door, peer, kind, flags, body)
        finally:
            if peer is not None:
                peer.close()
                await door.gone(peer)
            wire.close()
