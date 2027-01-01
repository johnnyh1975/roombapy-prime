"""A Classic robot on the local network, through roombapy, for `classic_robot.py`."""
from __future__ import annotations

import asyncio
import contextlib
import copy
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, TypeVar

from . import _classic_schedule
from ._classic_settings import missing, to_wire
from ._commands import room_on
from .errors import CloudErrorReason, CommandError, InvalidArgumentError
from .models import (
    ClassicFavorite,
    ClassicMap,
    CurrentStateShadow,
    P2MapVersion,
    RegionType,
    RobotSettings,
    RoomMetadataEntry,
    Schedule,
)
from .models.favorites import stored_command
from .mqtt_client import ShadowConnectionError, ShadowError, closed_error

if TYPE_CHECKING:
    from roombapy import RoombaClient

_T = TypeVar("_T")

#: How long a robot may take to send its state after the connection, in several messages.
FIRST_STATE_TIMEOUT = 20.0
#: How long to connect; roombapy gives up after about 18 seconds itself.
CONNECT_TIMEOUT = 45.0
#: How long to wait for single things that not every robot reports.
_KEYS_TIMEOUT = 5.0
#: A robot has told everything when it was silent this long after its first state. Some
#: things come much later, such as the name of a 980.
_SILENCE = 0.5
#: How long a robot may take to report a schedule that was sent.
_SCHEDULE_TIMEOUT = 10.0
#: The pauses between two attempts to reach a robot that somebody watches.
RETRY_FIRST = 5.0
RETRY_MOST = 60.0


def need_roombapy() -> None:
    """Raises ImportError, with what to install, when roombapy is not there."""
    try:
        import roombapy  # noqa: F401
    except ImportError as exc:
        raise ImportError(
            'A Classic robot is controlled through roombapy: pip install "roombapy-prime[local]"'
        ) from exc


async def _in_time(connecting: Awaitable[None]) -> None:
    try:
        async with asyncio.timeout(CONNECT_TIMEOUT):
            await connecting
    except TimeoutError:
        raise ShadowConnectionError(
            f"No local connection to the robot within {CONNECT_TIMEOUT:g} s. Check its address, "
            "that it has power, and that no other program is connected to it.",
            reason=CloudErrorReason.TIMEOUT) from None


class ClassicLocal:
    """One robot behind a `RoombaClient`: an own one that is connected when it is needed,
    or one of the caller, who connects and disconnects it. Once closed, it never connects
    again: whoever still holds it would take the robot's only connection."""

    def __init__(
        self, *, client: RoombaClient | None = None,
        address: str = "", blid: str = "", password: str = "",
    ) -> None:
        self._given = client
        self._client = client
        self._access = (address, blid, password)
        self._connecting = asyncio.Lock()
        #: One change of the schedules at a time: each one sends all of them.
        self._scheduling = asyncio.Lock()
        self._attempt: asyncio.Future[None] | None = None
        self._closed = asyncio.Event()
        #: The client that has told everything about its robot.
        self._told: RoombaClient | None = None
        #: Those who watch and have to learn that it was closed.
        self._watching: set[asyncio.Event] = set()

    def stays_at(self, address: str) -> bool:
        """Whether a robot found at this address needs no new way: this one leads there, has a
        connection, or belongs to the caller."""
        return (self._given is not None or self._access[0] == address
                or (self._client is not None and self._client.connected))

    def again(self) -> ClassicLocal:
        """The same way to the robot, open."""
        address, blid, password = self._access
        return ClassicLocal(client=self._given, address=address, blid=blid, password=password)

    async def _new_client(self) -> RoombaClient:
        from roombapy import RoombaAuthError, RoombaClient, RoombaConnectionError

        # In a thread: it reads the certificates from the disk.
        client = await asyncio.to_thread(RoombaClient, *self._access)
        if self._closed.is_set():
            raise closed_error("The connection to the robot")
        self._attempt = asyncio.ensure_future(_in_time(client.connect()))
        try:
            await self._attempt
        except asyncio.CancelledError:
            # The connection can have been made in the same moment, and nobody owns it.
            await asyncio.shield(client.disconnect())
            caller = asyncio.current_task()
            if not self._closed.is_set() or (caller is not None and caller.cancelling()):
                raise
            raise closed_error("The connection to the robot") from None
        except RoombaAuthError as err:
            raise _refused(err) from err
        except RoombaConnectionError as err:
            raise ShadowConnectionError(str(err)) from err
        finally:
            self._attempt = None
        if self._closed.is_set():
            # close() may have been cancelled before it got to this one.
            await asyncio.shield(client.disconnect())
            raise closed_error("The connection to the robot")
        return client

    async def _connected(self) -> RoombaClient:
        async with self._connecting:
            if self._closed.is_set():
                raise closed_error("The connection to the robot")
            # After a refused password roombapy does not try again by itself.
            if self._client is None or (
                    self._given is None and self._client.auth_error is not None):
                self._client = await self._new_client()
            if not self._client.connected:
                raise ShadowConnectionError(
                    "The local connection to the robot is down at the moment. Try again shortly."
                    if self._given is None else "The RoombaClient is not connected; call its connect()",
                    reason=(CloudErrorReason.CONNECTION_FAILED if self._given is None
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
        """Whether the connection to the robot stands, now and again after each change. A
        robot that cannot be reached is tried again. Raises ShadowError for a refused
        password, and when this is closed."""
        async def now(client: RoombaClient, _news: asyncio.Event) -> bool:
            return client.connected

        last: bool | None = None
        pause = RETRY_FIRST
        while True:
            try:
                async with contextlib.aclosing(
                        self._changes(lambda one: one.connected, now)) as changes:
                    async for online in changes:
                        pause = RETRY_FIRST
                        if online is not last:
                            last = online
                            yield online
            except ShadowConnectionError:
                if self._closed.is_set():
                    raise
                if last is not False:
                    last = False
                    yield False
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._closed.wait(), pause)
            pause = min(2 * pause, RETRY_MOST)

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
        self._watching.add(news)
        try:
            await asyncio.sleep(0)  # It listens before the state is read.
            last = await first(client, news)
            yield last
            while True:
                if self._closed.is_set():
                    raise closed_error("The connection to the robot")
                news.clear()
                now = read(client)
                if now != last:
                    last = now
                    yield last
                    continue
                if client.auth_error is not None:
                    raise _refused(client.auth_error)
                if listening.done():
                    raise closed_error("The connection to the robot")
                await news.wait()
        finally:
            self._watching.discard(news)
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
                    if self._closed.is_set():
                        raise closed_error("The connection to the robot")
                    news.clear()
                    state = _state_of(client)
                    if state.bat_pct is not None and state.clean_mission_status is not None:
                        return state
                    await news.wait()
        except TimeoutError:
            raise ShadowError(
                f"The robot is connected and did not send its state within "
                f"{FIRST_STATE_TIMEOUT:g} s. Try again.",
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

    async def _everything(self) -> dict[str, Any]:
        """All that the robot reports, not only what came first. Raises ShadowError."""
        client = await self._connected()
        if self._told is not client:
            news = asyncio.Event()
            async with contextlib.aclosing(self.watch()) as states:
                await anext(states)
            detach = client.register_on_message_callback(lambda _message: news.set())
            self._watching.add(news)
            try:
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(_KEYS_TIMEOUT):
                        while not self._closed.is_set():
                            news.clear()
                            await asyncio.wait_for(news.wait(), _SILENCE)
            finally:
                self._watching.discard(news)
                detach()
            if self._closed.is_set():
                raise closed_error("The connection to the robot")
            self._told = client
        return copy.deepcopy(dict(client.reported))

    async def settings(self) -> RobotSettings:
        """Raises ShadowError."""
        return RobotSettings.from_json(await self._everything())

    async def watch_settings(self) -> AsyncGenerator[RobotSettings, None]:
        """The settings now, and again whenever one changes. Raises ShadowError."""
        await self._everything()

        async def now(client: RoombaClient, _news: asyncio.Event) -> RobotSettings:
            return _settings_of(client)

        async with contextlib.aclosing(self._changes(_settings_of, now)) as changes:
            async for settings in changes:
                yield settings

    async def change_settings(
        self, changes: Mapping[str, Any], wait: float | None
    ) -> RobotSettings | None:
        """Raises InvalidArgumentError, NotSupportedError, CommandError and ShadowError."""
        desired = to_wire(changes, await self._everything())
        await self._write(desired)
        if wait is None:
            return None
        client = await self._connected()
        if await self._until(lambda said: not missing(changes, desired, said), wait):
            return _settings_of(client)
        raise CommandError(
            f"The change was sent, and the robot did not report it within {wait:g} s: "
            f"{', '.join(missing(changes, desired, client.reported))}.",
            reason=CloudErrorReason.ROBOT_DID_NOT_REACT)

    async def schedules(self) -> list[Schedule]:
        """Raises NotSupportedError and ShadowError."""
        return _classic_schedule.read(self._access[1], await self._everything())

    async def switch_schedule(self, schedule: Schedule, enabled: bool) -> None:
        """Ends when the robot reports it. Raises InvalidArgumentError, CommandError and
        ShadowError."""
        async with self._scheduling:
            desired = _classic_schedule.switched(await self._everything(), schedule, enabled)
            await self._write(desired)
            done = await self._until(
                lambda said: _classic_schedule.is_switched(said, schedule, enabled),
                _SCHEDULE_TIMEOUT)
        if not done:
            raise CommandError(
                "The schedule was sent, and the robot did not report it within "
                f"{_SCHEDULE_TIMEOUT:g} s.", reason=CloudErrorReason.ROBOT_DID_NOT_REACT)

    async def _until(
        self, done: Callable[[Mapping[str, Any]], bool], seconds: float
    ) -> bool:
        """Whether the robot reports in time what `done` looks for. Raises ShadowError."""
        client = await self._connected()
        news = asyncio.Event()
        detach = client.register_on_message_callback(lambda _message: news.set())
        self._watching.add(news)
        try:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(seconds):
                    while not done(client.reported):
                        if self._closed.is_set():
                            raise closed_error("The connection to the robot")
                        news.clear()
                        await news.wait()
                    return True
            return False
        finally:
            self._watching.discard(news)
            detach()

    async def _write(self, desired: Mapping[str, Any]) -> None:
        """All of it in one message. Raises ShadowError."""
        from roombapy import RoombaConnectionError

        client = await self._connected()
        try:
            await client.set_preferences(desired)
        except RoombaConnectionError as err:
            raise ShadowConnectionError(
                "The change did not go out, for the connection to the robot broke off. Try again.",
                reason=CloudErrorReason.PUBLISH_NOT_DELIVERED) from err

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
                f"The robot is connected and did not say within {_KEYS_TIMEOUT:g} s what it is. "
                "Try again.",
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
        self._watching.add(news)
        try:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(_KEYS_TIMEOUT):
                    while any(client.reported.get(key) is None for key in keys):
                        if self._closed.is_set():
                            raise closed_error("The connection to the robot")
                        news.clear()
                        await news.wait()
        finally:
            self._watching.discard(news)
            detach()
        return dict(client.reported)

    async def close(self) -> None:
        """Ends the connection, also one that is just being made, and every watch."""
        self._closed.set()
        for news in self._watching:
            news.set()
        if self._attempt is not None:
            self._attempt.cancel()
        async with self._connecting:
            client, self._client = self._client, None
            if client is not None and self._given is None:
                await asyncio.shield(client.disconnect())


def _state_of(client: RoombaClient) -> CurrentStateShadow:
    # A copy: roombapy changes the one it keeps.
    return CurrentStateShadow.from_json(copy.deepcopy(dict(client.reported)), from_classic=True)


def _settings_of(client: RoombaClient) -> RobotSettings:
    return RobotSettings.from_json(copy.deepcopy(dict(client.reported)))


def _refused(err: Exception) -> ShadowError:
    return ShadowError(str(err), reason=CloudErrorReason.LOCAL_PASSWORD_REJECTED)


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


def classic_favorite_start(blid: str, favorite: ClassicFavorite) -> dict[str, Any]:
    """What a `start` for this favorite carries beside the command. Raises
    InvalidArgumentError when it is in doubt what it cleans: a robot that is told rooms and
    not their map cleans the whole house."""
    def refuse(why: str) -> InvalidArgumentError:
        return InvalidArgumentError(f"The favorite {favorite.name!r} {why}")

    if favorite.unreadable_commands:
        raise refuse("holds a command that could not be read; the rest would be half of it")
    if len(favorite.commands) != 1:
        raise refuse(f"holds {len(favorite.commands)} commands, and it is not known how the app "
                     "runs those")
    command = favorite.commands[0]
    if command.robot_id not in (None, blid):
        raise refuse("is for another robot")
    (sent,) = filter(None, map(stored_command, favorite.raw["commanddefs"]))
    if sent.get("command") != "start":
        raise refuse("does not hold a cleaning")
    regions = sent.get("regions")
    if regions is not None and not (command.regions and len(command.regions) == len(regions)):
        raise refuse("names rooms in a form that cannot be sent")
    if regions and not sent.get("pmap_id"):
        raise refuse("names rooms and not their map, and the robot would clean the whole house")
    # Who started it and when is said anew. The app sends the id of the favorite along.
    return {
        **{key: value for key, value in sent.items()
           if value is not None and key not in ("command", "initiator", "time")},
        "favorite_id": favorite.favorite_id,
    }


def with_version(start: dict[str, Any], maps: Sequence[ClassicMap]) -> dict[str, Any]:
    """The start of a favorite with the newest version of its map, its own or the cloud's:
    a robot refuses an old one (error 224). As text they are in the order of time. Zones go
    without."""
    versions = [one.map_version for one in maps if one.map_id == start.get("pmap_id")]
    newest = max(filter(None, [*versions, start.get("user_pmapv_id")]), default=None)
    rooms = any(one.get("type", RegionType.RID) == RegionType.RID for one in start["regions"])
    return {**start, "user_pmapv_id": newest} if newest and rooms else start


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
