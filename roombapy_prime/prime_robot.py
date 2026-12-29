"""A Prime robot over the cloud: state, commands and watchers.

Get one from `CloudAccount.prime_robot()`. Each `watch_*()` call has its own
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
    Mapping,
    Sequence,
)
from datetime import UTC, datetime
from typing import Any, TypeVar

from ._deprecation import warn_deprecated
from .auth import LoginResult
from .errors import RobotNotReadyError
from .models import (
    DNDStatusResponse,
    FavoriteV1,
    HouseholdSchedule,
    MapUpdateMessage,
    P2MapData,
    PositionUpdateMessage,
    RobotPartsInfo,
    RobotSerialInfo,
    RoutineCommand,
    ScheduleOptions,
    SchedulesResponse,
    SignedUrl,
    parse_livemap_message_data,
)
from .mqtt_client import (
    ConnectionShare,
    PrimeMqttClient,
    RobotChannel,
    ShadowResponse,
    mask_id,
    redact_topic,
    redact_topics,
)
from .rest import PrimeRestClient

_LOGGER = logging.getLogger(__name__)


#: Ten seconds, matching LiveMapKeepAliveConfig's own default. A margin
#: before the stream lapses, not an interval.
_LIVEMAP_REFRESH_WINDOW_S: float = 10.0


class _StreamExpiry:
    """Holds the live-map stream's expiry, as the robot reports it.

    Every position message carries `update_expire_ts`. The app schedules
    its next keep-alive at `expiration - now - refreshWindowMillis`, so
    the ping lands shortly before the stream would lapse rather than at
    a fixed cadence.

    WRITTEN FROM THE MQTT CALLBACK, READ FROM THE KEEP-ALIVE TASK. Both
    run on the same event loop -- the callback hands over via
    call_soon_threadsafe -- so a plain attribute is enough and a lock
    would only add a way to deadlock a background task.
    """

    def __init__(self) -> None:
        self._expires_at: datetime | None = None

    def set_result_if_pending(self, expires_at: datetime) -> None:
        self._expires_at = expires_at

    def next_delay(self, fallback: float) -> float:
        """Seconds until the next ping should go out.

        Falls back whenever the robot has not told us anything, and that
        covers more than the first message: a robot that never sends the
        field keeps the old fixed cadence rather than losing its stream.

        Clamped at both ends. Zero would spin, and an expiry far in the
        future would leave the stream unattended for hours if the robot
        ever reported a bad one -- an hour is generous for something the
        app treats in seconds.
        """
        if self._expires_at is None:
            return fallback
        remaining = (
            self._expires_at - datetime.now(tz=UTC)
        ).total_seconds() - _LIVEMAP_REFRESH_WINDOW_S
        return min(max(remaining, 1.0), 3600.0)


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
) -> None:
    """Put an item into a watcher's queue; a full one loses its oldest item,
    which is logged. For state and position the newest counts."""
    if queue.full():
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


class PrimeRobot:
    """A Prime robot over the cloud. Build it with
    `CloudAccount.prime_robot()`, then call `connect()`.

    Calls that need the topic prefix (commands, live map, mission timeline,
    dock reports) raise RobotNotReadyError when the login gave none.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#connect-and-read"""

    def __init__(
        self,
        blid: str,
        mqtt_client: PrimeMqttClient | RobotChannel,
        rest_client: PrimeRestClient,
        relogin: Relogin | None = None,
        robot_id: str | None = None,
        irbt_topic_prefix: str | None = None,
        deployment: dict[str, Any] | None = None,
        svc_deployment_id: str | None = None,
    ) -> None:
        """`relogin` returns a new login; without it the token is not renewed.
        `robot_id` is the id the login gives, which can differ from the BLID.
        `deployment` is kept for diagnostics only."""
        self.blid = blid
        # The part of iRobot's cloud this robot lives in; decides its prefix.
        self.svc_deployment_id = svc_deployment_id
        self.robot_id = robot_id or blid
        self._mqtt = mqtt_client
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
        under the old one are ignored: build the robot again. Stays True."""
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

        Raises ShadowError or a subclass."""
        await self._mqtt.connect(timeout)
        # One loop however often connect() is called, and none for a client that
        # was closed meanwhile: it would log in every hour for nothing.
        if (
            self._relogin is not None
            and not self._mqtt.closed
            and (self._refresh_task is None or self._refresh_task.done())
        ):
            self._refresh_task = asyncio.ensure_future(self._refresh_loop())

    async def disconnect(self) -> None:
        """Close the connection of this robot. Running watchers wait; nothing
        reconnects until connect() is called again."""
        if self._refresh_task is not None:
            self._refresh_task.cancel()
            await asyncio.wait({self._refresh_task})
            self._refresh_task = None
        await self._mqtt.disconnect()

    async def _refresh_loop(self) -> None:
        """Renew the token shortly before it expires, for as long as the robot is
        connected. A failed attempt is repeated after a pause. Ends when the token
        has no known expiry."""
        while True:
            wait_seconds = self._mqtt.seconds_until_token_refresh_due()
            if wait_seconds is None:
                return
            await asyncio.sleep(wait_seconds)
            assert self._relogin is not None  # invariant: only started if set
            if self._mqtt.closed:
                return
            try:
                # Robots on one connection wake for the same token, and a watcher may have
                # renewed it. Whoever comes second finds it fresh.
                async with self._share.lock:
                    still_due = self._mqtt.seconds_until_token_refresh_due()
                    if still_due is None:
                        return
                    if still_due > 1.0:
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

    async def get_state(self, timeout: float = 8.0) -> ShadowResponse:
        """Read the unnamed shadow: identity and capabilities of the robot.

        `ClassicShadowState.from_json(answer.payload["state"]["reported"])` reads
        it. Battery and mission are in `ro-currentstate`, see get_named_shadow().
        Raises ShadowError."""
        return await self._mqtt.get_shadow(None, timeout)

    async def get_settings(self, timeout: float = 8.0) -> ShadowResponse:
        """Read the settings, the shadow `rw-settings`.

        `RobotSettings.from_json(answer.payload["state"]["reported"])` reads it.
        Raises ShadowError."""
        return await self._mqtt.get_shadow("rw-settings", timeout)

    async def get_named_shadow(self, name: str, timeout: float = 8.0) -> ShadowResponse:
        """Read a shadow by name, see `NamedShadow`. Raises ShadowError, with the
        reason TIMEOUT when no answer came.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#shadows"""
        return await self._mqtt.get_shadow(name, timeout)

    async def set_setting(self, key: str, value: object, timeout: float = 8.0) -> ShadowResponse:
        """Writes to the "rw-settings" shadow. Only meaningful on
        SMART tier -- on EPHEMERAL, presumably the same timeout as
        get_settings(), never tested.

        CONFIRMED WORKING END TO END for childLock (DaRealGuGu, real
        device): write accepted, read-back confirmed, the change showed
        up in the iRobot app, and the robot made an audible
        announcement. That is the first setting whose PHYSICAL effect
        is confirmed rather than only its acceptance. ecoCharge,
        noAutoPasses and vacHigh were also written and read back
        successfully; their real-world effect is untested because none
        is readily observable.

        KNOWN EXCEPTION -- schedHold: the write is accepted and the
        read-back confirms it, but the schedule STAYS ACTIVE in the
        app. Writing schedHold here is not the mechanism the app itself
        uses to pause a schedule.

        AND THE FIRMWARE SAYS WHY. On Prime, `schedHold` appears
        exactly ONCE in the whole root filesystem: as an entry in the
        connectivity broker's key table. Not in `systemApp`, not in
        `everest-server`, not persisted anywhere. The broker's own
        scheduler path uses different identifiers entirely
        (`create_schedule_command`, `rw-schedule`, `cleanSchedule2`)
        and `schedHold` appears in none of them.

        So the value is stored and echoed and nothing reads it. That is
        the whole explanation, and it took a field observation plus a
        firmware read to get there.

        CLASSIC IS THE OPPOSITE, which is worth knowing before anyone
        generalises this. There `schedHold` has a full handler in the
        `scheduler` binary -- type check, value check, its own log line
        on acceptance ("schedHold set to %d"), persisted to the
        schedule keystore and reloaded at boot -- and the consumer sits
        in the trigger path, between the throttle checks and the point
        where a mission would start ("Scheduler is on hold"). It works
        there.

        Worth knowing how that was caught: this project's own
        cross-check against the classic/unnamed shadow's schedHold
        FLAGGED the mismatch (rw-settings said True while classic still
        said False) BEFORE the tester looked in the app -- and the app
        then confirmed it. Two sources disagreeing turned out to mean
        "the write did not really take", which makes that cross-check a
        genuine signal rather than a curiosity. Disabling moved both
        sources in step, so the divergence is specific to enabling.

        Uses the same generic shadow-write mechanism
        trigger_echo_via_shadow() already confirmed works at the
        transport level (a real, accepted update/delta response, not
        just "no error") -- the "rw-" prefix on this shadow's own name
        (as opposed to the four "ro-" shadows) is itself a real signal
        it's meant to be writable, consistent with that result.

        Example: set_setting("carpetBoost", True) to enable the real,
        sensor-driven "boost suction when carpet detected" feature
        (confirmed via iRobot's own public product documentation --
        NOT the three-way Auto/Performance/Eco selector some app code
        suggests, which is confirmed dead code, see
        CarpetBoostSettings's own docstring in models/mission_control.py).

        WHAT IS NOT YET CONFIRMED for any individual key: whether
        writing it actually changes the robot's real behavior, the way
        writing rw-constatus's "echo" field was confirmed to accept
        the write but NOT trigger the expected chime (see
        trigger_echo_via_shadow()'s own entry in docs/internal/EVIDENCE_TRAIL.md). A successful
        ShadowResponse here confirms the WRITE itself worked, not that
        the underlying feature actually changed -- checking the real
        app's own settings screen (or observing the actual behavior)
        after calling this is the only way to confirm a real effect."""
        # ONE KEY, ONE VALUE -- CONFIRMED AS THE VENDOR'S OWN SHAPE.
        #
        # `RobotServiceHandler.settingFromKey(keyPath)` in app 3.0.0 is a
        # switch over 24 individual keys, each returning its own Setting,
        # and `updateSetting(keyPath, value, assetId)` writes exactly
        # that pair. This method already did it that way; the analysis
        # confirms it rather than changing it.
        #
        # DOTTED KEYS ARE ADDRESSED DIRECTLY. `padWetness.padPlate` and
        # the five `langs2.*` keys appear in that switch with their dots
        # intact -- the app targets the sub-key, it does not read the
        # whole map, change one entry and write it back.
        #
        # That retires the read-modify-write advice this project carried
        # for `padWetness`: it described the OLD app's behaviour.
        #
        # WHAT IT DOES NOT RETIRE, BUT DOES NARROW: this project carried
        # the caveat that a region's params override the global value
        # during a mission, and named `CommandParams.copyWith` as the
        # mechanism.
        #
        # THAT MECHANISM IS GONE IN 3.0. `CommandParams.copyWith` has no
        # counterpart there, and `fillBlanksWith` and
        # `onlyUserModifiableParams` -- the other two halves of the
        # merge -- appear nowhere in the extracted surface at all
        # (1636 Kotlin files, 1193 Dart files, count-checked; the six
        # surviving `copyWith` methods sit on unrelated models). Two
        # separate command builders now, neither of which merges.
        #
        # WHAT REMAINS is narrower and still real: `params` is OPTIONAL
        # at region level (`addElement("params", true)`), so a command
        # MAY carry per-region parameters, and those describe that
        # region. A global setting is outranked only by a command that
        # actually sends them -- not by the mere existence of regions.
        #
        # So a global wetness control is tenable, provided the command
        # sending it does not carry region-specific params of its own.
        return await self._mqtt.update_shadow({key: value}, "rw-settings", timeout)

    async def trigger_echo_via_shadow(self, value: object = True, timeout: float = 8.0) -> ShadowResponse:
        """DISPROVEN (chairstacker, real device test) --
        writing to "rw-constatus"'s "echo" field does NOT trigger the
        "find my robot" chime. Kept for what it does confirm (see
        below), not as a working locate mechanism.

    Full evidence trail, correction history and open questions:
    docs/internal/EVIDENCE_TRAIL.md#prime_robottrigger_echo_via_shadow
    """
        return await self._mqtt.update_shadow({"echo": value}, "rw-constatus", timeout)

    async def send_simple_command(self, command: str, initiator: str = "localApp") -> bool:
        """Publishes a simple mission command: `start`, `stop`, `pause`,
        `resume`, `dock`, `find` or another `MissionCommandType` value.
        `start` cleans the whole house.

        True means that the broker took the command, not that the robot
        did it; read the state to see that. A robot can also ignore every
        command until it is switched off and on: then its phase stays `run`
        while the battery charges.

        The robot uses its own cleaning settings, not those of the
        account, which the app would send along.

        Raises RobotNotReadyError without a topic prefix from the login.

        When a robot does not react:
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#when-it-goes-wrong"""
        if self._irbt_topic_prefix is None:
            raise RobotNotReadyError(
                "send_simple_command() needs irbt_topic_prefix (from LoginResult) -- "
                "missing here, so the correct topic can't be built."
            )
        return await self._mqtt.publish_cmd(self._irbt_topic_prefix, command, initiator)

    async def send_routine_command_via_cmd_topic(self, command: RoutineCommand) -> bool:
        """Publishes a command for rooms or zones. For the whole house use
        `send_simple_command("start")`.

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
        if self._irbt_topic_prefix is None:
            raise RobotNotReadyError(
                "send_routine_command_via_cmd_topic() needs irbt_topic_prefix (from LoginResult) "
                "-- missing here, so the correct topic can't be built."
            )
        # A stored favorite says "rmtApp", the app that created it. Sent as it
        # is, the app's activity log would name the app for a start from here.
        # The robot does not check the value. Only the payload is changed:
        # the favorite keeps what the app recorded.
        payload = command.to_json()
        payload["initiator"] = "localApp"
        return await self._mqtt.publish_cmd_payload(self._irbt_topic_prefix, payload)

    async def send_umi_get_request(self, args: list[str], request_id: int = 1) -> None:
        """EXPERIMENTAL. Sends a request in the form of an older protocol
        (`{"do": "get", "args": [...], "id": n}`) on the command topic. No
        robot is known to answer it. For the position use
        `watch_live_map()`."""
        if self._irbt_topic_prefix is None:
            raise RobotNotReadyError(
                "send_umi_get_request() needs irbt_topic_prefix (from LoginResult) -- "
                "missing here, so the correct topic can't be built."
            )
        payload = {"do": "get", "args": args, "id": request_id}
        await self._mqtt.publish_cmd_payload(self._irbt_topic_prefix, payload)

    # --- REST-based p2maps operations (already natively async) -------

    async def get_active_map_versions(self) -> list[dict[str, Any]]:
        """Deprecated: use `account.prime_rest().get_active_map_versions()`.

        Calls `PrimeRestClient.get_active_map_versions()` with this robot's
        BLID; see there for the request and the answer. Warns with
        `DeprecationWarning`; works through 1.x.
        """
        warn_deprecated(
            "PrimeRobot.get_active_map_versions()",
            "use account.prime_rest().get_active_map_versions(blid); REST calls live on the REST client",
        )
        return await self._rest.get_active_map_versions(self.blid)

    async def get_map_metadata(self, p2map_id: str) -> P2MapData:
        """Deprecated: use `account.prime_rest().get_map_metadata()`.

        Calls `PrimeRestClient.get_map_metadata()`; see there for the request
        and the answer. Warns with `DeprecationWarning`; works through 1.x.
        """
        warn_deprecated(
            "PrimeRobot.get_map_metadata()",
            "use account.prime_rest().get_map_metadata(...); REST calls live on the REST client",
        )
        return await self._rest.get_map_metadata(p2map_id)

    async def get_map_region_names(
        self, map_id: str, map_version: str
    ) -> dict[str, str]:
        """Deprecated: use `account.prime_rest().get_map_region_names()`.

        Calls `PrimeRestClient.get_map_region_names()`; see there for the
        request and the answer. Warns with `DeprecationWarning`; works through
        1.x.
        """
        warn_deprecated(
            "PrimeRobot.get_map_region_names()",
            "use account.prime_rest().get_map_region_names(map_id, map_version); REST calls live on the REST client",
        )
        from .models.robot_info import parse_map_version_regions

        return parse_map_version_regions(
            await self._rest.get_map_version(map_id, map_version)
        )

    async def get_map_geojson_link(self, map_id: str, map_version: str) -> dict[str, Any]:
        """Deprecated: use `account.prime_rest().get_map_link()`.

        Calls `PrimeRestClient.get_map_link()` and returns its raw answer;
        `get_map_link()` returns a `MapLink`. Warns with `DeprecationWarning`;
        works through 1.x.
        """
        warn_deprecated(
            "PrimeRobot.get_map_geojson_link()",
            "use account.prime_rest().get_map_link(map_id, map_version), which returns a MapLink; REST calls live on the REST client",
        )
        return await self._rest.get_map_geojson_link(map_id, map_version)

    async def download_map_bundle(self, url: str | SignedUrl) -> bytes:
        """Deprecated: use `account.prime_rest().download_map_bundle()`.

        Calls `PrimeRestClient.download_map_bundle()`; see there for the
        request and the answer. Warns with `DeprecationWarning`; works through
        1.x.
        """
        warn_deprecated(
            "PrimeRobot.download_map_bundle()",
            "use account.prime_rest().download_map_bundle(url); REST calls live on the REST client",
        )
        return await self._rest.download_map_bundle(url)

    # --- Favorites (FavoriteV1) ------------------------------------------

    async def get_favorites(
        self, app_edition: str | None = "1"
    ) -> list[FavoriteV1]:
        """Deprecated: use `account.prime_rest().get_favorites()`.

        Calls `PrimeRestClient.get_favorites()`; see there for the request and
        the answer. Warns with `DeprecationWarning`; works through 1.x.
        """
        warn_deprecated(
            "PrimeRobot.get_favorites()",
            "use account.prime_rest().get_favorites(); REST calls live on the REST client",
        )
        # Only forwarded when it differs from the client's own default,
        # so the plain call stays a plain call.
        if app_edition == "1":
            return await self._rest.get_favorites()
        return await self._rest.get_favorites(app_edition)

    async def get_favorites_raw(
        self, app_edition: str | None = "1"
    ) -> list[dict[str, Any]]:
        """Deprecated: use `account.prime_rest().get_favorites_raw()`.

        Calls `PrimeRestClient.get_favorites_raw()`; see there for the request
        and the answer. Warns with `DeprecationWarning`; works through 1.x.
        """
        warn_deprecated(
            "PrimeRobot.get_favorites_raw()",
            "use account.prime_rest().get_favorites_raw(); REST calls live on the REST client",
        )
        if app_edition == "1":
            return await self._rest.get_favorites_raw()
        return await self._rest.get_favorites_raw(app_edition)

    async def get_mission_history(
        self,
        blid: str | None = None,
        *,
        max_reports: int | None = None,
        max_age: int | None = None,
        filter_type: str | None = None,
        exclusive_start_timestamp: int | None = None,
        supported_done_codes: list[str] | None = None,
    ) -> Any:
        """Deprecated: use `account.prime_rest().get_mission_history()`.

        Calls `PrimeRestClient.get_mission_history()` with this robot's BLID;
        see there for the request and the answer. Warns with
        `DeprecationWarning`; works through 1.x.
        """
        warn_deprecated(
            "PrimeRobot.get_mission_history()",
            "use account.prime_rest().get_mission_history(blid, ...); REST calls live on the REST client",
        )
        return await self._rest.get_mission_history(
            blid or self.blid,
            max_reports=max_reports,
            max_age=max_age,
            filter_type=filter_type,
            exclusive_start_timestamp=exclusive_start_timestamp,
            supported_done_codes=supported_done_codes,
        )

    async def get_schedules(self, household_id: str) -> SchedulesResponse:
        """Deprecated: use `account.prime_rest().get_schedules()`.

        Calls `PrimeRestClient.get_schedules()`; see there for the request and
        the answer. Warns with `DeprecationWarning`; works through 1.x.
        """
        warn_deprecated(
            "PrimeRobot.get_schedules()",
            "use account.prime_rest().get_schedules(household_id); REST calls live on the REST client",
        )
        return await self._rest.get_schedules(household_id)

    async def get_clean_score_raw(self, p2map_id: str) -> Any:
        """Deprecated: use `account.prime_rest().get_clean_score_raw()`.

        Calls `PrimeRestClient.get_clean_score_raw()`; see there for the
        request and the answer. Warns with `DeprecationWarning`; works through
        1.x.
        """
        warn_deprecated(
            "PrimeRobot.get_clean_score_raw()",
            "use account.prime_rest().get_clean_score_raw(p2map_id); REST calls live on the REST client",
        )
        return await self._rest.get_clean_score_raw(p2map_id)

    async def get_schedules_raw(self, household_id: str) -> Any:
        """Deprecated: use `account.prime_rest().get_schedules_raw()`.

        Calls `PrimeRestClient.get_schedules_raw()`; see there for the request
        and the answer. Warns with `DeprecationWarning`; works through 1.x.
        """
        warn_deprecated(
            "PrimeRobot.get_schedules_raw()",
            "use account.prime_rest().get_schedules_raw(household_id); REST calls live on the REST client",
        )
        return await self._rest.get_schedules_raw(household_id)

    async def create_schedules(self, household_id: str, schedules: list[ScheduleOptions]) -> dict[str, Any]:
        """Deprecated: use `account.prime_rest().create_schedules()`.

        Calls `PrimeRestClient.create_schedules()`; see there for the request
        and the answer. Warns with `DeprecationWarning`; works through 1.x.
        """
        warn_deprecated(
            "PrimeRobot.create_schedules()",
            "use account.prime_rest().create_schedules(...); REST calls live on the REST client",
        )
        return await self._rest.create_schedules(household_id, schedules)

    async def update_schedules(
        self, household_id: str, household_schedule_id: str, schedules: list[HouseholdSchedule]
    ) -> dict[str, Any]:
        """Deprecated: use `account.prime_rest().update_schedules()`.

        Calls `PrimeRestClient.update_schedules()`; see there for the request
        and the answer. Warns with `DeprecationWarning`; works through 1.x.
        """
        warn_deprecated(
            "PrimeRobot.update_schedules()",
            "use account.prime_rest().update_schedules(...); REST calls live on the REST client",
        )
        return await self._rest.update_schedules(household_id, household_schedule_id, schedules)

    async def delete_schedule(self, household_id: str, household_schedule_id: str) -> dict[str, Any]:
        """Deprecated: use `account.prime_rest().delete_schedule()`.

        Calls `PrimeRestClient.delete_schedule()`; see there for the request
        and the answer. Warns with `DeprecationWarning`; works through 1.x.
        """
        warn_deprecated(
            "PrimeRobot.delete_schedule()",
            "use account.prime_rest().delete_schedule(...); REST calls live on the REST client",
        )
        return await self._rest.delete_schedule(household_id, household_schedule_id)

    async def get_household_id(self) -> str | None:
        """Convenience wrapper: finds the household_id of the
        household that contains THIS robot (matched by
        HouseholdRobot.robot_id == self.blid), without the caller
        needing to know the response shape.

        Response shape handled defensively on purpose: get_user_households()'s
        own docstring describes a CONFIRMED real response with
        household_id/owner_cognito_id/etc. as TOP-LEVEL keys (a single
        household, not a list) -- but parse_user_households() (this
        module's own models) expects `list[dict] | None`. These two
        haven't been reconciled against a real multi-household account,
        so this method accepts either shape rather than assuming one:
        a bare dict (single household) or a list of dicts (multiple
        households, or a wrapping structure).

        Returns None if no household contains a robot matching this
        blid (including the case where the account genuinely has none) --
        never raises for a simple "not found".

        This used to
        compare only `robot.robot_id == self.blid`, i.e. it silently
        assumed those two identifiers are the same value. On one real
        account they are not -- a 16-character BLID
        ("0123456789ABCDEF") alongside a 32-character robot_id
        ("FEDCBA9876543210FEDCBA9876543210"), with the robot's own map
        id carrying the robot_id's prefix rather than the BLID's. On
        another account they are identical, so the assumption held
        everywhere it had been tested.

        The consequence was not an error but a silent None, which then
        made every household-scoped operation -- schedule writes above
        all -- fail on that account for reasons that would have looked
        like anything except an identifier mismatch.

        Now matches against self.robot_id -- the value the LOGIN
        response gives for this BLID -- falling back to the BLID itself.
        A first attempt at this compared against a `blid` attribute on
        the household robot entries; that was useless, because those
        entries carry only robot_id and never had such a field. The
        identifier we need was in the login response all along."""
        from .models import parse_user_households

        raw = await self._rest.get_user_households()
        if isinstance(raw, dict) and "household_robots" in raw:
            raw_list = [raw]
        elif isinstance(raw, list):
            raw_list = raw
        else:
            raw_list = []

        for household in parse_user_households(raw_list):
            if any(r.robot_id in (self.robot_id, self.blid) for r in household.household_robots):
                return household.household_id
        return None

    async def get_dnd_settings(self, household_id: str) -> DNDStatusResponse:
        """Deprecated: use `account.prime_rest().get_dnd_settings()`.

        Calls `PrimeRestClient.get_dnd_settings()`; see there for the request
        and the answer. Warns with `DeprecationWarning`; works through 1.x.
        """
        warn_deprecated(
            "PrimeRobot.get_dnd_settings()",
            "use account.prime_rest().get_dnd_settings(household_id); REST calls live on the REST client",
        )
        return await self._rest.get_dnd_settings(household_id)

    async def set_dnd_settings(self, household_id: str, settings: dict[str, Any]) -> dict[str, Any]:
        """Deprecated: use `account.prime_rest().set_dnd_settings()`.

        Calls `PrimeRestClient.set_dnd_settings()`; see there for the request
        and the answer. Warns with `DeprecationWarning`; works through 1.x.
        """
        warn_deprecated(
            "PrimeRobot.set_dnd_settings()",
            "use account.prime_rest().set_dnd_settings(...); REST calls live on the REST client",
        )
        return await self._rest.set_dnd_settings(household_id, settings)

    async def get_robot_parts(self) -> RobotPartsInfo:
        """Deprecated: use `account.prime_rest().get_robot_parts()`.

        Calls `PrimeRestClient.get_robot_parts()` with this robot's BLID; see
        there for the request and the answer. Warns with `DeprecationWarning`;
        works through 1.x.
        """
        warn_deprecated(
            "PrimeRobot.get_robot_parts()",
            "use account.prime_rest().get_robot_parts(blid); REST calls live on the REST client",
        )
        return await self._rest.get_robot_parts(self.blid)

    async def reset_robot_parts(
        self,
        part_ids: Sequence[str],
        counters: Mapping[str, int] | None = None,
    ) -> dict[str, Any]:
        """Deprecated: use `account.prime_rest().reset_robot_parts()`.

        Calls `PrimeRestClient.reset_robot_parts()` with this robot's BLID; see
        there for the request and the answer. Warns with `DeprecationWarning`;
        works through 1.x.
        """
        warn_deprecated(
            "PrimeRobot.reset_robot_parts()",
            "use account.prime_rest().reset_robot_parts(blid, part_ids); REST calls live on the REST client",
        )
        return await self._rest.reset_robot_parts(self.blid, part_ids, counters)

    async def get_serial_number_data(self) -> RobotSerialInfo:
        """Deprecated: use `account.prime_rest().get_serial_number_data()`.

        Calls `PrimeRestClient.get_serial_number_data()` with this robot's
        BLID; see there for the request and the answer. Warns with
        `DeprecationWarning`; works through 1.x.
        """
        warn_deprecated(
            "PrimeRobot.get_serial_number_data()",
            "use account.prime_rest().get_serial_number_data(blid); REST calls live on the REST client",
        )
        return await self._rest.get_serial_number_data(self.blid)

    async def get_time_estimates(
        self,
        smart_map_id: str | None = None,
        region_id: str | None = None,
        zone_id: str | None = None,
    ) -> dict[str, Any]:
        """Deprecated: use `account.prime_rest().get_time_estimates()`.

        Calls `PrimeRestClient.get_time_estimates()` with this robot's BLID;
        see there for the request and the answer. Warns with
        `DeprecationWarning`; works through 1.x.
        """
        warn_deprecated(
            "PrimeRobot.get_time_estimates()",
            "use account.prime_rest().get_time_estimates(blid, ...); REST calls live on the REST client",
        )
        # Only what was asked for is forwarded, so the plain call stays
        # a plain call -- a caller that names nothing produces exactly
        # the request this library has field-confirmed.
        narrowing = {
            k: v for k, v in (
                ("smart_map_id", smart_map_id),
                ("region_id", region_id),
                ("zone_id", zone_id),
            ) if v is not None
        }
        return await self._rest.get_time_estimates(self.blid, **narrowing)

    # --- Continuous dispatch loops --------------------------------------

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
        if self._irbt_topic_prefix is None:
            # Same guard the watch_*() methods carry; this one was
            # missing, so a robot constructed without a LoginResult
            # would have sent the request to "None/things/...".
            raise RobotNotReadyError(
                "request_mission_timeline() needs irbt_topic_prefix (from LoginResult) -- "
                "this was None."
            )
        await self._mqtt.request_mission_timeline(self._irbt_topic_prefix, request_id)
        return request_id

    async def watch_mission_timeline(
        self,
        *,
        queue_maxsize: int = DEFAULT_WATCH_QUEUE_MAXSIZE,
        max_reconnect_backoff: float = DEFAULT_MAX_RECONNECT_BACKOFF_SECONDS,
    ) -> AsyncIterator[ShadowResponse]:
        """Yields what this robot reports about its mission while it runs.
        Reads only.

        `models.MissionTimelineReport.from_json(message.payload)` reads a
        message; the mission is over when its `event` is `fin`. Reconnects on
        its own. Raises RobotNotReadyError without a topic prefix from the
        login.
        https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md#follow-it-live"""
        if self._irbt_topic_prefix is None:
            raise RobotNotReadyError(
                "watch_mission_timeline() needs irbt_topic_prefix (from LoginResult) -- "
                "this was None."
            )
        topic = self._mqtt.mission_timeline_topic(self._irbt_topic_prefix, report=True)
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
        """Watch the `dock/{reportType}/report` family.

        `dock/paddry/report` is confirmed live (chairstacker) and
        parses into DockReport. With no `report_type` this subscribes
        the whole family via a `+` wildcard, which is the only way to
        find out whether a sibling like `charge` or `battery` exists --
        the open question this method is built to answer.

        Payloads parse with DockReport.from_json(); a `reportType` the
        parser has not seen still comes through, with its fields
        best-effort mapped and the rest reaching the caller as raw.

        `evac/report` is a sibling one level up and is not covered here
        -- use watch_raw_topic for it.
        """
        if self._irbt_topic_prefix is None:
            raise RobotNotReadyError(
                "watch_dock_reports() needs irbt_topic_prefix (from LoginResult) -- "
                "this was None."
            )
        topic = self._mqtt.dock_report_topic(self._irbt_topic_prefix, report_type)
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
        if self._irbt_topic_prefix is None:
            raise RobotNotReadyError(
                "watch_rejected_commands() needs irbt_topic_prefix (from LoginResult) -- "
                "this was None."
            )
        topic = self._mqtt.rejected_report_topic(self._irbt_topic_prefix)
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

        Only changes from now on arrive, so read the shadows first. Reconnects on its
        own.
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
        """The loop behind the `watch_*()` calls: yields the messages of a topic and
        carries on after a drop. Ends only when the caller leaves it."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[ShadowResponse] = asyncio.Queue(maxsize=queue_maxsize)

        def _on_message(response: ShadowResponse) -> None:
            loop.call_soon_threadsafe(_put_with_backpressure, queue, response, topic)

        await self._mqtt.subscribe(topic, _on_message)
        generation = self._mqtt.generation
        try:
            while True:
                get_task = asyncio.ensure_future(queue.get())
                end_task = asyncio.ensure_future(self._mqtt.wait_for_disconnect(generation))
                done = await _first_of(get_task, end_task)

                if get_task in done:
                    # A drop that came with this message is reported by the next wait.
                    yield get_task.result()
                    continue

                generation = await self._resume_after_end(
                    generation, topic, max_reconnect_backoff
                )
        finally:
            await self._mqtt.unsubscribe(topic, _on_message)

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
                "second Home Assistant, a diagnostic script, the "
                "iRobot app) is the thing to rule out -- AWS IoT "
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
                    await mqtt.wait_for_state_change(backoff)
                    timing.backoff += _time.monotonic() - started
                    backoff = min(backoff * 2, max_reconnect_backoff)
                    continue

                started = _time.monotonic()
                await self._confirm_subscriptions(topic, backoff, max_reconnect_backoff)
                timing.subscriptions = _time.monotonic() - started
                if reported:
                    self._resumed(topic, timing, reason, rebuilt_by="this_watcher")
                return mqtt.generation

        await mqtt.wait_until_open()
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
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning(
                    "roombapy-prime: MQTT reconnect attempt failed (%s)", exc
                )
                return

    async def watch_live_map(
        self,
        *,
        queue_maxsize: int = DEFAULT_WATCH_QUEUE_MAXSIZE,
        #: THE APP DOES NOT USE A FIXED INTERVAL. LiveMapKeepAlivePublisher
        #: schedules relative to an expiration/refreshWindowMillis whose
        #: value has not been reconstructed, so this is a stand-in.
        #:
        #: Ten seconds is almost certainly too aggressive: it is 8,640
        #: REST calls per robot per day, running whether or not anything
        #: is moving. scripts/check_request_budget.py in the integration
        #: exists because of a bug of exactly that size, and it cannot
        #: see this one -- it lives here, not in an entity.
        #:
        #: Not changed on a guess. Raising it without knowing the real
        #: expiry would trade a cost problem for a stream that dies
        #: mid-mission, which is worse.
        keep_alive_interval: float = 10.0,
    ) -> AsyncIterator[PositionUpdateMessage | MapUpdateMessage]:
        """Yields the robot's live position and map updates while it
        cleans, until the caller stops iterating.

        CONFIRMED LIVE (jayjay13011, roombapy-prime
        v0.1.11a6): both PositionUpdateMessage and MapUpdateMessage
        deliveries via this exact method were verified against a real
        capture with topic tracking -- previously this whole method had
        never been live-tested successfully. See livemap_topic()'s own
        docstring for the topic confirmation, and
        models/livemap.py's PositionUpdateMessage/MapUpdateMessage for
        the confirmed payload shapes (including operating_modes
        genuinely varying, not a fixed constant -- see that module).

    Full evidence trail, correction history and open questions:
    docs/internal/EVIDENCE_TRAIL.md#prime_robotwatch_live_map
    """
        if self._irbt_topic_prefix is None:
            msg = (
                "watch_live_map() needs irbt_topic_prefix (from LoginResult) -- "
                "None means: the discovery response didn't contain the "
                "(uncertain-named) field, or the field name was a wrong guess. See "
                "auth.py's LoginResult docstring."
            )
            raise RobotNotReadyError(msg)

        topic = self._mqtt.livemap_topic(self._irbt_topic_prefix)
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[PositionUpdateMessage | MapUpdateMessage | Exception] = asyncio.Queue(
            maxsize=queue_maxsize
        )

        def _on_livemap_message(response: ShadowResponse) -> None:
            if not isinstance(response.payload, dict):
                error = ValueError(
                    f"Expected JSON object on livemap topic, got: {response.payload!r}"
                )
                loop.call_soon_threadsafe(_put_with_backpressure, queue, error, topic)
                return
            try:
                parsed = parse_livemap_message_data(response.payload)
            except ValueError as exc:
                loop.call_soon_threadsafe(_put_with_backpressure, queue, exc, topic)
                return
            # The robot tells us how long its stream stays valid. Handing
            # that to the keep-alive turns a fixed poll into a schedule
            # the robot itself sets -- see _keep_alive_loop().
            expires = getattr(parsed, "expires_at", None)
            if expires is not None:
                loop.call_soon_threadsafe(expiry.set_result_if_pending, expires)
            loop.call_soon_threadsafe(_put_with_backpressure, queue, parsed, topic)

        expiry = _StreamExpiry()
        #: Set after a reconnect: ping now rather than at the next turn
        #: of the loop (1.0.1). The app does the same
        #: (`withKeepAliveOnReconnect`, app 3.4.1): the robot stops
        #: publishing when the connection drops, and the resumed
        #: subscription stays empty until somebody asks again -- up to a
        #: whole keep-alive interval later.
        reconnected = asyncio.Event()

        async def _wait_for_next_ping(delay: float) -> None:
            try:
                await asyncio.wait_for(reconnected.wait(), timeout=delay)
            except TimeoutError:
                pass
            reconnected.clear()

        async def _keep_alive_loop() -> None:
            # THE FIRST PING COMES BEFORE THE FIRST SLEEP, and that is a
            # correction rather than a tidy-up.
            #
            # This loop used to sleep first. The subscription was in
            # place, but nothing had asked the robot to publish -- so
            # `watch_live_map()` sat in `await queue.get()` with an empty
            # queue, producing no messages, no exception and no counter
            # movement.
            #
            # If that first ping then FAILS, the except below logs a
            # warning and carries on, so the state is permanent and
            # completely silent: subscribed, waiting, forever. A field
            # capture showed exactly that -- mid-mission, every live-map
            # counter at zero, no error recorded anywhere
            # (@chairstacker).
            #
            # `_ping_failures` is counted so the caller can tell "one
            # hiccup" from "this has never worked". Continuing after a
            # single failure is right; continuing after fifty is how a
            # dead stream stays invisible.
            while True:
                backoff: float | None = None
                try:
                    await self._rest.get_live_map_stream(self.blid)
                    self._live_map_ping_failures = 0
                except Exception as exc:
                    self._live_map_ping_failures = (
                        self._live_map_ping_failures + 1
                    )
                    # BACK OFF, AND ESPECIALLY ON 429.
                    #
                    # Retrying at the same cadence used to be the whole
                    # behaviour, and against a rate limit it is the one
                    # thing that cannot work: on a failure no message
                    # arrives, so `expiry` is never set, so `next_delay`
                    # falls back to `keep_alive_interval` -- ten seconds,
                    # forever, at exactly the endpoint that just said
                    # there were too many requests.
                    #
                    # It scales with robot count, which is why it stayed
                    # invisible. @jpatchMC ran two Prime robots on one
                    # account and got HTTP 429 from
                    # /v1/p2maps/livemap?robotId=... twelve times a
                    # minute between them. One robot's map and status
                    # went quiet while the other kept working, commands
                    # still went through on both -- those travel over
                    # MQTT and never touch this endpoint -- and the only
                    # sign was this warning repeating.
                    #
                    # He then reloaded the entries repeatedly to clear
                    # it, which is what locked the account out. The
                    # lockout was downstream of this.
                    status = getattr(exc, "status", None)
                    attempt = min(self._live_map_ping_failures, 6)
                    backoff = min(keep_alive_interval * (2 ** attempt), 300.0)
                    if status == 429:
                        # A rate limit is a statement about the whole
                        # account, not this robot: another watcher is
                        # asking too, and both must give way or neither
                        # recovers. Starting at a minute rather than at
                        # the doubled interval reflects that.
                        backoff = min(max(backoff, 60.0), 300.0)
                    _LOGGER.warning(
                        "watch_live_map(): keep-alive ping failed (%d in a row, "
                        "HTTP %s), retrying in %.0fs -- the robot only publishes "
                        "while these pings succeed, so a run of failures means a "
                        "silent, empty stream rather than a slow one",
                        self._live_map_ping_failures, status or "?", backoff,
                        exc_info=True,
                    )
                # PACED BY THE ROBOT, not by a constant.
                #
                # Each position message carries `update_expire_ts`: when
                # the stream lapses unless asked again. The app pings a
                # refresh window before that, defaulting to ten seconds
                # -- a SAFETY MARGIN, not an interval.
                #
                # This loop polled at a flat ten seconds, which is the
                # same number meaning something else entirely: 8,640
                # REST calls per robot per day, running whether or not
                # anything moves. With a one-minute validity window the
                # same coverage costs about sixty.
                #
                # `keep_alive_interval` stays the fallback for as long as
                # the robot has not said anything, and for robots that
                # never send the field. Pacing on a guessed expiry would
                # risk the stream lapsing mid-mission, and this project
                # has just spent a week on one silent stream.
                #
                # A RECONNECT CUTS THE WAIT SHORT, but not a backoff: a
                # failing or rate-limited ping is not asked again sooner
                # because the connection came back.
                if backoff is not None:
                    await asyncio.sleep(backoff)
                    reconnected.clear()
                else:
                    await _wait_for_next_ping(expiry.next_delay(keep_alive_interval))

        await self._mqtt.subscribe(topic, _on_livemap_message)
        generation = self._mqtt.generation
        keep_alive_task = asyncio.ensure_future(_keep_alive_loop())
        try:
            while True:
                # WATCH FOR THE DROP, NOT JUST FOR MESSAGES.
                #
                # This used to be a bare `await queue.get()`, and after
                # the first reconnect the live map was permanently dead: an
                # empty queue, and a keep-alive still reporting success
                # because the REST ping is a different transport entirely.
                # That is the shape @chairstacker reported -- every
                # live-map counter at zero mid-mission with no error
                # anywhere.
                #
                # THE SAME RESUME AS EVERY OTHER WATCHER since 0.5.0b1.
                # This used to subscribe again after a drop and let the
                # client reconnect lazily -- a second reconnect path next
                # to _watch_topic()'s, without its lock, its relogin or
                # its backoff, and one that also reconnected after
                # robot.disconnect(). A reconnect
                # restores this topic like every other persistent one.
                get_task = asyncio.ensure_future(queue.get())
                end_task = asyncio.ensure_future(self._mqtt.wait_for_disconnect(generation))
                done = await _first_of(get_task, end_task)

                if get_task not in done:
                    generation = await self._resume_after_end(
                        generation, topic, max_reconnect_backoff=60.0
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
            await self._mqtt.unsubscribe(topic, _on_livemap_message)
