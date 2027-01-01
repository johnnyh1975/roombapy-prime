"""A Prime robot over the cloud: state, commands and watchers.

Get one from a `Home` or from `CloudAccount.prime_robot()`. Each `watch_*()` call has its own
queue. When the connection drops, one watcher repairs it and the others carry on
with the new one, see `_resume_after_end()`.

With automatic renewal, the account keeps user name and password in memory as
long as it exists.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time as _time
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Awaitable,
    Callable,
    Sequence,
)
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, Literal, Self, TypeVar, Unpack, overload

from ._commands import (
    DONE,
    Done,
    favorite_command,
    has_begun,
    map_with,
    params_by_room,
    room_command,
    send_and_wait,
    settings_not_in,
    settings_to_wire,
)
from ._robot_rest_calls import DeprecatedRestCalls
from ._shadow_view import ShadowView, reported_of
from .auth import LoginResult
from .errors import (
    CloudError,
    CloudErrorReason,
    CommandError,
    NotSupportedError,
    RobotNotReadyError,
)
from .models import (
    ConnectionStatusShadow,
    CommandParams,
    CurrentStateShadow,
    DockReport,
    FavoriteV1,
    MapUpdateMessage,
    MissionTimelineReport,
    NamedShadow,
    PositionUpdateMessage,
    RegionType,
    RobotSettings,
    RoutineCommand,
    SettingsChanges,
    parse_livemap_message_data,
)
from .mqtt_client import (
    ConnectionShare,
    PrimeMqttClient,
    RobotChannel,
    ShadowError,
    ShadowResponse,
    closed_error,
    mask_id,
    redact_topic,
    redact_topics,
)
from .rest import PrimeRestClient
from .robots import (
    Listed,
    RobotKind,
    Room,
    RoomRobot,
    as_entries,
    classic_kind_of,
    one_map_of,
)

_LOGGER = logging.getLogger(__name__)


#: How long before the end of the live map stream it is asked for again.
_LIVEMAP_REFRESH_WINDOW_S: float = 10.0


class _StreamExpiry:
    """When the robot stops sending its live map, as it last said. Written and read
    in the event loop, so it needs no lock."""

    def __init__(self) -> None:
        self._expires_at: datetime | None = None

    def set_result_if_pending(self, expires_at: datetime) -> None:
        self._expires_at = expires_at

    def next_delay(self, fallback: float) -> float:
        """Seconds until the next request; `fallback` while the robot has not said
        when it stops. Between a second and an hour, so that a wrong time neither
        floods the server nor leaves the stream alone."""
        if self._expires_at is None:
            return fallback
        remaining = (
            self._expires_at - datetime.now(tz=UTC)
        ).total_seconds() - _LIVEMAP_REFRESH_WINDOW_S
        return min(max(remaining, 1.0), 3600.0)


def _live_map_receiver(
    queue: asyncio.Queue[PositionUpdateMessage | MapUpdateMessage | Exception],
    expiry: _StreamExpiry, topic: str,
) -> Callable[[ShadowResponse], None]:
    """The callback of the live map topic: reads a message and puts it, or the
    error, into `queue`. Called in the event loop it will be read in."""
    loop = asyncio.get_running_loop()

    def on_message(response: ShadowResponse) -> None:
        item: PositionUpdateMessage | MapUpdateMessage | Exception
        if not isinstance(response.payload, dict):
            item = ValueError(
                f"Expected JSON object on livemap topic, got: {response.payload!r}"
            )
        else:
            try:
                item = parse_livemap_message_data(response.payload)
            except ValueError as exc:
                item = exc
        expires = getattr(item, "expires_at", None)
        if expires is not None:
            loop.call_soon_threadsafe(expiry.set_result_if_pending, expires)
        loop.call_soon_threadsafe(_put_with_backpressure, queue, item, topic)

    return on_message


async def _first_of(*tasks: asyncio.Future[Any]) -> set[asyncio.Future[Any]]:
    """Wait for the first task, then cancel the others and wait for their end.

    asyncio.wait() raises only our own cancellation, not theirs, so that one is
    not mistaken for the other."""
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except BaseException:
        for task in tasks:
            task.cancel()
        raise
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.wait(pending)
    return done

Relogin = Callable[[], Awaitable[LoginResult]]

#: Messages a slow caller may have waiting before the oldest is dropped.
DEFAULT_WATCH_QUEUE_MAXSIZE = 100
DEFAULT_MAX_RECONNECT_BACKOFF_SECONDS = 60.0


_QueueItemT = TypeVar("_QueueItemT")


def _put_with_backpressure(
    queue: asyncio.Queue[_QueueItemT], item: _QueueItemT, topic: str
) -> bool:
    """Put an item into a watcher's queue; a full one loses its oldest item,
    which is logged. For state and position the newest counts. Returns whether
    one was lost."""
    lost = queue.full()
    if lost:
        try:
            dropped = queue.get_nowait()
            if isinstance(dropped, Exception):
                _LOGGER.error(
                    "watch_*() queue for topic %s full -- an ERROR was dropped "
                    "while discarding the oldest entry (not just a routine "
                    "message): %r. The caller missed this error signal.",
                    redact_topic(topic),
                    dropped,
                )
            else:
                _LOGGER.warning(
                    "watch_*() queue for topic %s full -- oldest entry "
                    "dropped to make room (consumer is falling behind)",
                    redact_topic(topic),
                )
        except asyncio.QueueEmpty:
            pass
    queue.put_nowait(item)
    return lost


class _ResumeTiming:
    """Seconds spent in each step of a resume after a drop."""

    __slots__ = ("start", "waiting", "login", "connecting", "backoff",
                 "subscriptions", "failed_attempts")

    def __init__(self, start: float) -> None:
        self.start = start
        self.waiting = 0.0
        self.login = 0.0
        self.connecting = 0.0
        self.backoff = 0.0
        self.subscriptions = 0.0
        self.failed_attempts = 0

    def since_start(self) -> float:
        return _time.monotonic() - self.start


def _online_of(reported: dict[str, Any]) -> bool | None:
    connected = ConnectionStatusShadow.from_json(reported).connected
    return connected if isinstance(connected, bool) else None


class PrimeRobot(RoomRobot, DeprecatedRestCalls):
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
        from_classic: bool = False,
        *,
        listed: Listed | None = None,
        open_channel: Callable[[], RobotChannel] | None = None,
    ) -> None:
        """`relogin` returns a new login; without it the token is not renewed.
        `robot_id` is the id the login gives, which can differ from the BLID.
        `deployment` is kept for diagnostics only. `from_classic` is for a Classic robot,
        whose error numbers mean something else. `listed` has the robots of the account.

        `open_channel` is for a robot of a home, instead of `mqtt_client`: the robot then
        connects at the first call, and takes a new topic prefix itself."""
        super().__init__(blid, listed=listed)
        if from_classic:
            self.kind = classic_kind_of(self._entry)
        # The part of iRobot's cloud this robot lives in; decides its prefix.
        self.svc_deployment_id = svc_deployment_id
        self.robot_id = robot_id or blid
        self._from_classic = from_classic
        self._channel = mqtt_client
        self._open_channel = open_channel
        self._connecting = asyncio.Lock()
        #: How often connecting has failed, and why the last time.
        self._failed_connects: tuple[int, CloudError | None] = (0, None)
        #: Set when the home is closed.
        self._gone = asyncio.Event()
        #: Set when this connection still listens to the topics of an old prefix; the
        #: generation that does.
        self._topics_moved = asyncio.Event()
        self._moved_generation = 0
        # For a client without a share, such as a stand-in in a test.
        self._own_share = ConnectionShare()
        self._reconnect_log: list[dict[str, Any]] = []
        self._rest = rest_client
        self._relogin = relogin
        self._irbt_topic_prefix = irbt_topic_prefix
        self._topic_prefix_changed = False
        self._topic_prefix_changed_callback: Callable[[], None] | None = None
        # In a row, see watch_live_map().
        self._live_map_ping_failures = 0
        if relogin is not None:
            async def observed_relogin() -> LoginResult:
                result = await relogin()
                self._check_topic_prefix(result)
                return result

            self._relogin = observed_relogin
        # Counts up, as in the app; a report carries the id of its request.
        self._timeline_request_id = 0
        self.deployment = deployment or {}
        self._refresh_task: asyncio.Task[None] | None = None

    @property
    def _mqtt(self) -> PrimeMqttClient | RobotChannel:
        # Not before it is needed: an account whose login gave no token can still have
        # Classic robots.
        if self._channel is None:
            assert self._open_channel is not None  # invariant: one of the two is given
            self._channel = self._open_channel()
        return self._channel

    async def _ready(self) -> PrimeMqttClient | RobotChannel:
        """The connection for a call; a robot of a home opens it now if need be."""
        if self._open_channel is None:
            return self._mqtt
        failed_before, _ = self._failed_connects
        async with self._connecting:
            if self._closed:
                raise closed_error("This home")
            failed, error = self._failed_connects
            if error is not None and failed != failed_before:
                # It failed while this call waited. Without the old traceback, which would
                # grow with each call.
                raise error.with_traceback(None)
            try:
                if self._mqtt.closed:
                    await self.connect()
                else:
                    # The connection may have been down for longer than its token lasts.
                    await self._renew_expired_token()
            except CloudError as err:
                self._failed_connects = (failed + 1, err)
                raise
            if self._closed:
                await self.disconnect()
                raise closed_error("This home")
            return self._mqtt

    def _source(self) -> object | None:
        return self

    @property
    def connection(self) -> Literal["local", "cloud"] | None:
        return "cloud"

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
        self._gone.set()
        await self.disconnect()

    @property
    def irbt_topic_prefix(self) -> str | None:
        """The start of this robot's topics, from the login. None when the login
        gave none; calls that need it then raise RobotNotReadyError."""
        return self._irbt_topic_prefix

    @property
    def token_expires_at(self) -> float | None:
        """When the MQTT token expires, in epoch seconds. None when not known."""
        return self._mqtt._token.expires  # noqa: SLF001 - own transport

    def token_seconds_remaining(self, now: float | None = None) -> float | None:
        """Seconds until the MQTT token expires. None when not known."""
        return self._mqtt._token.seconds_until_expiry(now)  # noqa: SLF001 - own transport

    @property
    def topic_prefix_changed(self) -> bool:
        """Whether a newer login gave this robot another topic prefix. Commands
        under the old one are ignored: build the robot again. Stays True.

        Always False for a robot of a home, which takes the new one itself."""
        return self._topic_prefix_changed

    def set_topic_prefix_changed_callback(self, callback: Callable[[], None] | None) -> None:
        """Call `callback` when `topic_prefix_changed` becomes True, at once if it
        is already. None removes it.

        It runs on the event loop, possibly during a login. It must not block;
        schedule the rebuild instead."""
        if self._topic_prefix_changed_callback is callback:
            return
        self._topic_prefix_changed_callback = callback
        if self._topic_prefix_changed:
            self._notify_topic_prefix_changed()

    def _notify_topic_prefix_changed(self) -> None:
        if self._topic_prefix_changed_callback is not None:
            try:
                self._topic_prefix_changed_callback()
            except Exception:  # noqa: BLE001 - an observer must not break authentication
                _LOGGER.warning("roombapy-prime: topic prefix change observer failed")

    def _fallback_is_evidence(self, fallback: Any, deployment_id: str | None) -> bool:
        """Whether the account's prefix, taken when the new login lists none for this
        robot, shows a move.

        Only for a robot that was built from the account's prefix itself. Else the
        discovery is incomplete, and a rebuild would trade a known prefix for a
        guess."""
        if not isinstance(fallback, str) or not fallback:
            return False
        # Built from its own deployment.
        if self._irbt_topic_prefix != self.deployment.get("irbtTopics"):
            return False
        # The same, when that one had the account's prefix.
        built_id = self.svc_deployment_id
        built_prefix = self._irbt_topic_prefix or ""
        if isinstance(built_id, str) and built_id and built_prefix.startswith(f"{built_id}-"):
            return False
        # A prefix of another deployment may be wrong for this robot.
        return deployment_id is None or fallback.startswith(f"{deployment_id}-")

    def _check_topic_prefix(self, result: LoginResult) -> None:
        if not self._irbt_topic_prefix and self._open_channel is not None:
            self._irbt_topic_prefix = result.irbt_topic_prefix_for(self.blid)
        if self._topic_prefix_changed or not self._irbt_topic_prefix:
            return
        entry = result.robots.get(self.blid)
        if entry is None:
            return
        # The prefix LoginResult.irbt_topic_prefix_for() would give a rebuild,
        # without its logs: the robot's own deployment first.
        deployment_id = getattr(entry, "svc_deployment_id", None)
        if not isinstance(deployment_id, str) or not deployment_id:
            deployment_id = None
        deployment = result.deployments.get(deployment_id) if deployment_id else None
        known_prefix = deployment.get("irbtTopics") if isinstance(deployment, dict) else None
        if not isinstance(known_prefix, str) or not known_prefix:
            known_prefix = result.irbt_topic_prefix
            if not self._fallback_is_evidence(known_prefix, deployment_id):
                return
        if known_prefix == self._irbt_topic_prefix:
            return
        if self._open_channel is not None:
            old = self._irbt_topic_prefix
            self._irbt_topic_prefix = known_prefix
            if old and known_prefix:
                self._move_topics(old, known_prefix)
            self.svc_deployment_id = deployment_id
            self.deployment = result.deployment or {}
            return
        self._topic_prefix_changed = True
        _LOGGER.warning(
            "roombapy-prime: MQTT topic prefix changed for robot %s in a renewed "
            "login; rebuild the robot to use it",
            mask_id(self.blid),
        )
        self._notify_topic_prefix_changed()

    @property
    def _share(self) -> ConnectionShare:
        """The connection's lock and record of drops, this robot's own for a client
        without one."""
        share = getattr(self._mqtt, "share", None)
        return share if isinstance(share, ConnectionShare) else self._own_share

    #: Pause after a failed renewal of the token.
    _REFRESH_RETRY_SECONDS = 60.0

    async def connect(self, timeout: float = 10.0) -> None:
        """Open the connection and, with automatic renewal, keep its token fresh.

        Raises ShadowError or a subclass, and AuthError when an expired token cannot be
        renewed."""
        await self._renew_expired_token()
        if self._closed:
            raise closed_error("This home")
        await self._mqtt.connect(timeout)
        # One loop however often connect() is called, and none for a client that
        # was closed meanwhile: it would log in every hour for nothing.
        if (
            self._relogin is not None
            and not self._mqtt.closed
            and (self._refresh_task is None or self._refresh_task.done())
        ):
            self._refresh_task = asyncio.ensure_future(self._refresh_loop())

    #: A token with less than this left is renewed before the connect.
    _TOKEN_TOO_OLD_SECONDS = 30.0

    async def _renew_expired_token(self) -> None:
        remaining = self.token_seconds_remaining()
        if self._relogin is None or self._mqtt.connected or remaining is None:
            return
        if remaining < self._TOKEN_TOO_OLD_SECONDS:
            await self._mqtt.use_token((await self._relogin()).token_for_blid(self.blid))

    async def disconnect(self) -> None:
        """Close the connection of this robot. Running watchers wait until it is connected
        again: with connect(), and for a robot of a home also with its next call."""
        if self._refresh_task is not None:
            self._refresh_task.cancel()
            await asyncio.wait({self._refresh_task})
            self._refresh_task = None
        if self._channel is not None:
            await self._channel.disconnect()

    async def __aenter__(self) -> Self:
        await self.connect()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.disconnect()

    async def _refresh_loop(self) -> None:
        """Renew the token shortly before it expires, for as long as the robot is
        connected, and reconnect when its topics have moved. A failed attempt is repeated
        after a pause."""
        while True:
            wait_seconds = self._mqtt.seconds_until_token_refresh_due()
            if wait_seconds is None and self._open_channel is None:
                return  # Nothing to wait for: no expiry, and its topics do not move.
            waits: list[asyncio.Future[Any]] = [asyncio.ensure_future(self._topics_moved.wait())]
            if wait_seconds is not None:
                waits.append(asyncio.ensure_future(asyncio.sleep(wait_seconds)))
            await _first_of(*waits)
            assert self._relogin is not None  # invariant: only started if set
            if self._mqtt.closed:
                return
            try:
                # Robots on one connection wake for the same token, and a watcher may have
                # renewed it. Whoever comes second finds it fresh.
                async with self._share.lock:
                    # Another reconnect may have taken the watchers along.
                    moved = (self._topics_moved.is_set()
                             and self._mqtt.generation == self._moved_generation)
                    self._topics_moved.clear()
                    still_due = self._mqtt.seconds_until_token_refresh_due()
                    if not moved and still_due is None and self._open_channel is None:
                        return
                    if not moved and (still_due is None or still_due > 1.0):
                        continue
                    login_result = await self._relogin()
                    new_token = login_result.token_for_blid(self.blid)
                    await self._mqtt.replace_token(new_token)
                # Without this pause the loop would log in as fast as the server answers.
                if self._mqtt.seconds_until_token_refresh_due() == 0.0:
                    _LOGGER.warning(
                        "roombapy-prime: the new token for %s is due for refresh at "
                        "once -- is the system clock right? Next attempt in %.0fs",
                        mask_id(self.blid), self._REFRESH_RETRY_SECONDS,
                    )
                    await asyncio.sleep(self._REFRESH_RETRY_SECONDS)
            # Edge of a background task: whatever fails, the next try follows.
            except Exception as exc:  # noqa: BLE001
                # Expected now and then, so no traceback.
                if isinstance(exc, TimeoutError) or "timed out" in str(exc).lower():
                    _LOGGER.warning(
                        "roombapy-prime: token refresh for %s timed out -- "
                        "retrying in %.0fs (the refresh runs %.0fs before "
                        "expiry, so there is room for this)",
                        mask_id(self.blid), self._REFRESH_RETRY_SECONDS,
                        self._mqtt.REFRESH_MARGIN_SECONDS,
                    )
                else:
                    _LOGGER.exception(
                        "roombapy-prime: proactive token refresh failed for %s -- "
                        "will retry in %.0fs rather than giving up on future refreshes",
                        mask_id(self.blid), self._REFRESH_RETRY_SECONDS,
                    )
                await asyncio.sleep(self._REFRESH_RETRY_SECONDS)

    # --- Shadow-based operations (via mqtt_client.py) -----------------

    async def get_current_state(self) -> CurrentStateShadow:
        """Battery, dock, bin and what the robot is doing, as an object.

        What the robot did not report is None. A robot that is offline leaves its
        last state behind. Raises ShadowError, with the reason TIMEOUT when no
        answer came.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#read-battery-and-state"""
        return CurrentStateShadow.from_json(
            reported_of((await self.get_named_shadow(NamedShadow.CURRENT_STATE)).payload),
            from_classic=self._from_classic,
        )

    async def is_online(self) -> bool | None:
        """Whether the robot is connected to iRobot's cloud, None when it did not say. A
        robot that is not still has a state, its last one. Raises ShadowError.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#know-whether-it-is-online"""
        answer = await self.get_named_shadow(NamedShadow.CONNECTION_STATUS)
        return _online_of(reported_of(answer.payload))

    async def get_current_settings(self) -> RobotSettings:
        """The settings of the robot as an object. `change_settings()` changes them.
        Raises ShadowError."""
        return RobotSettings.from_json(reported_of((await self.get_settings()).payload))

    async def get_state(self, timeout: float = 8.0) -> ShadowResponse:
        """Read the unnamed shadow: identity and capabilities of the robot.

        `ClassicShadowState.from_json(answer.payload["state"]["reported"])` reads
        it. For battery and mission use `get_current_state()`.
        Raises ShadowError."""
        return await (await self._ready()).get_shadow(None, timeout)

    async def get_settings(self, timeout: float = 8.0) -> ShadowResponse:
        """Read the shadow `rw-settings` as it was sent. `get_current_settings()` has
        it as an object. Raises ShadowError."""
        return await (await self._ready()).get_shadow("rw-settings", timeout)

    async def get_named_shadow(self, name: str, timeout: float = 8.0) -> ShadowResponse:
        """Read a shadow by name, see `NamedShadow`. Raises ShadowError, with the
        reason TIMEOUT when no answer came.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#shadows"""
        return await (await self._ready()).get_shadow(name, timeout)

    @overload
    async def change_settings(
        self, *, wait: None = None, **changes: Unpack[SettingsChanges]
    ) -> None: ...

    @overload
    async def change_settings(
        self, *, wait: float, **changes: Unpack[SettingsChanges]
    ) -> RobotSettings: ...

    async def change_settings(
        self, *, wait: float | None = None, **changes: Unpack[SettingsChanges]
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
        desired = settings_to_wire(changes)
        if wait is None:
            await (await self._ready()).update_shadow(desired, NamedShadow.SETTINGS)
            return None
        async with contextlib.aclosing(self.watch_current_settings()) as reports:
            now = await anext(reports)
            await (await self._ready()).update_shadow(desired, NamedShadow.SETTINGS)
            try:
                async with asyncio.timeout(wait):
                    while missing := settings_not_in(now, changes):
                        now = await anext(reports)
            except TimeoutError:
                raise CommandError(
                    f"The cloud took the change, and the robot did not report it within "
                    f"{wait:g} s: {', '.join(missing)}.",
                    reason=CloudErrorReason.ROBOT_DID_NOT_REACT,
                ) from None
            return now

    async def set_setting(self, key: str, value: object, timeout: float = 8.0) -> ShadowResponse:
        """Changes one setting by its key on the wire, for what `change_settings()` does
        not know. Neither key nor value is checked. A key with a dot, such as
        `padWetness.padPlate`, is sent as it is.

        The answer says that the cloud took the change. Read it back with
        `get_settings()`; and a stored value can still have no effect, `schedHold` for
        one. Raises ShadowError.

        Keys, values and what was seen to work:
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#settings"""
        return await (await self._ready()).update_shadow({key: value}, "rw-settings", timeout)

    async def trigger_echo_via_shadow(self, value: object = True, timeout: float = 8.0) -> ShadowResponse:
        """Writes `echo` to the shadow `rw-constatus`. The robot takes it and does NOT
        make a sound; to find it use `find()`."""
        return await (await self._ready()).update_shadow({"echo": value}, "rw-constatus", timeout)

    def _require_topic_prefix(self, caller: str) -> str:
        if self._irbt_topic_prefix is None:
            raise RobotNotReadyError(
                f"{caller}() needs a topic prefix, and the login gave none for this "
                "robot. Log in again; a PrimeRobot built by hand takes it as "
                "irbt_topic_prefix."
            )
        return self._irbt_topic_prefix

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
        mqtt = await self._ready()
        prefix = self._require_topic_prefix("send_simple_command")
        return await mqtt.publish_cmd(prefix, command, initiator)

    async def _command(
        self, name: str, send: Callable[[], Awaitable[bool]], wait: float | None, done: Done,
    ) -> CurrentStateShadow | None:
        return await send_and_wait(
            name, send, self.watch_current_state, wait, done, self.is_online)

    async def _do(self, command: str, wait: float | None) -> CurrentStateShadow | None:
        return await self._command(
            command, lambda: self.send_simple_command(command), wait, DONE[command])

    async def find(self) -> None:
        await self._command(
            "find", lambda: self.send_simple_command("find"), None, lambda _before, _now: True)

    async def get_rooms(self) -> list[Room]:
        rest = self._cloud("get_rooms()")
        maps = [one for one in await rest.list_maps(self.blid) if one.p2map_id]
        rooms = await asyncio.gather(*(rest.get_map_rooms(one.p2map_id) for one in maps))
        return [
            Room(
                room_id=str(room.room_id), name=room.name,
                is_zone=room.region_type == RegionType.ZID,
                map_id=one.p2map_id, map_name=one.name,
            )
            for one, listed in zip(maps, rooms, strict=True) for room in listed
        ]

    @overload
    async def clean_rooms(
        self, rooms: Sequence[str | Room], *, ordered: bool = False, wait: None = None,
        params: CommandParams | Sequence[CommandParams | None] | None = None,
    ) -> None: ...

    @overload
    async def clean_rooms(
        self, rooms: Sequence[str | Room], *, ordered: bool = False, wait: float,
        params: CommandParams | Sequence[CommandParams | None] | None = None,
    ) -> CurrentStateShadow: ...

    async def clean_rooms(
        self, rooms: Sequence[str | Room], *, ordered: bool = False, wait: float | None = None,
        params: CommandParams | Sequence[CommandParams | None] | None = None,
    ) -> CurrentStateShadow | None:
        """Cleans these rooms or zones, and no others: names as in the app, or entries of
        `get_rooms()` for a room without a name and where two maps have the same names.
        `ordered=True` keeps this order. `params` says how to clean: one for all, or a
        list with one for each room; without it the robot decides. `wait` as in
        `start()`. The maps are read first, with two requests for each and one for their
        list.

        Raises InvalidArgumentError and sends nothing when no room is given, when no map
        or several have them all, or when one is there twice or is neither room nor
        zone. Raises RestError when the maps cannot be read. Otherwise as `start()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#clean-rooms"""
        map_id = one_map_of(rooms)
        entries = as_entries(rooms)
        how = params_by_room(entries, params)
        rest = self._cloud("clean_rooms()")
        maps = [
            one for one in await rest.list_maps(self.blid)
            if one.p2map_id and map_id in (None, one.p2map_id)
        ]
        found = await asyncio.gather(*(rest._rooms_to_clean(one.p2map_id) for one in maps))
        maps = [
            replace(one, rooms_metadata=listed) for one, listed in zip(maps, found, strict=True)
        ]
        command = room_command(
            self.blid, map_with(maps, entries), entries, ordered=ordered, params=how)
        return await self._command(
            "clean_rooms", lambda: self.send_routine_command_via_cmd_topic(command), wait, has_begun)

    @overload
    async def run_favorite(self, favorite: FavoriteV1, *, wait: None = None) -> None: ...

    @overload
    async def run_favorite(self, favorite: FavoriteV1, *, wait: float) -> CurrentStateShadow: ...

    async def run_favorite(
        self, favorite: FavoriteV1, *, wait: float | None = None
    ) -> CurrentStateShadow | None:
        """Runs a favorite, one of `rest.list_favorites()`: the robot starts to clean.
        `wait` and errors as in `start()`.

        Raises InvalidArgumentError and sends nothing for a favorite of another robot, for
        a deleted one, and for one that does not hold exactly one command.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#run-a-favorite"""
        command = favorite_command(self.blid, favorite)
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
        mqtt = await self._ready()
        prefix = self._require_topic_prefix("send_routine_command_via_cmd_topic")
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
        mqtt = await self._ready()
        prefix = self._require_topic_prefix("send_umi_get_request")
        payload = {"do": "get", "args": args, "id": request_id}
        await mqtt.publish_cmd_payload(prefix, payload)

    # --- Over REST ----------------------------------------------------

    async def get_household_id(self) -> str | None:
        """The id of the household this robot belongs to, for schedules and quiet times.
        None when no household lists it."""
        from .models import parse_user_households

        for household in parse_user_households(await self._rest.get_user_households()):
            if any(r.robot_id in (self.robot_id, self.blid) for r in household.household_robots):
                return household.household_id
        return None

    # --- Continuous dispatch loops --------------------------------------

    async def watch_current_state(self) -> AsyncGenerator[CurrentStateShadow, None]:
        """Battery, dock and what the robot is doing: as it is now, and again whenever
        something in it changes. Each time the whole state.

        Goes on by itself after a lost connection, and reads again what it missed.
        Raises ShadowError when the first read fails.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md#follow-the-state"""
        last: CurrentStateShadow | None = None
        async with contextlib.aclosing(self.watch_shadow(NamedShadow.CURRENT_STATE)) as inner:
            async for reported in inner:
                state = CurrentStateShadow.from_json(reported, from_classic=self._from_classic)
                if state != last:
                    last = state
                    yield state

    async def watch_current_settings(self) -> AsyncGenerator[RobotSettings, None]:
        """The settings: as they are now, and again whenever one changes, also from the
        app. Otherwise like `watch_current_state()`."""
        last: RobotSettings | None = None
        async with contextlib.aclosing(self.watch_shadow(NamedShadow.SETTINGS)) as inner:
            async for reported in inner:
                settings = RobotSettings.from_json(reported)
                if settings != last:
                    last = settings
                    yield settings

    async def watch_online(self) -> AsyncGenerator[bool | None, None]:
        """`is_online()`: as it is now, and again whenever it changes. Otherwise like
        `watch_current_state()`."""
        last: bool | None = None
        first = True
        async with contextlib.aclosing(self.watch_shadow(NamedShadow.CONNECTION_STATUS)) as inner:
            async for reported in inner:
                online = _online_of(reported)
                if first or online != last:
                    first, last = False, online
                    yield online

    async def watch_shadow(self, name: str) -> AsyncGenerator[dict[str, Any], None]:
        """What the robot reports in any shadow (`NamedShadow`), for those without a
        call of their own: as it is now, and again after each update. Each time the
        whole. Otherwise like `watch_current_state()`.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#watch-for-changes"""
        # Listens before it reads, so that nothing falls between the two. All names at
        # once, because then the watchers share one subscription and no message comes
        # twice.
        view = ShadowView()
        topic = f"$aws/things/{self.blid}/shadow/name/+/update/accepted"
        wanted = f"/shadow/name/{name}/update/accepted"
        have_read = False
        incomplete = True
        async with contextlib.aclosing(self._watch_topic_and_gaps(
            topic, queue_maxsize=DEFAULT_WATCH_QUEUE_MAXSIZE,
            max_reconnect_backoff=DEFAULT_MAX_RECONNECT_BACKOFF_SECONDS,
        )) as inner:
            async for message in inner:
                if message is None:
                    incomplete = True
                elif not message.topic.endswith(wanted):
                    continue
                if incomplete:
                    try:
                        view.replace((await self.get_named_shadow(name)).payload)
                        have_read, incomplete = True, False
                    except ShadowError as exc:
                        if not have_read:
                            raise
                        # The next update tries again.
                        _LOGGER.warning(
                            "roombapy-prime: could not read %s again after a gap (%s); "
                            "what changed meanwhile is missing until the next update",
                            name, exc,
                        )
                if message is not None:
                    view.update(message.payload)
                yield view.reported

    async def watch_mission(self) -> AsyncGenerator[MissionTimelineReport, None]:
        """What the robot reports about its mission while it runs: which room, what
        came before. Silent until it does; `request_mission_timeline()` asks.

        The mission is over with the event `fin`. Goes on by itself after a lost
        connection. Raises RobotNotReadyError without a topic prefix from the login.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md#follow-it-live"""
        topic = self._mqtt.mission_timeline_topic(
            self._require_topic_prefix("watch_mission"), report=True
        )
        async with contextlib.aclosing(self._watch_topic(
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
        topic = self._mqtt.dock_report_topic(self._require_topic_prefix("watch_dock"), None)
        async with contextlib.aclosing(self._watch_topic(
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
        topic = self._mqtt.shadow_topic("update/delta", named=named)
        # A bare `async for` would not close the inner generator, and the
        # subscription would stay.
        async with contextlib.aclosing(
            self._watch_topic(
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
        mqtt = await self._ready()
        prefix = self._require_topic_prefix("request_mission_timeline")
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
        prefix = self._require_topic_prefix("watch_mission_timeline")
        topic = self._mqtt.mission_timeline_topic(prefix, report=True)
        # See watch_state()'s equivalent comment -- aclosing() is required,
        # not a bare `async for`, for the inner generator's cleanup to run
        # reliably when THIS generator is closed.
        async with contextlib.aclosing(
            self._watch_topic(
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
        prefix = self._require_topic_prefix("watch_dock_reports")
        topic = self._mqtt.dock_report_topic(prefix, report_type)
        async with contextlib.aclosing(
            self._watch_topic(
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
        prefix = self._require_topic_prefix("watch_rejected_commands")
        topic = self._mqtt.rejected_report_topic(prefix)
        async with contextlib.aclosing(
            self._watch_topic(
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
            self._watch_topic(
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
            self._watch_topic(
                topic, queue_maxsize=queue_maxsize, max_reconnect_backoff=max_reconnect_backoff
            )
        ) as inner:
            async for response in inner:
                yield response

    async def _watch_topic(
        self,
        topic: str,
        *,
        queue_maxsize: int,
        max_reconnect_backoff: float,
    ) -> AsyncGenerator[ShadowResponse, None]:
        """The messages of a topic, see _watch_topic_and_gaps()."""
        async with contextlib.aclosing(self._watch_topic_and_gaps(
            topic, queue_maxsize=queue_maxsize, max_reconnect_backoff=max_reconnect_backoff
        )) as inner:
            async for response in inner:
                if response is not None:
                    yield response

    async def _watch_topic_and_gaps(
        self,
        topic: str,
        *,
        queue_maxsize: int,
        max_reconnect_backoff: float,
    ) -> AsyncGenerator[ShadowResponse | None, None]:
        """The loop behind the `watch_*()` calls: yields the messages of a topic and
        carries on after a drop. Ends only when the caller leaves it.

        None stands where messages can be missing: at the start, after a drop of the
        connection, and where a slow caller lost some."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[ShadowResponse] = asyncio.Queue(maxsize=queue_maxsize)

        lost = False

        def _put(response: ShadowResponse) -> None:
            nonlocal lost
            lost = _put_with_backpressure(queue, response, topic) or lost

        def _on_message(response: ShadowResponse) -> None:
            loop.call_soon_threadsafe(_put, response)

        prefix = self._irbt_topic_prefix
        mqtt = await self._ready()
        await self._subscribe(topic, prefix, _on_message)
        generation = mqtt.generation
        try:
            yield None
            while True:
                get_task = asyncio.ensure_future(queue.get())
                done = await _first_of(get_task, *self._ends_of(generation))
                if self._closed:
                    raise closed_error("This home")

                if get_task in done:
                    # A drop that came with this message is reported by the next wait.
                    if lost:
                        lost = False
                        yield None
                    yield get_task.result()
                    continue

                generation = await self._resume_after_end(
                    generation, self._moved(topic, prefix), max_reconnect_backoff
                )
                yield None
        finally:
            await self._mqtt.unsubscribe(self._moved(topic, prefix), _on_message)

    def _ends_of(self, generation: int) -> tuple[asyncio.Future[Any], ...]:
        """What ends the wait for a message: the end of this connection, or of the home."""
        return (asyncio.ensure_future(self._mqtt.wait_for_disconnect(generation)),
                asyncio.ensure_future(self._gone.wait()))

    def _moved(self, topic: str, old: str | None) -> str:
        """The topic under the prefix of today. A robot of a home can have got another one
        with a new login."""
        new = self._irbt_topic_prefix
        if new == old or not old or not new or not topic.startswith(f"{old}/"):
            return topic
        return new + topic[len(old):]

    async def _subscribe(
        self, topic: str, prefix: str | None, on_message: Callable[[ShadowResponse], None]
    ) -> None:
        now = self._irbt_topic_prefix
        await self._mqtt.subscribe(self._moved(topic, prefix), on_message)
        if now and self._irbt_topic_prefix and now != self._irbt_topic_prefix:
            self._move_topics(now, self._irbt_topic_prefix)

    def _move_topics(self, old: str, new: str) -> None:
        """Take the running watchers to the topics of a new prefix. Before the reconnect:
        the cloud closes a connection that asks for a topic it does not allow."""
        if isinstance(self._channel, RobotChannel):
            self._channel.move_topics(old, new)
            # After a login that renewed no token nothing would reconnect.
            self._moved_generation = self._channel.generation
            self._topics_moved.set()

    #: How often a watcher reconnects because a restored subscription was not
    #: confirmed. Some sessions never confirm and still deliver.
    _MAX_UNCONFIRMED_RETRIES = 2
    #: When the restored subscriptions are looked at again after a reconnect.
    _SUBACK_RECHECK_SECONDS = 1.0
    _FIRST_RECONNECT_BACKOFF = 1.0

    def _report_drop(self, generation: int, reason: str, topic: str) -> bool:
        """Log the end of a connection, once for all watchers. Returns whether this
        call did."""
        share = self._share
        if generation <= share.drop_reported_generation:
            return False
        share.drop_reported_generation = generation
        _LOGGER.warning(
            "roombapy-prime: MQTT connection dropped (%s) while watching %s -- reconnecting",
            reason, redact_topic(topic),
        )
        # A single drop is normal. Several in five minutes point to another program
        # with the same client id.
        now = _time.monotonic()
        recent = [t for t in share.recent_drops if now - t < 300.0]
        recent.append(now)
        share.recent_drops = recent
        if len(recent) >= 3:
            _LOGGER.warning(
                "roombapy-prime: %d disconnections in five minutes on "
                "%s -- faster than a session lifetime, so something is "
                "cutting them short. Our own token refresh is no "
                "longer a candidate: those are recognised and not "
                "reported here. Another client on the same account (a "
                "second one of yours, or the iRobot app) is the thing to rule out -- AWS IoT "
                "evicts the older connection when a second one uses "
                "the same client_id, and this server assigns it. Each "
                "drop reconnects on its own; watch for the 'watch "
                "resumed' line.",
                len(recent), redact_topic(topic),
            )
        return True

    async def _resume_after_end(
        self, generation: int, topic: str, max_reconnect_backoff: float
    ) -> int:
        """Return the connection to watch next, after `generation` has ended.
        Repairs it unless somebody else does.

        One watcher at a time: two would tear down each other's connection. After
        disconnect() it waits for connect()."""
        mqtt = self._mqtt
        timing = _ResumeTiming(_time.monotonic())
        # A reconnect in progress finishes first; its result may do.
        await mqtt.wait_until_settled()
        reported = False
        reason: str | None = None
        async with self._share.lock:
            timing.waiting = timing.since_start()
            backoff = self._FIRST_RECONNECT_BACKOFF
            while not mqtt.closed:
                current = mqtt.generation
                if mqtt.connected and current != generation:
                    # Repaired by somebody else. A deliberate end is not logged.
                    end = mqtt.ended(generation)
                    if end is not None and not end[1]:
                        reason = end[0]
                        reported = self._report_drop(generation, end[0], topic) or reported
                    if reported:
                        self._resumed(topic, timing, reason, rebuilt_by="another_caller")
                    else:
                        _LOGGER.debug(
                            "roombapy-prime: resuming %s on connection %d",
                            redact_topic(topic), current,
                        )
                    return current

                now_reason = mqtt.disconnect_reason or "unknown"
                reason = reason or now_reason
                reported = self._report_drop(current, now_reason, topic) or reported
                started = _time.monotonic()
                try:
                    # A new login only when the token is due: with an expired one every attempt
                    # would fail, and a login for each short drop would be slow.
                    relogin = self._relogin
                    if relogin is not None and mqtt.seconds_until_token_refresh_due() == 0.0:
                        login_result = await relogin()
                        timing.login += _time.monotonic() - started
                        started = _time.monotonic()
                        await mqtt.replace_token(login_result.token_for_blid(self.blid))
                    else:
                        await mqtt.reconnect(if_generation=current)
                    timing.connecting += _time.monotonic() - started
                # Edge of a background task: whatever fails, the next try follows.
                except Exception as exc:  # noqa: BLE001
                    timing.connecting += _time.monotonic() - started
                    if mqtt.closed:
                        break
                    timing.failed_attempts += 1
                    _LOGGER.warning(
                        "roombapy-prime: MQTT reconnect attempt failed (%s) -- retrying in %.0fs",
                        exc, backoff,
                    )
                    started = _time.monotonic()
                    # Ends early when a read or a command has repaired it.
                    await _first_of(
                        asyncio.ensure_future(mqtt.wait_for_state_change(backoff)),
                        asyncio.ensure_future(self._gone.wait()))
                    timing.backoff += _time.monotonic() - started
                    backoff = min(backoff * 2, max_reconnect_backoff)
                    continue

                started = _time.monotonic()
                await self._confirm_subscriptions(topic, backoff, max_reconnect_backoff)
                timing.subscriptions = _time.monotonic() - started
                if reported:
                    self._resumed(topic, timing, reason, rebuilt_by="this_watcher")
                return mqtt.generation

        await _first_of(asyncio.ensure_future(mqtt.wait_until_open()),
                        asyncio.ensure_future(self._gone.wait()))
        if self._closed:
            raise closed_error("This home")
        return mqtt.generation

    RECONNECT_LOG_SIZE = 20

    @property
    def reconnect_log(self) -> tuple[dict[str, Any], ...]:
        """The last 20 reconnects, newest last: when, why, and the seconds each
        step took. Holds no topic, id or message."""
        return tuple(dict(entry) for entry in self._reconnect_log)

    def _resumed(
        self, topic: str, timing: _ResumeTiming, reason: str | None, *, rebuilt_by: str
    ) -> None:
        """Log that watching goes on, and add the entry to `reconnect_log`."""
        total = timing.since_start()
        if rebuilt_by == "another_caller":
            _LOGGER.warning(
                "roombapy-prime: MQTT reconnected, watch resumed for %s after %.1fs "
                "(rebuilt by another caller; waited %.1fs for it)",
                redact_topic(topic), total, timing.waiting,
            )
        else:
            _LOGGER.warning(
                "roombapy-prime: MQTT reconnected, watch resumed for %s after %.1fs "
                "(waiting for another reconnect %.1fs, login %.1fs, connecting %.1fs, "
                "%d failed attempt(s) with %.1fs backoff, subscriptions %.1fs)",
                redact_topic(topic), total, timing.waiting, timing.login,
                timing.connecting, timing.failed_attempts, timing.backoff,
                timing.subscriptions,
            )
        self._reconnect_log.append({
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "reason": reason,
            "rebuilt_by": rebuilt_by,
            "total_s": round(total, 3),
            "waiting_s": round(timing.waiting, 3),
            "login_s": round(timing.login, 3),
            "connecting_s": round(timing.connecting, 3),
            "failed_attempts": timing.failed_attempts,
            "backoff_s": round(timing.backoff, 3),
            "subscriptions_s": round(timing.subscriptions, 3),
        })
        del self._reconnect_log[: -self.RECONNECT_LOG_SIZE]

    async def _confirm_subscriptions(
        self, topic: str, backoff: float, max_reconnect_backoff: float
    ) -> None:
        """Check that the restored subscriptions were confirmed. If not, reconnect,
        at most _MAX_UNCONFIRMED_RETRIES times, then carry on: a session that
        delivers without confirming must not be torn down for ever."""
        mqtt = self._mqtt
        for attempt in range(self._MAX_UNCONFIRMED_RETRIES + 1):
            await asyncio.sleep(self._SUBACK_RECHECK_SECONDS)
            generation = mqtt.generation
            unconfirmed = mqtt.resubscribe_still_unconfirmed()
            if not unconfirmed or not mqtt.connected:
                return
            if attempt == self._MAX_UNCONFIRMED_RETRIES:
                _LOGGER.warning(
                    "roombapy-prime: after %d reconnects, %d subscription(s) are still "
                    "unacknowledged (%s) -- resuming anyway. Some sessions deliver "
                    "without a visible SUBACK; if %s stays silent, this is why.",
                    attempt, len(unconfirmed), redact_topics(unconfirmed), redact_topic(topic),
                )
                return
            _LOGGER.warning(
                "roombapy-prime: MQTT reconnected for %s but %d subscription(s) were "
                "never acknowledged (%s) -- reconnecting again in %.0fs (%d of %d)",
                redact_topic(topic), len(unconfirmed), redact_topics(unconfirmed), backoff,
                attempt + 1, self._MAX_UNCONFIRMED_RETRIES,
            )
            # The cloud is refusing or ignoring us already.
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, max_reconnect_backoff)
            try:
                await mqtt.reconnect(if_generation=generation)
            # Edge of a background task: whatever fails, the next try follows.
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning(
                    "roombapy-prime: MQTT reconnect attempt failed (%s)", exc
                )
                return

    async def _keep_live_map_alive(
        self, expiry: _StreamExpiry, reconnected: asyncio.Event, interval: float
    ) -> None:
        """Ask the robot for its live map, again and again, until cancelled."""
        while True:
            # Ask first, then wait: without a request nothing arrives.
            backoff: float | None = None
            try:
                await self._rest.get_live_map_stream(self.blid)
                self._live_map_ping_failures = 0
            # Edge of a background task: whatever fails, the next try follows.
            except Exception as exc:
                self._live_map_ping_failures += 1
                status = getattr(exc, "status", None)
                attempt = min(self._live_map_ping_failures, 6)
                backoff = min(interval * (2 ** attempt), 300.0)
                # The limit counts for the whole account, so give other watchers room.
                if status == 429:
                    backoff = min(max(backoff, 60.0), 300.0)
                _LOGGER.warning(
                    "watch_live_map(): keep-alive ping failed (%d in a row, "
                    "HTTP %s), retrying in %.0fs -- the robot only publishes "
                    "while these pings succeed, so a run of failures means a "
                    "silent, empty stream rather than a slow one",
                    self._live_map_ping_failures, status or "?", backoff,
                    exc_info=True,
                )
            # A reconnect ends the wait early, but not a back-off.
            if backoff is not None:
                await asyncio.sleep(backoff)
            else:
                try:
                    await asyncio.wait_for(
                        reconnected.wait(), timeout=expiry.next_delay(interval)
                    )
                except TimeoutError:
                    pass
            reconnected.clear()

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
        message of an unknown shape raises ValueError. Raises RobotNotReadyError when
        the login gave no topic prefix.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#follow-the-robot"""
        mqtt = await self._ready()
        topic = mqtt.livemap_topic(self._require_topic_prefix("watch_live_map"))
        prefix = self._irbt_topic_prefix
        queue: asyncio.Queue[PositionUpdateMessage | MapUpdateMessage | Exception] = asyncio.Queue(
            maxsize=queue_maxsize
        )
        expiry = _StreamExpiry()
        # After a reconnect the robot only sends again once it is asked.
        reconnected = asyncio.Event()
        on_message = _live_map_receiver(queue, expiry, topic)

        await self._subscribe(topic, prefix, on_message)
        generation = mqtt.generation
        keep_alive_task = asyncio.ensure_future(
            self._keep_live_map_alive(expiry, reconnected, keep_alive_interval)
        )
        try:
            while True:
                get_task = asyncio.ensure_future(queue.get())
                done = await _first_of(get_task, *self._ends_of(generation))
                if self._closed:
                    raise closed_error("This home")

                # The connection dropped; asking over REST would still succeed.
                if get_task not in done:
                    generation = await self._resume_after_end(
                        generation, self._moved(topic, prefix), max_reconnect_backoff=60.0
                    )
                    reconnected.set()
                    continue

                item = get_task.result()
                if isinstance(item, Exception):
                    raise item
                yield item
        finally:
            keep_alive_task.cancel()
            await asyncio.wait({keep_alive_task})
            await self._mqtt.unsubscribe(self._moved(topic, prefix), on_message)
