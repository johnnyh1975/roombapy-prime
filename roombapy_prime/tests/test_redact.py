"""roombapy_prime/_redact.py: what a log line, an exception or a dump
may show (0.9.6)."""
from __future__ import annotations

from roombapy_prime._redact import (
    REDACTED,
    mask_id,
    redact_secrets,
    redact_topic,
    redact_url,
)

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
