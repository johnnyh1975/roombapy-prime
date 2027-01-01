"""Tests for verify_mission_timeline.py -- the new diagnostic script for
capturing whatever arrives on the mission-timeline topic(s) during a
real, actively-running mission (see the module's own docstring for the
full context: prompted by a live idle-vs-mid-mission DIFF of
get_state() -- two point-in-time snapshots compared, not a test of
watch_state()'s own persistent delta subscription, which has never
actually been run live during a mission; see watch_state()'s own
docstring for that correction)."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from roombapy_prime.mqtt_client import SubscriptionRejectedError
from roombapy_prime_tools.diagnostics import Report
from roombapy_prime_tools.verify_mission_timeline import (
    _add_topic_grouped_views,
    _build_watch_specs,
    _end_watches,
    _watch_one,
)


def _fake_robot() -> MagicMock:
    robot = MagicMock()
    robot.irbt_topic_prefix = "v011-irbthbu"
    robot.blid = "BLID123"
    return robot


def test_build_watch_specs_defaults_to_the_two_base_topics() -> None:
    robot = _fake_robot()

    specs = _build_watch_specs(robot, watch_wildcard=False, watch_shadow_delta=False)

    labels = [label for _factory, label in specs]
    # REVERSED (this session): rejected/report is now OFF by default --
    # it is an unconfirmed topic, and subscribing to it has been linked
    # to the "Unspecified error" disconnects seen in real field logs.
    assert labels == ["mission/timeline/report"]


def test_build_watch_specs_adds_irbt_wildcard_when_requested() -> None:
    robot = _fake_robot()

    specs = _build_watch_specs(robot, watch_wildcard=True, watch_shadow_delta=False)

    labels = [label for _factory, label in specs]
    assert "v011-irbthbu/things/BLID123/#" in labels


def test_build_watch_specs_adds_shadow_delta_when_requested() -> None:
    """NEW (this session, parallel reverse-engineering track) --
    watch_state() has existed for a while but was never run live during
    an active mission; this flag exists to actually test that now.
    SAFE by design: subscribes to exactly one specific,
    AWS-documented shadow topic, not a wildcard on the reserved "$aws/"
    namespace -- see _build_watch_specs()'s own docstring for why that
    distinction matters (a real field incident, not just theory)."""
    robot = _fake_robot()

    specs = _build_watch_specs(robot, watch_wildcard=False, watch_shadow_delta=True)

    factories = dict(specs)
    labels = list(factories.values())
    assert "$aws/things/{blid}/shadow/update/delta" in labels
    # The factory for this one is robot.watch_state itself (not a lambda
    # wrapper, unlike the wildcard ones) -- assert that specifically.
    matching = [f for f, label in specs if label == "$aws/things/{blid}/shadow/update/delta"]
    assert matching == [robot.watch_state]


def test_build_watch_specs_adds_rrtp_candidate_when_requested() -> None:
    """NEW (this session): the position/pose candidate topic found via
    decompilation of createRobotPositionTopic() -- see the module
    docstring for the full evidence trail. Uses watch_raw_topic() (a
    lambda wrapper), same pattern as the wildcard topic, not a
    dedicated PrimeRobot method yet -- this stays a diagnostic-script-
    only candidate until live-confirmed."""
    robot = _fake_robot()

    specs = _build_watch_specs(robot, watch_wildcard=False, watch_shadow_delta=False, watch_rrtp_candidate=True)

    labels = [label for _factory, label in specs]
    assert "v011-irbthbu/things/BLID123/mission/rrtp/report/update" in labels


def test_build_watch_specs_no_longer_accepts_watch_aws_tree() -> None:
    """REMOVED (this session, real field incident): a --watch-aws-tree
    flag briefly wildcard-subscribed to the entire reserved "$aws/"
    namespace. AWS's own documentation explicitly warns against this
    ("avoid wild card subscriptions to shadow topics... avoid
    subscribing to topic filters like $aws/things/thingName/shadow/#",
    and "unsupported publish or subscribe operations to reserved
    topics can result in a terminated connection"). A field tester hit
    exactly this: a hung run needing Ctrl+C, followed by a SEPARATE,
    later process failing all four named-shadow GETs with timeouts --
    consistent with a degraded/terminated connection, not just a local
    hang. This test asserts the parameter is gone, not just unused --
    a stray keyword argument should raise, not silently succeed."""
    robot = _fake_robot()

    with pytest.raises(TypeError):
        _build_watch_specs(robot, watch_wildcard=False, watch_shadow_delta=False, watch_aws_tree=True)


def test_build_watch_specs_remaining_flags_combine_without_interfering() -> None:
    robot = _fake_robot()

    specs = _build_watch_specs(robot, watch_wildcard=True, watch_shadow_delta=True)

    labels = [label for _factory, label in specs]
    # rejected/report no longer appears unless explicitly requested.
    assert labels == [
        "mission/timeline/report",
        "v011-irbthbu/things/BLID123/#",
        "$aws/things/{blid}/shadow/update/delta",
    ]


@pytest.mark.parametrize(
    "answer,expected",
    [("y", True), ("Y", True), ("yes", True), ("ja", True), ("j", True),
     ("n", False), ("", False), ("no", False), ("anything else", False)],
)
def test_confirm_only_accepts_explicit_affirmatives(answer, expected, monkeypatch) -> None:
    monkeypatch.setattr("builtins.input", lambda _prompt: answer)
    from roombapy_prime_tools._cli import confirm

    assert confirm("Proceed?") is expected


async def _fake_agen(payloads: list[dict], topic: str = "some/topic"):
    for p in payloads:
        response = MagicMock()
        response.topic = topic
        response.payload = p
        yield response


class _FakeAsyncGenWrapper:
    """Wraps an async generator function so .aclose() can be asserted
    on -- MagicMock's auto-generated attributes don't track async
    generator protocol calls the same way a real one does."""

    def __init__(self, payloads: list[dict], topic: str = "some/topic") -> None:
        self._gen = _fake_agen(payloads, topic)

        # An async function, so AsyncMock awaits it: a bound
        # `gen.aclose` as side_effect was called and its coroutine
        # returned unawaited ("never awaited", 0.9.6).
        async def _aclose() -> None:
            await self._gen.aclose()

        self.aclose = AsyncMock(side_effect=_aclose)

    def __aiter__(self):
        return self._gen.__aiter__()


@pytest.mark.asyncio
async def test_watch_one_captures_topic_and_payload_per_message() -> None:
    """BUG FOUND AND FIXED (this session): previously stored/printed
    only the static watch label, not response.topic (the actual
    concrete topic each message arrived on) -- invisible for a
    specific-topic watch (label == topic there), but for a wildcard
    watch this silently discarded exactly the information that would
    show which distinct topics were actually active. A live capture
    with 81 wildcard messages (chairstacker) surfaced this."""
    report = Report()
    raw_capture: dict = {}
    wrapper = _FakeAsyncGenWrapper(
        [{"phase": "run"}, {"phase": "charge"}], topic="prefix/things/BLID/pos_update"
    )

    await _watch_one(lambda: wrapper, "prefix/things/BLID/#", raw_capture, report)

    assert raw_capture["watch: prefix/things/BLID/#"] == [
        {"topic": "prefix/things/BLID/pos_update", "payload": {"phase": "run"}},
        {"topic": "prefix/things/BLID/pos_update", "payload": {"phase": "charge"}},
    ]
    wrapper.aclose.assert_awaited_once()
    entry = next(e for e in report.results if e.name == "Watch prefix/things/BLID/#")
    assert entry.status == "OK"
    assert "2 message(s)" in entry.detail


@pytest.mark.asyncio
async def test_watch_one_reports_clearly_when_nothing_arrives() -> None:
    """A null result is itself meaningful (see the module docstring) --
    must still report OK with a clear explanation, not look like a
    failure or go unreported."""
    report = Report()
    raw_capture: dict = {}
    wrapper = _FakeAsyncGenWrapper([])

    await _watch_one(lambda: wrapper, "mission/timeline/report", raw_capture, report)

    assert raw_capture["watch: mission/timeline/report"] == []
    entry = next(e for e in report.results if e.name == "Watch mission/timeline/report")
    assert entry.status == "OK"
    assert "no messages arrived" in entry.detail


@pytest.mark.asyncio
async def test_watch_one_closes_generator_on_cancellation() -> None:
    """The normal way a watch ends (the surrounding asyncio.wait_for()
    timeout in run() cancels the task) must still call .aclose() on
    the generator, and must not propagate CancelledError back out --
    it's expected, not a failure."""
    report = Report()
    raw_capture: dict = {}

    async def _never_ending():
        response = MagicMock()
        response.topic = "mission/timeline/report"
        response.payload = {"phase": "run"}
        yield response
        # Then just hangs -- simulates a live, ongoing subscription.
        await asyncio.Event().wait()

    wrapper = _FakeAsyncGenWrapper([])
    wrapper._gen = _never_ending()

    task = asyncio.ensure_future(
        _watch_one(lambda: wrapper, "mission/timeline/report", raw_capture, report)
    )
    await asyncio.sleep(0.05)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    wrapper.aclose.assert_awaited_once()


class TestAddTopicGroupedViews:
    """NEW (this session) -- the terminal output already groups a
    watch's messages by distinct topic (_watch_one()'s frequency
    summary); this closes the same gap for the saved --dump-config
    JSON, which stayed a flat list even after the response.topic fix."""

    def test_groups_watch_entries_by_topic_alongside_the_flat_list(self) -> None:
        redacted = {
            "watch: prefix/things/BLID/#": [
                {"topic": "a/pos_update", "payload": {"n": 1}},
                {"topic": "a/pos_update", "payload": {"n": 2}},
                {"topic": "a/map_update", "payload": {"n": 3}},
            ],
        }

        _add_topic_grouped_views(redacted)

        # Original flat list untouched -- arrival order preserved.
        assert redacted["watch: prefix/things/BLID/#"] == [
            {"topic": "a/pos_update", "payload": {"n": 1}},
            {"topic": "a/pos_update", "payload": {"n": 2}},
            {"topic": "a/map_update", "payload": {"n": 3}},
        ]
        # New grouped sibling view.
        assert redacted["watch: prefix/things/BLID/# (grouped by topic)"] == {
            "a/pos_update": [{"n": 1}, {"n": 2}],
            "a/map_update": [{"n": 3}],
        }

    def test_ignores_empty_watch_entries(self) -> None:
        redacted = {"watch: rejected/report": []}
        _add_topic_grouped_views(redacted)
        assert "watch: rejected/report (grouped by topic)" not in redacted

    def test_ignores_non_watch_keys(self) -> None:
        """Defensive -- shouldn't break if raw_capture ever gains a key
        that isn't shaped like a watch entry."""
        redacted = {"Discovery deployment object (for irbt_topic_prefix)": {"some": "dict"}}
        _add_topic_grouped_views(redacted)
        assert len(redacted) == 1


class TestTheEndOfTheWatches:
    @pytest.mark.asyncio
    async def test_a_failed_watch_is_reported_and_a_stopped_one_is_not(self, capsys):
        async def failing() -> None:
            raise SubscriptionRejectedError("refused")

        async def listening() -> None:
            await asyncio.Event().wait()

        tasks = [asyncio.create_task(listening()), asyncio.create_task(failing())]
        await asyncio.sleep(0)
        report = Report()

        await _end_watches(tasks, ["good/topic", "bad/topic"], report)

        assert [(r.name, r.status) for r in report.results] == [("Watch bad/topic", "FAILED")]
        assert "bad/topic" in capsys.readouterr().out


class _Connected:
    """Stands in for connected_robot()."""

    def __init__(self, robot, report):
        self._pair = (robot, report)

    def __call__(self, *_args, **_kwargs):
        return self

    async def __aenter__(self):
        return self._pair

    async def __aexit__(self, *_exc):
        return None


class TestARun:
    DURATION = 60.0

    async def _run(self, monkeypatch, start_mission: bool, agreed: bool = True, interrupted: bool = False):
        from roombapy_prime_tools import verify_mission_timeline as tool

        robot, report = _fake_robot(), Report()
        robot.deployment = {}
        robot.svc_deployment_id = "v011"
        robot.send_simple_command = AsyncMock()
        robot.disconnect = AsyncMock()
        robot.watch_mission_timeline = lambda: _FakeAsyncGenWrapper([{"phase": "run"}])
        monkeypatch.setattr(tool, "connected_robot", _Connected(robot, report))
        monkeypatch.setattr(tool, "yes", AsyncMock(return_value=agreed))
        real_sleep = asyncio.sleep

        async def sleep(seconds):
            if interrupted and seconds == self.DURATION:
                raise asyncio.CancelledError
            await real_sleep(0)

        monkeypatch.setattr(tool.asyncio, "sleep", sleep)
        await tool.run("u", "p", "US", "BLID123", self.DURATION, False, start_mission, False, 1.0)
        return [c.args[0] for c in robot.send_simple_command.await_args_list], report

    @pytest.mark.asyncio
    async def test_without_start_mission_nothing_is_sent(self, monkeypatch):
        sent, report = await self._run(monkeypatch, start_mission=False)
        assert sent == []
        assert ("Watch mission/timeline/report", "OK") in [(r.name, r.status) for r in report.results]

    @pytest.mark.asyncio
    async def test_a_mission_ends_with_stop_and_dock(self, monkeypatch):
        sent, _ = await self._run(monkeypatch, start_mission=True)
        assert sent == ["start", "stop", "dock"]

    @pytest.mark.asyncio
    async def test_ctrl_c_stops_the_robot_and_sends_it_home(self, monkeypatch):
        sent, report = await self._run(monkeypatch, start_mission=True, interrupted=True)
        assert sent == ["start", "stop", "dock"]
        assert "Watch mission/timeline/report" in [r.name for r in report.results]

    @pytest.mark.asyncio
    async def test_a_no_sends_nothing(self, monkeypatch):
        sent, _ = await self._run(monkeypatch, start_mission=True, agreed=False)
        assert sent == []


class TestRejectedReportIsOptedIn:
    """FIELD FINDING (DaRealGuGu, a24): every stage that got a PUBACK
    started a mission; every stage that didn't got nothing -- the
    payload never mattered. The log was full of "Unspecified error"
    disconnects, and this module's own header already warned that
    subscribing to an unconfirmed topic causes exactly that.

    watch_rejected_commands() is EXPLORATORY, never confirmed live, and
    across five real runs by three testers has produced zero messages.
    So it moved behind its own flag here too,"""

    def test_default_omits_the_unconfirmed_channel(self):
        from roombapy_prime_tools.verify_mission_timeline import _build_watch_specs

        robot = _fake_robot()

        specs = _build_watch_specs(robot, watch_wildcard=False, watch_shadow_delta=False)

        assert "rejected/report" not in [label for _factory, label in specs]

    def test_explicitly_requesting_it_adds_it_back(self):
        """The flag has to actually do something -- otherwise it's not a
        fix, just a quieter-looking bug."""
        from roombapy_prime_tools.verify_mission_timeline import _build_watch_specs

        robot = _fake_robot()

        specs = _build_watch_specs(
            robot, watch_wildcard=False, watch_shadow_delta=False, watch_rejected=True
        )

        assert "rejected/report" in [label for _factory, label in specs]


@pytest.mark.parametrize("given", ["nan", "inf", "-1", "soon"])
def test_a_time_that_never_ends_is_refused(given, monkeypatch, capsys):
    from roombapy_prime_tools import verify_mission_timeline as tool

    monkeypatch.setattr("sys.argv", ["tool", "--blid", "B", "--duration", given])
    with pytest.raises(SystemExit) as ended:
        tool.main()
    assert ended.value.code == 2 and "invalid seconds value" in capsys.readouterr().err
