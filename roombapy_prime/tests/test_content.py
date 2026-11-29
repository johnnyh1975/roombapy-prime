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
