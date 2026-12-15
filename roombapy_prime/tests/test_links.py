"""models.links: a presigned URL prints without its signature (1.0)."""
from __future__ import annotations

import datetime
import logging

import pytest

from roombapy_prime.models import MapLink, SignedUrl

URL = (
    "https://bucket.example.invalid/p2maps/v011/0123456789ABCDEF/bundle.tgz"
    "?X-Amz-Date=20261129T100000Z&X-Amz-Expires=3600"
    "&X-Amz-Credential=ASIAEXAMPLEKEY000000&X-Amz-Signature=deadbeef"
)


class TestSignedUrl:
    def test_it_prints_and_logs_without_its_query(self, caplog: pytest.LogCaptureFixture) -> None:
        url = SignedUrl(URL)
        caplog.set_level(logging.INFO)
        logging.getLogger("t").info("got %s and %r", url, url)
        for text in (str(url), repr(url), caplog.text):
            assert "deadbeef" not in text and "ASIAEXAMPLEKEY000000" not in text
            assert "bucket.example.invalid" in text

    def test_reveal_gives_the_url(self) -> None:
        assert SignedUrl(URL).reveal() == URL

    def test_when_it_expires(self) -> None:
        assert SignedUrl(URL).expires_at == datetime.datetime(2026, 11, 29, 11, 0, tzinfo=datetime.UTC)
        assert SignedUrl("https://cdn.example.invalid/a?Signature=s").expires_at is None

    def test_only_an_http_url_is_one(self) -> None:
        assert SignedUrl.from_json("ftp://x") is None
        assert SignedUrl.from_json(None) is None


class TestMapLink:
    def test_the_confirmed_key(self) -> None:
        link = MapLink.from_json({"map_url": URL, "expires_in": 3600})
        assert link.url is not None and link.url.reveal() == URL
        assert "deadbeef" not in repr(link)

    def test_another_key_is_still_found(self) -> None:
        link = MapLink.from_json({"url": URL})
        assert link.url is not None and link.url.host == "bucket.example.invalid"

    def test_no_link(self) -> None:
        assert MapLink.from_json({}).url is None
        assert MapLink.from_json(None).url is None


def test_the_confirmed_key_wins_over_any_other_address() -> None:
    link = MapLink.from_json({
        "other": "https://a.example.com/x.json",
        "map_url": "https://b.example.com/y.json",
    })

    assert link.url is not None
    assert link.url.reveal() == "https://b.example.com/y.json"
