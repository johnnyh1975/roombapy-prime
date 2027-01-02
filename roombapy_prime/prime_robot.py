"""A Prime robot over the cloud: state, commands and watchers.

Get one from a `Home` or from `CloudAccount.prime_robot()`. Each `watch_*()` call has its own
queue. When the connection drops, one watcher repairs it and the others carry on
with the new one, see `_prime_repair`.

With automatic renewal, the account keeps user name and password in memory as
long as it exists.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import weakref
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Awaitable,
    Callable,
    Iterable,
    Sequence,
)
from dataclasses import replace
from datetime import time
from typing import Any, Literal, Self, Unpack, overload

from ._cleaning_options import options_by_room, prime_params
from ._commands import (
    DONE,
    Done,
    asked,
    check_time,
    check_wait,
    check_new,
    check_when,
    favorite_command,
    has_begun,
    map_with,
    room_command,
    send_and_wait,
    settings_not_in,
    settings_to_wire,
)
from ._deprecation import warn_deprecated
from ._prime_live_map import LiveMap
from ._prime_maps import maps_of
from ._prime_repair import ConnectionRepair
from ._prime_schedules import (
    changed_options,
    new_options,
    schedule_command,
    with_other_options,
)
from ._prime_session import PrimeSession
from ._prime_session import Relogin as Relogin
from ._prime_watch import (
    DEFAULT_MAX_RECONNECT_BACKOFF_SECONDS,
    DEFAULT_WATCH_QUEUE_MAXSIZE,
    TopicWatch,
)
from ._robot_rest_calls import DeprecatedRestCalls
from ._shadow_view import reported_of
from .errors import (
    ErrorReason,
    CommandError,
    InvalidArgumentError,
    NotSupportedError,
    RoombaError,
)
from .errors import RobotNotReadyError as RobotNotReadyError
from .models import (
    ConnectionStatusShadow,
    CleaningOptions,
    RobotState,
    DockReport,
    FavoriteV1,
    FloorPlan,
    MapUpdateMessage,
    MissionTimelineReport,
    NamedShadow,
    PositionUpdateMessage,
    QuietTimes,
    RobotSettings,
    RoutineCommand,
    Schedule,
    ScheduleOptions,
    PrimeSettingsChanges,
)
from .mqtt_client import (
    PrimeMqttClient,
    RobotChannel,
    ShadowError as ShadowError,
    ShadowResponse,
    closed_error,
)
from .rest import PrimeRestClient
from .rest._schedules import add_entry, change_entry, remove_entry
from .robots import (
    Favorite,
    Listed,
    RobotKind,
    RobotMap,
    Room,
    SmartRobot,
    as_entries,
    check_change,
    check_enabled,
    check_rooms,
    classic_kind_of,
    need_map,
    one_map_of,
)

_LOGGER = logging.getLogger(__name__)


def _online_of(reported: dict[str, Any]) -> bool | None:
    connected = ConnectionStatusShadow.from_json(reported).connected
    return connected if isinstance(connected, bool) else None


def _is_quiet_time(schedule: Schedule) -> bool:
    """They come among the schedules, and have an end."""
    options = _options_of(schedule)
    return options.end is not None or bool(options.end_commands)


def _options_of(schedule: Schedule) -> ScheduleOptions:
    return schedule.stored if isinstance(schedule.stored, ScheduleOptions) else ScheduleOptions()


class PrimeRobot(SmartRobot, DeprecatedRestCalls):
    """A Prime robot, over the cloud. Get it from `home.robot()`; it connects at the first
    call that needs it.

    `CloudAccount.prime_robot()` builds one that you connect yourself, with
    `async with robot:` or with `connect()` and `disconnect()`.

    Calls that need the topic prefix (commands, live map, mission timeline,
    dock reports) raise RobotNotReadyError when the login gave none.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#connect-and-read"""

    kind = RobotKind.PRIME

    def __init__(
        self,
        blid: str,
        mqtt_client: PrimeMqttClient | RobotChannel | None,
        rest_client: PrimeRestClient,
        relogin: Relogin | None = None,
        robot_id: str | None = None,
        irbt_topic_prefix: str | None = None,
        deployment: dict[str, Any] | None = None,
        svc_deployment_id: str | None = None,
        *,
        _from_classic: bool = False,
        _listed: Listed | None = None,
        _open_channel: Callable[[], RobotChannel] | None = None,
    ) -> None:
        """`relogin` returns a new login; without it the token is not renewed.
        `robot_id` is the id the login gives, which can differ from the BLID.
        `deployment` is kept for diagnostics only. The last three are for the library itself."""
        # _listed has the robots of the account. _open_channel is for a robot of a home, instead
        # of mqtt_client: it connects at the first call, and takes a new topic prefix itself.
        super().__init__(blid, listed=_listed)
        if _from_classic:
            self.kind = classic_kind_of(self._entry)
        self.robot_id = robot_id or blid
        self._from_classic = _from_classic
        self._rest = rest_client
        # Weak, or a robot nobody holds any more would stay and go on reporting that its
        # topics have moved.
        me = weakref.ref(self)
        self._session = PrimeSession(
            blid, mqtt_client, _open_channel, relogin, prefix=irbt_topic_prefix,
            deployment=deployment or {}, svc_deployment_id=svc_deployment_id,
            is_closed=lambda: (robot := me()) is not None and robot._closed,
        )
        self._repair = ConnectionRepair(self._session)
        self._watch = TopicWatch(self._session, self._repair)
        self._live_map = LiveMap(self._session, self._repair, self._watch, rest_client)
        # Counts up, as in the app; a report carries the id of its request.
        self._timeline_request_id = 0

    def _source(self) -> object | None:
        return self

    @property
    def connection(self) -> Literal["local", "cloud"] | None:
        return "cloud"

    @property
    def has_history(self) -> bool:
        return not self._from_classic and (self._listed is None or self.on_account)

    def _cloud(self, what: str) -> PrimeRestClient:
        if self._from_classic:
            raise NotSupportedError(
                f"{what} is not read for {self._label}, a Classic robot built with "
                "allow_classic=True; account.classic_rest has what the cloud keeps about it")
        if self._closed:
            raise closed_error("This home")
        if self._listed is not None:
            self._need_account(what)
        return self._rest

    async def _close(self) -> None:
        self._closed = True
        await self._session.close()

    @property
    def irbt_topic_prefix(self) -> str | None:
        """The start of this robot's topics, from the login. None when the login
        gave none; calls that need it then raise RobotNotReadyError."""
        return self._session.prefix

    @property
    def svc_deployment_id(self) -> str | None:
        """The part of iRobot's cloud this robot lives in; decides its prefix."""
        return self._session.svc_deployment_id

    @svc_deployment_id.setter
    def svc_deployment_id(self, value: str | None) -> None:
        warn_deprecated("Setting PrimeRobot.svc_deployment_id", "pass it to PrimeRobot()", since="1.3")
        self._session.svc_deployment_id = value

    @property
    def deployment(self) -> dict[str, Any]:
        """What the login said about that part, for diagnostics."""
        return self._session.deployment

    @deployment.setter
    def deployment(self, value: dict[str, Any]) -> None:
        warn_deprecated("Setting PrimeRobot.deployment", "pass it to PrimeRobot()", since="1.3")
        self._session.deployment = value

    @property
    def token_expires_at(self) -> float | None:
        """When the MQTT token expires, in epoch seconds. None when not known."""
        return self._session.mqtt._token.expires  # noqa: SLF001 - own transport

    def token_seconds_remaining(self, now: float | None = None) -> float | None:
        """Seconds until the MQTT token expires. None when not known."""
        return self._session.mqtt._token.seconds_until_expiry(now)  # noqa: SLF001 - own transport

    @property
    def topic_prefix_changed(self) -> bool:
        """Whether a newer login gave this robot another topic prefix. Commands
        under the old one are ignored: build the robot again. Stays True.

        Always False for a robot of a home, which takes the new one itself."""
        return self._session.prefix_changed

    def set_topic_prefix_changed_callback(self, callback: Callable[[], None] | None) -> None:
        """Call `callback` when `topic_prefix_changed` becomes True, at once if it
        is already. None removes it.

        It runs on the event loop, possibly during a login. It must not block;
        schedule the rebuild instead."""
        self._session.on_prefix_changed(callback)

    async def connect(self, timeout: float = 10.0) -> None:
        """Open the connection and, with automatic renewal, keep its token fresh.

        Raises ShadowError or a subclass, and AuthError when an expired token cannot be
        renewed."""
        await self._session.connect(timeout)

    async def disconnect(self) -> None:
        """Close the connection of this robot. Running watchers wait until it is connected
        again: with connect(), and for a robot of a home also with its next call."""
        await self._session.disconnect()

    async def __aenter__(self) -> Self:
        await self.connect()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.disconnect()

    # --- Shadow-based operations (via mqtt_client.py) -----------------

    async def get_current_state(self) -> RobotState:
        """Battery, dock, bin and what the robot is doing, as an object.

        What the robot did not report is None. A robot that is offline leaves its
        last state behind. Raises ShadowError, with the reason TIMEOUT when no
        answer came.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#read-battery-and-state"""
        return RobotState.from_json(
            reported_of((await self.get_named_shadow(NamedShadow.CURRENT_STATE)).payload),
            from_classic=self._from_classic,
        )

    async def is_online(self) -> bool | None:
        """Whether the robot is connected to iRobot's cloud, None when it did not say. A
        robot that is not still has a state, its last one. Raises ShadowError and AuthError.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#know-whether-it-is-online"""
        answer = await self.get_named_shadow(NamedShadow.CONNECTION_STATUS)
        return _online_of(reported_of(answer.payload))

    async def get_current_settings(self) -> RobotSettings:
        """The settings of the robot as an object. `change_settings()` changes them.
        Raises ShadowError and AuthError."""
        return self._told(RobotSettings.from_json(reported_of((
            await self.get_named_shadow(NamedShadow.SETTINGS)).payload)))

    async def get_state(self, timeout: float = 8.0) -> ShadowResponse:
        """Read the unnamed shadow: identity and capabilities of the robot.

        `ClassicShadowState.from_json(answer.payload["state"]["reported"])` reads
        it. For battery and mission use `get_current_state()`.
        Raises ShadowError and AuthError."""
        return await (await self._session.ready()).get_shadow(None, timeout)

    async def get_settings(self, timeout: float = 8.0) -> ShadowResponse:
        """Deprecated: use `get_current_settings()`, or `get_named_shadow("rw-settings")`
        for the settings as they were sent."""
        warn_deprecated(
            "PrimeRobot.get_settings()",
            "use get_current_settings(), or get_named_shadow(\"rw-settings\") for the settings as "
            "they were sent", since="1.3")
        return await self.get_named_shadow("rw-settings", timeout)

    async def get_named_shadow(self, name: str, timeout: float = 8.0) -> ShadowResponse:
        """Read a shadow by name, see `NamedShadow`. Raises ShadowError, with the
        reason TIMEOUT when no answer came, and AuthError when a login has to be renewed
        and is not.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#shadows"""
        return await (await self._session.ready()).get_shadow(name, timeout)

    @overload
    async def change_settings(
        self, *, wait: None = None, **changes: Unpack[PrimeSettingsChanges]
    ) -> None: ...

    @overload
    async def change_settings(
        self, *, wait: float, **changes: Unpack[PrimeSettingsChanges]
    ) -> RobotSettings: ...

    async def change_settings(
        self, *, wait: float | None = None, **changes: Unpack[PrimeSettingsChanges]
    ) -> RobotSettings | None:
        """Changes settings, by their names in RobotSettings:
        `change_settings(child_lock=True)`. Several go out together.

        Without `wait` the call ends when the cloud took the change. `wait=10` waits up
        to 10 seconds until the robot reports the new values, and returns its settings.
        A value it reports can still have no effect.

        Raises InvalidArgumentError and sends nothing for a name that cannot be changed
        and for None, CommandError when the robot did not report the change in time, and
        ShadowError when the cloud refused it.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#change-a-setting"""
        check_wait(wait)
        desired = settings_to_wire(changes)
        if wait is None:
            await (await self._session.ready()).update_shadow(desired, NamedShadow.SETTINGS)
            return None
        async with contextlib.aclosing(self.watch_current_settings()) as reports:
            now = await anext(reports)
            await (await self._session.ready()).update_shadow(desired, NamedShadow.SETTINGS)
            try:
                async with asyncio.timeout(wait):
                    while missing := settings_not_in(now, changes):
                        now = await anext(reports)
            except TimeoutError:
                offline = await asked(self.is_online) is False
                raise CommandError(
                    "The cloud took the change, and the robot "
                    + ("is offline" if offline else f"did not report it within {wait:g} s")
                    + f": {', '.join(missing)}.",
                    reason=(ErrorReason.ROBOT_OFFLINE if offline
                            else ErrorReason.ROBOT_DID_NOT_REACT),
                ) from None
            return now

    async def set_setting(self, key: str, value: object, timeout: float = 8.0) -> ShadowResponse:
        """Changes one setting by its key on the wire, for what `change_settings()` does
        not know. Neither key nor value is checked. A key with a dot, such as
        `padWetness.padPlate`, is sent as it is.

        The answer says that the cloud took the change. Read it back with
        `get_current_settings()`; and a stored value can still have no effect, `schedHold` for
        one. Raises ShadowError.

        Keys, values and what was seen to work:
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#settings"""
        return await (await self._session.ready()).update_shadow({key: value}, "rw-settings", timeout)

    async def trigger_echo_via_shadow(self, value: object = True, timeout: float = 8.0) -> ShadowResponse:
        """Writes `echo` to the shadow `rw-constatus`. The robot takes it and does NOT
        make a sound; to find it use `find()`."""
        return await (await self._session.ready()).update_shadow({"echo": value}, "rw-constatus", timeout)

    async def send_simple_command(self, command: str, initiator: str = "localApp") -> bool:
        """Sends any command by its name, see `MissionCommandType`; it can move the
        robot. The common ones are methods: `start()`, `pause()`, `resume()`, `stop()`,
        `dock()` and `find()`. The text is not checked.

        True means that the broker took the command, not that the robot
        did it; read the state to see that. A robot can also ignore every
        command until it is switched off and on: then its phase stays `run`
        while the battery charges.

        The robot uses its own cleaning settings, not those of the
        account, which the app would send along.

        Raises RobotNotReadyError without a topic prefix from the login.

        When a robot does not react:
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#when-it-goes-wrong"""
        mqtt = await self._session.ready()
        prefix = self._session.require_prefix("send_simple_command")
        return await mqtt.publish_cmd(prefix, command, initiator)

    async def _command(
        self, name: str, send: Callable[[], Awaitable[bool]], wait: float | None, done: Done,
    ) -> RobotState | None:
        return await send_and_wait(
            name, send, self.watch_current_state, wait, done, self.is_online)

    async def _do(self, command: str, wait: float | None) -> RobotState | None:
        return await self._command(
            command, lambda: self.send_simple_command(command), wait, DONE[command])

    async def find(self) -> None:
        await self._command(
            "find", lambda: self.send_simple_command("find"), None, lambda _before, _now: True)

    async def get_floor_plan(self, robot_map: RobotMap) -> FloorPlan:
        rest = self._cloud("get_floor_plan()")
        return self._named(await rest.get_floor_plan(*self._plan_of(robot_map)), robot_map)

    async def _maps(self, name: str) -> list[RobotMap]:
        return await maps_of(self._cloud(name), self.blid)

    @overload
    async def clean_rooms(
        self, rooms: Sequence[str | Room], *, ordered: bool = False, wait: None = None,
        options: CleaningOptions | Sequence[CleaningOptions | None] | None = None,
    ) -> None: ...

    @overload
    async def clean_rooms(
        self, rooms: Sequence[str | Room], *, ordered: bool = False, wait: float,
        options: CleaningOptions | Sequence[CleaningOptions | None] | None = None,
    ) -> RobotState: ...

    async def clean_rooms(
        self, rooms: Sequence[str | Room], *, ordered: bool = False, wait: float | None = None,
        options: CleaningOptions | Sequence[CleaningOptions | None] | None = None,
    ) -> RobotState | None:
        """Cleans these rooms or zones, and no others: names as in the app, or entries of
        `list_rooms()` for a room without a name and where two maps have the same names.
        `ordered=True` keeps this order. `options` says how to clean: one for all, or a
        list with one for each room; without it the robot decides. `wait` as in
        `start()`. The maps are read first, with two requests for each and one for their
        list.

        Raises InvalidArgumentError and sends nothing when no room is given, when no map
        or several have them all, or when one is there twice or is neither room nor
        zone. Raises RestError when the maps cannot be read. Otherwise as `start()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#clean-rooms"""
        command = await self._rooms_command("clean_rooms()", rooms, ordered, options)
        return await self._command(
            "clean_rooms", lambda: self.send_routine_command_via_cmd_topic(command), wait, has_begun)

    async def _rooms_command(
        self, name: str, rooms: Sequence[str | Room], ordered: bool,
        options: CleaningOptions | Sequence[CleaningOptions | None] | None,
    ) -> RoutineCommand:
        map_id = one_map_of(rooms)
        entries = as_entries(rooms)
        params = [prime_params(how) for how in options_by_room(entries, options)]
        rest = self._cloud(name)
        maps = [
            one for one in await rest.list_maps(self.blid)
            if one.p2map_id and map_id in (None, one.p2map_id)
        ]
        need_map(maps, rooms)
        found = await asyncio.gather(*(rest._rooms_to_clean(one.p2map_id) for one in maps))
        maps = [
            replace(one, rooms_metadata=listed) for one, listed in zip(maps, found, strict=True)
        ]
        return room_command(
            self.blid, map_with(maps, entries), entries, ordered=ordered, params=params)

    async def list_schedules(self) -> list[Schedule]:
        rest = self._cloud("list_schedules()")
        return await self._with_room_names([
            one for one in await rest.list_schedules(await self._household())
            if one.robot_id in (None, self.robot_id, self.blid) and not _options_of(one).deleted
            and not _is_quiet_time(one)
        ])

    async def _household(self) -> str:
        household = await self.get_household_id()
        if household is None:
            raise NotSupportedError(
                f"No household of the account lists {self._label}, and its schedules and quiet "
                "times belong to one")
        return household

    async def get_quiet_times(self) -> QuietTimes:
        """When the robots of its household stay quiet, for all of them together: `start` and
        `end` are None when no time is set. Raises RestError, and NotSupportedError when no
        household lists this robot.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#set-quiet-times"""
        rest = self._cloud("get_quiet_times()")
        stored = await rest.get_dnd_settings(await self._household())
        return QuietTimes(stored.start, stored.end, stored)

    async def set_quiet_times(self, start: time, end: time) -> None:
        """Keeps all robots of its household quiet every day from `start` to `end`:
        `set_quiet_times(time(22), time(7, 30))`. Provisional: nobody has done it successfully
        yet, so a minor release may change this call; `get_quiet_times()` says whether it took.
        Raises as `get_quiet_times()`, and
        InvalidArgumentError for anything but a time of day.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#set-quiet-times"""
        rest = self._cloud("set_quiet_times()")
        check_time("start", start)
        check_time("end", end)
        await rest.set_quiet_times(start, end, await self._household())

    def _check_cleaning(self, schedule: Schedule) -> None:
        self._check_schedule(schedule, None, self.robot_id, self.blid)
        if _is_quiet_time(schedule):
            raise InvalidArgumentError("This is a quiet time and not a cleaning")

    async def add_schedule(
        self, weekdays: Iterable[int], start: time, *, name: str | None = None,
        enabled: bool = True, rooms: Sequence[str | Room] | None = None, ordered: bool = False,
        options: CleaningOptions | Sequence[CleaningOptions | None] | None = None,
    ) -> Schedule:
        rest = self._cloud("add_schedule()")
        days, at = check_new(weekdays, start)
        check_enabled(enabled)
        if rooms is None:
            raise NotSupportedError(
                "How a Prime robot keeps a schedule for the whole house is not known. Pass "
                "the rooms to clean: names, or entries of list_rooms()")
        household = await self._household()
        command = await schedule_command(
            rest, await self._rooms_command("add_schedule()", rooms, ordered, options))
        (made,) = await self._with_room_names([await add_entry(rest, household, new_options(
            self.blid, days, at, name, enabled, command))])
        return made

    async def change_schedule(
        self, schedule: Schedule, *, weekdays: Iterable[int] | None = None,
        start: time | None = None, name: str | None = None, enabled: bool | None = None,
        rooms: Sequence[str | Room] | None = None, ordered: bool = False,
        options: CleaningOptions | Sequence[CleaningOptions | None] | None = None,
    ) -> Schedule:
        rest = self._cloud("change_schedule()")
        self._check_cleaning(schedule)
        days, at = check_when(weekdays, start)
        check_rooms(rooms, ordered, options, schedule)
        if enabled is not None:
            check_enabled(enabled)
        check_change(days, at, name, enabled, rooms, options)
        command = None if rooms is None else await schedule_command(
            rest, await self._rooms_command("change_schedule()", rooms, ordered, options))
        kept = (schedule.rooms or []) if rooms is None and options is not None else []
        params = [prime_params(how) for how in options_by_room(as_entries(kept), options)] if kept else []

        def change(stored: dict[str, Any]) -> dict[str, Any]:
            if kept:
                stored = with_other_options(stored, kept, params)
            return changed_options(
                stored, days, at, name, enabled, command, keep_params=options is None)

        (changed,) = await self._with_room_names([await change_entry(rest, schedule, change)])
        return changed

    async def remove_schedule(self, schedule: Schedule) -> None:
        rest = self._cloud("remove_schedule()")
        self._check_cleaning(schedule)
        await remove_entry(rest, schedule)

    @overload
    async def run_favorite(
        self, favorite: str | Favorite | FavoriteV1, *, wait: None = None) -> None: ...

    @overload
    async def run_favorite(
        self, favorite: str | Favorite | FavoriteV1, *, wait: float) -> RobotState: ...

    async def run_favorite(
        self, favorite: str | Favorite | FavoriteV1, *, wait: float | None = None
    ) -> RobotState | None:
        """Runs a favorite: one of `list_favorites()`, or its name or id, or a FavoriteV1 of
        `rest.list_favorites()`. The robot starts to clean. `wait` and errors as in `start()`.

        Raises InvalidArgumentError and sends nothing for a favorite of another robot, for
        a deleted one, and for one that does not hold exactly one command.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#run-a-favorite"""
        check_wait(wait)
        if isinstance(favorite, str):
            favorite = await self._favorite_named(favorite)
        stored = favorite.stored if isinstance(favorite, Favorite) else favorite
        if not isinstance(stored, FavoriteV1):
            raise InvalidArgumentError(
                "A favorite is a name, or an entry of this robot's list_favorites()")
        command = favorite_command(self.blid, stored)
        return await self._command(
            "run_favorite", lambda: self.send_routine_command_via_cmd_topic(command), wait, has_begun)

    async def send_routine_command_via_cmd_topic(self, command: RoutineCommand) -> bool:
        """Sends a command you built, such as one with other parameters for each room. For
        rooms use `clean_rooms()`, for a favorite `run_favorite()`, for the whole
        house `start()`.

        A form that is confirmed on robots:

            RoutineCommand(
                command_type=MissionCommandType.START,
                asset_id=robot.blid,
                map_id=<active p2map_id>,
                regions=[Region(region_id=<room id>, region_type=RegionType.RID,
                                params=CommandParams(operating_mode=...))],
            )

        WITHOUT REGIONS THE ROBOT CLEANS THE WHOLE HOUSE, and it did so too
        for a room command without a map id.

        True means that the broker took the command, not that the robot
        did what was meant. `initiator` is always sent as "localApp".

        Raises RobotNotReadyError without a topic prefix from the login.
        How to find room ids, and what to do when nothing happens:
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md"""
        mqtt = await self._session.ready()
        prefix = self._session.require_prefix("send_routine_command_via_cmd_topic")
        # A stored favorite says "rmtApp", the app that created it. Sent as it
        # is, the app's activity log would name the app for a start from here.
        # The robot does not check the value. Only the payload is changed:
        # the favorite keeps what the app recorded.
        payload = command.to_json()
        payload["initiator"] = "localApp"
        return await mqtt.publish_cmd_payload(prefix, payload)

    async def send_umi_get_request(self, args: list[str], request_id: int = 1) -> None:
        """EXPERIMENTAL. Sends a request in the form of an older protocol
        (`{"do": "get", "args": [...], "id": n}`) on the command topic. No
        robot is known to answer it. For the position use
        `watch_live_map()`."""
        mqtt = await self._session.ready()
        prefix = self._session.require_prefix("send_umi_get_request")
        payload = {"do": "get", "args": args, "id": request_id}
        await mqtt.publish_cmd_payload(prefix, payload)

    # --- Over REST ----------------------------------------------------

    async def get_household_id(self) -> str | None:
        """The id of the household this robot belongs to, for schedules and quiet times.
        None when no household lists it."""
        from .models import parse_user_households

        if self._closed:
            raise closed_error("This home")
        for household in parse_user_households(await self._rest.get_user_households()):
            if any(r.robot_id in (self.robot_id, self.blid) for r in household.household_robots):
                return household.household_id
        return None

    # --- Continuous dispatch loops --------------------------------------

    async def watch_current_state(self) -> AsyncGenerator[RobotState, None]:
        """Battery, dock and what the robot is doing: as it is now, and again whenever
        something in it changes. Each time the whole state.

        Goes on by itself after a lost connection, and reads again what it missed.
        Raises ShadowError when the first read fails.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#follow-the-state"""
        last: RobotState | None = None
        async with contextlib.aclosing(self._states()) as inner:
            async for state in inner:
                if isinstance(state, RobotState) and state != last:
                    last = state
                    yield state

    async def _states(self) -> AsyncGenerator[RobotState | RoombaError, None]:
        last: RobotState | RoombaError | None = None
        async with contextlib.aclosing(self._watch_shadow(NamedShadow.CURRENT_STATE)) as inner:
            async for reported in inner:
                new = reported if isinstance(reported, RoombaError) else RobotState.from_json(
                    reported, from_classic=self._from_classic)
                if new != last:
                    last = new
                    yield new

    async def watch_current_settings(self) -> AsyncGenerator[RobotSettings, None]:
        """The settings: as they are now, and again whenever one changes, also from the
        app. Otherwise like `watch_current_state()`."""
        last: RobotSettings | None = None
        async with contextlib.aclosing(self.watch_shadow(NamedShadow.SETTINGS)) as inner:
            async for reported in inner:
                settings = self._told(RobotSettings.from_json(reported))
                if settings != last:
                    last = settings
                    yield settings

    async def watch_online(self) -> AsyncGenerator[bool | None, None]:
        """`is_online()`: as it is now, and again whenever it changes. None while iRobot's
        cloud cannot be reached, because then nobody knows. Otherwise like
        `watch_current_state()`."""
        last: bool | None = None
        first = True
        async with contextlib.aclosing(
                self._watch_shadow(NamedShadow.CONNECTION_STATUS)) as inner:
            async for reported in inner:
                online = None if isinstance(reported, RoombaError) else _online_of(reported)
                if first or online != last:
                    first, last = False, online
                    yield online

    async def watch_shadow(self, name: str) -> AsyncGenerator[dict[str, Any], None]:
        """What the robot reports in any shadow (`NamedShadow`), for those without a
        call of their own: as it is now, and again after each update. Each time the
        whole. Otherwise like `watch_current_state()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#watch-for-changes"""
        async with contextlib.aclosing(self._watch_shadow(name)) as inner:
            async for reported in inner:
                if not isinstance(reported, RoombaError):
                    yield reported

    def _watch_shadow(self, name: str) -> AsyncGenerator[dict[str, Any] | RoombaError, None]:
        return self._watch.shadow(self.blid, name, self.get_named_shadow)

    async def watch_mission(self) -> AsyncGenerator[MissionTimelineReport, None]:
        """What the robot reports about its mission while it runs: which room, what
        came before. Silent until it does; `request_mission_timeline()` asks.

        The mission is over with the event `fin`. Goes on by itself after a lost
        connection. Raises RobotNotReadyError without a topic prefix from the login.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md#follow-it-live"""
        topic = self._session.mqtt.mission_timeline_topic(
            self._session.require_prefix("watch_mission"), report=True
        )
        async with contextlib.aclosing(self._watch.messages(
            topic, queue_maxsize=DEFAULT_WATCH_QUEUE_MAXSIZE,
            max_reconnect_backoff=DEFAULT_MAX_RECONNECT_BACKOFF_SECONDS,
        )) as inner:
            async for message in inner:
                if isinstance(message.payload, dict):
                    yield MissionTimelineReport.from_json(message.payload)

    async def watch_dock(self) -> AsyncGenerator[DockReport, None]:
        """What the dock reports about its work, such as drying the pad. Otherwise like
        `watch_mission()`. For the state of the dock use `watch_current_state()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#dock-reports"""
        topic = self._session.mqtt.dock_report_topic(self._session.require_prefix("watch_dock"), None)
        async with contextlib.aclosing(self._watch.messages(
            topic, queue_maxsize=DEFAULT_WATCH_QUEUE_MAXSIZE,
            max_reconnect_backoff=DEFAULT_MAX_RECONNECT_BACKOFF_SECONDS,
        )) as inner:
            async for message in inner:
                if isinstance(message.payload, dict):
                    yield DockReport.from_json(message.payload)

    async def watch_state(
        self,
        named: str | None = None,
        *,
        queue_maxsize: int = DEFAULT_WATCH_QUEUE_MAXSIZE,
        max_reconnect_backoff: float = DEFAULT_MAX_RECONNECT_BACKOFF_SECONDS,
    ) -> AsyncIterator[ShadowResponse]:
        """Yields what differs between the wanted and the reported state of one
        shadow; `named=None` is the unnamed one.

        Values a robot only reports, such as the battery, never appear here. Use
        `watch_named_shadows_updates()` for those. Reconnects on its own."""
        topic = self._session.mqtt.shadow_topic("update/delta", named=named)
        # A bare `async for` would not close the inner generator, and the
        # subscription would stay.
        async with contextlib.aclosing(
            self._watch.messages(
                topic, queue_maxsize=queue_maxsize, max_reconnect_backoff=max_reconnect_backoff
            )
        ) as inner:
            async for response in inner:
                yield response

    async def request_mission_timeline(self) -> int:
        """Asks the robot for a mission report now and returns the number of the
        request. The report arrives at `watch_mission_timeline()` with the
        same `timeline_request_id`. An idle robot does not answer; during a
        mission this has not been tried.

        Raises RobotNotReadyError without a topic prefix from the login."""
        self._timeline_request_id += 1
        request_id = self._timeline_request_id
        mqtt = await self._session.ready()
        prefix = self._session.require_prefix("request_mission_timeline")
        await mqtt.request_mission_timeline(prefix, request_id)
        return request_id

    async def watch_mission_timeline(
        self,
        *,
        queue_maxsize: int = DEFAULT_WATCH_QUEUE_MAXSIZE,
        max_reconnect_backoff: float = DEFAULT_MAX_RECONNECT_BACKOFF_SECONDS,
    ) -> AsyncIterator[ShadowResponse]:
        """Yields what this robot reports about its mission while it runs.
        Reads only.

        The messages as they were sent; `watch_mission()` has them as objects.
        Reconnects on its own. Raises RobotNotReadyError without a topic prefix from the
        login.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md#follow-it-live"""
        prefix = self._session.require_prefix("watch_mission_timeline")
        topic = self._session.mqtt.mission_timeline_topic(prefix, report=True)
        # See watch_state()'s equivalent comment -- aclosing() is required,
        # not a bare `async for`, for the inner generator's cleanup to run
        # reliably when THIS generator is closed.
        async with contextlib.aclosing(
            self._watch.messages(
                topic, queue_maxsize=queue_maxsize, max_reconnect_backoff=max_reconnect_backoff
            )
        ) as inner:
            async for response in inner:
                yield response

    async def watch_dock_reports(
        self,
        report_type: str | None = None,
        *,
        queue_maxsize: int = DEFAULT_WATCH_QUEUE_MAXSIZE,
        max_reconnect_backoff: float = DEFAULT_MAX_RECONNECT_BACKOFF_SECONDS,
    ) -> AsyncIterator[ShadowResponse]:
        """Reports of the dock: of all kinds, or of one `report_type`.

        The messages as they were sent; `watch_dock()` has them as objects. Reports about
        emptying the bin come on another topic, see `watch_raw_topic()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#dock-reports"""
        prefix = self._session.require_prefix("watch_dock_reports")
        topic = self._session.mqtt.dock_report_topic(prefix, report_type)
        async with contextlib.aclosing(
            self._watch.messages(
                topic, queue_maxsize=queue_maxsize, max_reconnect_backoff=max_reconnect_backoff
            )
        ) as inner:
            async for response in inner:
                yield response

    async def watch_rejected_commands(
        self,
        *,
        queue_maxsize: int = DEFAULT_WATCH_QUEUE_MAXSIZE,
        max_reconnect_backoff: float = DEFAULT_MAX_RECONNECT_BACKOFF_SECONDS,
    ) -> AsyncIterator[ShadowResponse]:
        """Yields what a robot reports about commands it rejects. Not
        confirmed: no message on this topic has been recorded, so the
        content is unknown and silence proves nothing.

        Reconnects on its own, like the other watch_*() methods. Raises
        RobotNotReadyError without a topic prefix from the login."""
        prefix = self._session.require_prefix("watch_rejected_commands")
        topic = self._session.mqtt.rejected_report_topic(prefix)
        async with contextlib.aclosing(
            self._watch.messages(
                topic, queue_maxsize=queue_maxsize, max_reconnect_backoff=max_reconnect_backoff
            )
        ) as inner:
            async for response in inner:
                yield response

    async def watch_raw_topic(
        self,
        topic: str,
        *,
        queue_maxsize: int = DEFAULT_WATCH_QUEUE_MAXSIZE,
        max_reconnect_backoff: float = DEFAULT_MAX_RECONNECT_BACKOFF_SECONDS,
    ) -> AsyncIterator[ShadowResponse]:
        """Yields the messages on any topic. Reconnects on its own.

        The topic is not checked, and the cloud closes the connection over one it does
        not allow. Raises SubscriptionRejectedError when it refuses it.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#topics"""
        async with contextlib.aclosing(
            self._watch.messages(
                topic, queue_maxsize=queue_maxsize, max_reconnect_backoff=max_reconnect_backoff
            )
        ) as inner:
            async for response in inner:
                yield response

    async def watch_named_shadows_updates(
        self,
        *,
        queue_maxsize: int = DEFAULT_WATCH_QUEUE_MAXSIZE,
        max_reconnect_backoff: float = DEFAULT_MAX_RECONNECT_BACKOFF_SECONDS,
    ) -> AsyncIterator[ShadowResponse]:
        """Yields every update of every named shadow, as the robot reports it.
        `message.topic` names the shadow; the payload holds what was sent with this
        update, not the whole shadow.

        Only changes from now on arrive, so read the shadows first. For battery, state
        and settings use `watch_current_state()` and `watch_current_settings()`, which
        do that. Reconnects on its own.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#watch-for-changes"""
        topic = f"$aws/things/{self.blid}/shadow/name/+/update/accepted"
        async with contextlib.aclosing(
            self._watch.messages(
                topic, queue_maxsize=queue_maxsize, max_reconnect_backoff=max_reconnect_backoff
            )
        ) as inner:
            async for response in inner:
                yield response

    RECONNECT_LOG_SIZE = ConnectionRepair.LOG_SIZE

    @property
    def reconnect_log(self) -> tuple[dict[str, Any], ...]:
        """The last 20 reconnects, newest last: when, why, and the seconds each
        step took. Holds no topic, id or message."""
        return tuple(dict(entry) for entry in self._repair.log)

    async def watch_live_map(
        self,
        *,
        queue_maxsize: int = DEFAULT_WATCH_QUEUE_MAXSIZE,
        keep_alive_interval: float = 10.0,
    ) -> AsyncIterator[PositionUpdateMessage | MapUpdateMessage]:
        """Positions and new floor plans while the robot drives, until the caller
        stops.

        The robot sends only while it is asked to; this method asks before the time it
        names runs out, and every `keep_alive_interval` seconds until it has named one.
        Requests that fail are logged and repeated more slowly.

        A caller that is too slow loses the oldest messages (`queue_maxsize`). A
        message that cannot be read is left out and logged. Raises RobotNotReadyError when
        the login gave no topic prefix.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#follow-the-robot"""
        async with contextlib.aclosing(
            self._live_map.messages(queue_maxsize, keep_alive_interval)
        ) as inner:
            async for message in inner:
                yield message
