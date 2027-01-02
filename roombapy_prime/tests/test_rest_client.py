"""Tests for roombapy_prime.rest_client.

No aioresponses here: the installed aioresponses (0.7.9) is incompatible
with the installed aiohttp (3.14.1) in this environment -- its internal
ClientResponse construction is missing a now-required stream_writer
kwarg. Rather than pin/downgrade a dependency just for tests, this uses
the same hand-rolled fake-double style as test_mqtt_client.py: a minimal
stand-in for aiohttp.ClientSession that records calls and returns a
canned response, no real sockets.

Verifies URL construction, query params, request bodies, and SigV4
signature headers match what's confirmed (see aws_sigv4.py, FINDINGS).
Response handling is only checked against synthetic bodies, since no
real p2maps REST response was ever captured live.
"""
from __future__ import annotations

import asyncio
import json
import traceback
from unittest.mock import MagicMock

import aiohttp
from typing import Any

import pytest

from roombapy_prime.auth import CloudCredentials
from roombapy_prime.errors import ErrorReason, InvalidArgumentError, reason_for_status
from roombapy_prime.models import (
    ClassicMap,
    ClassicRoom,
    HouseholdSchedule,
    ScheduleFrequency,
    ScheduleOptions,
)
from roombapy_prime.rest_client import (
    ClassicRestClient,
    CloudRestClient,
    PrimeRestClient,
    RestClientError,
    RestConnectionError,
    RestError,
    RestHTTPError,
    RestRateLimitedError,
    RestServerError,
    RestSSLError,
    RestTimeoutError,
)

HTTP_BASE_AUTH = "https://fake-http-base-auth.example.invalid"


def _dummy_credentials() -> CloudCredentials:
    return CloudCredentials(
        access_key_id="AKIDEXAMPLE", secret_key="secretkey123",
        session_token="sessiontoken456", cognito_id="us-east-1:0",
    )


class _FakeResponse:
    def __init__(
        self, status: int, body: str, url: str, raw_bytes: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self._body = body
        self.url = url
        self._raw_bytes = raw_bytes
        self.headers = headers or {}

    async def text(self) -> str:
        return self._body

    async def read(self) -> bytes:
        return self._raw_bytes if self._raw_bytes is not None else self._body.encode()

    async def __aenter__(self) -> _FakeResponse:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None


class _RecordedCall:
    def __init__(self, method: str, url: str, params: dict | None, data: bytes | None, headers: dict | None) -> None:
        self.method = method
        self.url = url
        self.params = params
        self.data = data
        self.headers = headers

    @property
    def body_json(self) -> dict:
        assert self.data is not None
        return json.loads(self.data)


class _FakeSession:
    """Stand-in for aiohttp.ClientSession. Queue up responses with
    .queue_response(...), call get()/post() exactly like PrimeRestClient
    does, inspect .calls afterwards."""

    def __init__(self) -> None:
        self.calls: list[_RecordedCall] = []
        self.redirects: list[bool] = []
        self._responses: list[_FakeResponse] = []

    def queue_response(
        self, status: int = 200, payload: dict | None = None, raw_body: str | None = None,
        raw_bytes: bytes | None = None, headers: dict[str, str] | None = None,
    ) -> None:
        body = raw_body if raw_body is not None else json.dumps(payload if payload is not None else {})
        self._responses.append(
            _FakeResponse(status=status, body=body, url="", raw_bytes=raw_bytes, headers=headers)
        )

    def get(self, url: str, params: dict | None = None, headers: dict | None = None, data: bytes | None = None, allow_redirects: bool = True) -> _FakeResponse:
        self.redirects.append(allow_redirects)
        self.calls.append(_RecordedCall("GET", url, params, data, headers))
        return self._responses.pop(0)

    def post(self, url: str, params: dict | None = None, headers: dict | None = None, data: bytes | None = None, allow_redirects: bool = True) -> _FakeResponse:
        self.redirects.append(allow_redirects)
        self.calls.append(_RecordedCall("POST", url, params, data, headers))
        return self._responses.pop(0)

    def put(self, url: str, params: dict | None = None, headers: dict | None = None, data: bytes | None = None, allow_redirects: bool = True) -> _FakeResponse:
        self.redirects.append(allow_redirects)
        self.calls.append(_RecordedCall("PUT", url, params, data, headers))
        return self._responses.pop(0)

    def delete(self, url: str, params: dict | None = None, headers: dict | None = None, data: bytes | None = None, allow_redirects: bool = True) -> _FakeResponse:
        self.redirects.append(allow_redirects)
        self.calls.append(_RecordedCall("DELETE", url, params, data, headers))
        return self._responses.pop(0)


@pytest.mark.parametrize("value", [".", ".."])
def test_a_dot_segment_is_no_id(value) -> None:
    """Quoting leaves it as it is, and it would shorten the address."""
    from roombapy_prime import InvalidArgumentError
    from roombapy_prime.rest_client import _path_segment

    with pytest.raises(InvalidArgumentError):
        _path_segment(value)


@pytest.mark.asyncio
async def test_a_signed_request_does_not_follow_a_redirect() -> None:
    """The session token in its headers would go to the other host."""
    session = _FakeSession()
    session.queue_response(status=302, raw_body="", headers={"Location": "https://example.com/"})
    with pytest.raises(RestError, match="HTTP 302") as caught:
        await PrimeRestClient(session, "https://api.example.com", _dummy_credentials()).get_favorites_raw()
    assert caught.value.status == 302
    assert session.redirects == [False]


def test_an_error_keeps_the_answer_without_its_secrets() -> None:
    signed = "https://example.com/a?X-Amz-Signature=5EC2E7"
    answer = RestError("x", raw_response=json.dumps(
        {"message": "no", "session_token": "5EC2E7", "email": "5EC2E7", "url": signed}
    )).raw_response
    assert answer is not None and "5EC2E7" not in answer
    assert json.loads(answer)["message"] == "no"
    assert RestError("x", raw_response=f"<a>{signed}</a>").raw_response == (
        "<a>https://example.com/a?<redacted></a>"
    )
    assert RestError("x", raw_response='{"a":1}').raw_response == '{"a":1}'


def test_path_segment_encodes_traversal_and_slash_characters() -> None:
    """NEW (session 54, security hardening pass) -- direct unit test
    for _path_segment(), the helper added after a security review found
    every URL-path identifier (BLIDs, map IDs, favorite IDs, etc.) was
    previously interpolated via a raw f-string with no escaping at all.
    A value containing "/" or ".." could otherwise redirect the request
    to an unintended path on the same host."""
    from roombapy_prime.rest_client import _path_segment

    assert _path_segment("../../etc/passwd") == "..%2F..%2Fetc%2Fpasswd"
    assert _path_segment("a/b") == "a%2Fb"
    # legitimate identifiers are a no-op -- purely additive safety
    assert _path_segment("BLID123") == "BLID123"
    assert _path_segment("map-uuid-1234") == "map-uuid-1234"


@pytest.mark.asyncio
async def test_get_map_metadata_rejects_path_traversal_in_id() -> None:
    """Regression test proving the fix actually reaches a real
    call site, not just the helper in isolation: a p2map_id containing
    a "/" must not be able to redirect the request path."""
    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.get_map_metadata("../admin")

    call = session.calls[0]
    assert "/../admin" not in call.url
    assert call.url == f"{HTTP_BASE_AUTH}/v1/p2maps/..%2Fadmin"


@pytest.mark.asyncio
async def test_get_map_metadata_url_and_response() -> None:
    """UPDATED (session 51): get_map_metadata() now returns a parsed
    P2MapData (confirmed via P2MapData$$serializer), not raw JSON."""
    session = _FakeSession()
    session.queue_response(payload={"p2map_id": "map123", "name": "Downstairs", "visible": True})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    result = await client.get_map_metadata("map123")

    assert result.p2map_id == "map123"
    assert result.name == "Downstairs"
    assert result.visible is True
    assert session.calls[0].method == "GET"
    assert session.calls[0].url == f"{HTTP_BASE_AUTH}/v1/p2maps/map123"


@pytest.mark.asyncio
async def test_requests_are_signed_with_sigv4() -> None:
    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.get_map_metadata("map123")

    headers = session.calls[0].headers
    assert headers["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/")
    assert headers["x-amz-security-token"] == "sessiontoken456"
    assert "x-amz-date" in headers


@pytest.mark.asyncio
async def test_set_map_name_body_and_query() -> None:
    """CORRECTED (session 51): confirmed via
    EditMapSettingsRequest$Command$SetName$$serializer -- real key is
    "name", not "type" as previously implemented (a genuine bug, not
    just an unconfirmed guess)."""
    session = _FakeSession()
    session.queue_response(payload={"ok": True})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    result = await client.set_map_name("map123", "Erdgeschoss")

    call = session.calls[0]
    assert result == {"ok": True}
    assert call.method == "POST"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/p2maps/map123/settings"
    assert call.params == {"trigger_fast_updates": "true"}
    assert call.body_json == {"name": "Erdgeschoss"}


@pytest.mark.asyncio
async def test_set_map_orientation_clamps_angle() -> None:
    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.set_map_orientation("map123", 4.0)  # > pi, needs clamping

    sent_angle = session.calls[0].body_json["user_orientation_rad"]
    assert -3.141592653589793 < sent_angle <= 3.141592653589793


@pytest.mark.asyncio
async def test_set_map_orientation_already_in_range_is_unchanged() -> None:
    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.set_map_orientation("map123", 1.0)

    sent_angle = session.calls[0].body_json["user_orientation_rad"]
    assert sent_angle == pytest.approx(1.0)


@pytest.mark.asyncio
async def test_delete_map_is_soft_delete_via_settings_endpoint() -> None:
    """NEW (July 11, third session) -- confirmed from DeleteMapRequest.java:
    despite the name, not an HTTP DELETE, but POST .../settings with
    {"visible": false}, see delete_map()'s docstring."""
    session = _FakeSession()
    session.queue_response(payload={"ok": True})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    result = await client.delete_map("map123")

    call = session.calls[0]
    assert result == {"ok": True}
    assert call.method == "POST"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/p2maps/map123/settings"
    assert call.params == {"trigger_fast_updates": "true"}
    assert call.body_json == {"visible": False}


# --- Favorites (FavoriteV1) -- NEW, fourth session -----------------------

@pytest.mark.asyncio
async def test_get_favorites_url_and_query() -> None:
    """CONFIRMED: GET /v1/user/favorites?app_edition=1, httpMethod from
    FetchFavoriteRequest.java."""
    from roombapy_prime.models import MissionCommandType

    session = _FakeSession()
    session.queue_response(payload=[
        {
            "favorite_id": "fav1",
            "name": "Kitchen clean",
            "default": False,
            "deleted": False,
            "hidden": False,
            "commanddefs": [{"command": "clean", "robot_id": "BLID123", "ordered": 0, "select_all": True}],
        }
    ])
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    result = await client.get_favorites()

    call = session.calls[0]
    assert call.method == "GET"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/user/favorites"
    assert call.params == {"app_edition": "1"}
    assert len(result) == 1
    assert result[0].favorite_id == "fav1"
    assert result[0].name == "Kitchen clean"
    assert len(result[0].command_defs) == 1
    assert result[0].command_defs[0].command_type == MissionCommandType.CLEAN
    assert result[0].command_defs[0].clean_all is True


@pytest.mark.asyncio
async def test_get_favorites_non_list_response_is_empty() -> None:
    session = _FakeSession()
    session.queue_response(payload={"unexpected": "shape"})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    result = await client.get_favorites()

    assert result == []


@pytest.mark.asyncio
@pytest.mark.parametrize("wrapped", [3, "fav1", {"favorite_id": "fav1"}, True])
async def test_get_favorites_wrapped_value_that_is_not_a_list_is_empty(wrapped) -> None:
    # Found by feeding every client method odd answers: an object whose
    # `favorites` is not a list raised TypeError past `except RestError`.
    session = _FakeSession()
    session.queue_response(payload={"favorites": wrapped})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    assert await client.get_favorites() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [[["a", 1]], [1, 2], 3, "text", True])
@pytest.mark.parametrize("method", ["get_map_version", "get_map_region_names",
                                    "get_map_region_ids"])
async def test_a_map_version_that_is_not_an_object_is_a_rest_error(method, payload) -> None:
    # dict() made a document of a list of pairs and raised TypeError or
    # ValueError for anything else -- neither a RestError.
    session = _FakeSession()
    session.queue_response(payload=payload)
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    with pytest.raises(RestError, match="map version v1 of map … is not an object"):
        await getattr(client, method)("m1", "v1")


@pytest.mark.asyncio
async def test_a_map_version_object_is_returned_as_sent() -> None:
    session = _FakeSession()
    document = {"geojson_details": {"regions": []}, "p2map_id": "m1"}
    session.queue_response(payload=document)
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    assert await client.get_map_version("m1", "v1") == document
    assert session.calls[0].url == f"{HTTP_BASE_AUTH}/v1/p2maps/m1/versions/v1"


@pytest.mark.asyncio
async def test_get_favorites_handles_json_encoded_commanddefs_strings() -> None:
    """NEW (this session, parallel native-analysis track): Favorite's
    own Kotlin/Java field is typed List<String>, not a list of
    already-structured objects -- meaning each entry may arrive as a
    JSON-ENCODED STRING rather than a dict directly. A real
    string-shaped response would previously have crashed outright
    (subscripting a string with c["command"]) -- this defends against
    that."""
    import json

    from roombapy_prime.models import MissionCommandType

    session = _FakeSession()
    session.queue_response(payload=[
        {
            "favorite_id": "fav1",
            "name": "Kitchen clean",
            "default": False,
            "deleted": False,
            "hidden": False,
            "commanddefs": [
                json.dumps({"command": "clean", "robot_id": "BLID123", "ordered": 0, "select_all": True})
            ],
        }
    ])
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    result = await client.get_favorites()

    assert len(result) == 1
    assert len(result[0].command_defs) == 1
    assert result[0].command_defs[0].command_type == MissionCommandType.CLEAN
    assert result[0].command_defs[0].asset_id == "BLID123"


@pytest.mark.asyncio
async def test_get_favorites_handles_mixed_dict_and_string_commanddefs() -> None:
    """Defensive: a response mixing both shapes across entries (however
    unlikely) must not crash either -- each entry is checked
    independently, not the whole list at once."""
    import json

    session = _FakeSession()
    session.queue_response(payload=[
        {
            "favorite_id": "fav1",
            "name": "Mixed",
            "commanddefs": [
                {"command": "clean", "robot_id": "BLID_A", "ordered": 0, "select_all": True},
                json.dumps({"command": "dock", "robot_id": "BLID_B", "ordered": 0, "select_all": False}),
            ],
        }
    ])
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    result = await client.get_favorites()

    assert len(result[0].command_defs) == 2
    assert result[0].command_defs[0].asset_id == "BLID_A"
    assert result[0].command_defs[1].asset_id == "BLID_B"


@pytest.mark.asyncio
async def test_create_favorite_sends_body_and_query() -> None:
    """CONFIRMED (POST method, via CreateFavoriteRequest.<init>) -- see
    create_favorite()'s docstring."""
    from roombapy_prime.models import FavoriteV1, MissionCommandType, RoutineCommand

    session = _FakeSession()
    session.queue_response(payload={"favorite_id": "new1"})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    favorite = FavoriteV1(
        name="Living room",
        command_defs=[RoutineCommand(command_type=MissionCommandType.CLEAN, asset_id="BLID123")],
    )
    result = await client.create_favorite(favorite)

    call = session.calls[0]
    assert result == {"favorite_id": "new1"}
    assert call.method == "POST"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/user/favorites"
    assert call.params == {"app_edition": "1"}
    assert call.body_json["name"] == "Living room"
    assert call.body_json["commanddefs"][0]["command"] == "clean"


@pytest.mark.asyncio
async def test_update_favorite_uses_put_and_favorite_id_in_url() -> None:
    from roombapy_prime.models import FavoriteV1

    session = _FakeSession()
    session.queue_response(payload={"favorite_id": "fav1"})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    favorite = FavoriteV1(name="Renamed")
    await client.update_favorite("fav1", favorite)

    call = session.calls[0]
    assert call.method == "PUT"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/user/favorites/fav1"
    assert call.body_json["name"] == "Renamed"


@pytest.mark.asyncio
async def test_delete_favorite_uses_delete_method() -> None:
    """CONFIRMED from DeleteFavoriteRequest.java (httpMethod = "DELETE")."""
    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.delete_favorite("fav1")

    call = session.calls[0]
    assert call.method == "DELETE"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/user/favorites/fav1"
    assert call.params == {"app_edition": "1"}


@pytest.mark.asyncio
async def test_order_favorite_uses_put_and_order_suffix() -> None:
    """CONFIRMED from OrderFavoriteRequest.java (httpMethod = "PUT",
    urlString + "/order", insert_at/insert_before/insert_after as
    query parameters -- CORRECTED, see order_favorite()'s docstring)."""
    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.order_favorite("fav1", insert_before="fav0")

    call = session.calls[0]
    assert call.method == "PUT"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/user/favorites/fav1/order"
    assert call.params == {"app_edition": "1", "insert_before": "fav0"}


@pytest.mark.asyncio
async def test_get_mission_history_url_and_query() -> None:
    """CONFIRMED from FetchMissionHistoryRequest.java."""
    session = _FakeSession()
    session.queue_response(payload={"missions": []})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    result = await client.get_mission_history(
        "blid123", max_reports=10, max_age=30, supported_done_codes=["OK", "C"]
    )

    assert result == {"missions": []}
    call = session.calls[0]
    assert call.method == "GET"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/blid123/missionhistory"
    assert call.params == {"maxReports": "10", "maxAge": "30", "supportedDoneCodes": "OK,C"}


@pytest.mark.asyncio
async def test_get_mission_history_no_params() -> None:
    session = _FakeSession()
    session.queue_response(payload={"missions": []})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.get_mission_history("blid123")

    call = session.calls[0]
    assert call.params == {}


@pytest.mark.asyncio
async def test_get_schedules_url() -> None:
    """UPDATED (session 51): get_schedules() now returns a parsed
    SchedulesResponse (confirmed via SchedulesResponse$$serializer/
    SchedulesList$$serializer), not raw JSON."""
    session = _FakeSession()
    session.queue_response(payload={
        "household_schedules": [{"household_schedule_id": "hs1", "schedules": [{"schedule_id": "s1"}]}]
    })
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    result = await client.get_schedules("hh1")

    assert session.calls[0].url == f"{HTTP_BASE_AUTH}/v1/households/hh1/settings/schedule"
    assert session.calls[0].method == "GET"
    assert len(result.household_schedules) == 1
    assert result.household_schedules[0].household_schedule_id == "hs1"


@pytest.mark.asyncio
async def test_delete_schedule_url() -> None:
    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.delete_schedule("hh1", "sched1")

    call = session.calls[0]
    assert call.method == "DELETE"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/households/hh1/settings/schedule/sched1"


@pytest.mark.asyncio
async def test_create_schedules_posts_body() -> None:
    """The shape that four field rounds of HTTP 500 came down to.

    CreateSchedulesRequest.getHttpBody() serialises a ScheduleListUpdate
    of HouseholdScheduleUpdate objects, built as
    `HouseholdScheduleUpdate(options, null)`. So each entry is
    {"options": {...}, "schedule_id": null} -- this test used to assert
    the ScheduleOptions sitting in the array directly, which is what the
    client sent and what the server rejected without ever naming a
    field.

    The top-level key was never the problem, and `schedule_id` is
    OMITTED rather than sent as null: both elements are optional with
    default null, and CreateSchedulesRequest uses Json.Default without
    encodeDefaults, so write$Self skips it. Sending an explicit null and
    leaving the key out are not the same thing to a server.

    (Earlier correction still holds: the inner key is "robot_id",
    confirmed via ScheduleOptions$$serializer's <clinit>, not
    "assetId".)"""
    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.create_schedules(
        "hh1", [ScheduleOptions(asset_id="asset1", name="Morning", frequency=ScheduleFrequency.WEEKLY)]
    )

    call = session.calls[0]
    assert call.method == "POST"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/households/hh1/settings/schedule"
    assert call.body_json == {
        "schedules": [{
            "options": {
                "robot_id": "asset1", "name": "Morning", "frequency": "WEEKLY",
            },
        }]
    }


@pytest.mark.asyncio
async def test_update_schedules_puts_body() -> None:
    """CORRECTED (session 46) -- real keys are "schedule_id" (on
    HouseholdSchedule) and "robot_id" (on ScheduleOptions), both
    confirmed via their respective $$serializer <clinit>s, not
    "scheduleId"/"assetId" as previously guessed."""
    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    options = ScheduleOptions(asset_id="asset1", name="Evening")
    await client.update_schedules("hh1", "sched1", [HouseholdSchedule(schedule_id="sched1", options=options)])

    call = session.calls[0]
    assert call.method == "PUT"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/households/hh1/settings/schedule/sched1"
    assert call.body_json == {
        "schedules": [{"schedule_id": "sched1", "options": {"robot_id": "asset1", "name": "Evening"}}]
    }


@pytest.mark.asyncio
async def test_get_user_households_url() -> None:
    """HTTP method pure REST convention, not confirmed from a request
    class -- see get_user_households()'s docstring."""
    session = _FakeSession()
    session.queue_response(payload={"households": []})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    result = await client.get_user_households()

    assert result == {"households": []}
    call = session.calls[0]
    assert call.method == "GET"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/user/households"


@pytest.mark.asyncio
async def test_get_dnd_settings_url() -> None:
    """UPDATED (session 53): get_dnd_settings() now returns a parsed
    DNDStatusResponse, not raw JSON -- a genuine architectural gap
    found in a broader review (the confirmed model existed since the
    ninth session, but was never actually wired in)."""
    session = _FakeSession()
    session.queue_response(payload={"dailyStart": 1320, "dailyEnd": 420})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    result = await client.get_dnd_settings("hh1")

    call = session.calls[0]
    assert call.method == "GET"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/households/hh1/settings/dnd"
    assert result.daily_start == 1320
    assert result.daily_end == 420


@pytest.mark.asyncio
async def test_set_dnd_settings_puts_body() -> None:
    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.set_dnd_settings("hh1", {"enabled": True})

    call = session.calls[0]
    assert call.method == "PUT"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/households/hh1/settings/dnd"
    assert call.body_json == {"enabled": True}


@pytest.mark.asyncio
async def test_get_cleaning_profiles_query_with_map() -> None:
    """CORRECTED (session 38) -- confirmed directly from
    CleaningProfileRequest.getQueryParams()'s decompiled Kotlin logic:
    "robotId" (not "asset_id"), plus "includeSmart": "true" whenever
    p2map_id is present."""
    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.get_cleaning_profiles("asset1", "map1")

    call = session.calls[0]
    assert call.method == "GET"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/profiles"
    assert call.params == {"robotId": "asset1", "includeSmart": "true", "p2map_id": "map1"}


@pytest.mark.asyncio
async def test_get_cleaning_profiles_query_without_map() -> None:
    """CORRECTED (session 38) -- when p2map_id is absent, the real
    query drops the map id entirely and sends "includeSmart": "false"
    instead."""
    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.get_cleaning_profiles("asset1")

    call = session.calls[0]
    assert call.params == {"robotId": "asset1", "includeSmart": "false"}


@pytest.mark.asyncio
async def test_get_default_routines_url() -> None:
    """UPDATED (session 53): now returns a parsed RoutinesDefaultsResponse
    -- same architectural gap as get_dnd_settings(), see that test."""
    session = _FakeSession()
    session.queue_response(payload={"routines": [{"name": "Whole Home"}]})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    result = await client.get_default_routines("map1")

    call = session.calls[0]
    assert call.method == "GET"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/p2maps/map1/routines/defaults"
    assert len(result.routines) == 1
    assert result.routines[0].name == "Whole Home"


@pytest.mark.asyncio
async def test_get_robot_parts_url() -> None:
    """Confirmed from base_roomba_config.json (commandId "GetRobotParts"),
    not from bytecode interpretation. UPDATED (session 53): now
    returns a parsed RobotPartsInfo -- same architectural gap as
    get_dnd_settings(), see that test."""
    session = _FakeSession()
    session.queue_response(payload={"robot_id": "BLID123", "num_parts": 2, "parts": []})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    result = await client.get_robot_parts("BLID123")

    call = session.calls[0]
    assert call.method == "GET"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/robots/BLID123/parts"
    assert result.robot_id == "BLID123"
    assert result.num_parts == 2


@pytest.mark.asyncio
async def test_reset_robot_parts_url() -> None:
    """Confirmed from base_roomba_config.json (commandId "ResetRobotParts")."""
    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.reset_robot_parts("BLID123", ["35"])

    call = session.calls[0]
    assert call.method == "POST"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/robots/BLID123/parts"


@pytest.mark.asyncio
async def test_get_serial_number_data_query() -> None:
    """Confirmed from base_roomba_config.json (commandId "GetSerialNumberData").
    UPDATED (session 53): now returns a parsed RobotSerialInfo -- same
    architectural gap as get_dnd_settings(), see that test."""
    session = _FakeSession()
    session.queue_response(payload={"sku": "i7", "name": "House_Bot"})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    result = await client.get_serial_number_data("BLID123")

    call = session.calls[0]
    assert call.method == "GET"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/robots"
    assert call.params == {"robot_id": "BLID123"}
    assert result.sku == "i7"
    assert result.name == "House_Bot"


@pytest.mark.asyncio
async def test_edit_map_v1_sends_command_envelope() -> None:
    """UPDATE (this session): live APK decompilation of the FULL
    EditMapV1Request.java confirms the inner "edit_cmd" shape is
    {"command": "arrange_room", "params": {"room_ids": [...]}}, not the
    flat {"type": "MergeRooms", "room_ids": [...]} previously assumed --
    the outer envelope ({"edit_cmd": ..., "response_type": ...}) itself
    is unchanged and was already correct."""
    from roombapy_prime.models import MergeRoomsV1

    session = _FakeSession()
    session.queue_response(payload={"updated": True})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    result = await client.edit_map("map123", MergeRoomsV1(ids=["a", "b"]))

    call = session.calls[0]
    assert result == {"updated": True}
    assert call.url == f"{HTTP_BASE_AUTH}/v1/p2maps/map123/versions"
    assert call.body_json == {
        "edit_cmd": {"command": "arrange_room", "params": {"room_ids": ["a", "b"]}},
        "response_type": "link",
    }


@pytest.mark.asyncio
async def test_get_live_map_stream_parses_response() -> None:
    session = _FakeSession()
    session.queue_response(payload={"mqtt_topic": "some/topic", "livemap_url": "https://example.invalid/m.png"})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    result = await client.get_live_map_stream("BLID123")

    call = session.calls[0]
    assert call.url == f"{HTTP_BASE_AUTH}/v1/p2maps/livemap"
    assert call.params == {"robotId": "BLID123"}
    assert result.mqtt_topic == "some/topic"
    assert result.initial_map_url == "https://example.invalid/m.png"


@pytest.mark.asyncio
async def test_error_response_raises_rest_error() -> None:
    session = _FakeSession()
    session.queue_response(status=404, raw_body="not found")
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    with pytest.raises(RestError) as exc_info:
        await client.get_map_metadata("map123")

    assert exc_info.value.status == 404
    assert exc_info.value.raw_response == "not found"


@pytest.mark.asyncio
async def test_non_json_success_response_raises_rest_error() -> None:
    """SYNTHETIC edge case -- confirms a malformed/HTML success response
    doesn't silently return garbage."""
    session = _FakeSession()
    session.queue_response(status=200, raw_body="<html>not json</html>")
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    with pytest.raises(RestError, match="Non-JSON") as excinfo:
        await client.get_map_metadata("map123")

    assert excinfo.value.reason is ErrorReason.RESPONSE_MALFORMED


# --- reactive 403 -> relogin -> retry (ported from cloud_api.py's _aws_get) --

@pytest.mark.asyncio
async def test_get_active_map_versions_url_and_query() -> None:
    """NEW (July 11) -- endpoint confirmed from the inner coroutine
    class P2MapAPIFetching$fetchActiveVersions$2."""
    session = _FakeSession()
    session.queue_response(payload=[{"mapId": "m1", "mapVersionId": "v1"}])
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    result = await client.get_active_map_versions("BLID123")

    call = session.calls[0]
    assert call.method == "GET"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/p2maps"
    assert call.params == {"robotId": "BLID123", "visible": "true"}
    assert result == [{"mapId": "m1", "mapVersionId": "v1"}]


@pytest.mark.asyncio
async def test_get_active_map_versions_non_list_response_is_empty() -> None:
    """SYNTHETIC defensive check -- no real non-list response ever seen."""
    session = _FakeSession()
    session.queue_response(payload={"unexpected": "shape"})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    result = await client.get_active_map_versions("BLID123")

    assert result == []


@pytest.mark.asyncio
async def test_get_map_geojson_link_url_and_query() -> None:
    """NEW (July 11, third session) -- endpoint confirmed from
    P2MapGeoJSONRequest.java.
    The response shape itself remains unconfirmed -- this test only
    checks URL/query, not which JSON key carries the URL."""
    session = _FakeSession()
    session.queue_response(payload={"some_unconfirmed_key": "https://example.invalid/bundle.tar.gz"})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    result = await client.get_map_geojson_link("map123", "v1")

    call = session.calls[0]
    assert call.method == "GET"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/p2maps/map123/versions/v1/geojson"
    assert call.params == {"response_type": "link"}
    assert result == {"some_unconfirmed_key": "https://example.invalid/bundle.tar.gz"}


@pytest.mark.asyncio
async def test_download_map_bundle_returns_raw_bytes() -> None:
    """NEW (July 11, fifth session) -- deliberately WITHOUT SigV4
    signing, see download_map_bundle()'s docstring."""
    session = _FakeSession()
    fake_bundle_bytes = b"\x1f\x8b\x08\x00fake-gzip-bytes-not-a-real-archive"
    session.queue_response(raw_bytes=fake_bundle_bytes)
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    result = await client.download_map_bundle("https://presigned.example.invalid/bundle.tar.gz?sig=abc")

    assert result == fake_bundle_bytes
    call = session.calls[0]
    assert call.method == "GET"
    assert call.url == "https://presigned.example.invalid/bundle.tar.gz?sig=abc"
    # KEIN SigV4-Header -- bewusst, siehe Docstring
    assert call.headers is None


@pytest.mark.asyncio
async def test_download_map_bundle_error_response_raises() -> None:
    session = _FakeSession()
    session.queue_response(status=403, raw_body="access denied, link expired")
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    with pytest.raises(RestError) as exc_info:
        await client.download_map_bundle("https://presigned.example.invalid/expired.tar.gz")

    assert exc_info.value.status == 403


class TestAnErrorDoesNotCarryTheSignature:
    """0.9.6: a failed bundle download put the whole presigned URL --
    signature, credential and session token -- into the exception text,
    and applications log exceptions."""

    _URL = (
        "https://presigned.example.invalid/p2maps/0123456789ABCDEF/bundle.tgz"
        "?X-Amz-Credential=ASIAEXAMPLEKEY000000&X-Amz-Signature=deadbeef"
    )

    @pytest.mark.asyncio
    async def test_a_failed_download(self) -> None:
        session = _FakeSession()
        session.queue_response(status=403, raw_body="expired")
        client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

        with pytest.raises(RestError) as exc_info:
            await client.download_map_bundle(self._URL)

        text = str(exc_info.value)
        assert "deadbeef" not in text and "ASIAEXAMPLEKEY000000" not in text
        assert "0123456789ABCDEF" not in text
        assert "presigned.example.invalid" in text

    @pytest.mark.asyncio
    async def test_a_failed_request(self) -> None:
        session = _FakeSession()
        session.queue_response(status=404, raw_body="no")
        session._responses[0].url = self._URL
        client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

        with pytest.raises(RestError) as exc_info:
            await client.get_map_metadata("m")

        assert "deadbeef" not in str(exc_info.value)
        assert "HTTP 404 from https://presigned.example.invalid/" in str(exc_info.value)


@pytest.mark.asyncio
async def test_403_without_relogin_raises_immediately() -> None:
    session = _FakeSession()
    session.queue_response(status=403, raw_body="forbidden")
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())  # no relogin

    with pytest.raises(RestError) as exc_info:
        await client.get_map_metadata("map123")

    assert exc_info.value.status == 403
    assert len(session.calls) == 1  # no retry attempted


@pytest.mark.asyncio
async def test_403_with_relogin_retries_once_with_new_credentials() -> None:
    session = _FakeSession()
    session.queue_response(status=403, raw_body="forbidden")
    session.queue_response(payload={"ok": True})  # the retry succeeds

    new_credentials = CloudCredentials(
        access_key_id="NEW_KEY", secret_key="new_secret",
        session_token="new_token", cognito_id="eu-west-1:1",
    )
    relogin_calls = []

    async def fake_relogin():
        relogin_calls.append(1)
        result = type("FakeLoginResult", (), {"credentials": new_credentials})()
        return result

    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials(), relogin=fake_relogin)

    result = await client.get_map_metadata("map123")

    # UPDATED (session 51): get_map_metadata() now returns a parsed P2MapData
    # (see test_get_map_metadata_url_and_response) -- {"ok": True} has no
    # recognized P2MapData field, so this parses to all-None. This test's
    # actual focus is the retry mechanism below, not the parsing itself.
    from roombapy_prime.models import P2MapData

    assert result == P2MapData()
    assert relogin_calls == [1]
    assert len(session.calls) == 2
    # the retried request must be signed with the NEW credentials
    assert session.calls[1].headers["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=NEW_KEY/")


@pytest.mark.asyncio
async def test_403_retry_only_happens_once_not_infinitely() -> None:
    """SYNTHETIC -- confirms _retry=False on the second attempt prevents
    an infinite loop if the new credentials also get a 403."""
    session = _FakeSession()
    session.queue_response(status=403, raw_body="forbidden")
    session.queue_response(status=403, raw_body="still forbidden")

    async def fake_relogin():
        result = type("FakeLoginResult", (), {"credentials": _dummy_credentials()})()
        return result

    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials(), relogin=fake_relogin)

    with pytest.raises(RestError) as exc_info:
        await client.get_map_metadata("map123")

    assert exc_info.value.status == 403
    assert len(session.calls) == 2  # exactly one retry, not more


@pytest.mark.asyncio
async def test_poll_echo_value_url() -> None:
    """Confirmed from base_roomba_config.json (commandId "PollEchoValueCommand,Set")."""
    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.poll_echo_value("BLID123")

    call = session.calls[0]
    assert call.method == "POST"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/robots/BLID123/echo"


@pytest.mark.asyncio
async def test_get_time_estimates_sends_body() -> None:
    """Confirmed from base_roomba_config.json (commandId "GetTimeEstimates")."""
    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.get_time_estimates("BLID123")

    call = session.calls[0]
    assert call.method == "POST"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/time-estimates"
    # `robot_id`, not `assetId`. The old test asserted the latter --
    # a placeholder from when the key was unknown, which quietly read
    # as a confirmed fact for months.
    #
    # Traced from the native format string `{ "%s": "%s" }` with
    # kRobotId as the first substitution.
    assert call.body_json == {"robot_id": "BLID123"}


@pytest.mark.asyncio
async def test_reset_robot_url() -> None:
    """Confirmed from base_roomba_config.json (commandId "ResetRobotCommand")."""
    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.reset_robot("BLID123")

    call = session.calls[0]
    assert call.method == "POST"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/BLID123/reset"


@pytest.mark.asyncio
async def test_get_notifications_query() -> None:
    """Confirmed from base_roomba_config.json (commandId "GetNotifications")."""
    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.get_notifications("BLID123", app_version="2.5.0")

    call = session.calls[0]
    assert call.method == "GET"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/robots/BLID123/timeline"
    assert call.params == {
        "event_type": "HKC",
        "details_type_filter": "all",
        "app_version": "2.5.0",
        "limit": "50",
    }


# =========================================================================
# SSL certificate error clarity (this session, same fix as auth.py --
# see _raise_clear_ssl_error()'s docstring for why this belongs here
# too: _request() is the single chokepoint nearly every endpoint in
# this file goes through).
# =========================================================================


class _NetworkFailingSession:
    """Minimal stand-in that raises a given exception on any
    get/post/put/delete call -- mirrors _FakeSession's method surface.
    Generalized (this session) from the SSL-only _SSLFailingSession to
    also cover ClientConnectorError/ServerTimeoutError."""

    def __init__(self, exc: BaseException) -> None:
        self._exc = exc

    def get(self, *args: object, **kwargs: object) -> None:
        raise self._exc

    def post(self, *args: object, **kwargs: object) -> None:
        raise self._exc

    def put(self, *args: object, **kwargs: object) -> None:
        raise self._exc

    def delete(self, *args: object, **kwargs: object) -> None:
        raise self._exc


def _ssl_error() -> aiohttp.ClientSSLError:
    return aiohttp.ClientSSLError(None, OSError("certificate has expired"))


def _connector_error() -> aiohttp.ClientConnectorError:
    return aiohttp.ClientConnectorError(None, OSError("Name or service not known"))


def _timeout_error() -> aiohttp.ServerTimeoutError:
    return aiohttp.ServerTimeoutError("Connection timeout to host")


@pytest.mark.asyncio
async def test_request_chokepoint_ssl_error_gets_clear_message() -> None:
    """Exercised via get_map_metadata() (any endpoint would do -- all
    go through the same _request() chokepoint)."""
    client = PrimeRestClient(_NetworkFailingSession(_ssl_error()), HTTP_BASE_AUTH, _dummy_credentials())

    with pytest.raises(RestSSLError) as excinfo:
        await client.get_map_metadata("map123")

    # "certificate has expired" -- since 0.4.0 diagnosed as login does,
    # no longer one fixed "almost always temporary" for every cause.
    assert "certificate has expired" in str(excinfo.value)
    assert excinfo.value.reason is ErrorReason.SSL_CERTIFICATE_EXPIRED
    assert isinstance(excinfo.value.__cause__, aiohttp.ClientSSLError)


@pytest.mark.asyncio
async def test_download_map_bundle_ssl_error_gets_clear_message() -> None:
    """download_map_bundle() deliberately bypasses _request() (different,
    unsigned host) -- needs its own SSL wrap, tested separately here."""
    client = PrimeRestClient(_NetworkFailingSession(_ssl_error()), HTTP_BASE_AUTH, _dummy_credentials())

    with pytest.raises(RestSSLError) as excinfo:
        await client.download_map_bundle("https://presigned.example.invalid/bundle.tar.gz")

    assert "certificate" in str(excinfo.value).lower()
    assert isinstance(excinfo.value.__cause__, aiohttp.ClientSSLError)


@pytest.mark.asyncio
async def test_request_chokepoint_connector_error_gets_clear_message() -> None:
    client = PrimeRestClient(_NetworkFailingSession(_connector_error()), HTTP_BASE_AUTH, _dummy_credentials())

    with pytest.raises(RestConnectionError) as excinfo:
        await client.get_map_metadata("map123")

    assert "connect" in str(excinfo.value).lower()
    assert isinstance(excinfo.value.__cause__, aiohttp.ClientConnectorError)


@pytest.mark.asyncio
async def test_download_map_bundle_connector_error_gets_clear_message() -> None:
    client = PrimeRestClient(_NetworkFailingSession(_connector_error()), HTTP_BASE_AUTH, _dummy_credentials())

    with pytest.raises(RestConnectionError) as excinfo:
        await client.download_map_bundle("https://presigned.example.invalid/bundle.tar.gz")

    assert isinstance(excinfo.value.__cause__, aiohttp.ClientConnectorError)


@pytest.mark.asyncio
async def test_request_chokepoint_timeout_error_gets_clear_message() -> None:
    client = PrimeRestClient(_NetworkFailingSession(_timeout_error()), HTTP_BASE_AUTH, _dummy_credentials())

    with pytest.raises(RestTimeoutError) as excinfo:
        await client.get_map_metadata("map123")

    assert "too long" in str(excinfo.value).lower()
    assert isinstance(excinfo.value.__cause__, aiohttp.ServerTimeoutError)


@pytest.mark.asyncio
async def test_download_map_bundle_timeout_error_gets_clear_message() -> None:
    client = PrimeRestClient(_NetworkFailingSession(_timeout_error()), HTTP_BASE_AUTH, _dummy_credentials())

    with pytest.raises(RestTimeoutError) as excinfo:
        await client.download_map_bundle("https://presigned.example.invalid/bundle.tar.gz")

    assert isinstance(excinfo.value.__cause__, aiohttp.ServerTimeoutError)


# ── every transport failure is a RestError (0.4.0) ─────────────────────────
#
# Measured before this: against a local server, a connection dropped
# mid-answer escaped as aiohttp.ServerDisconnectedError and a timeout from
# the caller's session as a bare TimeoutError -- past every `except
# RestError` and `except RoombaError`.


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exc", "expected", "reason"),
    [
        (aiohttp.ServerDisconnectedError(), RestConnectionError, ErrorReason.CONNECTION_BROKEN),
        (aiohttp.ClientPayloadError("transfer cut short"), RestConnectionError,
         ErrorReason.CONNECTION_BROKEN),
        (aiohttp.ClientOSError(104, "Connection reset by peer"), RestConnectionError,
         ErrorReason.CONNECTION_BROKEN),
        (aiohttp.ClientConnectorError(None, OSError("Name or service not known")), RestConnectionError,
         ErrorReason.CONNECTION_FAILED),
        (TimeoutError(), RestTimeoutError, ErrorReason.TIMEOUT),
    ],
    ids=["server-disconnected", "payload-cut", "connection-reset", "no-connection", "bare-timeout"],
)
@pytest.mark.parametrize("call", ["request", "bundle"])
async def test_every_transport_failure_is_a_cloud_error(exc, expected, reason, call) -> None:
    """`reason` separates the two RestConnectionError cases a person is
    told different things about: a connection that broke off, and none
    at all."""
    from roombapy_prime.errors import RoombaError

    client = PrimeRestClient(_NetworkFailingSession(exc), HTTP_BASE_AUTH, _dummy_credentials())

    with pytest.raises(expected) as excinfo:
        if call == "request":
            await client.get_map_metadata("map123")
        else:
            await client.download_map_bundle("https://presigned.example.invalid/bundle.tar.gz")

    assert isinstance(excinfo.value, RoombaError)
    assert excinfo.value.__cause__ is exc
    assert excinfo.value.reason is reason


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "expected", "reason"),
    [
        (502, RestServerError, ErrorReason.SERVER_ERROR),
        (404, RestClientError, ErrorReason.REQUEST_REFUSED),
        (200, RestError, ErrorReason.RESPONSE_MALFORMED),
    ],
    ids=["502", "404", "200-not-json"],
)
async def test_a_response_error_is_a_rest_error_not_a_connection_error(status, expected, reason) -> None:
    """The server answered; calling that a broken connection would send
    someone to check their network for nothing. An error status gets its
    HTTP class; a 200 whose body is the problem stays a plain RestError."""
    exc = aiohttp.ContentTypeError(None, (), status=status, message="text/html")
    client = PrimeRestClient(_NetworkFailingSession(exc), HTTP_BASE_AUTH, _dummy_credentials())

    with pytest.raises(RestError) as excinfo:
        await client.get_map_metadata("map123")

    assert type(excinfo.value) is expected
    assert not isinstance(excinfo.value, RestConnectionError)
    assert excinfo.value.status == status
    assert excinfo.value.reason is reason


# ── HTTP status as error classes (0.4.0) ───────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (400, RestClientError), (404, RestClientError), (409, RestClientError),
        (429, RestRateLimitedError),
        (500, RestServerError), (502, RestServerError), (503, RestServerError),
    ],
)
@pytest.mark.parametrize("call", ["request", "bundle"])
async def test_each_error_status_has_its_class(status, expected, call) -> None:
    session = _FakeSession()
    session.queue_response(status=status, raw_body="server said no")
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    with pytest.raises(expected) as excinfo:
        if call == "request":
            await client.get_map_metadata("map123")
        else:
            await client.download_map_bundle("https://presigned.example.invalid/bundle.tar.gz")

    assert isinstance(excinfo.value, RestHTTPError)
    assert excinfo.value.status == status
    assert excinfo.value.reason is reason_for_status(status)
    assert excinfo.value.raw_response == "server said no"


@pytest.mark.asyncio
async def test_a_403_the_relogin_did_not_cure_is_a_client_error() -> None:
    session = _FakeSession()
    session.queue_response(status=403, raw_body="forbidden")
    session.queue_response(status=403, raw_body="still forbidden")

    async def relogin():
        result = MagicMock()
        result.credentials = _dummy_credentials()
        return result

    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials(), relogin=relogin)

    with pytest.raises(RestClientError) as excinfo:
        await client.get_map_metadata("map123")

    assert excinfo.value.status == 403
    assert len(session.calls) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("12", 12.0),
        ("0", 0.0),
        ("-5", 0.0),
        ("Wed, 21 Oct 2015 07:28:00 GMT", 0.0),  # a date in the past: go now
        ("soon", None),
        (None, None),
    ],
    ids=["seconds", "zero", "negative", "past-date", "garbage", "absent"],
)
async def test_a_429_carries_the_wait_the_server_asked_for(header, expected) -> None:
    session = _FakeSession()
    session.queue_response(
        status=429, raw_body="slow down",
        headers={"Retry-After": header} if header is not None else {},
    )
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    with pytest.raises(RestRateLimitedError) as excinfo:
        await client.get_map_metadata("map123")

    assert excinfo.value.retry_after == expected


def test_a_future_retry_after_date_is_the_seconds_until_then() -> None:
    import datetime
    import email.utils

    from roombapy_prime.rest_client import _retry_after_seconds

    in_a_minute = datetime.datetime.now(datetime.UTC) + datetime.timedelta(seconds=60)
    seconds = _retry_after_seconds(email.utils.format_datetime(in_a_minute, usegmt=True))

    assert seconds is not None and 55 <= seconds <= 60


class _SlowResponse:
    def __init__(self, delay: float, status: int = 200, body: str = "{}") -> None:
        self.status = status
        self.url = ""
        self._delay = delay
        self._body = body

    async def text(self) -> str:
        return self._body

    async def read(self) -> bytes:
        return self._body.encode()

    async def __aenter__(self) -> _SlowResponse:
        await asyncio.sleep(self._delay)
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None


class _SlowSession:
    """Answers after `delay` seconds; `statuses` in order, then 200."""

    def __init__(self, delay: float, statuses: list[int] | None = None) -> None:
        self._delay = delay
        self._statuses = list(statuses or [])
        self.calls = 0

    def get(self, *args: object, **kwargs: object) -> _SlowResponse:
        self.calls += 1
        status = self._statuses.pop(0) if self._statuses else 200
        return _SlowResponse(self._delay, status)


@pytest.mark.asyncio
@pytest.mark.parametrize("call", ["request", "bundle"])
async def test_a_request_that_takes_too_long_is_a_timeout(call) -> None:
    client = PrimeRestClient(
        _SlowSession(delay=1.0), HTTP_BASE_AUTH, _dummy_credentials(), request_timeout=0.05
    )

    with pytest.raises(RestTimeoutError):
        if call == "request":
            await client.get_map_metadata("map123")
        else:
            await client.download_map_bundle("https://presigned.example.invalid/bundle.tar.gz")


@pytest.mark.asyncio
async def test_the_default_timeout_is_thirty_seconds_and_none_means_no_limit() -> None:
    assert PrimeRestClient(None, HTTP_BASE_AUTH, _dummy_credentials())._request_timeout == 30.0
    client = PrimeRestClient(
        _SlowSession(delay=0.05), HTTP_BASE_AUTH, _dummy_credentials(), request_timeout=None
    )
    await client.get_map_metadata("map123")


@pytest.mark.asyncio
async def test_a_slow_relogin_does_not_eat_the_requests_time() -> None:
    """The relogin runs outside the timeout, and the retry gets its own."""
    from roombapy_prime.auth import LoginResult

    async def slow_relogin() -> LoginResult:
        await asyncio.sleep(0.3)
        result = MagicMock(spec=LoginResult)
        result.credentials = _dummy_credentials()
        return result

    session = _SlowSession(delay=0.05, statuses=[403])
    client = PrimeRestClient(
        session, HTTP_BASE_AUTH, _dummy_credentials(),
        relogin=slow_relogin, request_timeout=0.2,
    )

    await client.get_map_metadata("map123")

    assert session.calls == 2


class TestEditMapResponseType:
    """`response_type` is the least-verified part of the map-edit
    request, and a real edit keeps failing with HTTP 500.

    Two field runs (DaRealGuGu) resent two untouched zones and got a
    500 both times -- once with a payload carrying a genuine extra
    coordinate, and again after that was corrected. So the extra point
    was a real deviation from the documented format but demonstrably
    not the cause.

    "link" asks the server for a presigned DOWNLOAD url. That is
    confirmed for FETCHING a map; on an EDIT it may be meaningless.
    This module's own docstring flagged it as unverified from the
    start, which is why it became a parameter rather than a silently
    changed default -- swapping one unverified guess for another would
    leave us equally uninformed."""

    def _client(self):
        from unittest.mock import AsyncMock

        from roombapy_prime.rest_client import PrimeRestClient

        client = PrimeRestClient(_FakeSession(), "https://auth.example", _dummy_credentials())  # type: ignore[arg-type]
        client._request = AsyncMock(return_value={"ok": True})
        return client

    def _command(self):
        from unittest.mock import MagicMock

        command = MagicMock()
        command.to_v1_command_body.return_value = {"command": "set_virtual_wall", "params": {}}
        return command

    def _body(self, client):
        return client._request.call_args.kwargs["body"]

    @pytest.mark.asyncio
    async def test_the_default_still_sends_link(self):
        """Unchanged behaviour for existing callers -- this is a new
        option, not a new default."""
        client = self._client()

        await client.edit_map("MAP1", self._command())

        assert self._body(client)["response_type"] == "link"

    @pytest.mark.asyncio
    async def test_none_omits_the_key_entirely(self):
        """Not an empty string, not null -- the key must be absent, so
        the server sees a request that never mentions it."""
        client = self._client()

        await client.edit_map("MAP1", self._command(), response_type=None)

        assert "response_type" not in self._body(client)

    @pytest.mark.asyncio
    async def test_an_explicit_value_is_passed_through(self):
        client = self._client()

        await client.edit_map("MAP1", self._command(), response_type="binary")

        assert self._body(client)["response_type"] == "binary"

    @pytest.mark.asyncio
    async def test_the_command_body_is_unaffected_by_the_variant(self):
        """The point of varying only the envelope: if a variant works,
        it has to be the envelope that mattered, not the command."""
        client = self._client()

        bodies = []
        for response_type in (None, "link", "binary"):
            await client.edit_map("MAP1", self._command(), response_type=response_type)
            bodies.append(self._body(client)["edit_cmd"])

        assert bodies[0] == bodies[1] == bodies[2]


@pytest.mark.asyncio
async def test_update_schedules_was_never_affected_by_the_create_bug() -> None:
    """The two paths disagreed about a shape only one of them had
    confirmed, in the same module.

    create_schedules() takes ScheduleOptions and put them straight into
    the array -- wrong. update_schedules() takes HouseholdSchedule, and
    HouseholdSchedule.to_json() already emits {schedule_id, options} --
    right, by accident of which type each signature happened to take.

    That is why toggling a schedule worked in the field for months
    while creating one never did. Worth a test of its own so a future
    refactor cannot quietly align them on the wrong shape.
    """
    from roombapy_prime.models.schedules_dnd import HouseholdSchedule

    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.update_schedules("hh1", "hs1", [
        HouseholdSchedule.from_json(
            {"schedule_id": "s1", "options": {"name": "Morning", "enabled": False}}
        )
    ])

    entry = session.calls[0].body_json["schedules"][0]
    assert set(entry) == {"schedule_id", "options"}
    assert entry["schedule_id"] == "s1"
    assert entry["options"]["enabled"] is False


class TestFavouritesParseWhicheverSpellingArrives:
    """The model's own `to_json` disagreed with this parser. It writes
    `default`, `deleted`, `hidden` and `commanddefs`; the parser read
    `favorite_id`, `display_order` and `modification_secs`. Both were
    written from the app's source, and the parser's docstring admitted
    nobody had seen a real response.

    A favourite whose id does not parse is dropped by the caller -- so a
    mismatch produces an account with no favourites rather than an
    error. @chairstacker has seven and saw no buttons.
    """

    def _parsed(self, raw):
        from roombapy_prime.rest_client import PrimeRestClient

        return PrimeRestClient._favorite_from_json(raw)

    def test_the_spelling_the_model_itself_writes(self):
        favorite = self._parsed({"favoriteid": "F1", "name": "Kitchen"})

        assert favorite.favorite_id == "F1"

    def test_the_spelling_the_parser_expected(self):
        favorite = self._parsed({"favorite_id": "F2", "name": "Hall"})

        assert favorite.favorite_id == "F2"

    def test_a_bare_id_also_works(self):
        assert self._parsed({"id": "F3"}).favorite_id == "F3"

    def test_command_defs_under_either_name(self):
        assert self._parsed({"favoriteid": "F", "commanddefs": []}) is not None
        assert self._parsed({"favoriteid": "F", "command_defs": []}) is not None

    def test_nothing_recognisable_leaves_the_id_empty(self):
        """The caller drops those, which is right -- a favourite with no
        id cannot be run."""
        assert self._parsed({"name": "Nameless"}).favorite_id is None

    def test_the_first_spelling_present_wins(self):
        """Both at once should not be ambiguous. Order is the order
        given, and the app's own is first."""
        favorite = self._parsed({"favoriteid": "A", "favorite_id": "B"})

        assert favorite.favorite_id == "A"


class TestTheTimeEstimateBodyHasFourFields:
    """`TimeEstimatesRequestBody` declares `robot_id`, `smart_map_id`,
    `region_id` and `zone_id`. This client sent one.

    Sending only `robot_id` asks for every estimate on every map — which
    works, and is what a caller wanting one room's number pays for.
    """

    async def _body(self, **kwargs):
        from unittest.mock import AsyncMock, patch

        from roombapy_prime.rest_client import PrimeRestClient

        client = PrimeRestClient(_FakeSession(), "https://x", _dummy_credentials())  # type: ignore[arg-type]
        with patch.object(
            client, "_request", AsyncMock(return_value={}), create=True
        ) as req:
            await PrimeRestClient.get_time_estimates(client, "BLID", **kwargs)
        return req.await_args.kwargs["body"]

    @pytest.mark.asyncio
    async def test_the_broad_request_is_unchanged(self):
        """The shape field-confirmed on two accounts."""
        assert await self._body() == {"robot_id": "BLID"}

    @pytest.mark.asyncio
    async def test_a_map_can_be_named(self):
        body = await self._body(smart_map_id="M1")

        assert body == {"robot_id": "BLID", "smart_map_id": "M1"}

    @pytest.mark.asyncio
    async def test_a_room_can_be_named(self):
        body = await self._body(smart_map_id="M1", region_id="11")

        assert body["region_id"] == "11"

    @pytest.mark.asyncio
    async def test_none_means_omitted_not_null(self):
        """A JSON null is a value the server may reject; an absent key
        is what the DTO's nullability actually describes."""
        body = await self._body(zone_id=None)

        assert "zone_id" not in body


class TestThePartResetCarriesTheAppsBody:
    """0.6.0. The body is `AssetResetHealthPayloadDto`: `parts`, a list
    of `AssetPartResetDto` (`part_id`, `counter`), and nothing else.

    0.5.0 sent `robot_id` and `num_parts` as well -- the fields of
    `AssetHealthResetDto`, which is what the request ANSWERS with, not
    what it sends. A body modelled on the response.
    """

    async def _body(self, part_ids, counters=None):
        from unittest.mock import AsyncMock, patch

        from roombapy_prime.rest_client import PrimeRestClient

        client = PrimeRestClient(_FakeSession(), "https://x", _dummy_credentials())  # type: ignore[arg-type]
        with patch.object(
            client, "_request", AsyncMock(return_value={}), create=True
        ) as req:
            await PrimeRestClient.reset_robot_parts(
                client, "BLID", part_ids, counters
            )
        return req.await_args.kwargs["body"]

    @pytest.mark.asyncio
    async def test_the_body_is_parts_and_nothing_else(self):
        """The app's own request: one part, counter 0."""
        assert await self._body(["35"]) == {"parts": [{"part_id": "35", "counter": 0}]}

    @pytest.mark.asyncio
    async def test_several_parts_are_sent_as_objects_not_strings(self):
        body = await self._body(["67", "72"])

        assert body["parts"] == [
            {"part_id": "67", "counter": 0},
            {"part_id": "72", "counter": 0},
        ]

    @pytest.mark.asyncio
    async def test_an_explicit_counter_wins_over_the_default(self):
        body = await self._body(["67", "72"], {"72": 5})

        assert body["parts"] == [
            {"part_id": "67", "counter": 0},
            {"part_id": "72", "counter": 5},
        ]

    @pytest.mark.asyncio
    async def test_numeric_ids_and_counter_keys_match(self):
        """A caller holding part ids as numbers: the id goes out as a
        string, and its counter is still found."""
        body = await self._body([72], {72: 5})

        assert body["parts"] == [{"part_id": "72", "counter": 5}]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("part_ids", [[], [""]])
    async def test_no_part_is_an_error_not_a_request(self, part_ids):
        """There is no "reset everything" body; 0.5.0's `robot_id`-only
        request named nothing to reset."""
        with pytest.raises(ValueError, match="at least one part id"):
            await self._body(part_ids)


class TestThePartsCatalogue:
    """0.6.0: the content host's catalogue, unauthenticated as the app's
    `ContentStackHost` is, so no SigV4 headers."""

    _ANSWER = {
        "buyPartsUrl": "https://store.example/parts",
        "parts": [
            {
                "part_id": "30", "part_name": "Filter", "part_name_id": "care_filter_dmc",
                "sku": "4419682,4639161", "clean_interval": "",
                "clean_interval_text_id": "clean_interval_1_2_weeks_dmc",
                "replace_interval": "", "replace_interval_text_id": None,
                "image": "filter", "guide_url": "https://help.example/web/parts/30.html",
                "buy_url": "https://directory.example/30", "robot_health_image": None,
                "robot_health_description_id": None, "scripted_ID": None,
                "part_category": None,
            },
            {"part_id": 31, "counter_enabled": False},
            "not a part",
        ],
    }

    @pytest.mark.asyncio
    async def test_the_request_is_unsigned_on_the_content_host(self) -> None:
        session = _FakeSession()
        session.queue_response(payload=self._ANSWER)
        client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

        catalog = await client.get_parts_catalog("R980020", "de-DE", "DE")

        call = session.calls[0]
        assert (call.method, call.url) == (
            "GET", "https://content-prod.iot.irobotapi.com/v2/de-DE/DE/R980020/parts"
        )
        assert call.headers == {"Content-Type": "application/json"}
        assert catalog.buy_parts_url == "https://store.example/parts"

    @pytest.mark.asyncio
    async def test_every_known_field_is_read(self) -> None:
        session = _FakeSession()
        session.queue_response(payload=self._ANSWER)
        client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

        catalog = await client.get_parts_catalog("R980020")

        assert session.calls[0].url.endswith("/v2/en-US/US/R980020/parts")
        assert [p.part_id for p in catalog.parts] == ["30", "31"]
        part = catalog.part("30")
        assert part is not None
        assert (part.part_name, part.sku, part.clean_interval_text_id) == (
            "Filter", "4419682,4639161", "clean_interval_1_2_weeks_dmc"
        )
        assert (part.guide_url, part.buy_url, part.image) == (
            "https://help.example/web/parts/30.html", "https://directory.example/30", "filter"
        )
        assert part.counter_enabled is None
        assert catalog.part(31) is not None
        assert catalog.part("31").counter_enabled is False
        assert catalog.part("99") is None

    @pytest.mark.asyncio
    async def test_path_segments_are_escaped(self) -> None:
        session = _FakeSession()
        session.queue_response(payload={})
        client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

        catalog = await client.get_parts_catalog("../x", "en/US", "US")

        assert session.calls[0].url == (
            "https://content-prod.iot.irobotapi.com/v2/en%2FUS/US/..%2Fx/parts"
        )
        assert catalog.parts == []

    @pytest.mark.asyncio
    async def test_an_http_error_is_a_rest_error(self) -> None:
        session = _FakeSession()
        session.queue_response(status=404, raw_body="not found")
        client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

        with pytest.raises(RestHTTPError):
            await client.get_parts_catalog_raw("X")


class TestFavouritesArriveInTwoShapes:
    """@chairstacker's two favourites appear as buttons on Roomba+
    v3.5.1 and not on the alpha — the same account, the same endpoint,
    two answers.

    v3.5.1 reaches `/v1/user/favorites` through the Classic cloud
    client, which does:

        result if isinstance(result, list) else result.get("favorites", [])

    This side returned `[]` for the object form. **That unwrap has been
    in the Classic path since it was written**, so the wrapped shape is
    not new server behaviour — this side simply never handled it.
    """

    async def _favourites(self, response):
        from unittest.mock import AsyncMock, patch

        from roombapy_prime.rest_client import PrimeRestClient

        client = PrimeRestClient(_FakeSession(), "https://x", _dummy_credentials())  # type: ignore[arg-type]
        with patch.object(
            client, "_request", AsyncMock(return_value=response), create=True
        ):
            return await PrimeRestClient.get_favorites(client)

    @pytest.mark.asyncio
    async def test_a_bare_list_still_works(self):
        result = await self._favourites([{"favoriteid": "F1", "name": "Kitchen"}])

        assert len(result) == 1

    @pytest.mark.asyncio
    async def test_an_object_wrapping_the_list_is_unwrapped(self):
        """The shape the Classic path has always handled."""
        result = await self._favourites(
            {"favorites": [{"favoriteid": "F1", "name": "Kitchen"}]}
        )

        assert len(result) == 1
        assert result[0].name == "Kitchen"

    @pytest.mark.asyncio
    async def test_an_object_without_the_key_is_empty_not_a_crash(self):
        assert await self._favourites({"error": "nope"}) == []

    @pytest.mark.asyncio
    async def test_neither_shape_is_reported_rather_than_swallowed(self):
        """A string or a number is not "no favourites" -- it is a
        response nobody expected, and it should say so."""
        assert await self._favourites("nonsense") == []


class TestTheResetBodyIsAvailableButNotForced:
    """`ResetRequest$Body` declares `robot_password`, `synchronous` and
    `send_wipe`. This endpoint sent no body at all, so `send_wipe` — the
    field that decides how destructive a reset is — was left to a server
    default nobody here knows.

    Default behaviour is unchanged on purpose. Nothing has ever called
    this endpoint, and switching an untested call to a different
    untested one is a poor trade on an operation that may wipe a robot.
    """

    async def _sent(self, **kwargs):
        from unittest.mock import AsyncMock, patch

        from roombapy_prime.rest_client import PrimeRestClient

        client = PrimeRestClient(_FakeSession(), "https://x", _dummy_credentials())  # type: ignore[arg-type]
        with patch.object(
            client, "_request", AsyncMock(return_value={}), create=True
        ) as req:
            await PrimeRestClient.reset_robot(client, "BLID", **kwargs)
        return req.await_args

    @pytest.mark.asyncio
    async def test_no_arguments_still_sends_no_body(self):
        call = await self._sent()

        assert "body" not in call.kwargs

    @pytest.mark.asyncio
    async def test_send_wipe_false_is_expressible(self):
        """The conservative choice, and the one worth trying first if
        this is ever exercised."""
        call = await self._sent(send_wipe=False)

        assert call.kwargs["body"] == {"send_wipe": False}

    @pytest.mark.asyncio
    async def test_all_three_fields_go_out_when_given(self):
        call = await self._sent(
            robot_password="pw", synchronous=True, send_wipe=True
        )

        assert call.kwargs["body"] == {
            "robot_password": "pw",
            "synchronous": True,
            "send_wipe": True,
        }


class TestTheRawMapEndpointWasNeverImplemented:
    """`_MapFetcherServiceChannel` lists `fetchMapRawData` beside
    `fetchMapGeoJson`, and only one of the two existed here — the
    GeoJSON one, because that is the one a bundle search turned up.

    Found by diffing the app's service channels against this client, a
    comparison nobody had made. Reading the research prose did not
    surface it; the channel list is data, and data can be diffed.
    """

    async def _url(self, **kwargs):
        from unittest.mock import AsyncMock, patch

        from roombapy_prime.rest_client import PrimeRestClient

        client = PrimeRestClient(_FakeSession(), "https://x", _dummy_credentials())  # type: ignore[arg-type]
        with patch.object(
            client, "_request", AsyncMock(return_value={}), create=True
        ) as req:
            await PrimeRestClient.get_map_raw_link(client, "m1", "v2", **kwargs)
        return req.await_args

    @pytest.mark.asyncio
    async def test_it_is_the_geojson_url_with_raw(self):
        call = await self._url()

        assert call.args[1].endswith("/v1/p2maps/m1/versions/v2/raw")

    @pytest.mark.asyncio
    async def test_the_response_type_is_forwarded(self):
        call = await self._url()

        assert call.kwargs["query"] == {"response_type": "link"}

    @pytest.mark.asyncio
    async def test_it_can_be_asked_for_without_a_link(self):
        call = await self._url(response_type=None)

        assert call.kwargs["query"] == {}


class TestFirmwareCatalogueParameters:
    """The 403 was the wrong host, not a permission.

    We called `/v2/firmware` against `httpBaseAuth` (the SigV4 gateway)
    and read the 403 as "the consumer role has no invoke rights" —
    correct reading, wrong conclusion. The catalogue is on the content
    host and needs no auth.

    Found by samm-git/irobot-explore's reconstruction of app 1.6.0 and
    confirmed against 3.0.0's own `FirmwareRequest`, which declares
    **six** parameters where the reference names four.
    """

    @staticmethod
    async def _url(**kwargs):
        from roombapy_prime.rest_client import PrimeRestClient

        session = _FakeSession()
        session.queue_response(payload={})
        client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())  # type: ignore[arg-type]
        await client.get_firmware_raw(**kwargs)
        [call] = session.calls
        # Another host than the account's: the login has no business there.
        assert not {name.lower() for name in call.headers} & {"authorization", "x-amz-security-token"}
        return call.url

    @pytest.mark.asyncio
    async def test_it_uses_the_content_host(self):
        url = await self._url(sku="W155040")

        assert url.startswith("https://content-prod.iot.irobotapi.com/v2/firmware")

    @pytest.mark.asyncio
    async def test_the_plus_in_a_version_is_encoded(self):
        """`p25-705+9.3.6+I3.8.149` -- an unencoded `+` becomes a space
        and the lookup silently misses."""
        url = await self._url(software_ver="p25-705+9.3.6+I3.8.149")

        assert "%2B" in url
        assert "+9.3.6" not in url

    @pytest.mark.asyncio
    async def test_optional_parameters_are_omitted(self):
        """`FirmwareRequest` sets four of six only when non-null.
        Sending `track=prod&dockFwVer=` unconditionally is a guess about
        defaults, not what the app does."""
        url = await self._url(sku="W155040")

        for key in ("track", "dockFwVer", "dockFwVerSec", "dockHwRev"):
            assert key not in url

    @pytest.mark.asyncio
    async def test_the_two_the_reference_missed_are_available(self):
        url = await self._url(
            sku="W155040", dock_fw_ver_sec="2", dock_hw_rev="A"
        )

        assert "dockFwVerSec=2" in url
        assert "dockHwRev=A" in url


# ── Classic parity (0.4.0) ─────────────────────────────────────────────────
#
# The Classic calls moved here from ha_roomba_plus' cloud_api.py must send
# what 4.2.12 sent -- that request is the one confirmed on Classic robots.
# The expected signatures below were recorded from cloud_api.py of
# ha_roomba_plus 4.2.12 with the same host, credentials and clock, so an
# equal signature proves an equal canonical request: method, path, every
# query key and value, and the body bytes. The query and body are also
# checked directly, so a failure says which part moved.
#
# Cross-checked once against a live local aiohttp server as well: both
# implementations put the same raw path and query on the wire, key order
# included.

import datetime as _dt
from pathlib import Path
from unittest.mock import patch

from roombapy_prime import aws_sigv4

_CLASSIC_FIXTURES = Path(__file__).parent / "fixtures"
_FROZEN = _dt.datetime(2026, 9, 24, 12, 0, 0, tzinfo=_dt.UTC)


class _FrozenDatetime(_dt.datetime):
    @classmethod
    def now(cls, tz=None):  # type: ignore[override]
        return _FROZEN


def _signature(call: _RecordedCall) -> str:
    assert call.headers is not None
    return call.headers["Authorization"].split("Signature=")[1]


def _classic_fixture(name: str):
    return json.loads((_CLASSIC_FIXTURES / name).read_text(encoding="utf-8"))


@pytest.mark.asyncio
async def test_classic_get_pmaps_matches_4_2_12_and_parses_capture() -> None:
    session = _FakeSession()
    session.queue_response(raw_body=json.dumps(_classic_fixture("classic_pmaps_i3plus.json")))
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    with patch.object(aws_sigv4, "datetime", _FrozenDatetime):
        result = await client.get_pmaps("BLID1")

    call = session.calls[0]
    assert (call.method, call.url) == ("GET", f"{HTTP_BASE_AUTH}/v1/BLID1/pmaps")
    assert call.params == {"visible": "true", "activeDetails": "2"}
    assert _signature(call) == "cc35dc4170f87a9721229eb465660c29a772501fdbaa739c2542f74084f4e233"
    assert len(result) == 1
    assert {"pmap_id", "active_pmapv_id", "active_pmapv_details"} <= set(result[0])


@pytest.mark.asyncio
async def test_classic_get_pmaps_non_list_is_empty() -> None:
    session = _FakeSession()
    session.queue_response(payload={"unexpected": True})
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    assert await client.get_pmaps("BLID1") == []


@pytest.mark.asyncio
async def test_classic_get_pmap_umf_matches_4_2_12() -> None:
    """SYNTHETIC response: no capture of this endpoint's answer exists
    (the integration's UMF fixture is a mission map, see fixtures/README)."""
    session = _FakeSession()
    session.queue_response(payload={"format_version": 1, "maps": []})
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    with patch.object(aws_sigv4, "datetime", _FrozenDatetime):
        result = await client.get_pmap_umf("BLID1", "PM1", "V1")

    call = session.calls[0]
    assert call.url == f"{HTTP_BASE_AUTH}/v1/BLID1/pmaps/PM1/versions/V1/umf"
    assert call.params == {"activeDetails": "2"}
    assert _signature(call) == "192725f36bd74d0539122420838a71ea2a937db2a193965edbc5acddbdb485b5"
    assert result == {"format_version": 1, "maps": []}


@pytest.mark.asyncio
@pytest.mark.parametrize("body", ["[]", "[1]", '"x"', "", "{}"],
                         ids=["empty-list", "list", "text", "empty-body", "empty-object"])
async def test_classic_get_pmap_umf_without_a_map_is_an_error_not_an_empty_map(body) -> None:
    """An empty dict would be drawn as a blank map; ha_roomba_plus
    reported the map as unavailable instead, and still should. An empty
    body is the sly one: the request layer turns it into `{}`."""
    session = _FakeSession()
    session.queue_response(raw_body=body)
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    with pytest.raises(RestError, match="not a non-empty object") as excinfo:
        await client.get_pmap_umf("BLID1", "PM1", "V1")

    assert excinfo.value.reason is ErrorReason.RESPONSE_MALFORMED


@pytest.mark.asyncio
async def test_classic_mission_history_matches_4_2_12_and_returns_the_list() -> None:
    session = _FakeSession()
    session.queue_response(
        raw_body=json.dumps(_classic_fixture("classic_missionhistory_i3plus.json"))
    )
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    with patch.object(aws_sigv4, "datetime", _FrozenDatetime):
        result = await client.get_mission_history(
            "BLID1",
            app_id="IOS-APPID",
            filter_type="omit_quickly_canceled_not_scheduled",
            supported_done_codes=["dndEnd", "returnHomeEnd"],
            count=50,
            before=1780000000,
        )

    call = session.calls[0]
    assert call.url == f"{HTTP_BASE_AUTH}/v1/BLID1/missionhistory"
    # Order is part of "the same request": dicts keep insertion order and
    # aiohttp writes the query in that order.
    assert list(call.params.items()) == [
        ("app_id", "IOS-APPID"),
        ("filterType", "omit_quickly_canceled_not_scheduled"),
        ("supportedDoneCodes", "dndEnd,returnHomeEnd"),
        ("count", "50"),
        ("before", "1780000000"),
    ]
    assert _signature(call) == "2cbfe39884de19c6622c0fa6a6d3c7c5a941aa7f45d67663306360de5f88269b"
    assert isinstance(result, list) and len(result) == 3


@pytest.mark.asyncio
async def test_classic_robot_parts_read_matches_4_2_12_and_parses_capture() -> None:
    session = _FakeSession()
    session.queue_response(raw_body=json.dumps(_classic_fixture("classic_parts_i3plus.json")))
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    with patch.object(aws_sigv4, "datetime", _FrozenDatetime):
        result = await client.get_robot_parts("BLID1")

    assert _signature(session.calls[0]) == (
        "25c5dae5e04c05a8bada28ac0013ff9d15434cd53e01d7e596f6d3698c2ce641"
    )
    assert result.num_parts == 4
    assert {p.part_id for p in result.parts} == {"35", "36", "37", "139"}
    assert all(p.count_used is not None for p in result.parts)


@pytest.mark.asyncio
async def test_classic_set_robot_part_counter_matches_4_2_12_byte_for_byte() -> None:
    session = _FakeSession()
    session.queue_response(payload={"robot_id": "BLID1", "num_parts": 1, "parts": []})
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    with patch.object(aws_sigv4, "datetime", _FrozenDatetime):
        result = await client.set_robot_part_counter("BLID1", "35", 0)

    call = session.calls[0]
    assert (call.method, call.url) == ("POST", f"{HTTP_BASE_AUTH}/v1/robots/BLID1/parts")
    assert call.data == b'{"parts":[{"part_id":"35","counter":0}]}'
    assert _signature(call) == "4968bb135d7e1cbbf1d5e980d36e04b0e2466626c72e35e9adfd1135029cb849"
    assert result["num_parts"] == 1


@pytest.mark.asyncio
async def test_prime_bodies_keep_their_spacing() -> None:
    """compact_body is Classic's; the Prime writes keep json.dumps()'s
    default, the bytes their own field tests sent."""
    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.reset_robot_parts("BLID1", ["35"])

    assert session.calls[0].data == b'{"parts": [{"part_id": "35", "counter": 0}]}'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path", "expected_signature"),
    [
        ("get_favorites_raw", "/v1/user/favorites",
         "9956b526066ce18e691e232e4406a3b27d52da67024e126c1b77978e042b5b83"),
        ("get_automations_raw", "/v1/user/automations",
         "b229f6a327460045cd8a107d85b763d6f618ae3f55a14df7e580520391a04021"),
        ("get_favorites", "/v1/user/favorites",
         "9956b526066ce18e691e232e4406a3b27d52da67024e126c1b77978e042b5b83"),
        ("get_automations", "/v1/user/automations",
         "b229f6a327460045cd8a107d85b763d6f618ae3f55a14df7e580520391a04021"),
    ],
)
async def test_classic_account_reads_match_4_2_12(
    method: str, path: str, expected_signature: str
) -> None:
    """Called with no arguments, as the integration will: Classic's
    favorites default is no app_edition (the Prime client's is 1)."""
    session = _FakeSession()
    session.queue_response(raw_body="[]")
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    with patch.object(aws_sigv4, "datetime", _FrozenDatetime):
        await getattr(client, method)()

    call = session.calls[0]
    assert call.url == f"{HTTP_BASE_AUTH}{path}"
    assert not call.params
    assert _signature(call) == expected_signature


# ── One base, two generations (0.4.0) ──────────────────────────────────────


def test_both_clients_share_the_base_and_keep_to_their_generation() -> None:
    """Each client offers only what its generation answers. A Classic
    robot has no p2maps and a Prime robot no pmaps, and a method that
    exists on the wrong client is one somebody will call."""
    assert issubclass(PrimeRestClient, CloudRestClient)
    assert issubclass(ClassicRestClient, CloudRestClient)
    for classic_only in ("get_pmaps", "get_pmap_umf", "set_robot_part_counter"):
        assert hasattr(ClassicRestClient, classic_only)
        assert not hasattr(PrimeRestClient, classic_only), classic_only
    for prime_only in ("get_active_map_versions", "reset_robot_parts", "get_schedules"):
        assert hasattr(PrimeRestClient, prime_only)
        assert not hasattr(ClassicRestClient, prime_only), prime_only
    for shared in ("get_robot_parts", "get_favorites_raw", "get_automations_raw"):
        assert shared in vars(CloudRestClient), shared


@pytest.mark.asyncio
async def test_prime_favorites_default_is_unchanged() -> None:
    """Moving get_favorites_raw() into the base must not change what the
    Prime client sends by default."""
    session = _FakeSession()
    session.queue_response(raw_body="[]")
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.get_favorites_raw()

    assert session.calls[0].params == {"app_edition": "1"}


@pytest.mark.asyncio
async def test_each_mission_history_takes_only_its_own_parameters() -> None:
    session = _FakeSession()
    prime = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())
    classic = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    with pytest.raises(TypeError):
        await prime.get_mission_history("B", count=5)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        await classic.get_mission_history("B", max_reports=5)  # type: ignore[call-arg]


# ── Classic defaults and normalised answers (0.4.0) ────────────────────────


@pytest.mark.asyncio
async def test_classic_mission_history_default_call_is_the_4_2_12_request() -> None:
    """get_mission_history(blid) alone -- the call ha_roomba_plus makes
    most -- sends the Classic app's defaults and the client's app id."""
    session = _FakeSession()
    session.queue_response(raw_body="[]")
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials(), app_id="IOS-APPID")

    with patch.object(aws_sigv4, "datetime", _FrozenDatetime):
        await client.get_mission_history("BLID1")

    call = session.calls[0]
    assert list(call.params.items()) == [
        ("app_id", "IOS-APPID"),
        ("filterType", "omit_quickly_canceled_not_scheduled"),
        ("supportedDoneCodes", "dndEnd,returnHomeEnd"),
        ("count", "100"),
    ]
    assert _signature(call) == "2e4072ec8e82de02c0d99a602f66b5065d3644bbef7abc35882d8c7b753ecc1f"


@pytest.mark.asyncio
async def test_classic_mission_history_page_is_the_measured_prime_request() -> None:
    """0.4.0b3. The page request must be the one the 980 and the i7
    answered correctly -- PrimeRestClient's, key for key and in its
    order -- not the Classic one they ignored. No app_id, even though
    this client has one: the measured request carried none."""
    classic_session, prime_session = _FakeSession(), _FakeSession()
    classic_session.queue_response(raw_body="[]")
    prime_session.queue_response(raw_body="[]")
    classic = ClassicRestClient(
        classic_session, HTTP_BASE_AUTH, _dummy_credentials(), app_id="IOS-APPID"
    )
    prime = PrimeRestClient(prime_session, HTTP_BASE_AUTH, _dummy_credentials())

    with patch.object(aws_sigv4, "datetime", _FrozenDatetime):
        result = await classic.get_mission_history_page("BLID1", before=1780000000, page_size=10)
        await prime.get_mission_history(
            "BLID1", max_reports=10, filter_type="omit_quickly_canceled_not_scheduled",
            exclusive_start_timestamp=1780000000,
            supported_done_codes=["dndEnd", "returnHomeEnd"],
        )

    call = classic_session.calls[0]
    assert (call.method, call.url) == ("GET", f"{HTTP_BASE_AUTH}/v1/BLID1/missionhistory")
    assert list(call.params.items()) == [
        ("maxReports", "10"),
        ("filterType", "omit_quickly_canceled_not_scheduled"),
        ("exclusiveStartTimestamp", "1780000000"),
        ("supportedDoneCodes", "dndEnd,returnHomeEnd"),
    ]
    assert list(call.params.items()) == list(prime_session.calls[0].params.items())
    assert _signature(call) == _signature(prime_session.calls[0])
    assert result == []


@pytest.mark.asyncio
async def test_classic_mission_history_first_page_and_none_leave_keys_out() -> None:
    session = _FakeSession()
    session.queue_response(raw_body="[]")
    session.queue_response(raw_body="[]")
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.get_mission_history_page("BLID1")
    await client.get_mission_history_page(
        "BLID1", page_size=None, filter_type=None, supported_done_codes=None
    )

    assert list(session.calls[0].params.items()) == [
        ("maxReports", "100"),
        ("filterType", "omit_quickly_canceled_not_scheduled"),
        ("supportedDoneCodes", "dndEnd,returnHomeEnd"),
    ]
    assert session.calls[1].params == {}


@pytest.mark.asyncio
async def test_classic_mission_history_none_leaves_a_key_out() -> None:
    session = _FakeSession()
    session.queue_response(raw_body="[]")
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.get_mission_history(
        "BLID1", filter_type=None, supported_done_codes=None, count=None
    )

    assert session.calls[0].params == {}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ([{"favorite_id": "F"}], [{"favorite_id": "F"}]),
        ({"favorites": [{"favorite_id": "F"}]}, [{"favorite_id": "F"}]),
        ({"something_else": 1}, []),
        ({"favorites": "not a list"}, []),
        ("text", []),
    ],
    ids=["list", "wrapped", "object-without-favorites", "favorites-not-a-list", "scalar"],
)
async def test_classic_favorites_are_only_favorites(answer, expected) -> None:
    """An object without a list is no favourites -- not one favourite
    made of the whole answer, which became a nameless button."""
    session = _FakeSession()
    session.queue_response(raw_body=json.dumps(answer))
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    assert await client.get_favorites() == expected
    assert not session.calls[0].params


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "expected"),
    [({"automations": []}, {"automations": []}), ([1, 2], {}), ("text", {})],
    ids=["object", "list", "scalar"],
)
async def test_classic_automations_are_an_object(answer, expected) -> None:
    session = _FakeSession()
    session.queue_response(raw_body=json.dumps(answer))
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    assert await client.get_automations() == expected


@pytest.mark.asyncio
async def test_robot_parts_raw_keeps_every_key_the_model_would_drop() -> None:
    capture = _classic_fixture("classic_parts_i3plus.json")
    capture["parts"][0]["a_field_nobody_modelled"] = 7
    session = _FakeSession()
    session.queue_response(raw_body=json.dumps(capture))
    session.queue_response(raw_body=json.dumps(capture))
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    raw = await client.get_robot_parts_raw("BLID1")
    typed = await client.get_robot_parts("BLID1")

    assert raw == capture
    assert typed.num_parts == 4
    assert session.calls[0].url == session.calls[1].url


# ── reason: what to tell a person (0.4.0) ──────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("openssl_says", "reason", "wording"),
    [
        ("unable to get local issuer certificate", ErrorReason.SSL_LOCAL_TRUST_STORE,
         "waiting will not fix it"),
        ("certificate has expired", ErrorReason.SSL_CERTIFICATE_EXPIRED, "on their end"),
        ("some unfamiliar TLS failure", ErrorReason.SSL_UNVERIFIED, "trusted-root store"),
    ],
    ids=["local-trust-store", "expired", "unknown"],
)
@pytest.mark.parametrize("call", ["request", "bundle"])
async def test_a_certificate_failure_is_diagnosed_as_login_diagnoses_it(
    openssl_says, reason, wording, call
) -> None:
    """REST said "almost always a temporary problem on iRobot's servers
    ... not something wrong with your setup" for every certificate
    failure -- the claim login had dropped after a field report showed
    it wrong for a local trust store. Now the same three causes, and
    the one that says to wait is only the one where waiting helps."""
    exc = aiohttp.ClientSSLError(None, OSError(openssl_says))
    client = PrimeRestClient(_NetworkFailingSession(exc), HTTP_BASE_AUTH, _dummy_credentials())

    with pytest.raises(RestSSLError) as excinfo:
        if call == "request":
            await client.get_map_metadata("map123")
        else:
            await client.download_map_bundle("https://presigned.example.invalid/bundle.tar.gz")

    assert excinfo.value.reason is reason
    assert wording in str(excinfo.value)
    assert "almost always a temporary problem" not in str(excinfo.value)


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (None, ErrorReason.RESPONSE_MALFORMED),
        (200, ErrorReason.RESPONSE_MALFORMED),
        (404, ErrorReason.REQUEST_REFUSED),
        (429, ErrorReason.RATE_LIMITED),
        (502, ErrorReason.SERVER_ERROR),
    ],
)
def test_a_plain_rest_error_takes_its_reason_from_its_status(status, reason) -> None:
    """A RestError built elsewhere with an error status must not claim
    the answer was malformed when the status says why."""
    assert RestError("x", status=status).reason is reason


def test_a_rest_error_subclass_keeps_its_own_reason_whatever_the_status() -> None:
    assert RestConnectionError("x", status=502).reason is ErrorReason.CONNECTION_FAILED
    assert RestSSLError("x", status=404).reason is ErrorReason.SSL_UNVERIFIED
    assert RestRateLimitedError("x").reason is ErrorReason.RATE_LIMITED
    assert RestHTTPError("x", 404).reason is ErrorReason.REQUEST_REFUSED
    assert RestHTTPError("x", 503).reason is ErrorReason.SERVER_ERROR


def test_an_explicit_reason_wins_over_the_status() -> None:
    error = RestError("x", status=502, reason=ErrorReason.CONNECTION_BROKEN)
    assert error.reason is ErrorReason.CONNECTION_BROKEN


# ── The Prime app's device list (0.7.1) ────────────────────────────────────


@pytest.mark.asyncio
async def test_associated_robots_is_a_signed_get_on_http_base_auth() -> None:
    """The Prime app's `AssetListRequest`: GET, no query, no body, on the
    host and signing of the parts call. On the base, so both clients
    and CloudAccount have it."""
    session = _FakeSession()
    session.queue_response(raw_body='[{"robot_id": "0123456789ABCDEF"}]')
    client = CloudRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    data = await client.get_associated_robots_raw()

    call = session.calls[0]
    assert call.method == "GET"
    assert call.url == f"{HTTP_BASE_AUTH}/v1/user/associations/robots"
    assert not call.params
    assert call.data is None
    assert "Authorization" in (call.headers or {})
    assert data == [{"robot_id": "0123456789ABCDEF"}]
    assert "get_associated_robots_raw" in vars(CloudRestClient)


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ([], 0),
        ([{"robot_id": "A"}, {"robot_id": "B"}], 2),
        (["A"], 1),
        ({"robots": [{"id": "A"}]}, 1),
        ({"assets": [{"id": "A"}, {"id": "B"}]}, 2),
        ({"associations": []}, 0),
        ({"robots": {"A": {}, "B": {}}}, 2),
        ({"A": {"sku": "x"}, "B": {"sku": "y"}}, 2),
        ({}, None),
        ({"message": "Forbidden"}, None),
        ("A", None),
        (None, None),
    ],
)
def test_count_associated_robots_counts_without_guessing_zero(answer, expected) -> None:
    from roombapy_prime.rest_client import count_associated_robots

    assert count_associated_robots(answer) == expected



class TestTypedMapCalls:
    """1.0: Roomba+ parsed the active map versions by hand in three
    places and searched the link answer for any http value."""

    @pytest.mark.asyncio
    async def test_list_maps(self) -> None:
        session = _FakeSession()
        session.queue_response(raw_body=json.dumps([
            {"p2map_id": "m1", "active_p2mapv_id": "v1", "name": "Home", "state": "active"},
        ]))
        client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

        maps = await client.list_maps("0123456789ABCDEF")

        assert [m.p2map_id for m in maps] == ["m1"]

    @pytest.mark.asyncio
    async def test_the_link_and_the_download_with_it(self) -> None:
        from roombapy_prime.models import SignedUrl

        url = "https://presigned.example.invalid/b.tgz?X-Amz-Signature=deadbeef"
        session = _FakeSession()
        session.queue_response(payload={"map_url": url})
        session.queue_response(raw_bytes=b"tgz")
        client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

        link = await client.get_map_link("m1", "v1")
        assert isinstance(link.url, SignedUrl)
        assert await client.download_map_bundle(link.url) == b"tgz"
        assert session.calls[1].url == url


# --- The obstacle image review (Classic, 1.0) -------------------------------

_REVIEW = {
    "creation_time": 1_000_000,
    "approval_status": "unapproved",
    "manifest": {
        "error": "SUCCESS",
        "files": [
            {"name": "img_0", "type": "image",
             "image": {"class_label": "shoes", "event_type": "ODOA_KOZ"}},
        ],
    },
}


@pytest.mark.asyncio
async def test_the_review_is_asked_as_the_classic_app_asks() -> None:
    """Classic app 7.18.0: /v1/robots/%s/imageupload/metadata?association_id=%s&mission_num=%s,
    the app id of the login and the mission's nMssn. 0.9.6's tool left
    association_id out and a j9+ answered 400."""
    session = _FakeSession()
    session.queue_response(payload=_REVIEW)
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials(), app_id="APP-1")

    review = await client.get_mission_image_review("BLID1", 685)

    call = session.calls[0]
    assert (call.method, call.url) == (
        "GET", f"{HTTP_BASE_AUTH}/v1/robots/BLID1/imageupload/metadata",
    )
    assert list(call.params.items()) == [("association_id", "APP-1"), ("mission_num", "685")]
    assert review.mission_number == 685
    assert [i.class_label for i in review.images] == ["shoes"]


@pytest.mark.asyncio
async def test_a_404_is_no_images_and_other_refusals_raise() -> None:
    from roombapy_prime.models import ReviewStatus

    session = _FakeSession()
    session.queue_response(status=404, raw_body="{}")
    session.queue_response(status=403, raw_body="{}")
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials(), app_id="APP-1")

    assert (await client.get_mission_image_review("BLID1", 1)).status() is ReviewStatus.NO_IMAGES
    with pytest.raises(RestHTTPError):
        await client.get_mission_image_review("BLID1", 1)


@pytest.mark.asyncio
async def test_the_review_needs_an_app_id_and_a_whole_mission_number() -> None:
    client = ClassicRestClient(_FakeSession(), HTTP_BASE_AUTH, _dummy_credentials())
    with pytest.raises(InvalidArgumentError):
        await client.get_mission_image_review("BLID1", 1)
    client.app_id = "APP-1"
    with pytest.raises(InvalidArgumentError):
        await client.get_mission_image_review("BLID1", "685")  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_the_images_url_is_a_signed_url_or_none_and_downloads_unsigned() -> None:
    from roombapy_prime.models import SignedUrl

    session = _FakeSession()
    signed = "https://bucket.example.invalid/b.tar?X-Amz-Signature=deadbeef"
    session.queue_response(payload={"images_url": signed})
    session.queue_response(status=404, raw_body="{}")
    session.queue_response(raw_bytes=b"bundle")
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials(), app_id="APP-1")

    url = await client.get_mission_images_url("BLID1", 685, association_id="OTHER")
    assert isinstance(url, SignedUrl) and "deadbeef" not in repr(url)
    assert session.calls[0].url.endswith("/v1/robots/BLID1/imageupload/imagesurl")
    assert session.calls[0].params["association_id"] == "OTHER"
    assert await client.get_mission_images_url("BLID1", 685) is None

    assert await client.download_mission_images(url) == b"bundle"
    download = session.calls[2]
    assert download.url == signed and not (download.headers or {}).get("Authorization")


# --- 1.0: the rest package (review A1) and its one send() (review R8) ----


def test_rest_client_still_holds_every_name_and_they_are_the_packages() -> None:
    """The module became a package; importing from the old path keeps
    working and yields the very same objects, so an `except` or an
    isinstance on either path matches the other."""
    import roombapy_prime
    import roombapy_prime.rest_client as old
    from roombapy_prime import rest
    from roombapy_prime.rest import _transport, classic, cloud, content, errors, prime

    for name in rest.__all__:
        assert getattr(old, name) is getattr(rest, name)
    assert old.PrimeRestClient is prime.PrimeRestClient
    assert old.ClassicRestClient is classic.ClassicRestClient
    assert old.RestError is errors.RestError is roombapy_prime.RestError
    for name in ("_path_segment", "_raise_transport_error", "_parse_response"):
        assert getattr(old, name) is getattr(_transport, name)
    for name in ("_either", "count_associated_robots", "Relogin"):
        assert getattr(old, name) is getattr(cloud, name)
    assert old._get_content is content._get_content
    assert old._http_error is errors._http_error
    assert old._retry_after_seconds is errors._retry_after_seconds


def test_the_rest_layer_logs_under_the_name_it_always_had() -> None:
    from roombapy_prime.rest import _transport

    assert _transport._LOGGER.name == "roombapy_prime.rest_client"


class _Slow:
    """A request that never answers within the timeout."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def _hang(self, url: str, **kwargs: object) -> object:
        self.calls.append((url, dict(kwargs)))

        class _Never:
            async def __aenter__(self) -> None:
                await asyncio.sleep(10)

            async def __aexit__(self, *exc: object) -> None:
                return None

        return _Never()

    get = post = _hang


@pytest.mark.asyncio
async def test_every_request_path_shares_one_timeout_and_its_error() -> None:
    """Signed call, presigned download, content host and certificate
    request each had their own timeout block; now all go through
    send(), and all four answer a hang with RestTimeoutError."""
    from roombapy_prime.obstacle_images import _post_cca
    from roombapy_prime.rest.content import _get_content

    client = CloudRestClient(
        _Slow(), HTTP_BASE_AUTH, _dummy_credentials(), request_timeout=0.01  # type: ignore[arg-type]
    )
    attempts = [
        client._request("GET", f"{HTTP_BASE_AUTH}/v1/x"),
        client._download_unsigned("https://bucket.example.invalid/x", "a bundle"),
        _get_content(_Slow(), "https://content.example.invalid/x", 0.01),  # type: ignore[arg-type]
        _post_cca(_Slow(), "https://cert.example.invalid/CreateAppCertificate", {}, 0.01),  # type: ignore[arg-type]
    ]
    for attempt in attempts:
        with pytest.raises(RestTimeoutError):
            await attempt


@pytest.mark.asyncio
async def test_send_passes_what_the_reader_raises_unchanged() -> None:
    from roombapy_prime.rest._transport import send

    session = _FakeSession()
    session.queue_response(status=200, payload={"a": 1})

    class _Mine(Exception):
        pass

    async def read(resp: object) -> None:
        raise _Mine

    with pytest.raises(_Mine):
        await send(session, "GET", "https://x.example.invalid/", read, timeout=1)  # type: ignore[arg-type]
    assert session.calls[0].method == "GET"


# --- PrimeRestClient calls without a test of their own until the split
# measured rest/prime.py alone (1.0).


@pytest.mark.asyncio
async def test_prime_raw_reads_ask_the_documented_paths() -> None:
    session = _FakeSession()
    for _ in range(4):
        session.queue_response(payload={"k": 1})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())  # type: ignore[arg-type]

    assert await client.get_map_version("m/1", "v1") == {"k": 1}
    assert await client.get_schedules_raw("h1") == {"k": 1}
    assert await client.get_dnd_settings_raw("h1") == {"k": 1}
    assert await client.get_clean_score_raw("p1") == {"k": 1}
    assert [(c.method, c.url, c.params) for c in session.calls] == [
        ("GET", f"{HTTP_BASE_AUTH}/v1/p2maps/m%2F1/versions/v1", None),
        ("GET", f"{HTTP_BASE_AUTH}/v1/households/h1/settings/schedule", None),
        ("GET", f"{HTTP_BASE_AUTH}/v1/households/h1/settings/dnd", None),
        ("GET", f"{HTTP_BASE_AUTH}/v1/p2maps/clean-score", {"p2map_id": "p1"}),
    ]


@pytest.mark.asyncio
async def test_order_favorite_and_time_estimates_send_only_what_is_given() -> None:
    session = _FakeSession()
    for _ in range(2):
        session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())  # type: ignore[arg-type]

    await client.order_favorite("f1", insert_before="f0", insert_after="f2")
    await client.get_time_estimates("BLID", zone_id="z1")

    assert session.calls[0].params == {"app_edition": "1", "insert_before": "f0", "insert_after": "f2"}
    assert session.calls[1].body_json == {"robot_id": "BLID", "zone_id": "z1"}


@pytest.mark.asyncio
async def test_a_favorite_that_cannot_be_parsed_costs_only_itself(
    caplog: pytest.LogCaptureFixture,
) -> None:
    session = _FakeSession()
    session.queue_response(payload={"favorites": [
        {"favorite_id": "bad", "commanddefs": 5},
        {"favorite_id": "good", "name": "Kitchen"},
    ]})
    session.queue_response(payload={"favorites": [{"favorite_id": "bad", "commanddefs": 5}]})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())  # type: ignore[arg-type]

    with caplog.at_level("WARNING", logger="roombapy_prime.rest_client"):
        kept = await client.get_favorites()
        none = await client.get_favorites()

    assert [f.favorite_id for f in kept] == ["good"] and none == []
    assert "id=bad" in caplog.text and "none" in caplog.text


# --- 1.0: typed forms that lived only on PrimeRobot ---------------------------


def _prime_with(**methods: object) -> PrimeRestClient:
    client = PrimeRestClient(_FakeSession(), HTTP_BASE_AUTH, _dummy_credentials())  # type: ignore[arg-type]
    for name, value in methods.items():
        setattr(client, name, value)
    return client


@pytest.mark.asyncio
async def test_region_names_and_ids_come_from_the_map_version() -> None:
    from unittest.mock import AsyncMock

    document = {"geojson_details": {"regions": [
        {"id": "7", "name": "Kitchen"}, {"id": "12", "name": "Hall"},
    ]}}
    client = _prime_with(get_map_version=AsyncMock(return_value=document))

    assert await client.get_map_region_names("MAP-1", "V1") == {"7": "Kitchen", "12": "Hall"}
    assert await client.get_map_region_ids("MAP-1", "V1") == ["7", "12"]
    client.get_map_version.assert_awaited_with("MAP-1", "V1")  # type: ignore[attr-defined]


def _room(room_id: str, name: str | None, kind: str) -> dict[str, Any]:
    return {"room_id": room_id, "room_metadata": {"name": name, "region_type": kind}}


@pytest.mark.asyncio
async def test_the_rooms_of_a_map_come_from_its_list_and_its_version(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """SYNTHETIC, after what Roomba+ saw: a robot whose named rooms were in the version
    only, and rooms merged in the app that stayed in the list."""
    from unittest.mock import AsyncMock

    from roombapy_prime.models import P2MapData

    details = P2MapData.from_json({"user_p2mapv_id": "V2", "rooms_metadata": [
        _room("4", "Old name", "rid"), _room("5", "Merged", "rid"), _room("6", "Bath", "rid"),
        _room("7", "Rug", "zid"),
    ]})
    document = {"geojson_details": {"regions": [
        {"id": "4", "name": "Hall"}, {"id": "6"}, {"id": "7", "name": "Kitchen"}, {"id": "8"},
    ]}}
    client = _prime_with(
        get_map_metadata=AsyncMock(return_value=details),
        get_map_version=AsyncMock(side_effect=[document, {}, RestError("gone")]),
    )

    async def rooms() -> list[tuple[str, str | None, str | None]]:
        return [(r.room_id, r.name, r.region_type) for r in await client.list_rooms("MAP-1")]

    assert await rooms() == [
        ("4", "Hall", "rid"), ("6", "Bath", "rid"), ("7", "Rug", "zid"),
        ("7", "Kitchen", "rid"), ("8", None, "rid"),
    ]
    client.get_map_version.assert_awaited_with("MAP-1", "V2")  # type: ignore[attr-defined]
    listed = [(r.room_id, r.name, r.region_type) for r in details.rooms_metadata]
    assert await rooms() == listed
    assert "out of date" not in caplog.text
    assert await rooms() == listed
    assert "out of date" in caplog.text
    client.get_map_version.side_effect = RestError("gone")  # type: ignore[attr-defined]
    with pytest.raises(RestError):  # A command does not go by a list that may be old.
        await client._rooms_to_clean("MAP-1")

    client.get_map_metadata = AsyncMock(  # type: ignore[method-assign]
        return_value=P2MapData(rooms_metadata=details.rooms_metadata))
    assert await rooms() == listed


@pytest.mark.asyncio
async def test_edit_map_checked_reads_the_answer_as_a_result() -> None:
    from unittest.mock import AsyncMock

    from roombapy_prime.models import MapEditResult

    client = _prime_with(edit_map=AsyncMock(return_value={}))
    command = object()

    result = await client.edit_map_checked("MAP-1", command, response_type=None)  # type: ignore[arg-type]

    assert isinstance(result, MapEditResult)
    client.edit_map.assert_awaited_once_with("MAP-1", command, response_type=None)  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_get_firmware_unwraps_the_envelope_and_an_empty_one_is_no_items() -> None:
    """The response is `{"firmware": [item, ...]}` (confirmed live)."""
    from unittest.mock import AsyncMock

    from roombapy_prime.models import FirmwareItem

    client = _prime_with(get_firmware_raw=AsyncMock(
        side_effect=[{"firmware": [{"version": "8.6.2", "fused": 3}, "junk"]}, {}]
    ))

    items = await client.get_firmware("W155040")
    assert [(type(i), i.version, i.fused) for i in items] == [(FirmwareItem, "8.6.2", 3)]
    assert await client.get_firmware() == []


# --- What each favourite key fills ------------------------------------------
#
# Written out, as for the shadow and the mission history: mutmut on
# rest/prime.py found that no test pinned most of these. The names are
# the app's serializer names (FavoriteDTO, RoutineCommandDefDTO in
# vendor_reference.json) and the older spellings the parser also reads.

_FAVORITE_KEYS = [
    ("favoriteid", "favorite_id"),
    ("favorite_id", "favorite_id"),
    ("id", "favorite_id"),
    ("name", "name"),
    ("color", "color"),
    ("icon", "icon"),
    ("order", "order"),
    ("display_order", "display_order"),
    ("displayorder", "display_order"),
    ("modification_secs", "modification_secs"),
    ("modificationsecs", "modification_secs"),
    ("version", "version"),
    ("creation_timestamp", "creation_timestamp"),
    ("last_user_modified", "last_user_modified"),
    ("last_modified", "last_modified"),
]

_COMMAND_KEYS = [
    ("robot_id", "asset_id"),
    ("p2map_id", "map_id"),
    ("ordered", "ordered"),
    ("id_multipolys", "id_multipolys"),
    ("params", "params"),
    ("regions", "regions"),
    ("user_p2mapv_id", "pmap_version_id"),
    ("geom", "spot_geometry"),
    ("favorite_id", "favorite_id"),
    ("initiator", "initiator"),
    ("id", "command_id"),
]


def _favorite(data):
    return PrimeRestClient._favorite_from_json(data)


@pytest.mark.parametrize(("key", "field"), _FAVORITE_KEYS,
                         ids=[f"{f}<-{k}" for k, f in _FAVORITE_KEYS])
def test_a_favorite_key_fills_its_field(key, field) -> None:
    assert getattr(_favorite({key: f"from {key}"}), field) == f"from {key}"


@pytest.mark.parametrize(("key", "field"), _COMMAND_KEYS,
                         ids=[f"{f}<-{k}" for k, f in _COMMAND_KEYS])
@pytest.mark.parametrize("list_key", ["commanddefs", "command_defs"])
def test_a_command_key_fills_its_field(list_key, key, field) -> None:
    (command,) = _favorite({list_key: [{key: f"from {key}"}]}).command_defs
    assert getattr(command, field) == f"from {key}"


def test_the_favorite_id_spellings_in_order() -> None:
    assert _favorite({"id": "c", "favorite_id": "b", "favoriteid": "a"}).favorite_id == "a"
    assert _favorite({"id": "c", "favorite_id": "b"}).favorite_id == "b"
    assert _favorite({"displayorder": 2, "display_order": 1}).display_order == 1
    assert _favorite({"modificationsecs": 2, "modification_secs": 1}).modification_secs == 1
    assert _favorite({"command_defs": [{"id": "x"}],
                      "commanddefs": [{"id": "y"}]}).command_defs[0].command_id == "y"


def test_a_favorite_with_nothing_in_it() -> None:
    favorite = _favorite({})
    assert favorite.favorite_id is None
    assert favorite.command_defs == []
    assert (favorite.is_default, favorite.is_deleted, favorite.is_hidden) == (None, None, None)
    assert favorite.time_estimates is None


@pytest.mark.parametrize(("key", "field"), [("default", "is_default"),
                                            ("deleted", "is_deleted"),
                                            ("hidden", "is_hidden")])
def test_the_favorite_flags(key, field) -> None:
    assert getattr(_favorite({key: True}), field) is True
    assert getattr(_favorite({key: 1}), field) is True
    assert getattr(_favorite({key: 0}), field) is False
    assert getattr(_favorite({}), field) is None


def test_a_flag_that_was_not_sent_is_written_back_as_no() -> None:
    body = _favorite({"hidden": True}).to_json()
    assert (body["default"], body["deleted"], body["hidden"]) == (False, False, True)


def test_a_command_with_nothing_in_it() -> None:
    from roombapy_prime.models import MissionCommandType

    (command,) = _favorite({"commanddefs": [{}]}).command_defs
    assert command.command_type is None
    assert command.asset_id == ""
    assert command.ordered == 0
    assert command.clean_all is False
    assert command.initiator == "localApp"
    assert (command.map_id, command.params, command.regions, command.command_id) == (
        None, None, None, None)

    (command,) = _favorite({"commanddefs": [
        {"command": "clean", "select_all": 1, "initiator": ""}]}).command_defs
    assert command.command_type == MissionCommandType.CLEAN
    assert command.clean_all is True
    assert command.initiator == "localApp"
    # A command this library does not know yet stays as sent.
    (command,) = _favorite({"commanddefs": [{"command": "no-such-command"}]}).command_defs
    assert command.command_type == "no-such-command"


def test_command_defs_as_json_text_and_as_objects(caplog) -> None:
    favorite = _favorite({
        "favorite_id": "fav1",
        "commanddefs": ['{"id": "a"}', {"id": "b"}, "not json", 3, '"text"', "[1]"],
    })
    assert [c.command_id for c in favorite.command_defs] == ["a", "b"]
    assert "not valid JSON on favorite fav1" in caplog.text
    assert caplog.text.count("not valid JSON") == 1


# --- What get_favorites says when it finds none -----------------------------
#
# These lines are how a user's log tells "no favourites" from "the
# server sent something we could not read" (@chairstacker's missing
# buttons); each is pinned here.

async def _favorites_from(payload, caplog, level="WARNING", raw_body=None):
    import logging

    session = _FakeSession()
    session.queue_response(payload=payload, raw_body=raw_body)
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())
    with caplog.at_level(getattr(logging, level), logger="roombapy_prime"):
        result = await client.get_favorites()
    return result, session


@pytest.mark.asyncio
@pytest.mark.parametrize(("body", "kind"), [("3", "int"), ('"x"', "str"), ("true", "bool")])
async def test_favorites_neither_list_nor_object_is_logged(caplog, body, kind) -> None:
    result, _session = await _favorites_from(None, caplog, raw_body=body)
    assert result == []
    assert (f"/v1/user/favorites returned {kind} -- neither a list nor an object, "
            "treating as no favorites") in caplog.text


@pytest.mark.asyncio
async def test_favorites_object_without_the_list_names_its_keys(caplog) -> None:
    result, _session = await _favorites_from({"items": [], "count": 0}, caplog, level="DEBUG")
    assert result == []
    assert ("favorites response was an object with no 'favorites' key -- "
            "keys were ['count', 'items']") in caplog.text


@pytest.mark.asyncio
async def test_favorites_all_unreadable_is_logged_with_the_count(caplog) -> None:
    result, _session = await _favorites_from(
        [{"favorite_id": "f1", "commanddefs": 3}, {"favorite_id": "f2", "commanddefs": 4}],
        caplog)
    assert result == []
    assert "skipping a favorite that failed to parse (id=f1)" in caplog.text
    assert "skipping a favorite that failed to parse (id=f2)" in caplog.text
    assert ("the server returned 2 favorite(s) and none could be parsed -- "
            "this looks like an empty account and is not") in caplog.text


@pytest.mark.asyncio
async def test_favorites_one_unreadable_costs_only_that_one(caplog) -> None:
    result, _session = await _favorites_from(
        [{"favorite_id": "f1", "commanddefs": 3}, {"favorite_id": "f2"}, "junk"], caplog)
    assert [f.favorite_id for f in result] == ["f2"]
    assert "(id=f1)" in caplog.text
    assert "(id=None)" in caplog.text
    assert "none could be parsed" not in caplog.text


@pytest.mark.asyncio
async def test_favorites_empty_account_logs_nothing(caplog) -> None:
    result, _session = await _favorites_from([], caplog, level="DEBUG")
    assert result == []
    assert "roombapy-prime" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("edition", [None, ""])
async def test_favorites_without_an_edition_send_no_query(caplog, edition) -> None:
    session = _FakeSession()
    session.queue_response(payload=[])
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())
    await client.get_favorites(app_edition=edition)
    assert not session.calls[0].params


# --- What each call sends ----------------------------------------------------
#
# Method, address, query and body of the calls mutmut on rest/prime.py
# found unpinned. The method is compared in capitals: signing upper-cases
# it, so the spelling in the code is not what is checked here.

_FW = "https://content-prod.iot.irobotapi.com/v2/firmware"


def _merge_rooms():
    from roombapy_prime.models import MergeRoomsV1

    return MergeRoomsV1(ids=["a", "b"])


def _favorite_body():
    from roombapy_prime.models import FavoriteV1

    return FavoriteV1(favorite_id="F1", name="Kitchen")


_SENT = [
    ("get_map_raw_link", ("M1", "V1"), {},
     "GET", "/v1/p2maps/M1/versions/V1/raw", {"response_type": "link"}, None),
    ("get_map_raw_link", ("M1", "V1"), {"response_type": None},
     "GET", "/v1/p2maps/M1/versions/V1/raw", {}, None),
    ("get_map_raw_link", ("M1", "V1"), {"response_type": "full"},
     "GET", "/v1/p2maps/M1/versions/V1/raw", {"response_type": "full"}, None),
    ("get_map_link", ("M1", "V1"), {},
     "GET", "/v1/p2maps/M1/versions/V1/geojson", {"response_type": "link"}, None),
    ("list_maps", ("B1",), {},
     "GET", "/v1/p2maps", {"robotId": "B1", "visible": "true"}, None),
    ("set_map_orientation", ("M1", 0.5), {},
     "POST", "/v1/p2maps/M1/settings", {"trigger_fast_updates": "true"},
     {"user_orientation_rad": 0.5}),
    ("update_favorite", ("F1", "favorite"), {},
     "PUT", "/v1/user/favorites/F1", {"app_edition": "1"}, "favorite"),
    ("order_favorite", ("F1",), {"insert_at": 2},
     "PUT", "/v1/user/favorites/F1/order", {"app_edition": "1", "insert_at": "2"}, None),
    ("order_favorite", ("F1",), {"insert_at": 0},
     "PUT", "/v1/user/favorites/F1/order", {"app_edition": "1", "insert_at": "0"}, None),
    ("reset_robot", ("B1",), {},
     "POST", "/v1/B1/reset", None, None),
    ("reset_robot", ("B1",), {"robot_password": "pw", "synchronous": False,
                              "send_wipe": True},
     "POST", "/v1/B1/reset", None,
     {"robot_password": "pw", "synchronous": False, "send_wipe": True}),
    ("reset_robot", ("B1",), {"synchronous": True},
     "POST", "/v1/B1/reset", None, {"synchronous": True}),
    ("get_notifications", ("B1",), {},
     "GET", "/v1/robots/B1/timeline",
     {"event_type": "HKC", "details_type_filter": "all", "app_version": "2.2.4",
      "limit": "50"}, None),
    ("get_firmware", ("sku1",), {},
     "GET", _FW + "?sku=sku1", None, None),
    ("get_firmware_raw", ("sku1", "1.2+3", "prod", "d1", "d2", "r1"), {},
     "GET", _FW + "?sku=sku1&softwareVer=1.2%2B3&track=prod&dockFwVer=d1"
     "&dockFwVerSec=d2&dockHwRev=r1", None, None),
    ("get_firmware_raw", (), {"track": ""},
     "GET", _FW + "?track=", None, None),
    ("get_firmware_raw", ("", ""), {},
     "GET", _FW + "?", None, None),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "args", "kwargs", "method", "path", "query", "body"), _SENT,
                         ids=[f"{row[0]}-{i}" for i, row in enumerate(_SENT)])
async def test_what_a_call_sends(name, args, kwargs, method, path, query, body) -> None:
    session = _FakeSession()
    session.queue_response(payload={"ok": True})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())
    favorite = _favorite_body()
    args = tuple(favorite if a == "favorite" else a for a in args)

    await getattr(client, name)(*args, **kwargs)

    (call,) = session.calls
    assert call.method == method
    assert call.url == (path if path.startswith("https://") else f"{HTTP_BASE_AUTH}{path}")
    assert (call.params or {}) == (query or {})
    if body is None:
        assert call.data in (None, b"")
    else:
        assert call.body_json == (favorite.to_json() if body == "favorite" else body)


@pytest.mark.parametrize(("given", "sent"), [
    (0.5, 0.5), (-0.5, -0.5), (4.0, 4.0 - 2 * 3.141592653589793),
    (-4.0, -4.0 + 2 * 3.141592653589793), (7.0, 7.0 - 2 * 3.141592653589793),
    (13.0, 13.0 - 4 * 3.141592653589793),
])
@pytest.mark.asyncio
async def test_the_map_orientation_is_sent_within_one_turn(given, sent) -> None:
    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())
    await client.set_map_orientation("M1", given)
    assert session.calls[0].body_json["user_orientation_rad"] == pytest.approx(sent)


@pytest.mark.asyncio
async def test_a_checked_map_edit_asks_for_a_link_unless_told_otherwise() -> None:
    session = _FakeSession()
    session.queue_response(payload={})
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())
    await client.edit_map_checked("M1", _merge_rooms())
    await client.edit_map_checked("M1", _merge_rooms(), response_type=None)
    assert session.calls[0].body_json["response_type"] == "link"
    assert "response_type" not in session.calls[1].body_json


@pytest.mark.asyncio
async def test_firmware_lists_only_objects() -> None:
    session = _FakeSession()
    session.queue_response(payload={"firmware": [{"version": "1"}, 3, "x"]})
    session.queue_response(payload={"firmware": "nope"})
    session.queue_response(raw_body="[1]")
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())
    assert len(await client.get_firmware("s")) == 1
    assert await client.get_firmware("s") == []
    assert await client.get_firmware("s") == []


@pytest.mark.asyncio
async def test_a_map_bundle_download_error_says_what_failed() -> None:
    session = _FakeSession()
    session.queue_response(status=403, raw_body="denied")
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())
    with pytest.raises(RestError, match="HTTP 403 downloading map bundle from"):
        await client.download_map_bundle("https://bundle.example.invalid/m.zip?X-Amz-Signature=s")


@pytest.mark.asyncio
async def test_a_map_version_error_names_what_came_and_keeps_it() -> None:
    session = _FakeSession()
    session.queue_response(payload=[["a", 1]])
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())
    with pytest.raises(RestError, match=r"is not an object \(list\)") as caught:
        await client.get_map_version("m1", "v1")
    assert caught.value.raw_response == "[['a', 1]]"


@pytest.mark.parametrize(("count", "warned"), [(0, False), (1, False), (2, True), (3, True)])
@pytest.mark.asyncio
async def test_several_schedules_in_one_call_are_warned_about(caplog, count, warned) -> None:
    import logging

    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())
    options = ScheduleOptions(asset_id="asset1", name="Evening")
    with caplog.at_level(logging.WARNING, logger="roombapy_prime"):
        await client.create_schedules("H1", [options] * count)
    assert ("schedules in one call" in caplog.text) is warned


@pytest.mark.asyncio
async def test_a_map_version_error_keeps_at_most_300_characters() -> None:
    session = _FakeSession()
    session.queue_response(raw_body=json.dumps(list(range(400))))
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())
    with pytest.raises(RestError) as caught:
        await client.get_map_version("m1", "v1")
    assert caught.value.raw_response == str(list(range(400)))[:300]


@pytest.mark.asyncio
async def test_a_skipped_favorite_says_why(caplog) -> None:
    _result, _session = await _favorites_from([{"favorite_id": "f1", "commanddefs": 3}], caplog)
    assert "(id=f1): " in caplog.text
    assert any(r.levelname == "WARNING" for r in caplog.records)


@pytest.mark.asyncio
async def test_resetting_no_parts_says_so() -> None:
    client = PrimeRestClient(_FakeSession(), HTTP_BASE_AUTH, _dummy_credentials())
    with pytest.raises(InvalidArgumentError):
        await client.reset_robot_parts("B1", [])


# --- Classic: relogin, image review parameters, part counters ---------------
#
# mutmut found these passed through without a test: the Classic client
# never sent its relogin to the base class's 403 retry as far as any test
# knew, and the review's association id and mission number reach the
# query and the empty answer only through the code.

@pytest.mark.asyncio
async def test_a_classic_client_relogs_in_after_a_403() -> None:
    session = _FakeSession()
    session.queue_response(status=403, raw_body="forbidden")
    session.queue_response(payload={"ok": True})
    calls = []

    async def relogin():
        calls.append(1)
        return type("Login", (), {"credentials": CloudCredentials(
            access_key_id="NEW_KEY", secret_key="s", session_token="t", cognito_id="c")})()

    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials(), relogin)
    await client.set_robot_part_counter("BLID1", "p1", 10)
    assert calls == [1]
    assert session.calls[1].headers["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=NEW_KEY/")
    # A wrong counter cannot be undone.
    assert json.loads(session.calls[1].data) == {"parts": [{"part_id": "p1", "counter": 10}]}


@pytest.mark.asyncio
async def test_a_request_is_signed_for_the_region_of_the_account() -> None:
    session = _FakeSession()
    session.queue_response(payload={})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, CloudCredentials(
        access_key_id="A", secret_key="s", session_token="t", cognito_id="eu-west-1:0"))
    await client.get_map_metadata("M1")
    assert "/eu-west-1/execute-api/aws4_request" in session.calls[0].headers["Authorization"]


@pytest.mark.asyncio
async def test_the_review_asks_with_the_given_app_id_over_the_clients() -> None:
    session = _FakeSession()
    session.queue_response(payload={})
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials(), app_id="APP-1")
    await client.get_mission_image_review("BLID1", 685, association_id="OTHER")
    assert session.calls[0].params == {"association_id": "OTHER", "mission_num": "685"}


@pytest.mark.asyncio
async def test_a_review_404_is_no_images_for_that_mission() -> None:
    session = _FakeSession()
    session.queue_response(status=404, raw_body="none")
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials(), app_id="APP-1")
    review = await client.get_mission_image_review("BLID1", 685)
    assert review.mission_number == 685


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [["x"], {"images_url": ""}, {"images_url": 5}, {}])
async def test_an_images_url_answer_without_one_is_none(answer) -> None:
    session = _FakeSession()
    session.queue_response(raw_body=json.dumps(answer))
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials(), app_id="APP-1")
    assert await client.get_mission_images_url("BLID1", 685) is None


@pytest.mark.asyncio
async def test_an_image_bundle_download_error_names_it() -> None:
    session = _FakeSession()
    session.queue_response(status=403, raw_body="denied")
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials(), app_id="APP-1")
    with pytest.raises(RestError, match="HTTP 403 downloading image bundle from"):
        await client.download_mission_images("https://b.example.invalid/i.zip?X-Amz-Signature=s")


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", ["[1]", '"ok"', "3"])
async def test_a_part_counter_answer_that_is_no_object_is_empty(answer) -> None:
    session = _FakeSession()
    session.queue_response(raw_body=answer)
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())
    assert await client.set_robot_part_counter("BLID1", "p1", 10) == {}


def test_a_retry_after_date_without_a_zone_is_read_as_utc() -> None:
    # parsedate_to_datetime() gives a naive datetime for "-0000"; it must
    # not be compared with an aware one (TypeError).
    import datetime
    import email.utils

    from roombapy_prime.rest_client import _retry_after_seconds

    soon = datetime.datetime.now(datetime.UTC) + datetime.timedelta(seconds=120)
    header = email.utils.format_datetime(soon.replace(tzinfo=None))  # ends in -0000
    assert header.endswith("-0000")
    seconds = _retry_after_seconds(header)
    assert seconds is not None and 110 <= seconds <= 120


def test_the_http_errors_keep_their_message() -> None:
    from roombapy_prime.rest.errors import _http_error

    for status, kind in ((429, RestRateLimitedError), (404, RestClientError), (503, RestServerError)):
        error = _http_error(status, f"status {status}", "body")
        assert type(error) is kind
        assert str(error).startswith(f"status {status}")
        assert (error.status, error.raw_response) == (status, "body")
    assert RestRateLimitedError("slow").status == 429


@pytest.mark.asyncio
@pytest.mark.parametrize(("client_cls", "compact"), [(PrimeRestClient, False), (ClassicRestClient, True)])
async def test_the_retry_after_a_403_sends_the_same_request(client_cls, compact) -> None:
    # mutmut: only the retry's new signature was checked, not that the
    # address, query, body and its spacing stay the same.
    session = _FakeSession()
    session.queue_response(status=403, raw_body="forbidden")
    session.queue_response(payload={"ok": True})

    async def relogin():
        return type("Login", (), {"credentials": CloudCredentials(
            access_key_id="NEW", secret_key="s", session_token="t", cognito_id="c")})()

    client = client_cls(session, HTTP_BASE_AUTH + "/", _dummy_credentials(), relogin)
    await client._request("POST", f"{HTTP_BASE_AUTH}/v1/x", query={"q": "1"}, body={"a": 1, "b": [2]},
                          compact_body=compact)
    first, second = session.calls
    assert (second.method, second.url, second.params, second.data) == (
        first.method, first.url, first.params, first.data)
    assert second.data == (b'{"a":1,"b":[2]}' if compact else b'{"a": 1, "b": [2]}')
    assert client._http_base_auth == HTTP_BASE_AUTH


@pytest.mark.asyncio
async def test_a_download_refused_for_its_rate_says_when_to_retry() -> None:
    session = _FakeSession()
    session.queue_response(status=429, raw_body="slow", headers={"Retry-After": "12"})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())
    with pytest.raises(RestRateLimitedError) as caught:
        await client.download_map_bundle("https://b.example.invalid/m.tar.gz?X-Amz-Signature=s")
    assert caught.value.retry_after == 12.0


@pytest.mark.parametrize(("status", "kind"), [
    (400, RestClientError), (429, RestRateLimitedError), (500, RestServerError), (399, RestError),
])
def test_a_response_error_from_aiohttp_is_ours(status, kind) -> None:
    from multidict import CIMultiDict

    from roombapy_prime.rest._transport import _raise_transport_error

    exc = aiohttp.ClientResponseError(None, (), status=status, message="Nope",  # type: ignore[arg-type]
                                      headers=CIMultiDict({"Retry-After": "4"}))
    with pytest.raises(RestError) as caught:
        _raise_transport_error(exc)
    assert type(caught.value) is kind
    assert str(caught.value).startswith(f"iRobot's cloud answered unexpectedly: {status} Nope")
    assert caught.value.status == status
    if kind is RestRateLimitedError:
        assert caught.value.retry_after == 4.0


_SIGNED = "https://x.example.invalid/a?X-Amz-Signature=FAKESIG"


@pytest.mark.parametrize("exc", [
    aiohttp.TooManyRedirects(MagicMock(real_url=_SIGNED), (), status=302, message=""),
    aiohttp.ClientResponseError(MagicMock(real_url=_SIGNED), (), status=502, message=""),
    aiohttp.InvalidURL(_SIGNED),
], ids=["redirect-loop", "bad-status", "invalid-address"])
def test_a_transport_error_does_not_show_a_signed_address(exc: Exception) -> None:
    from roombapy_prime.rest._transport import _raise_transport_error

    def fail() -> None:
        try:
            raise exc
        except aiohttp.ClientError as caught:
            _raise_transport_error(caught)

    assert "FAKESIG" in str(exc)
    with pytest.raises(RestError) as raised:
        fail()
    assert "FAKESIG" not in "".join(traceback.format_exception(raised.value))


@pytest.mark.asyncio
async def test_a_broken_answer_with_a_signed_address_is_not_in_the_error_text() -> None:
    session = _FakeSession()
    session.queue_response(raw_body='{"map_url": "' + _SIGNED)
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())
    with pytest.raises(RestError) as caught:
        await client.get_map_metadata("map123")
    assert "FAKESIG" not in str(caught.value)


@pytest.mark.asyncio
async def test_a_non_json_answer_keeps_its_status_and_body() -> None:
    session = _FakeSession()
    session.queue_response(status=200, raw_body="<html>gateway</html>")
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())
    with pytest.raises(RestError) as caught:
        await client.get_map_metadata("map123")
    assert str(caught.value).startswith("Non-JSON response from ")
    assert caught.value.status == 200
    assert caught.value.raw_response == "<html>gateway</html>"


# --- Exactly, a mutmut round ---------------------------------------------------


@pytest.mark.asyncio
async def test_favorites_are_unwrapped_and_the_classic_client_passes_its_edition() -> None:

    from roombapy_prime.rest import ClassicRestClient

    session = _FakeSession()
    session.queue_response(payload={"favorites": [{"id": "f1"}]})
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    assert await client.get_favorites_raw("2") == [{"id": "f1"}]
    assert session.calls[0].params == {"app_edition": "2"}


@pytest.mark.asyncio
async def test_an_empty_umf_keeps_the_start_of_what_came() -> None:

    from roombapy_prime.rest import ClassicRestClient

    session = _FakeSession()
    session.queue_response(raw_body=json.dumps(["x" * 400]))
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    with pytest.raises(RestError) as excinfo:
        await client.get_pmap_umf("0123456789ABCDEF", "p", "v")

    raw = excinfo.value.raw_response
    assert raw is not None and len(raw) <= 300 and raw.startswith("['xxx")


@pytest.mark.asyncio
async def test_an_image_review_needs_an_app_id_and_a_whole_mission_number() -> None:
    from roombapy_prime.rest import ClassicRestClient

    session = _FakeSession()
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials(), app_id="")

    with pytest.raises(InvalidArgumentError):
        await client.get_mission_image_review("0123456789ABCDEF", 3)
    with pytest.raises(InvalidArgumentError):
        await client.get_mission_image_review("0123456789ABCDEF", True, association_id="APP")  # type: ignore[arg-type]
    assert session.calls == []


# ── Objects instead of iRobot's answer ─────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("client_class", [PrimeRestClient, ClassicRestClient])
async def test_list_missions_is_the_same_call_for_both_kinds(client_class) -> None:
    session = _FakeSession()
    session.queue_response(raw_body=json.dumps(_classic_fixture("classic_missionhistory_i3plus.json")))
    client = client_class(session, HTTP_BASE_AUTH, _dummy_credentials())

    missions = await client.list_missions("BLID1", limit=3, before=1780000000)
    assert {one.from_classic for one in missions} == {client_class is ClassicRestClient}

    assert [mission.square_feet_covered for mission in missions] == [78, 112, 228]
    call = session.calls[0]
    assert (call.method, call.url) == ("GET", f"{HTTP_BASE_AUTH}/v1/BLID1/missionhistory")
    assert call.params["maxReports"] == "3"
    assert call.params["exclusiveStartTimestamp"] == "1780000000"
    # The app's request: both kinds leave out the same missions.
    assert call.params["filterType"] == "omit_quickly_canceled_not_scheduled"
    assert call.params["supportedDoneCodes"] == "dndEnd,returnHomeEnd"

    session.queue_response(raw_body=json.dumps(_classic_fixture("classic_missionhistory_i3plus.json")))
    assert await client.get_missions("BLID1", limit=3, before=1780000000) == missions
    assert session.calls[1].params == call.params

    session.queue_response(raw_body="[]")
    await client.get_missions("BLID1", include_canceled=True)
    assert "filterType" not in session.calls[2].params

    session.queue_response(raw_body="[]")
    await client.list_missions("BLID1", before=_dt.datetime(2026, 5, 28, 20, 26, 40, tzinfo=_dt.UTC))
    assert session.calls[3].params["exclusiveStartTimestamp"] == "1780000000"


@pytest.mark.asyncio
@pytest.mark.parametrize("client_class", [PrimeRestClient, ClassicRestClient])
@pytest.mark.parametrize("limit", [None, 3])
async def test_list_missions_can_include_the_cancelled_ones(client_class, limit) -> None:
    session = _FakeSession()
    session.queue_response(raw_body="[]")
    client = client_class(session, HTTP_BASE_AUTH, _dummy_credentials())

    await client.list_missions("BLID1", limit=limit, include_cancelled=True)

    assert "filterType" not in session.calls[0].params
    assert session.calls[0].params["supportedDoneCodes"] == "dndEnd,returnHomeEnd"


@pytest.mark.asyncio
async def test_classic_list_missions_without_limit_asks_as_the_classic_app() -> None:
    """The server ignores `count` and returns all recent missions. With only
    `before` the page has the size of the app's own request."""
    session = _FakeSession()
    session.queue_response(raw_body="[]")
    session.queue_response(raw_body="[]")
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    assert await client.list_missions("BLID1") == []
    assert await client.list_missions("BLID1", before=1780000000) == []

    assert "BLID1" in session.calls[0].url + str(session.calls[0].params)
    assert "count" in session.calls[0].params and "maxReports" not in session.calls[0].params
    assert session.calls[1].params["maxReports"] == "100"


@pytest.mark.asyncio
async def test_classic_list_maps_reads_the_recorded_answer() -> None:
    session = _FakeSession()
    recorded = _classic_fixture("classic_pmaps_i3plus.json")
    session.queue_response(raw_body=json.dumps([*recorded, "no map"]))
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    [found] = await client.list_maps("BLID1")

    assert "/BLID1/" in session.calls[0].url
    assert (found.map_id, found.map_version) == ("Example-Map_Id-000004A", "251229T165154")
    assert (found.name, found.state, found.visible) == ("Dom", "active", True)
    assert (found.learning_percentage, found.user_orientation_rad) == (100, 3.2012)
    assert found.create_time == 1767026905
    assert [(room.region_id, room.name, room.region_type) for room in found.rooms] == [
        ("1", "Salon", "living_room"), ("4", "Kuchnia", "kitchen"), ("5", "Hol", "foyer"),
    ]
    assert found.zones == []
    assert found.raw == recorded[0]


_USER, _ROBOT = "260913T175356", "260926T064058"


@pytest.mark.parametrize(("active", "creator", "root", "expected"), [
    # The robot saved after a mission, and the cloud made that active (j7+, S9+).
    (_ROBOT, "robot", {"user_pmapv_id": _USER, "robot_pmapv_id": _ROBOT}, _USER),
    # The cloud's processing of the robot's upload (i7+).
    (_ROBOT, "cloud", {"user_pmapv_id": _USER, "robot_pmapv_id": _ROBOT}, _USER),
    ("260927T000000", "cloud", {"user_pmapv_id": _USER, "robot_pmapv_id": _ROBOT}, "260927T000000"),
    (_USER, "user", {"user_pmapv_id": "250101T000000", "robot_pmapv_id": _ROBOT}, _USER),
    # Nothing else is known.
    (_ROBOT, "robot", {}, _ROBOT),
])
def test_a_classic_map_version_is_not_one_the_robot_made(active, creator, root, expected) -> None:
    """SYNTHETIC, in the form of the recorded map. A command for rooms with the
    robot's own version ends with error 224."""
    found = ClassicMap.from_json({
        **root, "active_pmapv_id": active,
        "active_pmapv_details": {"active_pmapv": {"pmapv_id": active, "creator": creator}},
    })
    assert found.map_version == expected
    assert found.active_map_version == active
    assert found.user_map_version == root.get("user_pmapv_id")
    assert found.robot_map_version == root.get("robot_pmapv_id")


def test_a_classic_map_takes_the_last_user_version_from_the_details() -> None:
    found = ClassicMap.from_json({"active_pmapv_id": _ROBOT, "active_pmapv_details": {
        "active_pmapv": {"creator": "robot", "last_user_pmapv_id": _USER}}})
    assert (found.map_version, found.active_map_version) == (_USER, _ROBOT)


def test_a_classic_map_has_its_zones() -> None:
    """SYNTHETIC: the recorded map has no zone. The second has no id."""
    found = ClassicMap.from_json({"active_pmapv_details": {"zones": [{"id": 7, "name": "Sofa"}, {}]}})
    assert [(zone.region_id, zone.name) for zone in found.zones] == [("7", "Sofa"), (None, None)]


def test_the_id_of_a_classic_zone_can_have_a_key_of_its_own() -> None:
    """SYNTHETIC, with the keys that Roomba+ reads (its robot_map.py)."""
    zone = ClassicRoom.from_json({"zone_id": "21", "name": "Couch", "zone_type": "sofa"})

    assert zone == ClassicRoom("21", "Couch", "sofa")
    assert ClassicRoom.from_json({"id": "21", "zone_id": "0"}).region_id == "21"


@pytest.mark.asyncio
@pytest.mark.parametrize("as_list", [False, True], ids=["one-object", "list"])
async def test_get_households_reads_one_household_and_a_list(as_list: bool) -> None:
    household = {"household_id": "hh1", "household_robots": [{"robot_id": "0123456789ABCDEF"}]}
    session = _FakeSession()
    session.queue_response(raw_body=json.dumps([household] if as_list else household))
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    [found] = await client.get_households()

    assert found.household_id == "hh1"
    assert [robot.robot_id for robot in found.household_robots] == ["0123456789ABCDEF"]


@pytest.mark.asyncio
async def test_get_clean_score_and_room_times_are_objects() -> None:
    """SYNTHETIC answers in the form of recorded ones."""
    session = _FakeSession()
    session.queue_response(payload={"clean_scores": [
        {"p2map_id": "MAP1", "regions": [{"region_id": "11", "clean_score": 0.0}]},
    ]})
    session.queue_response(payload={"smart_maps": [{"smart_map_id": "MAP1", "areas": [{
        "area_id": "11", "area_type": "region",
        "estimates": [{"value": 600, "unit": "seconds", "params": {"operatingMode": 2}}],
    }]}]})
    client = PrimeRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    scores = await client.get_clean_score("MAP1")
    times = await client.get_room_times("BLID1")

    assert scores.clean_scores[0].regions[0].clean_score == 0.0
    assert times.by_region["11"][0].seconds == 600


@pytest.mark.asyncio
async def test_classic_favorites_as_objects() -> None:
    """SYNTHETIC: made-up values. The keys of the command are those of a
    favorite recorded on an i7."""
    entry = {
        "favorite_id": "F1", "name": "Kitchen", "hidden": False,
        "commanddefs": [{
            "command": "start", "robot_id": "0123456789ABCDEF", "pmap_id": "PMAP1",
            "user_pmapv_id": "V1", "regions": [{"region_id": "3", "type": "rid"}],
        }, '{"command": "dock"}', "not a command", 7],
    }
    session = _FakeSession()
    session.queue_response(raw_body=json.dumps([entry, "not a favorite", {"name": "Bare"}]))
    client = ClassicRestClient(session, HTTP_BASE_AUTH, _dummy_credentials())

    kitchen, bare = await client.list_favorites()

    command, as_text = kitchen.commands
    assert (as_text.command, kitchen.unreadable_commands) == ("dock", 2)
    assert (kitchen.favorite_id, kitchen.name, kitchen.is_hidden) == ("F1", "Kitchen", False)
    assert (command.robot_id, command.map_id, command.map_version_id) == (
        "0123456789ABCDEF", "PMAP1", "V1")
    assert [region.region_id for region in command.regions] == ["3"]
    assert kitchen.raw == entry
    assert (bare.is_hidden, bare.commands) == (None, [])
    assert not session.calls[0].params
