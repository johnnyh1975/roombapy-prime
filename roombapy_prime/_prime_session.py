"""The connection of one Prime robot: opened when a call needs it, its token renewed,
its topics followed when a new login moves them."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from ._redact import mask_id
from ._tasks import first_of
from .auth import LoginResult
from .errors import RoombaError, ErrorReason, RobotNotReadyError, closed_error, copy_of
from .mqtt_client import ConnectionShare, PrimeMqttClient, RobotChannel, ShadowResponse

#: The name that callers set a level for.
_LOGGER = logging.getLogger("roombapy_prime.prime_robot")

Relogin = Callable[[], Awaitable[LoginResult]]


class PrimeSession:
    """`channel` is a connection somebody else opens, `open_channel` one to open at the
    first call. Without `relogin` the token is not renewed."""

    def __init__(
        self, blid: str, channel: PrimeMqttClient | RobotChannel | None,
        open_channel: Callable[[], RobotChannel] | None, relogin: Relogin | None, *,
        prefix: str | None, deployment: dict[str, Any], svc_deployment_id: str | None,
        is_closed: Callable[[], bool],
    ) -> None:
        self.blid = blid
        self._channel = channel
        self._open_channel = open_channel
        self._is_closed = is_closed
        self._connecting = asyncio.Lock()
        #: How often connecting has failed, and why the last time.
        self._failed_connects: tuple[int, RoombaError | None] = (0, None)
        #: Set when the home is closed.
        self.gone = asyncio.Event()
        #: Set when this connection still listens to the topics of an old prefix; the
        #: generation that does.
        self._topics_moved = asyncio.Event()
        self._moved_generation = 0
        # For a client without a share, such as a stand-in in a test.
        self._own_share = ConnectionShare()
        self.prefix = prefix
        self.prefix_changed = False
        self._prefix_callback: Callable[[], None] | None = None
        self.svc_deployment_id = svc_deployment_id
        self.deployment = deployment
        self.relogin = relogin
        if relogin is not None:
            async def observed_relogin() -> LoginResult:
                result = await relogin()
                self.check_prefix(result)
                return result

            self.relogin = observed_relogin
        self._refresh_task: asyncio.Task[None] | None = None

    @property
    def closed(self) -> bool:
        """Whether the home was closed."""
        return self._is_closed()

    @property
    def mqtt(self) -> PrimeMqttClient | RobotChannel:
        # Not before it is needed: an account whose login gave no token can still have
        # Classic robots.
        if self._channel is None:
            assert self._open_channel is not None  # invariant: one of the two is given
            self._channel = self._open_channel()
        return self._channel

    async def ready(self) -> PrimeMqttClient | RobotChannel:
        """The connection for a call; a robot of a home opens it now if need be."""
        if self._open_channel is None:
            return self.mqtt
        failed_before, _ = self._failed_connects
        async with self._connecting:
            if self.closed:
                raise closed_error("This home")
            failed, error = self._failed_connects
            if error is not None and failed != failed_before:
                # It failed while this call waited.
                raise copy_of(error)
            try:
                if self.mqtt.closed:
                    await self.connect(10.0)
                else:
                    # The connection may have been down for longer than its token lasts.
                    await self._renew_spent_token()
            except RoombaError as err:
                self._failed_connects = (failed + 1, copy_of(err))
                raise
            if self.closed:
                await self.disconnect()
                raise closed_error("This home")
            return self.mqtt

    async def close(self) -> None:
        self.gone.set()
        await self.disconnect()

    def require_prefix(self, caller: str) -> str:
        if self.prefix is None:
            raise RobotNotReadyError(
                f"{caller}() needs a topic prefix, and the login gave none for this "
                "robot. Log in again; a PrimeRobot built by hand takes it as "
                "irbt_topic_prefix."
            )
        return self.prefix

    def on_prefix_changed(self, callback: Callable[[], None] | None) -> None:
        if self._prefix_callback is callback:
            return
        self._prefix_callback = callback
        if self.prefix_changed:
            self._notify()

    def _notify(self) -> None:
        if self._prefix_callback is not None:
            try:
                self._prefix_callback()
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
        if self.prefix != self.deployment.get("irbtTopics"):
            return False
        # The same, when that one had the account's prefix.
        built_id = self.svc_deployment_id
        built_prefix = self.prefix or ""
        if isinstance(built_id, str) and built_id and built_prefix.startswith(f"{built_id}-"):
            return False
        # A prefix of another deployment may be wrong for this robot.
        return deployment_id is None or fallback.startswith(f"{deployment_id}-")

    def check_prefix(self, result: LoginResult) -> None:
        if not self.prefix and self._open_channel is not None:
            self.prefix = result.irbt_topic_prefix_for(self.blid)
        if self.prefix_changed or not self.prefix:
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
        if known_prefix == self.prefix:
            return
        if self._open_channel is not None:
            old = self.prefix
            self.prefix = known_prefix
            if old and known_prefix:
                self._move_topics(old, known_prefix)
            self.svc_deployment_id = deployment_id
            self.deployment = result.deployment or {}
            return
        self.prefix_changed = True
        _LOGGER.warning(
            "roombapy-prime: MQTT topic prefix changed for robot %s in a renewed "
            "login; rebuild the robot to use it",
            mask_id(self.blid),
        )
        self._notify()

    @property
    def share(self) -> ConnectionShare:
        """The connection's lock and record of drops, this robot's own for a client
        without one."""
        share = getattr(self.mqtt, "share", None)
        return share if isinstance(share, ConnectionShare) else self._own_share

    #: Pause after a failed renewal of the token.
    _REFRESH_RETRY_SECONDS = 60.0

    async def connect(self, timeout: float) -> None:
        await self._renew_spent_token()
        if self.closed:
            raise closed_error("This home")
        await self.mqtt.connect(timeout)
        # One loop however often connect() is called, and none for a client that
        # was closed meanwhile: it would log in every hour for nothing.
        if (
            self.relogin is not None
            and not self.mqtt.closed
            and (self._refresh_task is None or self._refresh_task.done())
        ):
            self._refresh_task = asyncio.ensure_future(self._refresh_loop())

    #: A token with less than this left is renewed before the connect.
    _TOKEN_TOO_OLD_SECONDS = 30.0

    async def _renew_spent_token(self) -> None:
        """Log in again when the token has expired or the cloud has refused it, and take the
        token of another login for a robot that this one does not name."""
        if self.relogin is None:
            return
        mqtt = self.mqtt
        if isinstance(mqtt, RobotChannel) and not mqtt.covered:
            async with self.share.lock:
                token = (await self.relogin()).token_for_blid(self.blid)
                if not mqtt.covered and mqtt.would_do(token):
                    await (mqtt.replace_token(token) if mqtt.connected else mqtt.use_token(token))
        if self.mqtt.connected:
            return
        remaining = self.mqtt._token.seconds_until_expiry()  # noqa: SLF001 - own transport
        expired = remaining is not None and remaining < self._TOKEN_TOO_OLD_SECONDS
        if expired or self.mqtt.token_refused:
            await self.mqtt.use_token((await self.relogin()).token_for_blid(self.blid))

    async def disconnect(self) -> None:
        if self._refresh_task is not None:
            self._refresh_task.cancel()
            await asyncio.wait({self._refresh_task})
            self._refresh_task = None
        if self._channel is not None:
            await self._channel.disconnect()

    async def _refresh_loop(self) -> None:
        """Renew the token shortly before it expires, for as long as the robot is
        connected, and reconnect when its topics have moved. A failed attempt is repeated
        after a pause."""
        while True:
            wait_seconds = self.mqtt.seconds_until_token_refresh_due()
            if wait_seconds is None and self._open_channel is None:
                return  # Nothing to wait for: no expiry, and its topics do not move.
            waits: list[asyncio.Future[Any]] = [asyncio.ensure_future(self._topics_moved.wait())]
            if wait_seconds is not None:
                waits.append(asyncio.ensure_future(asyncio.sleep(wait_seconds)))
            await first_of(*waits)
            assert self.relogin is not None  # invariant: only started if set
            if self.mqtt.closed:
                return
            try:
                # Robots on one connection wake for the same token, and a watcher may have
                # renewed it. Whoever comes second finds it fresh.
                async with self.share.lock:
                    # Another reconnect may have taken the watchers along.
                    moved = (self._topics_moved.is_set()
                             and self.mqtt.generation == self._moved_generation)
                    self._topics_moved.clear()
                    still_due = self.mqtt.seconds_until_token_refresh_due()
                    if not moved and still_due is None and self._open_channel is None:
                        return
                    if not moved and (still_due is None or still_due > 1.0):
                        continue
                    login_result = await self.relogin()
                    new_token = login_result.token_for_blid(self.blid)
                    await self.mqtt.replace_token(new_token)
                # Without this pause the loop would log in as fast as the server answers.
                if self.mqtt.seconds_until_token_refresh_due() == 0.0:
                    _LOGGER.warning(
                        "roombapy-prime: the new token for %s is due for refresh at "
                        "once -- is the system clock right? Next attempt in %.0fs",
                        mask_id(self.blid), self._REFRESH_RETRY_SECONDS,
                    )
                    await asyncio.sleep(self._REFRESH_RETRY_SECONDS)
            # Edge of a background task: whatever fails, the next try follows.
            except Exception as exc:  # noqa: BLE001
                # Expected now and then, so no traceback.
                reason = exc.reason if isinstance(exc, RoombaError) else None
                if isinstance(exc, TimeoutError) or reason is ErrorReason.TIMEOUT:
                    _LOGGER.warning(
                        "roombapy-prime: token refresh for %s timed out -- "
                        "retrying in %.0fs (the refresh runs %.0fs before "
                        "expiry, so there is room for this)",
                        mask_id(self.blid), self._REFRESH_RETRY_SECONDS,
                        self.mqtt.REFRESH_MARGIN_SECONDS,
                    )
                elif reason is not None:
                    _LOGGER.warning(
                        "roombapy-prime: the token for %s could not be renewed (%s) -- next "
                        "attempt in %.0fs",
                        mask_id(self.blid), exc, self._REFRESH_RETRY_SECONDS,
                    )
                else:
                    _LOGGER.exception(
                        "roombapy-prime: proactive token refresh failed for %s -- "
                        "next attempt in %.0fs",
                        mask_id(self.blid), self._REFRESH_RETRY_SECONDS,
                    )
                await asyncio.sleep(self._REFRESH_RETRY_SECONDS)

    def moved(self, topic: str, old: str | None) -> str:
        """The topic under the prefix of today. A robot of a home can have got another one
        with a new login."""
        new = self.prefix
        if new == old or not old or not new or not topic.startswith(f"{old}/"):
            return topic
        return new + topic[len(old):]

    async def subscribe(
        self, topic: str, prefix: str | None, on_message: Callable[[ShadowResponse], None]
    ) -> None:
        now = self.prefix
        await self.mqtt.subscribe(self.moved(topic, prefix), on_message)
        if now and self.prefix and now != self.prefix:
            self._move_topics(now, self.prefix)

    def _move_topics(self, old: str, new: str) -> None:
        """Take the running watchers to the topics of a new prefix. Before the reconnect:
        the cloud closes a connection that asks for a topic it does not allow."""
        if isinstance(self._channel, RobotChannel):
            self._channel.move_topics(old, new)
            # After a login that renewed no token nothing would reconnect.
            self._moved_generation = self._channel.generation
            self._topics_moved.set()
