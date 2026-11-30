"""Cross-script tests for the safety gates in every main().

These were the least-covered lines in the whole tools package (20-25%
on several scripts) -- and they are the lines that decide whether a
command touches a real robot. A mistake here does not raise; it quietly
runs the wrong action, or asks for a password before discovering the
command was invalid all along.

That last one is not hypothetical: a field tester was prompted for
their iRobot credentials by a command that then told them a required
flag was missing. The ordering these tests pin down -- validate
everything, ask for credentials only once we know we are going to act
-- exists because of that report.

Parametrised across scripts on purpose: each was copied from the last,
so a gap in one is usually a gap in several.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from roombapy_prime_tools.diagnostics import Report

# (module name, no-action argv, action-without-gate argv, the gate flag)
_SCRIPTS = [
    (
        "verify_schedule_write",
        ["--blid", "B"],
        # --update-unchanged takes the household id as its value here,
        # unlike the same-named flag in verify_virtual_wall_write. Worth
        # noting: two scripts, one flag name, two different shapes.
        ["--blid", "B", "--update-unchanged", "HOUSEHOLD"],
        "--i-understand-this-changes-a-real-schedule",
    ),
    (
        "verify_virtual_wall_write",
        ["--blid", "B"],
        ["--blid", "B", "--update-unchanged", "--p2map-id", "M", "--p2mapv-id", "V"],
        "--i-understand-this-changes-real-map-zones",
    ),
    (
        "verify_favorite_write",
        ["--blid", "B"],
        ["--blid", "B", "--create-and-delete-test"],
        "--i-understand-this-changes-a-real-favorite",
    ),
    (
        "verify_settings_write",
        ["--blid", "B"],
        ["--blid", "B", "--toggle", "child_lock"],
        "--i-understand-this-changes-a-real-setting",
    ),
    (
        "verify_classic_cloud",
        ["--blid", "B"],
        ["--blid", "B", "--reset-part-with-prime-body", "35"],
        "--i-understand-this-resets-a-real-part-counter",
    ),
]


def _module(name):
    import importlib

    return importlib.import_module(f"roombapy_prime_tools.{name}")


@pytest.mark.parametrize("name,no_action,_action,_gate", _SCRIPTS, ids=[s[0] for s in _SCRIPTS])
def test_no_action_does_nothing_and_never_asks_for_credentials(name, no_action, _action, _gate):
    module = _module(name)

    with patch("sys.argv", [name, *no_action]), \
         patch.object(module, "resolve_credentials",
                      side_effect=AssertionError("must not ask for credentials")), \
         patch("asyncio.run", side_effect=AssertionError("must not run anything")):
        module.main()


@pytest.mark.parametrize("name,_no_action,action,_gate", _SCRIPTS, ids=[s[0] for s in _SCRIPTS])
def test_missing_gate_flag_aborts_before_asking_for_credentials(name, _no_action, action, _gate):
    """THE ordering that matters: a tester must learn the flag is
    missing BEFORE typing their password, not after."""
    module = _module(name)

    with patch("sys.argv", [name, *action]), \
         patch.object(module, "resolve_credentials",
                      side_effect=AssertionError("asked for credentials before validating")), \
         patch("asyncio.run", side_effect=AssertionError("must not run anything")), \
         pytest.raises(SystemExit) as exc:
        module.main()

    assert exc.value.code == 1


@pytest.mark.parametrize("name,_no_action,action,gate", _SCRIPTS, ids=[s[0] for s in _SCRIPTS])
def test_with_the_gate_flag_it_actually_dispatches(name, _no_action, action, gate):
    """The mirror image: with everything supplied, something must
    genuinely run -- otherwise a passing gate test could just be a
    script that never does anything at all."""
    module = _module(name)
    ran: list = []

    with patch("sys.argv", [name, *action, gate]), \
         patch.object(module, "resolve_credentials", return_value=("u", "p")), \
         patch.object(module, "run_script",
                      side_effect=lambda coro: ran.append(coro) or coro.close() or 0), \
         pytest.raises(SystemExit) as exc:
        module.main()

    # main() now exits with run_script()'s return code, which is correct
    # CLI behaviour -- a successful dispatch means exit 0.
    assert exc.value.code == 0

    assert len(ran) == 1


@pytest.mark.parametrize("name,_no_action,_action,_gate", _SCRIPTS, ids=[s[0] for s in _SCRIPTS])
def test_missing_blid_aborts(name, _no_action, _action, _gate):
    module = _module(name)

    with patch("sys.argv", [name]), \
         patch.dict("os.environ", {}, clear=True), \
         patch.object(module, "resolve_credentials",
                      side_effect=AssertionError("must not ask for credentials")), \
         pytest.raises(SystemExit) as exc:
        module.main()

    assert exc.value.code == 1


def _fake_run(collected: list):
    """Stands in for run_and_keep(): records the coroutine, closes it so
    Python does not warn about it never being awaited, and returns exit
    code 0 with the (report, capture) pair main() unpacks. A MagicMock
    will not do -- main() unpacks the report's summary() into three
    values.

    Until 0.7.0 this stood in for run_script() and its pair went straight
    into sys.exit(), which raised SystemExit -- the very exit the test
    expected. That is how four scripts lost their output files unseen."""
    def _runner(coro):
        collected.append(coro)
        coro.close()
        return 0, (Report(), {})
    return _runner


class TestMapEditAndTimelineGates:
    """The two remaining scripts' main() gates, which differ enough in
    shape not to fit the parametrised table above.

    verify_map_edit is unconditional -- it ALWAYS edits a map when it
    runs, so the gate applies to the whole script rather than to one
    action. verify_mission_timeline is the opposite: it is read-only
    unless --start-mission is passed, so its gate is conditional, and
    demanding the flag for a plain watch run would be pointless
    friction for the safest thing the script does.
    """

    def _module(self, name):
        import importlib

        return importlib.import_module(f"roombapy_prime_tools.{name}")

    def test_map_edit_without_its_flag_aborts_before_credentials(self):
        module = self._module("verify_map_edit")

        with patch("sys.argv", ["verify_map_edit", "--blid", "B"]), \
             patch.object(module, "resolve_credentials",
                          side_effect=AssertionError("asked before validating")), \
             patch.object(module, "run_and_keep", side_effect=AssertionError("must not run")), \
             pytest.raises(SystemExit) as exc:
            module.main()

        assert exc.value.code == 1

    def test_map_edit_with_the_flag_but_declined_prompt_runs_nothing(self):
        """A second gate after the flag: the flag says "I understand",
        the prompt says "do it now". Both are required."""
        module = self._module("verify_map_edit")

        with patch("sys.argv", ["verify_map_edit", "--blid", "B",
                                "--i-understand-this-will-edit-my-map"]), \
             patch.object(module, "resolve_credentials", return_value=("u", "p")), \
             patch.object(module, "confirm", return_value=False), \
             patch.object(module, "run_and_keep", side_effect=AssertionError("must not run")), \
             pytest.raises(SystemExit) as exc:
            module.main()

        assert exc.value.code == 0, "declining is a clean stop, not an error"

    def test_timeline_watching_needs_no_movement_flag(self):
        """The read-only path must stay frictionless -- it is the one
        we most want testers to reach for."""
        module = self._module("verify_mission_timeline")
        ran: list = []

        with patch("sys.argv", ["verify_mission_timeline", "--blid", "B", "--duration", "1"]), \
             patch.object(module, "resolve_credentials", return_value=("u", "p")), \
             patch.object(module, "run_and_keep", side_effect=_fake_run(ran)):
            module.main()  # a successful run ends normally, after its output

        assert len(ran) == 1

    def test_timeline_start_mission_without_the_flag_aborts(self):
        module = self._module("verify_mission_timeline")

        with patch("sys.argv", ["verify_mission_timeline", "--blid", "B", "--start-mission"]), \
             patch.object(module, "resolve_credentials",
                          side_effect=AssertionError("asked before validating")), \
             patch.object(module, "run_and_keep", side_effect=AssertionError("must not run")), \
             pytest.raises(SystemExit) as exc:
            module.main()

        assert exc.value.code == 1


class TestRunScriptFramesFailuresLegibly:
    """A field tester saw all five settings print correctly, saw the
    final report print correctly, and then got a raw traceback because
    an optional cross-check afterwards timed out. He read it right
    ("stage 0 shows properly the current state") -- but that is asking
    a lot: the output looked like total failure and was a complete
    success followed by an unrelated hiccup.

    The traceback stays, because it is what makes a report actionable.
    What was wrong was presenting it unframed, with nothing telling the
    tester whether the part they came for had worked."""

    async def _fails(self):
        raise RuntimeError("something timed out")

    async def _succeeds(self):
        return None

    def test_success_returns_zero(self):
        from roombapy_prime_tools._cli import run_script

        assert run_script(self._succeeds()) == 0

    def test_failure_returns_one_rather_than_propagating(self):
        from roombapy_prime_tools._cli import run_script

        assert run_script(self._fails()) == 1

    def test_the_banner_says_earlier_output_still_counts(self, capsys):
        from roombapy_prime_tools._cli import run_script

        run_script(self._fails())

        out = capsys.readouterr()
        combined = out.out + out.err
        assert "THE RUN ENDED WITH AN ERROR" in combined
        assert "still counts" in combined
        assert "WHOLE output" in combined, "must ask for everything, not just the traceback"

    def test_the_traceback_is_kept(self, capsys):
        """Removing it would make reports unactionable -- the framing is
        the fix, not suppression."""
        from roombapy_prime_tools._cli import run_script

        run_script(self._fails())

        combined = capsys.readouterr()
        assert "something timed out" in combined.out + combined.err

    def test_a_keyboard_interrupt_is_not_treated_as_a_crash(self):
        """Stopping a watch early is normal and expected -- the scripts
        even tell people to do it."""
        from roombapy_prime_tools._cli import run_script

        async def interrupted():
            raise KeyboardInterrupt

        assert run_script(interrupted()) == 130

    def test_run_and_keep_hands_back_the_result(self):
        """What the run returned is what main() writes to --output and
        --dump-config; run_script() drops it."""
        from roombapy_prime_tools._cli import run_and_keep

        async def returns():
            return "report", {"capture": 1}

        assert run_and_keep(returns()) == (0, ("report", {"capture": 1}))

    def test_run_and_keep_has_no_result_after_a_failure_or_interrupt(self):
        from roombapy_prime_tools._cli import run_and_keep

        async def interrupted():
            raise KeyboardInterrupt

        assert run_and_keep(self._fails()) == (1, None)
        assert run_and_keep(interrupted()) == (130, None)
