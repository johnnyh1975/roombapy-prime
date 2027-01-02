"""What a watcher does when its connection has ended: repair it, or wait for the one who does."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime
from typing import Any

from ._prime_session import PrimeSession
from ._redact import redact_topic, redact_topics
from ._tasks import first_of
from .auth import AuthCredentialsError, AuthRateLimitedError
from .errors import RoombaError, closed_error

#: The name that callers set a level for.
_LOGGER = logging.getLogger("roombapy_prime.prime_robot")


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
        return time.monotonic() - self.start


class ConnectionRepair:
    """One watcher at a time repairs; the others of the same connection wait for it."""

    #: How often a watcher reconnects because a restored subscription was not
    #: confirmed. Some sessions never confirm and still deliver.
    _MAX_UNCONFIRMED_RETRIES = 2
    #: When the restored subscriptions are looked at again after a reconnect.
    _SUBACK_RECHECK_SECONDS = 1.0
    _FIRST_RECONNECT_BACKOFF = 1.0
    #: How long the repair may take before the watchers are told that nothing arrives. Most
    #: drops are over after one attempt.
    OUTAGE_AFTER_SECONDS = 5.0
    LOG_SIZE = 20

    def __init__(self, session: PrimeSession) -> None:
        self._session = session
        #: The last reconnects, see `PrimeRobot.reconnect_log`.
        self.log: list[dict[str, Any]] = []

    async def resume_after_end(
        self, generation: int, topic: str, max_reconnect_backoff: float
    ) -> int:
        """Return the connection to watch next, after `generation` has ended.
        Repairs it unless somebody else does.

        One watcher at a time: two would tear down each other's connection. After
        disconnect() it waits for connect()."""
        mqtt = self._session.mqtt
        timing = _ResumeTiming(time.monotonic())
        # A reconnect in progress finishes first; its result may do.
        await mqtt.wait_until_settled()
        reported = False
        reason: str | None = None
        last_failure: type[Exception] | None = None
        async with self._session.share.lock:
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
                    self._session.share.set_outage(None)
                    return current

                now_reason = mqtt.disconnect_reason or "unknown"
                reason = reason or now_reason
                reported = self._report_drop(current, now_reason, topic) or reported
                started = time.monotonic()
                try:
                    # A new login only when the token is due or was refused: with such a one
                    # every attempt would fail, and a login for each short drop would be slow.
                    relogin = self._session.relogin
                    if relogin is not None and (
                            mqtt.token_refused or mqtt.seconds_until_token_refresh_due() == 0.0):
                        login_result = await relogin()
                        timing.login += time.monotonic() - started
                        started = time.monotonic()
                        await mqtt.replace_token(login_result.token_for_blid(self._session.blid))
                    else:
                        await mqtt.reconnect(if_generation=current)
                    timing.connecting += time.monotonic() - started
                # Edge of a background task: whatever fails, the next try follows.
                except Exception as exc:  # noqa: BLE001
                    timing.connecting += time.monotonic() - started
                    if mqtt.closed:
                        break
                    timing.failed_attempts += 1
                    self._tell_outage(exc, timing)
                    # Once a minute for days says nothing new.
                    _LOGGER.log(
                        logging.WARNING if type(exc) is not last_failure else logging.DEBUG,
                        "roombapy-prime: MQTT reconnect attempt failed (%s) -- retrying in %.0fs",
                        exc, backoff,
                    )
                    last_failure = type(exc)
                    started = time.monotonic()
                    # Ends early when a read or a command has repaired it.
                    await first_of(
                        asyncio.ensure_future(mqtt.wait_for_state_change(backoff)),
                        asyncio.ensure_future(self._session.gone.wait()))
                    timing.backoff += time.monotonic() - started
                    backoff = min(backoff * 2, max_reconnect_backoff)
                    continue

                started = time.monotonic()
                await self._confirm_subscriptions(topic, backoff, max_reconnect_backoff)
                timing.subscriptions = time.monotonic() - started
                self._session.share.set_outage(None)
                if reported:
                    self._resumed(topic, timing, reason, rebuilt_by="this_watcher")
                return mqtt.generation

        await first_of(asyncio.ensure_future(mqtt.wait_until_open()),
                        asyncio.ensure_future(self._session.gone.wait()))
        if self._session.closed:
            raise closed_error("This home")
        return mqtt.generation

    def _tell_outage(self, error: Exception, timing: _ResumeTiming) -> None:
        """A refused login at once, for no later attempt will do; anything else when it
        lasts."""
        refused = isinstance(error, (AuthCredentialsError, AuthRateLimitedError))
        if isinstance(error, RoombaError) and (
                refused or timing.since_start() >= self.OUTAGE_AFTER_SECONDS):
            self._session.share.set_outage(error)

    def _report_drop(self, generation: int, reason: str, topic: str) -> bool:
        """Log the end of a connection, once for all watchers. Returns whether this
        call did."""
        share = self._session.share
        if generation <= share.drop_reported_generation:
            return False
        share.drop_reported_generation = generation
        _LOGGER.warning(
            "roombapy-prime: MQTT connection dropped (%s) while watching %s -- reconnecting",
            reason, redact_topic(topic),
        )
        # A single drop is normal. Several in five minutes point to another program
        # with the same client id.
        now = time.monotonic()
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

    async def _confirm_subscriptions(
        self, topic: str, backoff: float, max_reconnect_backoff: float
    ) -> None:
        """Check that the restored subscriptions were confirmed. If not, reconnect,
        at most _MAX_UNCONFIRMED_RETRIES times, then carry on: a session that
        delivers without confirming must not be torn down for ever."""
        mqtt = self._session.mqtt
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
        self.log.append({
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
        del self.log[: -self.LOG_SIZE]
