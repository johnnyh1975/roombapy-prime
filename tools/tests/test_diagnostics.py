"""Tests for the testable parts of diagnostics.py -- the Report class
and helper functions, WITHOUT real network calls. The actual live
validation script by its nature can't be tested in a CI environment
without a real Prime account -- that's the whole point of the script.
These tests only ensure that the reporting logic and the best-effort
helper functions themselves are correct."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from roombapy_prime.auth import CloudCredentials, LoginResult, RobotLoginEntry
from .fake_robot import FakeRobot
from roombapy_prime_tools import diagnostics
from roombapy_prime_tools.diagnostics import Report, _extract_first_id, _report_device_info


def test_report_add_and_summary() -> None:
    report = Report()
    report.add("Check A", "OK")
    report.add("Check B", "FAILED", "irgendein Fehler")
    report.add("Check C", "SKIPPED", "kein Grund vorhanden")

    ok, failed, skipped = report.summary()
    assert (ok, failed, skipped) == (1, 1, 1)


def test_report_to_markdown_contains_all_entries() -> None:
    report = Report()
    report.add("Login", "OK")
    report.add("Kartenbearbeitung", "SKIPPED", "wird nie automatisch ausgefuehrt")

    markdown = report.to_markdown()

    assert "Login" in markdown
    assert "Kartenbearbeitung" in markdown
    assert "wird nie automatisch ausgefuehrt" in markdown
    assert "1 OK, 0 failed, 1 skipped" in markdown


def test_extract_first_id_flat_dict() -> None:
    assert _extract_first_id({"householdId": "hh1"}, ["householdId", "id"]) == "hh1"


def test_extract_first_id_nested_dict() -> None:
    data = {"households": [{"id": "hh1", "name": "Home"}]}
    assert _extract_first_id(data, ["householdId", "id"]) == "hh1"


def test_extract_first_id_not_found_returns_none() -> None:
    assert _extract_first_id({"foo": "bar"}, ["householdId", "id"]) is None


def test_extract_first_id_prefers_first_matching_key() -> None:
    assert _extract_first_id({"householdId": "hh1", "id": "other"}, ["householdId", "id"]) == "hh1"


def test_report_redact_replaces_secret_in_detail() -> None:
    from roombapy_prime_tools.diagnostics import Report

    report = Report()
    report.add("Login", "FAILED", "AuthError: bad credentials for geheim@example.com")
    report.redact("geheim@example.com", "supersecretpw")

    assert "geheim@example.com" not in report.results[0].detail
    assert "[REDACTED]" in report.results[0].detail


def test_report_redact_ignores_empty_secrets() -> None:
    from roombapy_prime_tools.diagnostics import Report

    report = Report()
    report.add("Login", "OK")
    report.redact("", None)  # type: ignore[arg-type]

    assert report.results[0].detail == ""


def test_report_redact_multiple_secrets() -> None:
    from roombapy_prime_tools.diagnostics import Report

    report = Report()
    report.add("X", "FAILED", "user=alice pass=hunter2")
    report.redact("alice", "hunter2")

    assert "alice" not in report.results[0].detail
    assert "hunter2" not in report.results[0].detail


def test_summary_counts_the_short_status_forms() -> None:
    """The markers accept "FAIL" and "SKIP"; the count must too, or a
    failed check prints "0 failed" and validate exits with success."""
    report = Report()
    report.add("a", "FAIL")
    report.add("b", "SKIP")
    report.add("c", "FAILED")
    report.add("d", "OK")

    assert report.summary() == (1, 2, 1)


def test_device_info_falls_back_to_the_top_level_and_shows_digicap() -> None:
    """A shadow without `state.reported` still names its fields from the
    top level; digiCap is printed with its contents."""
    from types import SimpleNamespace

    report = Report()
    _report_device_info(report, SimpleNamespace(payload={"sku": "Y351020"}))
    _report_device_info(report, SimpleNamespace(
        payload={"state": {"reported": {"digiCap": {"sanitize": 1}}}}
    ))
    _report_device_info(report, None)

    assert "'sku': 'Y351020'" in report.results[0].detail
    assert "digiCap: {'sanitize': 1}" in report.results[1].detail
    assert len(report.results) == 2


def test_build_issue_url_contains_encoded_summary() -> None:
    from roombapy_prime_tools.diagnostics import Report, build_issue_url

    report = Report()
    report.add("Login", "OK")
    report.add("Favoriten abrufen", "FAILED", "HTTP 500")

    url = build_issue_url(report, repo="someowner/somerepo")

    assert url.startswith("https://github.com/someowner/somerepo/issues/new?")
    assert "title=" in url
    assert "body=" in url
    # URL-encoded, so raw text won't appear, but the encoded form of a
    # distinctive substring should
    from urllib.parse import quote

    assert quote("Favoriten abrufen") in url


def test_to_markdown_includes_version_and_platform_info() -> None:
    from roombapy_prime_tools.diagnostics import Report

    report = Report()
    report.add("Login", "OK")

    markdown = report.to_markdown()

    assert "roombapy-prime" in markdown
    assert "Python" in markdown


def test_report_device_info_extracts_known_candidates() -> None:
    """UPDATED (session 25) -- now uses the real nesting confirmed via
    live data (chairstacker), payload["state"]["reported"], no longer
    the original (wrong) top-level assumption."""
    from roombapy_prime_tools.diagnostics import Report, _report_device_info
    from roombapy_prime.mqtt_client import ShadowResponse

    report = Report()
    state = ShadowResponse(
        topic="t",
        payload={"state": {"reported": {"sku": "G185020", "soldAsSku": "G185020", "extraField": "x"}}},
    )
    _report_device_info(report, state)

    assert len(report.results) == 1
    assert report.results[0].status == "OK"
    assert "'sku': 'G185020'" in report.results[0].detail
    assert "extraField" in report.results[0].detail  # state.reported-Schluesselliste enthaelt auch Unbekanntes


def test_report_device_info_handles_no_state() -> None:
    from roombapy_prime_tools.diagnostics import Report, _report_device_info

    report = Report()
    _report_device_info(report, None)

    assert len(report.results) == 0


def test_report_device_info_handles_no_known_candidates() -> None:
    from roombapy_prime_tools.diagnostics import Report, _report_device_info
    from roombapy_prime.mqtt_client import ShadowResponse

    report = Report()
    state = ShadowResponse(topic="t", payload={"state": {"reported": {"somethingElse": 1}}})
    _report_device_info(report, state)

    assert "none of the suspected candidate fields" in report.results[0].detail
    assert "somethingElse" in report.results[0].detail


def test_report_device_info_handles_missing_state_key_gracefully() -> None:
    """Verteidigung falls payload kein 'state'-Feld hat (z.B. eine ganz
    andere Antwortform) -- darf nicht abstuerzen."""
    from roombapy_prime_tools.diagnostics import Report, _report_device_info
    from roombapy_prime.mqtt_client import ShadowResponse

    report = Report()
    state = ShadowResponse(topic="t", payload={"somethingUnexpected": True})
    _report_device_info(report, state)

    assert len(report.results) == 1
    assert "none of the suspected candidate fields" in report.results[0].detail


def test_report_tier_inference_smart_when_settings_succeeded() -> None:
    from roombapy_prime_tools.diagnostics import Report, _report_tier_inference
    from roombapy_prime.mqtt_client import ShadowResponse

    report = Report()
    _report_tier_inference(report, ShadowResponse(topic="t", payload={}))

    assert "SMART" in report.results[0].detail


def test_report_tier_inference_ephemeral_when_settings_failed() -> None:
    from roombapy_prime_tools.diagnostics import Report, _report_tier_inference

    report = Report()
    _report_tier_inference(report, None)

    assert "EPHEMERAL" in report.results[0].detail


@pytest.mark.asyncio
async def test_check_candidate_shadows_queries_each_by_name() -> None:
    """With the unnamed one and `rw-settings`, which are read before it, all nine."""
    from unittest.mock import AsyncMock, MagicMock

    from roombapy_prime_tools.diagnostics import Report, _check_candidate_shadows
    from roombapy_prime.mqtt_client import ShadowResponse

    robot = MagicMock()
    robot.get_named_shadow = AsyncMock(
        side_effect=lambda name: ShadowResponse(topic="t", payload={"name": name})
    )
    report = Report()
    raw_capture: dict = {}

    await _check_candidate_shadows(report, robot, raw_capture)

    called_names = [call.args[0] for call in robot.get_named_shadow.await_args_list]
    # `na-irbtfeatures` IS A GUESS BEING TESTED IN THE FIELD.
    #
    # It appears in samm-git/irobot-explore's reconstruction of app
    # 1.6.0 and nowhere in 3.0.0 -- but "not in the app" is not "does
    # not exist", and a shadow `get` either answers or does not. Twelve
    # testers settle it as a side effect of a run they were doing
    # anyway.
    #
    # If it comes back empty on every robot, remove it here and there.
    assert called_names == [
        "rw-constatus",
        "rw-schedule",
        "rw-software",
        "ro-currentstate",
        "ro-stats",
        "ro-services",
        "ro-configinfo",
        "na-irbtfeatures",
    ]
    assert all(entry.status == "OK" for entry in report.results)
    assert raw_capture['Fetching named shadow "ro-currentstate" (get_named_shadow)'].payload == {
        "name": "ro-currentstate"
    }


@pytest.mark.asyncio
async def test_check_candidate_shadows_reports_failure_without_crashing() -> None:
    """A candidate shadow timing out (plausible -- these have never been
    queried before, might not even exist as a real name) must not abort
    the other checks."""
    from unittest.mock import AsyncMock, MagicMock

    from roombapy_prime_tools.diagnostics import Report, _check_candidate_shadows

    robot = MagicMock()

    async def _flaky(name: str):
        if name == "ro-stats":
            raise TimeoutError("no response")
        return MagicMock(payload={"name": name})

    robot.get_named_shadow = AsyncMock(side_effect=_flaky)
    report = Report()
    raw_capture: dict = {}

    await _check_candidate_shadows(report, robot, raw_capture)

    statuses = {entry.name: entry.status for entry in report.results}
    assert statuses['Fetching named shadow "ro-currentstate" (get_named_shadow)'] == "OK"
    assert statuses['Fetching named shadow "ro-stats" (get_named_shadow)'] == "FAILED"
    assert statuses['Fetching named shadow "ro-services" (get_named_shadow)'] == "OK"
    assert statuses['Fetching named shadow "ro-configinfo" (get_named_shadow)'] == "OK"


class _FakeRobotForTopicPrefix:
    def __init__(self, irbt_topic_prefix: str | None, deployment: dict | None = None) -> None:
        self.irbt_topic_prefix = irbt_topic_prefix
        self.deployment = deployment or {}


def test_report_topic_prefix_status_ok_when_found() -> None:
    from roombapy_prime_tools.diagnostics import Report, _report_topic_prefix_status

    report = Report()
    robot = _FakeRobotForTopicPrefix("v011-irbthbu")
    _report_topic_prefix_status(report, robot)

    assert report.results[0].status == "OK"
    assert "v011-irbthbu" in report.results[0].detail


@pytest.mark.parametrize(
    ("robot_depl", "status"),
    [("v011", "OK"), ("v007", "FAILED"), (None, "SKIPPED")],
)
def test_the_robots_deployment_is_reported_next_to_the_prefix(robot_depl, status) -> None:
    """0.8.3, @ecovictor75: robot on v011, commands under v007-irbthbu,
    nothing in any report. Now the second line says so."""
    from roombapy_prime_tools.diagnostics import Report, _report_topic_prefix_status

    report = Report()
    robot = _FakeRobotForTopicPrefix("v011-irbthbu")
    robot.svc_deployment_id = robot_depl
    _report_topic_prefix_status(report, robot)

    line = report.results[1]
    assert line.name == "robot deployment (svcDeplId)"
    assert line.status == status


def test_report_topic_prefix_status_reports_actual_deployment_keys_when_missing() -> None:
    """NEW (session 41) -- regression test against the bug a live test
    found: the guessed keys don't match reality for this account. Must
    report the ACTUAL deployment keys, not silently fail with no
    actionable information."""
    from roombapy_prime_tools.diagnostics import Report, _report_topic_prefix_status

    report = Report()
    robot = _FakeRobotForTopicPrefix(None, deployment={"httpBase": "x", "mqtt": "y", "someOtherKey": "z"})
    _report_topic_prefix_status(report, robot)

    assert report.results[0].status == "FAILED"
    assert "httpBase" in report.results[0].detail
    assert "someOtherKey" in report.results[0].detail
    # values must NOT leak, only structure/types (same rule as _shallow_summary elsewhere)
    assert "\"x\"" not in report.results[0].detail
    assert "'x'" not in report.results[0].detail


def test_report_topic_prefix_status_handles_empty_deployment() -> None:
    from roombapy_prime_tools.diagnostics import Report, _report_topic_prefix_status

    report = Report()
    robot = _FakeRobotForTopicPrefix(None, deployment={})
    _report_topic_prefix_status(report, robot)

    assert report.results[0].status == "FAILED"
    assert "empty" in report.results[0].detail


def test_shallow_summary_dict_shows_keys_and_types() -> None:
    from roombapy_prime_tools.diagnostics import _shallow_summary

    result = _shallow_summary({"foo": "bar", "count": 5})
    assert result == {"foo": "str", "count": "int"}


def test_shallow_summary_list_shows_length_and_first_element() -> None:
    from roombapy_prime_tools.diagnostics import _shallow_summary

    result = _shallow_summary([{"id": "a1"}, {"id": "a2"}])
    assert result == "list[2] first element: {'id': '...'}"


def test_shallow_summary_empty_list() -> None:
    from roombapy_prime_tools.diagnostics import _shallow_summary

    assert _shallow_summary([]) == "[] (empty list)"


def test_shallow_summary_never_leaks_actual_values() -> None:
    """Security-relevant: must never show the actual value, only the
    type -- protection against accidentally leaking sensitive data in
    a shared report."""
    from roombapy_prime_tools.diagnostics import _shallow_summary

    result = _shallow_summary({"address": "123 Secret Street", "email": "user@example.com"})
    assert "123 Secret Street" not in str(result)
    assert "user@example.com" not in str(result)


def test_shallow_summary_safe_for_geojson_geometry() -> None:
    """NEW (session 45) -- dedicated regression test for the new
    reliance this project places on _shallow_summary(): capturing a
    type-only structure summary of an ENTIRE map bundle (session 45's
    diagnostics.py change) rests on this function never leaking actual
    coordinate values for realistic GeoJSON-shaped geometry, not just
    the simple flat dicts the pre-existing leak test covers. A floor
    plan's actual coordinates are exactly the kind of thing this
    project has repeatedly said is more personal than most other data
    it captures -- this test exists so that property is verified
    directly against a realistic shape, not just assumed to generalize
    from the simpler existing test."""
    from roombapy_prime_tools.diagnostics import _shallow_summary

    realistic_room_with_geometry = {
        "room_id": "abc123",
        "name": "Living Room",
        "geometry": {
            "type": "Polygon",
            "coordinates": [[[3.14159, 2.71828], [1.41421, 1.73205], [2.23606, 1.61803]]],
        },
    }

    result = _shallow_summary(realistic_room_with_geometry)
    result_str = str(result)

    for coordinate in ("3.14159", "2.71828", "1.41421", "1.73205", "2.23606", "1.61803"):
        assert coordinate not in result_str
    # field names themselves are fine to show -- only their VALUES must never appear
    assert "geometry" in result_str


# =========================================================================
# Raw capture + redaction for --dump-config (session 24)
# =========================================================================


@pytest.mark.asyncio
async def test_try_captures_raw_result_when_capture_dict_given() -> None:
    from roombapy_prime_tools.diagnostics import Report, _try

    report = Report()
    capture: dict = {}

    async def fake_call():
        return {"foo": "bar"}

    result = await _try(report, "Test-Check", fake_call(), capture=capture)

    assert result == {"foo": "bar"}
    assert capture == {"Test-Check": {"foo": "bar"}}
    assert report.results[0].status == "OK"


@pytest.mark.asyncio
async def test_try_does_not_capture_on_failure() -> None:
    from roombapy_prime_tools.diagnostics import Report, _try

    report = Report()
    capture: dict = {}

    async def failing_call():
        raise ValueError("boom")

    await _try(report, "Test-Check", failing_call(), capture=capture)

    assert capture == {}
    assert report.results[0].status == "FAILED"


@pytest.mark.asyncio
async def test_try_without_capture_param_behaves_as_before() -> None:
    """Abwaertskompatibilitaet: capture ist optional, Standardverhalten
    unveraendert."""
    from roombapy_prime_tools.diagnostics import Report, _try

    report = Report()

    async def fake_call():
        return {"foo": "bar"}

    result = await _try(report, "Test-Check", fake_call())
    assert result == {"foo": "bar"}


def test_redact_raw_capture_masks_sensitive_keys() -> None:
    from roombapy_prime_tools.diagnostics import _redact_raw_capture

    data = {"address": "123 Main St", "latitude": 52.5, "batteryLevel": 80}
    result = _redact_raw_capture(data, [])

    assert result["address"] == "[REDACTED]"
    assert result["latitude"] == "[REDACTED]"
    assert result["batteryLevel"] == 80  # nicht sensibel, bleibt sichtbar


def test_redact_raw_capture_masks_password_hash() -> None:
    """NEW (this session): a real gap found by verifying this
    function's own coverage against ro-configinfo's actual field name
    -- "passwordHash" did NOT match the exact-match "password" entry
    ("passwordhash" != "password" after lowercasing). Fixed by adding
    it as its own entry rather than switching to substring matching."""
    from roombapy_prime_tools.diagnostics import _redact_raw_capture

    data = {"passwordHash": "abc123def456", "hwPartsRev": "rev3"}
    result = _redact_raw_capture(data, [])

    assert result["passwordHash"] == "[REDACTED]"
    assert result["hwPartsRev"] == "rev3"  # nicht sensibel, bleibt sichtbar


def test_redact_raw_capture_masks_credential_field_names() -> None:
    """NEW (session 54, security hardening) -- regression test for a
    latent gap found during a security review: ConnectionToken's
    iot_token/iot_signature and RobotLoginEntry's user_cert weren't
    covered by the key-based redaction, only the AWS Cognito
    credential field names were. No current raw_capture call site
    actually captures these objects, but this function's whole purpose
    is to be a general-purpose safety net, not just cover the specific
    fields anyone happened to test against."""
    from roombapy_prime_tools.diagnostics import _redact_raw_capture

    data = {
        "iot_token": "super-secret-mqtt-token",
        "iot_signature": "super-secret-signature",
        "user_cert": "-----BEGIN CERTIFICATE-----FAKE-----",
        "cognitoId": "eu-west-1:00000000-0000-0000-0000-000000000000",
        "sku": "i7",  # not sensitive, should remain visible
    }
    result = _redact_raw_capture(data, [])

    assert result["iot_token"] == "[REDACTED]"
    assert result["iot_signature"] == "[REDACTED]"
    assert result["user_cert"] == "[REDACTED]"
    assert result["cognitoId"] == "[REDACTED]"
    assert result["sku"] == "i7"


def test_redact_raw_capture_replaces_literal_secrets_in_strings() -> None:
    from roombapy_prime_tools.diagnostics import _redact_raw_capture

    data = {"someField": "value containing secretuser123"}
    result = _redact_raw_capture(data, ["secretuser123"])

    assert "secretuser123" not in result["someField"]
    assert "[REDACTED]" in result["someField"]


def test_redact_raw_capture_handles_nested_lists_and_dicts() -> None:
    from roombapy_prime_tools.diagnostics import _redact_raw_capture

    data = {"items": [{"ssid": "MyWifiNetwork", "name": "Living Room"}]}
    result = _redact_raw_capture(data, [])

    assert result["items"][0]["ssid"] == "[REDACTED]"
    assert result["items"][0]["name"] == "Living Room"


def test_redact_aws_url_secrets_strips_signature_and_token_but_keeps_path() -> None:
    """NEW (this session) -- prompted directly by a real leak: more than
    one tester pasted raw terminal output containing full presigned S3
    URLs with these query parameters completely intact. The base
    path/host must survive (useful for reverse engineering), only the
    actual secret-bearing query parameters get stripped."""
    from roombapy_prime_tools.diagnostics import redact_aws_url_secrets

    url = (
        "https://s3.amazonaws.com/elpasodata018-pmaptransferbucket-1pckk9n2mafep/"
        "p2maps/v011/dload_livemap/BLID/p2mapv_geojson.tgz"
        "?X-Amz-Algorithm=AWS4-HMAC-SHA256"
        "&X-Amz-Credential=ASIAEXAMPLEKEY000000%2F20260720%2Fus-east-1%2Fs3%2Faws4_request"
        "&X-Amz-Date=20260720T145204Z"
        "&X-Amz-Expires=3600"
        "&X-Amz-SignedHeaders=host"
        "&X-Amz-Security-Token=IQoJb3JpZ2luX2VjEN3abcdefghijklmnopqrstuvwxyz"
        "&X-Amz-Signature=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    )

    redacted = redact_aws_url_secrets(url)

    assert "ASIAEXAMPLEKEY000000" not in redacted
    assert "IQoJb3JpZ2luX2VjEN3abcdefghijklmnopqrstuvwxyz" not in redacted
    assert "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef" not in redacted
    assert redacted.count("[REDACTED]") == 3
    # The base path -- genuinely useful for reverse engineering -- survives.
    assert "dload_livemap/BLID/p2mapv_geojson.tgz" in redacted
    assert "X-Amz-Expires=3600" in redacted


def test_redact_aws_url_secrets_leaves_ordinary_text_unchanged() -> None:
    from roombapy_prime_tools.diagnostics import redact_aws_url_secrets

    text = "just an ordinary reported-state string, no URLs at all"
    assert redact_aws_url_secrets(text) == text


def test_redact_raw_capture_applies_aws_url_redaction_to_any_string_value() -> None:
    """The AWS-secret redaction isn't limited to a specific key name
    (unlike sensitive_keys) -- it applies to every string value,
    wherever a presigned URL happens to appear."""
    from roombapy_prime_tools.diagnostics import _redact_raw_capture

    data = {
        "livemap_url": (
            "https://s3.amazonaws.com/bucket/path?X-Amz-Signature=abcdef123456&X-Amz-Expires=3600"
        )
    }
    result = _redact_raw_capture(data, [])

    assert "abcdef123456" not in result["livemap_url"]
    assert "[REDACTED]" in result["livemap_url"]
    assert "X-Amz-Expires=3600" in result["livemap_url"]


def test_redact_raw_capture_preserves_non_sensitive_structure() -> None:
    """The point of the dump file: real values for unknown fields not
    recognized as sensitive stay visible -- that's what deliberately
    distinguishes it from _shallow_summary()."""
    from roombapy_prime_tools.diagnostics import _redact_raw_capture

    data = {"sku": "G185020", "softwareVer": "p25-405+9.3.7+I4.6.150", "missionCount": 42}
    result = _redact_raw_capture(data, [])

    assert result == data


def test_extract_first_id_finds_confirmed_household_id_field() -> None:
    """Regression test against the bug found in that session:
    _extract_first_id only searched for householdId/id, real data
    (chairstacker) shows household_id (snake_case)."""
    from roombapy_prime_tools.diagnostics import _extract_first_id

    real_households = [
        {
            "household_id": "22222222-2222-2222-2222-222222222222",
            "owner_cognito_id": "us-east-1:abc",
            "household_robots": [],
            "household_users": [],
        }
    ]
    result = _extract_first_id(real_households, ["household_id", "householdId", "id"])

    assert result == "22222222-2222-2222-2222-222222222222"


class TestPrintFinalSummary:
    """NEW (this session, prompted by real field friction): every
    script already printed each result line as it was added, but in a
    long run those end up scattered across the whole terminal output,
    with only a bare count ("3 OK, 0 failed, 0 skipped") at the very
    end -- no indication of WHICH checks those were. See
    print_final_summary()'s own docstring for the full reasoning."""

    def test_prints_every_result_again_at_the_end(self, capsys) -> None:
        report = Report()
        report.add("Login", "OK", "BLID=TESTBLID")
        report.add("Watch wildcard", "FAILED", "SubscriptionRejectedError: broker denied it")
        report.add("Something skipped", "SKIPPED", "not confirmed by user")
        capsys.readouterr()  # discard the per-add() lines, only test the final block

        report.print_final_summary()

        out = capsys.readouterr().out
        assert "FINAL REPORT" in out
        assert "Login" in out
        assert "BLID=TESTBLID" in out
        assert "Watch wildcard" in out
        assert "SubscriptionRejectedError" in out
        assert "Something skipped" in out

    def test_includes_the_counts(self, capsys) -> None:
        report = Report()
        report.add("A", "OK")
        report.add("B", "FAILED", "x")
        report.add("C", "SKIPPED", "y")
        capsys.readouterr()

        report.print_final_summary()

        assert "1 OK, 1 failed, 1 skipped" in capsys.readouterr().out

    def test_handles_an_empty_report_without_crashing(self, capsys) -> None:
        """A run that aborts before any check completes must still end
        with a readable block, not a traceback."""
        report = Report()

        report.print_final_summary()

        out = capsys.readouterr().out
        assert "FINAL REPORT" in out
        assert "0 OK, 0 failed, 0 skipped" in out


class TestReportNeverCrashesOnAStatus:
    """A reporting helper must not be the thing that fails.

    This dict raised KeyError twice on real testers: once for "FAIL",
    and -- after that call site was fixed and a test written for it --
    once for "SKIP". Both times a check that had finished cleanly turned
    into a Python traceback, and `print_final_summary` crashed on the way
    out too, so the tester saw a stack instead of the result they had
    just produced.

    THE FIRST FIX WAS THE WRONG SHAPE. It corrected the call site and
    tested that one string, which left the next typo free to do exactly
    the same thing. Fixing the lookup covers every future one."""

    def _report(self):
        from roombapy_prime_tools.diagnostics import Report

        return Report()

    def test_the_canonical_statuses_work(self):
        report = self._report()

        for status in ("OK", "FAILED", "SKIPPED"):
            report.add("check", status, "detail")

    def test_the_short_forms_are_accepted(self):
        """"FAIL" and "SKIP" are what somebody writes when they mean the
        long form. Both have been written here, by this codebase's own
        author, on separate occasions."""
        report = self._report()

        for status in ("FAIL", "SKIP"):
            report.add("check", status, "detail")

    def test_an_unknown_status_does_not_raise(self):
        """The general fix. A status nobody anticipated prints with a
        neutral marker -- ugly, visible, and harmless."""
        report = self._report()

        report.add("check", "SOMETHING_NEW", "detail")

    def test_the_summary_survives_an_unknown_status(self):
        """The second half of both crashes: even when `add` was
        survivable, the final summary re-did the same lookup and took
        the run down at the very end."""
        report = self._report()
        report.add("check", "SOMETHING_NEW", "detail")

        report.print_final_summary()


class TestTheDumpRedactorReachesInsideObjects:
    """A real leak, caught by a tester before he published his own dump
    (@utkjmitch, b7).

    `--dump-config` captured ShadowResponse OBJECTS, and json.dump's
    `default=str` turned each into a repr string on the way out. By then
    ro-configinfo's passwordHash was one flat string, and key-based
    redaction cannot reach inside a string.

    "passwordhash" was already in the sensitive-key set. The branch that
    uses it was never reached -- not a missing rule, a rule that never
    ran. Same shape as the a17 leak on the Home Assistant side, one
    layer down.
    """

    def _capture(self):
        from dataclasses import dataclass

        @dataclass
        class ShadowResponse:
            topic: str
            payload: dict

        return ShadowResponse(
            topic="$aws/things/BLID/shadow/get/accepted",
            payload={"state": {"reported": {
                "passwordHash": "SUPERSECRET123", "batPct": 55,
            }}},
        )

    def test_an_object_is_unpacked_so_key_redaction_applies(self):
        import json

        from roombapy_prime_tools.diagnostics import _redact_raw_capture

        text = json.dumps(
            _redact_raw_capture({"get_state": self._capture()}, ["u", "p"]),
            default=str,
        )

        assert "SUPERSECRET123" not in text
        # Unpacked rather than blanked: the dump exists to show real
        # field names and values, so everything else must survive.
        assert "batPct" in text
        assert "ShadowResponse(" not in text

    def test_a_secret_already_inside_a_string_is_still_caught(self):
        """The net under the fix. Unpacking objects is the repair; this
        catches a key that arrives embedded in text by some other route
        -- a log line, a repr built before we saw it, a payload a server
        sent as text."""
        from roombapy_prime_tools.diagnostics import _redact_raw_capture

        result = _redact_raw_capture(
            "ShadowResponse(payload={'passwordHash': 'SUPERSECRET123', 'batPct': 55})",
            [],
        )

        assert "SUPERSECRET123" not in result
        assert "batPct" in result

    def test_ordinary_text_is_left_alone(self):
        """The net is deliberately narrow -- it must not eat content."""
        from roombapy_prime_tools.diagnostics import _redact_raw_capture

        text = "phase=stuck error=46 condNotReady=[234] batPct=55"

        assert _redact_raw_capture(text, []) == text


class TestTheDumpRedactsIdentifiersATesterStrippedByHand:
    """@utkjmitch removed five things from his dump before sharing it:
    the password hash, the BLID, the serial number, and the household
    and cognito ids. Two were automated; the rest depended on him
    reviewing carefully.

    A dump the maintainers ask for should not need that.
    """

    def _redact(self, data):
        import json

        from roombapy_prime_tools.diagnostics import _redact_raw_capture

        return json.dumps(_redact_raw_capture(data, []), default=str)

    def test_serial_number_and_robot_id_are_masked(self):
        from dataclasses import dataclass

        @dataclass
        class RobotSerialInfo:
            robot_id: str
            serial_number: str
            sku: str

        out = self._redact({"serial": RobotSerialInfo("BLID123", "SER456", "y351020")})

        assert "BLID123" not in out
        assert "SER456" not in out
        # The SKU is exactly what a dump is for: it identifies the model,
        # not the unit or its owner.
        assert "y351020" in out

    def test_household_id_deliberately_survives(self):
        """Not an oversight. It is needed to read the schedule and map
        endpoints, and the tooling prints it on purpose so a tester can
        tell which household a call addressed. Masking it here while
        printing it there would be worse than either."""
        assert "HH-789" in self._redact({"household_id": "HH-789"})


def _answering(payload: dict) -> SimpleNamespace:
    return SimpleNamespace(payload=payload)


def _account(*ids: str) -> LoginResult:
    return LoginResult(
        mqtt_endpoint="", http_base="", http_base_auth="",
        credentials=CloudCredentials("", "", "", ""), connection_tokens=[], raw={},
        robots={i: RobotLoginEntry(robot_id=i, name=f"R{n}", sku="Y351020") for n, i in enumerate(ids)},
    )


class TestAWholeRun:
    """`run()` against a robot that takes only the library's own names and arguments."""

    ROBOT_ID = "0123456789ABCDEF"

    async def _run(self, monkeypatch, robot, capture=None, allow_writes=False, robots=1):
        monkeypatch.setattr(diagnostics, "build_prime_robot", robot)
        ids = [self.ROBOT_ID, "FEDCBA9876543210"][:robots]
        account = _account(*ids)
        monkeypatch.setattr(diagnostics, "login", AsyncMock(return_value=account))
        return await diagnostics.run("u", "p", "US", None, allow_writes, capture)

    def _robot(self, bundle_bytes, **answers) -> FakeRobot:
        robot = FakeRobot(
            **{
                "get_state": _answering({"state": {"reported": {"sku": "p25"}}}),
                "get_active_map_versions": [{"p2map_id": "M1", "active_p2mapv_id": "V1"}],
                "get_user_households": [{"household_id": "HH"}],
                "get_map_geojson_link": {"map_url": "https://example.com/map"},
                "download_map_bundle": bundle_bytes({"rooms": {"features": []}}),
                **answers,
            }
        )
        robot.irbt_topic_prefix = "v1-irbthbu"
        robot.deployment = {}
        robot.svc_deployment_id = "v1"
        robot.watch_state = _nothing
        return robot

    async def _login(self, robot):
        async def build(_session, _user, _password, _country, blid, *, login_result):
            if isinstance(robot, Exception):
                raise robot
            self.chosen = blid or next(iter(login_result.robots))
            return robot

        return build

    @pytest.mark.asyncio
    async def test_it_only_reads_and_every_check_works(self, monkeypatch, bundle_bytes):
        robot, capture = self._robot(bundle_bytes), {}
        report = await self._run(monkeypatch, await self._login(robot), capture)
        assert [r for r in report.results if r.status == "FAILED"] == []
        assert robot.sent() == ["connect", "download_map_bundle", "disconnect"]
        assert dict(robot.calls)["get_schedules"] == {"household_id": "HH"}
        assert capture["Map bundle (filenames only)"] == ["rooms"]

    @pytest.mark.asyncio
    async def test_a_failed_check_does_not_end_the_run(self, monkeypatch, bundle_bytes):
        robot = self._robot(bundle_bytes, connect=OSError("no route"), get_favorites=RuntimeError("HTTP 500"))
        report = await self._run(monkeypatch, await self._login(robot))
        assert [r.name for r in report.results if r.status == "FAILED"] == [
            "MQTT connection", "Fetching favorites (get_favorites)",
        ]
        assert robot.calls[-1][0] == "disconnect"

    @pytest.mark.asyncio
    async def test_without_a_login_nothing_else_is_tried(self, monkeypatch):
        report = await self._run(monkeypatch, await self._login(RuntimeError("wrong password")))
        assert [(r.name, r.status) for r in report.results] == [("Login", "FAILED")]

    @pytest.mark.asyncio
    async def test_with_several_robots_the_user_is_asked(self, monkeypatch, bundle_bytes, capsys):
        monkeypatch.setattr("builtins.input", lambda _prompt: "2")
        report = await self._run(
            monkeypatch, await self._login(self._robot(bundle_bytes)), robots=2,
        )
        assert self.chosen == "FEDCBA9876543210"
        assert [r for r in report.results if r.status == "FAILED"] == []
        assert "FEDCBA9876543210" not in capsys.readouterr().out

    @pytest.mark.asyncio
    async def test_a_report_shows_no_full_robot_id(self, monkeypatch, bundle_bytes):
        """It is pasted into a public issue."""
        capture: dict = {}
        robot = self._robot(
            bundle_bytes,
            get_favorites=RuntimeError(f"no access to {self.ROBOT_ID}"),
            get_active_map_versions=[{"p2map_id": f"{self.ROBOT_ID}_1", "active_p2mapv_id": "V1"}],
        )
        report = await self._run(monkeypatch, await self._login(robot), capture)
        details = " ".join(r.detail for r in report.results)
        assert "no access to …CDEF" in details and self.ROBOT_ID not in details
        assert self.ROBOT_ID in str(capture)
        clean = diagnostics._redact_raw_capture(
            {**capture, f"a/{self.ROBOT_ID}": 1, "robotid": "x1", "household_users": ["y1"]},
            [], report.robot_ids,
        )
        assert self.ROBOT_ID not in str(clean)
        assert "x1" not in str(clean) and "y1" not in str(clean)


def test_only_the_list_of_robots_shows_the_full_id(monkeypatch, capsys):
    account = _account("0123456789ABCDEF")
    monkeypatch.setattr(diagnostics, "login", AsyncMock(return_value=account))
    asyncio.run(diagnostics.list_robots("u", "p", "US"))
    assert "--blid 0123456789ABCDEF" in capsys.readouterr().out


async def _nothing():
    for _ in ():
        yield


@pytest.mark.asyncio
@pytest.mark.parametrize(("deletes", "status"), [
    ([None], "OK"),
    ([RuntimeError("HTTP 500"), None], "OK"),
    ([RuntimeError("HTTP 500"), RuntimeError("HTTP 500")], "FAILED"),
], ids=["at once", "at the second try", "never"])
async def test_the_test_favorite_is_deleted_or_named(
    monkeypatch: pytest.MonkeyPatch, deletes: list[Exception | None], status: str
) -> None:
    monkeypatch.setattr(diagnostics, "_BEFORE_DELETING_AGAIN", 0)
    report = Report()
    robot = AsyncMock()
    robot.create_favorite.return_value = {"favorite_id": "FAV1"}
    robot.get_favorites.return_value = [SimpleNamespace(favorite_id="FAV1")]
    robot.delete_favorite.side_effect = deletes

    await diagnostics._round_trip_favorite_test(robot, report)

    last = report.results[-1]
    assert (last.status, robot.delete_favorite.await_count) == (status, len(deletes))
    assert ("FAV1" in last.detail) is (status == "FAILED")
