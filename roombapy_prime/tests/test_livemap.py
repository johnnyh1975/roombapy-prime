"""Tests for live map decoding."""

from __future__ import annotations

import pytest

class TestLiveMapIsZlibCompressed:
    """CONFIRMED FROM A REAL FIELD CAPTURE (DaRealGuGu, and almost
    certainly the same cause as chairstacker's long-standing blank live
    map): the payload arrives zlib-compressed and was being fed to the
    protobuf parser as-is.

    The resulting "Unsupported protobuf wire type 4 at offset 7" reads
    like a protocol mismatch and is really just compressed data. The
    answer was in the first two bytes of the diagnostic hex dump added
    for exactly this purpose -- everything before that was guesswork
    about expired URLs and error pages."""

    def test_the_real_field_header_is_recognised_as_zlib(self):
        """First bytes taken verbatim from the field report."""
        from roombapy_prime.models.livemap import _maybe_decompress

        real_prefix = bytes.fromhex("789ced9d099414f59dc7a7ffba3a1986")

        assert real_prefix[:2] == b"\x78\x9c", "0x78 0x9c is zlib, default compression"
        with pytest.raises(ValueError, match="zlib header"):
            _maybe_decompress(real_prefix)   # a truncated stream, but recognised

    def test_a_compressed_payload_round_trips(self):
        import zlib

        from roombapy_prime.models.livemap import _maybe_decompress

        payload = b"\x08\x01\x10\x02" * 40

        assert _maybe_decompress(zlib.compress(payload)) == payload

    def test_an_uncompressed_payload_passes_through_untouched(self):
        """Not established that every firmware compresses, so this stays
        tolerant rather than assuming."""
        from roombapy_prime.models.livemap import _maybe_decompress

        payload = b"\x08\x01\x10\x02"

        assert _maybe_decompress(payload) is payload

    def test_a_corrupt_zlib_stream_names_the_header_rather_than_confusing_the_parser(self):
        """Without this, a bad stream would reach the protobuf parser and
        produce an offset error pointing at the wrong layer entirely --
        which is exactly how this bug hid for so long."""
        from roombapy_prime.models.livemap import _maybe_decompress

        with pytest.raises(ValueError, match="789c"):
            _maybe_decompress(b"\x78\x9c" + b"not actually deflate data")


class TestAMapUpdateWithoutTheBundleUrl:
    """ha_roomba_plus #280 (@LasseBSJ): a Prime robot sends map updates
    without `livemap_url`. Requiring it raised KeyError on every one,
    the watcher logged it as an error, and the message was lost with
    the url it did carry."""

    def test_it_parses_with_the_url_it_carries(self):
        from roombapy_prime.models.livemap import MapUpdateMessage, parse_livemap_message_data

        msg = parse_livemap_message_data({
            "map_update": {"livemap_url_raw": "https://example.invalid/rawmap"},
            "timestamp": 1764771836,
        })

        assert isinstance(msg, MapUpdateMessage)
        assert msg.livemap_url is None
        assert msg.livemap_url_raw == "https://example.invalid/rawmap"
        assert msg.timestamp == 1764771836

    def test_the_keys_are_logged_not_the_urls(self, caplog):
        import logging

        from roombapy_prime.models.livemap import parse_livemap_message_data

        with caplog.at_level(logging.DEBUG, logger="roombapy_prime.models.livemap"):
            parse_livemap_message_data(
                {"map_update": {"livemap_url_raw": "https://example.invalid/secret"}}
            )

        assert "keys ['livemap_url_raw']" in caplog.text
        assert "example.invalid" not in caplog.text

    def test_both_urls_as_before(self):
        from roombapy_prime.models.livemap import parse_livemap_message_data

        msg = parse_livemap_message_data({"map_update": {
            "livemap_url": "https://example.invalid/a.tgz",
            "livemap_url_raw": "https://example.invalid/a.raw",
        }})

        assert (msg.livemap_url, msg.livemap_url_raw) == (
            "https://example.invalid/a.tgz", "https://example.invalid/a.raw",
        )

    def test_a_map_update_that_is_not_an_object_is_empty(self):
        from roombapy_prime.models.livemap import parse_livemap_message_data

        msg = parse_livemap_message_data({"map_update": None})

        assert (msg.livemap_url, msg.livemap_url_raw, msg.timestamp) == (None, None, None)


# --- Exact parsing (mutmut) -------------------------------------------------


def test_a_position_message_is_stamped_in_utc() -> None:
    import datetime as dt

    from roombapy_prime.models import PositionUpdateMessage

    message = PositionUpdateMessage.from_json({"cur_path": [7, 1, 2, 90, 0, 1_700_000_000]})

    assert message.last_update_timestamp.tzinfo is dt.UTC


def test_a_position_message_without_a_path_quotes_at_most_300_characters() -> None:
    from roombapy_prime.models import PositionUpdateMessage

    with pytest.raises(ValueError) as excinfo:
        PositionUpdateMessage.from_json({"cur_path": None, "pad": "x" * 400})

    assert str(excinfo.value).startswith("pos_update without a cur_path list: {'cur_path': None")
    assert len(str(excinfo.value)) == 300


def test_a_path_that_holds_no_numbers_says_so() -> None:
    from roombapy_prime.models import PositionUpdateMessage

    with pytest.raises(ValueError, match="^cur_path holds what is not a number: "):
        PositionUpdateMessage.from_json({"cur_path": ["x", 1, 2, 90, 0, 1]})


def test_a_map_update_keeps_only_a_whole_number_as_its_stamp(caplog: pytest.LogCaptureFixture) -> None:
    import logging

    from roombapy_prime.models import MapUpdateMessage

    caplog.set_level(logging.DEBUG, logger="roombapy_prime")

    assert MapUpdateMessage.from_json({"map_update": {}, "timestamp": 5}).timestamp == 5
    assert MapUpdateMessage.from_json({"map_update": {}, "timestamp": True}).timestamp is None
    caplog.clear()
    MapUpdateMessage.from_json({"map_update": {"livemap_url": 123}})
    assert caplog.records[-1].getMessage() == (
        "livemap: map update without livemap_url, keys ['livemap_url']"
    )


def test_a_stamp_past_the_year_2200_is_read_as_milliseconds() -> None:
    from roombapy_prime.models.livemap import _as_datetime

    assert _as_datetime(7_258_118_400).timestamp() == 7_258_118_400  # type: ignore[union-attr]
    assert _as_datetime(7_258_118_401).timestamp() == 7_258_118.401  # type: ignore[union-attr]


def test_a_rawmap_size_that_is_no_number_is_named() -> None:
    from roombapy_prime.models.livemap import _expect_int

    with pytest.raises(ValueError, match="^rawmap width: expected a varint, got bytes$"):
        _expect_int(b"x", "width")
