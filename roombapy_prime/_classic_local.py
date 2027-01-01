"""A Classic robot on the local network, through roombapy, for `home.py`."""
from __future__ import annotations

import asyncio
import contextlib
import copy
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from typing import TYPE_CHECKING, Any, TypeVar

from ._commands import room_on
from .errors import CloudErrorReason
from .models import (
    ClassicMap,
    CurrentStateShadow,
    P2MapVersion,
    RegionType,
    RoomMetadataEntry,
)
from .mqtt_client import ShadowConnectionError, ShadowError

if TYPE_CHECKING:
    from roombapy import RoombaClient

_T = TypeVar("_T")

#: How long a robot may take to send its state after the connection, in several messages.
FIRST_STATE_TIMEOUT = 20.0
#: How long to wait for single things that not every robot reports.
_KEYS_TIMEOUT = 5.0


def need_roombapy() -> None:
    """Raises ImportError, with what to install, when roombapy is not there."""
    try:
        import roombapy  # noqa: F401
    except ImportError as exc:
        raise ImportError(
            'A Classic robot is controlled through roombapy: pip install "roombapy-prime[local]"'
        ) from exc


class ClassicLocal:
    """One robot behind a `RoombaClient`: an own one that is connected when it is needed,
    or one of the caller, who connects and disconnects it."""

    def __init__(
        self, *, client: RoombaClient | None = None,
        address: str = "", blid: str = "", password: str = "",
    ) -> None:
        self._client = client
        self._owned = client is None
        self._access = (address, blid, password)
        self._connecting = asyncio.Lock()

    async def _connected(self) -> RoombaClient:
        from roombapy import RoombaAuthError, RoombaClient, RoombaConnectionError

        async with self._connecting:
            # After a refused password roombapy does not try again by itself.
            if self._owned and (self._client is None or self._client.auth_error is not None):
                # In a thread: it reads the certificates from the disk.
                client = await asyncio.to_thread(RoombaClient, *self._access)
                try:
                    await client.connect()
                except RoombaAuthError as err:
                    raise _refused(err) from err
                except RoombaConnectionError as err:
                    raise ShadowConnectionError(str(err)) from err
                self._client = client
            assert self._client is not None
            if not self._client.connected:
                raise ShadowConnectionError(
                    "The local connection to the robot is down at the moment"
                    if self._owned else "The RoombaClient is not connected; call its connect()",
                    reason=(CloudErrorReason.CONNECTION_FAILED if self._owned
                            else CloudErrorReason.NOT_CONNECTED),
                )
            return self._client

    async def watch(self) -> AsyncGenerator[CurrentStateShadow, None]:
        """The state now, and again whenever something in it changes. Raises ShadowError."""
        async with contextlib.aclosing(self._changes(_state_of, self._first_state)) as states:
            async for state in states:
                yield state

    async def is_online(self) -> bool:
        """Whether the robot answers here. Raises ShadowError for a refused password."""
        try:
            return (await self._connected()).connected
        except ShadowConnectionError:
            return False

    async def watch_online(self) -> AsyncGenerator[bool, None]:
        """Whether the connection to the robot stands, now and again after each change."""
        async def now(client: RoombaClient, _news: asyncio.Event) -> bool:
            return client.connected

        async with contextlib.aclosing(self._changes(lambda one: one.connected, now)) as changes:
            async for online in changes:
                yield online

    async def _changes(
        self, read: Callable[[RoombaClient], _T],
        first: Callable[[RoombaClient, asyncio.Event], Awaitable[_T]],
    ) -> AsyncGenerator[_T, None]:
        """What `first` gives, and then what `read` gives whenever that is another value."""
        client = await self._connected()
        news = asyncio.Event()

        async def listen() -> None:
            async with contextlib.aclosing(client.watch()) as messages:  # type: ignore[type-var]
                async for _message in messages:
                    news.set()

        listening = asyncio.ensure_future(listen())
        listening.add_done_callback(lambda _done: news.set())
        detach = client.register_on_connection_state_callback(lambda *_: news.set())
        try:
            await asyncio.sleep(0)  # It listens before the state is read.
            last = await first(client, news)
            yield last
            while True:
                news.clear()
                now = read(client)
                if now != last:
                    last = now
                    yield last
                    continue
                if client.auth_error is not None:
                    raise _refused(client.auth_error)
                if listening.done():
                    raise ShadowConnectionError(
                        "The connection was closed", reason=CloudErrorReason.NOT_CONNECTED)
                await news.wait()
        finally:
            detach()
            listening.cancel()
            await asyncio.gather(listening, return_exceptions=True)

    async def _first_state(
        self, client: RoombaClient, news: asyncio.Event
    ) -> CurrentStateShadow:
        """The state as soon as the robot has sent its battery and its mission."""
        try:
            async with asyncio.timeout(FIRST_STATE_TIMEOUT):
                while True:
                    news.clear()
                    state = _state_of(client)
                    if state.bat_pct is not None and state.clean_mission_status is not None:
                        return state
                    await news.wait()
        except TimeoutError:
            raise ShadowError(
                f"The robot is connected and did not send its state within "
                f"{FIRST_STATE_TIMEOUT:g} s",
                reason=CloudErrorReason.TIMEOUT,
            ) from None

    async def send(self, command: str, params: dict[str, Any] | None = None) -> bool:
        """Whether the command went out. Raises ShadowError without a connection."""
        from roombapy import RoombaConnectionError

        client = await self._connected()
        try:
            await client.send_command(command, params)
        except RoombaConnectionError:
            return False
        return True

    async def passes(self) -> dict[str, bool]:
        """The robot's own number of passes, as a room command carries it; empty for a
        robot that does not report it."""
        reported = await self._reported("noAutoPasses", "twoPass")
        found = {key: reported.get(key) for key in ("noAutoPasses", "twoPass")}
        if all(isinstance(value, bool) for value in found.values()):
            return {key: bool(value) for key, value in found.items()}
        return {}

    async def who(self) -> dict[str, Any]:
        """What a login says about a robot, under the same keys, from the robot itself.
        Raises ShadowError when it cannot be reached or does not say what it is."""
        reported = await self._reported("name", "sku", "cap")
        if not reported.get("sku") and not reported.get("cap"):
            raise ShadowError(
                f"The robot is connected and did not say within {_KEYS_TIMEOUT:g} s what it is",
                reason=CloudErrorReason.TIMEOUT,
            )
        _address, blid, password = self._access
        said = {key: reported.get(key) for key in ("name", "sku", "cap", "softwareVer")}
        return {**said, "id": blid, "password": password}

    async def _reported(self, *keys: str) -> dict[str, Any]:
        """What the robot has reported, once these are in it. They are still on their way
        right after the connection; one that does not come is left out."""
        client = await self._connected()
        news = asyncio.Event()
        detach = client.register_on_message_callback(lambda _message: news.set())
        try:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(_KEYS_TIMEOUT):
                    while any(client.reported.get(key) is None for key in keys):
                        news.clear()
                        await news.wait()
        finally:
            detach()
        return dict(client.reported)

    async def close(self) -> None:
        async with self._connecting:
            client, self._client = self._client, None
            if client is not None and self._owned:
                await client.disconnect()


def _state_of(client: RoombaClient) -> CurrentStateShadow:
    # A copy: roombapy changes the one it keeps.
    return CurrentStateShadow.from_json(copy.deepcopy(dict(client.reported)), from_classic=True)


def _refused(err: Exception) -> ShadowError:
    return ShadowError(str(err), reason=CloudErrorReason.CREDENTIALS_REJECTED)


def as_prime_map(one: ClassicMap) -> P2MapVersion:
    """The rooms of a Classic map in the form the room commands look them up in."""
    return P2MapVersion(
        p2map_id=one.map_id or "", name=one.name,
        rooms_metadata=[
            RoomMetadataEntry(room_id=room.region_id, name=room.name, region_type=kind)
            for kind, listed in ((RegionType.RID, one.rooms), (RegionType.ZID, one.zones))
            for room in listed if room.region_id is not None
        ],
    )


def classic_room_start(
    one: ClassicMap, rooms: Sequence[str | RoomMetadataEntry],
    *, ordered: bool, passes: dict[str, bool],
) -> dict[str, Any]:
    """What a `start` for these rooms carries beside the command. Raises
    InvalidArgumentError when a room is in doubt."""
    home = as_prime_map(one)
    regions = [
        {
            "region_id": room.room_id, "type": str(room.region_type),
            **({"params": dict(passes)} if passes else {}),
        }
        for room in (room_on(home, wanted) for wanted in rooms)
    ]
    start: dict[str, Any] = {"ordered": int(ordered), "pmap_id": one.map_id, "regions": regions}
    # A robot refuses a version that is not the user's (error 224). Zones go without.
    if one.map_version and any(region["type"] == RegionType.RID for region in regions):
        start["user_pmapv_id"] = one.map_version
    return start
