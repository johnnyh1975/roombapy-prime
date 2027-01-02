"""roombapy_prime/_redact.py: what a log line, an exception or a dump
may show (0.9.6)."""
from __future__ import annotations

from typing import Any

import pytest

from roombapy_prime._redact import (
    REDACTED,
    mask_id,
    redact_ids,
    redact_secrets,
    redact_topic,
    redact_url,
)
from roombapy_prime.auth import ConnectionToken, RobotLoginEntry
from roombapy_prime.models.households import HouseholdUser
from roombapy_prime.models.links import MapLink
from roombapy_prime.models.livemap import LiveMapStreamInit, MapUpdateMessage
from roombapy_prime.models.mission_history import MissionHistoryEntry
from roombapy_prime.models.parts import RobotPartsInfo
from roombapy_prime.models.shadow_config import ConfigInfoShadow
from roombapy_prime.mqtt_client import ShadowResponse

PRESIGNED = (
    "https://bucket.example.invalid/p2maps/v011/0123456789ABCDEF/bundle.tgz"
    "?X-Amz-Credential=ASIAEXAMPLEKEY000000&X-Amz-Security-Token=tok"
    "&X-Amz-Signature=abc123"
)


class TestRedactUrl:
    def test_the_whole_query_goes(self) -> None:
        text = redact_url(PRESIGNED)
        assert "?" + REDACTED in text
        for secret in ("ASIAEXAMPLEKEY000000", "tok", "abc123", "X-Amz"):
            assert secret not in text

    def test_ids_in_the_path_are_masked_and_the_endpoint_stays(self) -> None:
        text = redact_url(PRESIGNED)
        assert "0123456789ABCDEF" not in text
        assert text.startswith("https://bucket.example.invalid/p2maps/v011/…CDEF/")
        assert text.endswith("bundle.tgz?" + REDACTED)

    def test_a_signature_under_another_name_goes_too(self) -> None:
        assert "sig" not in redact_url("https://cdn.example.invalid/a.jpg?Signature=sig&Key-Pair-Id=k")

    def test_credentials_in_the_host_go(self) -> None:
        assert "secret" not in redact_url("https://user:secret@host.example.invalid/x")

    def test_something_that_is_no_url(self) -> None:
        assert redact_url("not a url") == REDACTED

    def test_a_url_that_cannot_be_parsed(self) -> None:
        assert redact_url("https://[not-a-host/x?sig=1") == REDACTED

    def test_a_url_without_query_keeps_its_path(self) -> None:
        assert redact_url("https://api.example.invalid/v1/user/favorites") == (
            "https://api.example.invalid/v1/user/favorites"
        )


class TestRedactSecrets:
    LOGIN = {
        "credentials": {"AccessKeyId": "AK", "SecretKey": "SK", "SessionToken": "ST"},
        "robots": {"0123456789ABCDEF": {"password": ":1:0000000000:FAKE", "sku": "j755020"}},
        "connection_tokens": [{"iot_token": "T", "iot_signature": "S", "expires": 1}],
        "map": "https://x.example.invalid/m?X-Amz-Signature=s",
    }

    def test_secrets_are_blanked_and_the_shape_stays(self) -> None:
        clean = redact_secrets(self.LOGIN)
        assert clean["credentials"] == {
            "AccessKeyId": REDACTED, "SecretKey": REDACTED, "SessionToken": REDACTED,
        }
        assert clean["robots"]["0123456789ABCDEF"] == {"password": REDACTED, "sku": "j755020"}
        assert clean["connection_tokens"] == [
            {"iot_token": REDACTED, "iot_signature": REDACTED, "expires": 1},
        ]
        assert "X-Amz" not in clean["map"]

    def test_the_original_is_not_changed(self) -> None:
        redact_secrets(self.LOGIN)
        assert self.LOGIN["credentials"]["SecretKey"] == "SK"

    def test_a_value_nested_without_end_stops(self) -> None:
        deep: dict = {}
        node = deep
        for _ in range(40):
            node["next"] = {}
            node = node["next"]
        node["password"] = "SECRETVALUE"
        assert "SECRETVALUE" not in repr(redact_secrets(deep))

    def test_none_and_plain_values_pass(self) -> None:
        assert redact_secrets(None) is None
        assert redact_secrets("text") == "text"


def test_mask_id_and_topic_are_the_ones_mqtt_client_exports() -> None:
    from roombapy_prime import mqtt_client

    assert mqtt_client.mask_id is mask_id
    assert mqtt_client.redact_topic is redact_topic
    assert redact_topic("$aws/things/0123456789ABCDEF/shadow") == "$aws/things/…CDEF/shadow"


# --- The edges mutmut found unpinned -----------------------------------------

def test_a_password_with_an_at_sign_leaves_no_trace_in_the_host() -> None:
    from roombapy_prime._redact import redact_url

    url = "https://user:p@ss@host.example.invalid/x?token=1"
    redacted = redact_url(url)
    assert redacted.startswith("https://host.example.invalid/x?")
    assert "ss@" not in redacted and "user" not in redacted


@pytest.mark.parametrize("url", ["https:///x?q=1", "//host.example.invalid/x?q=1", "not a url"])
def test_a_url_without_scheme_or_host_is_redacted_whole(url) -> None:
    from roombapy_prime._redact import REDACTED, redact_url

    assert redact_url(url) == REDACTED


def _nested(levels: int, leaf: Any) -> Any:
    for n in range(levels):
        leaf = [leaf] if n % 2 else {"k": leaf}
    return leaf


def _leaf(value: Any) -> Any:
    while isinstance(value, (list, dict)):
        value = value[0] if isinstance(value, list) else value["k"]
    return value


@pytest.mark.parametrize(("levels", "kept"), [(32, True), (33, False)])
def test_secrets_are_redacted_to_a_depth_of_32(levels, kept) -> None:
    from roombapy_prime._redact import REDACTED, redact_secrets

    leaf = _leaf(redact_secrets(_nested(levels, "plain")))
    assert leaf == ("plain" if kept else REDACTED)


def test_a_signed_url_deep_in_a_list_is_redacted() -> None:
    from roombapy_prime._redact import redact_secrets

    out = redact_secrets({"a": [{"b": ["https://h.example.invalid/f?X-Amz-Signature=s"]}]})
    assert "X-Amz-Signature" not in str(out)
    assert out["a"][0]["b"][0].startswith("https://h.example.invalid/f?")


def test_an_id_of_five_characters_shows_its_last_four() -> None:
    assert mask_id("ABCDE") == "…BCDE"
    assert mask_id("ABCD") == "…"


@pytest.mark.parametrize("key", [
    "regToken", "secret_key", "session_token", "access_key_id", "identity_id", "email", "UID", "loginID",
])
def test_a_secret_is_known_in_every_spelling(key) -> None:
    assert redact_secrets({key: "x", "name": "y"}) == {key: "<redacted>", "name": "y"}


def test_a_tuple_is_read_like_a_list() -> None:
    assert redact_secrets(({"password": "x"},)) == ({"password": "<redacted>"},)


_ID = "0123456789ABCDEF"
_SIGNED = "https://s3.example/map?X-Amz-Signature=abcdef"


@pytest.mark.parametrize(("answer", "hidden"), [
    (ConfigInfoShadow.from_json({
        "passwordHash": "HASH", "hwPartsRev": {"navSerialNo": "SERIAL", "mobBlid": _ID}}),
     ("HASH", "SERIAL", _ID)),
    (MapUpdateMessage(livemap_url=_SIGNED, livemap_url_raw=_SIGNED), ("abcdef",)),
    (LiveMapStreamInit.from_json({"livemap_url": _SIGNED}), ("abcdef",)),
    (MapLink.from_json({"map_url": _SIGNED}), ("abcdef",)),
    (RobotPartsInfo.from_json({"robot_id": _ID}), (_ID,)),
    (MissionHistoryEntry.from_json({"robot_id": _ID}), (_ID,)),
    (HouseholdUser.from_json({"cognito_id": _ID, "entity_id": f"user#{_ID}"}), (_ID,)),
    (RobotLoginEntry.from_json({"id": _ID, "password": "LOCAL"}), (_ID, "LOCAL")),
    (ConnectionToken.from_json({
        "client_id": "app", "iot_token": "TOKEN", "iot_signature": "SIGN",
        "iot_authorizer_name": "name", "expires": 1, "devices": [_ID]}), (_ID, "TOKEN", "SIGN")),
    (ShadowResponse(f"$aws/things/{_ID}/shadow/get/accepted", {}), (_ID,)),
], ids=lambda value: type(value).__name__ if not isinstance(value, tuple) else "")
def test_a_printed_answer_holds_no_id_secret_or_signed_address(
    answer: object, hidden: tuple[str, ...]
) -> None:
    assert [one for one in hidden if one in f"{answer} {answer!r}"] == []


def test_a_hardware_address_in_the_text_of_another_library_is_masked() -> None:
    assert redact_ids('{"mac": "aa:bb:cc:dd:ee:ff", "at": "12:30:00"}') == (
        '{"mac": "…", "at": "12:30:00"}')
