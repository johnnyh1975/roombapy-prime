"""roombapy_prime.content: the catalogues without a login (1.0)."""
from __future__ import annotations

import json

import pytest

from roombapy_prime import content
from roombapy_prime.rest_client import RestClientError


class _Response:
    def __init__(self, status: int, body: str) -> None:
        self.status = status
        self._body = body
        self.url = "https://content-prod.iot.irobotapi.com/v2/x"
        self.headers: dict[str, str] = {}

    async def text(self) -> str:
        return self._body

    async def __aenter__(self) -> _Response:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


class _Session:
    def __init__(self, status: int = 200, body: object = None) -> None:
        self.calls: list[tuple[str, dict]] = []
        self._status = status
        self._body = json.dumps(body if body is not None else {})

    def get(self, url: str, headers: dict | None = None) -> _Response:
        self.calls.append((url, headers or {}))
        return _Response(self._status, self._body)


@pytest.mark.asyncio
async def test_the_parts_catalogue_needs_only_a_session() -> None:
    session = _Session(body={"parts": [{"part_id": "135", "part_name": "Pad"}]})

    catalogue = await content.get_parts_catalog(session, "c975840", "de-DE", "DE")  # type: ignore[arg-type]

    url, headers = session.calls[0]
    assert url == "https://content-prod.iot.irobotapi.com/v2/de-DE/DE/c975840/parts"
    assert headers == {"Content-Type": "application/json"}
    assert catalogue is not None


@pytest.mark.asyncio
async def test_the_help_catalogue() -> None:
    session = _Session(body={"articles": []})

    raw = await content.get_help_catalog_raw(session, "j755020", "en-US", "US")  # type: ignore[arg-type]

    assert session.calls[0][0] == "https://content-prod.iot.irobotapi.com/v2/help/en-US/US/j755020"
    assert raw == {"articles": []}


@pytest.mark.asyncio
async def test_a_path_segment_cannot_leave_its_place() -> None:
    session = _Session()
    await content.get_help_catalog_raw(session, "../x", "en-US", "US")  # type: ignore[arg-type]
    assert "/../" not in session.calls[0][0]


@pytest.mark.asyncio
async def test_an_error_status_is_a_rest_error() -> None:
    with pytest.raises(RestClientError):
        await content.get_parts_catalog_raw(_Session(status=404), "x")  # type: ignore[arg-type]


@pytest.mark.asyncio
@pytest.mark.parametrize("fetch", ["fetch_parts_catalog_raw", "fetch_help_catalog_raw"])
async def test_a_content_fetch_waits_the_time_it_is_given(monkeypatch, fetch) -> None:
    # mutmut: the timeout reached the request only through the code.
    from roombapy_prime.rest import content as rest_content

    seen = []

    async def send(session, method, url, read, *, timeout, headers):
        seen.append((method, timeout, headers))
        return {}

    monkeypatch.setattr(rest_content, "send", send)
    await getattr(rest_content, fetch)(object(), "j755020", request_timeout=3.5)
    await getattr(rest_content, fetch)(object(), "j755020")
    assert seen == [
        ("GET", 3.5, {"Content-Type": "application/json"}),
        ("GET", rest_content.DEFAULT_REQUEST_TIMEOUT, {"Content-Type": "application/json"}),
    ]


@pytest.mark.asyncio
async def test_a_clients_parts_catalog_waits_its_own_time(monkeypatch) -> None:
    from roombapy_prime.rest import cloud
    from roombapy_prime.rest_client import PrimeRestClient

    seen = []

    async def fetch(session, sku, language, country, *, request_timeout):
        seen.append((sku, language, country, request_timeout))
        return {}

    monkeypatch.setattr(cloud, "fetch_parts_catalog_raw", fetch)
    client = PrimeRestClient(object(), "https://a.example.invalid", None, request_timeout=4.0)
    await client.get_parts_catalog_raw("j755020", "de-DE", "DE")
    assert seen == [("j755020", "de-DE", "DE", 4.0)]


@pytest.mark.asyncio
async def test_the_parsed_catalogue_asks_as_told_and_parses_the_answer(monkeypatch) -> None:
    seen = []

    async def raw(session, sku, language, country, *, request_timeout):
        seen.append((sku, language, country, request_timeout))
        return {"parts": [{"part_id": "p1"}]}

    monkeypatch.setattr(content, "get_parts_catalog_raw", raw)
    catalog = await content.get_parts_catalog(object(), "j7", "de-DE", "DE", request_timeout=2.0)
    assert seen == [("j7", "de-DE", "DE", 2.0)]
    assert [p.part_id for p in catalog.parts] == ["p1"]
