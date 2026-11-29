"""roombapy-prime-capture-obstacle-review: shape only, read only (0.9.6)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from roombapy_prime.rest_client import RestClientError

from roombapy_prime_tools import capture_obstacle_review as tool

BLID = "0123456789ABCDEF"
SIGNED = (
    "https://images.example.invalid/0123456789ABCDEF/m/1.jpg"
    "?X-Amz-Credential=ASIAEXAMPLEKEY000000&X-Amz-Signature=deadbeef&X-Amz-Expires=3600"
)


class TestDescribe:
    def test_a_url_keeps_its_host_and_its_query_names_only(self) -> None:
        shape = tool.describe({"url": SIGNED})
        assert shape == {
            "url": "<url host=images.example.invalid query=X-Amz-Credential,X-Amz-Expires,X-Amz-Signature>",
        }

    def test_categories_and_states_show_names_and_ids_do_not(self) -> None:
        shape = tool.describe({
            "category": "pet_waste", "status": "pending", "roomName": "Kitchen",
            "room_name": "kitchen", "imageId": "abc", "label": "socks", "title": "hall",
        })
        assert shape == {
            "category": "pet_waste", "status": "pending", "roomName": "<str len=7>",
            "room_name": "<str len=7>", "imageId": "<str len=3>", "label": "socks", "title": "<str len=4>",
        }

    def test_counts_show_and_positions_do_not(self) -> None:
        shape = tool.describe({"count": 2, "nImages": 3, "x": 1.5, "y": -0.2, "timestamp": 1795896302})
        assert shape == {"count": 2, "nImages": 3, "x": "<float>", "y": "<float>", "timestamp": "<int>"}

    def test_a_list_is_its_length_and_its_shapes(self) -> None:
        shape = tool.describe([{"category": "cables"}, {"category": "cables"}, {"category": "socks"}])
        assert shape == {"<list>": 3, "items": [{"category": "cables"}, {"category": "socks"}]}


def test_recent_missions_newest_first_with_their_detections() -> None:
    history = [
        {"nMssn": 10, "startTime": 100, "odoaFeats": {"cables": 0}},
        {"nMssn": 12, "startTime": 300, "odoaFeats": {"pet_waste": 1, "socks": 2}},
        {"nMssn": 11, "startTime": 200},
    ]
    rows = tool.recent_missions(history)
    assert [r["mission_number"] for r in rows] == [12, 11, 10]
    assert rows[0]["detections"] == 3
    assert rows[0]["odoaFeats"] == {"pet_waste": 1, "socks": 2}
    assert rows[1]["odoaFeats"] is None


class _Client:
    _http_base_auth = "https://api.example.invalid"

    def __init__(self, answers: dict[str, object]) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self._answers = answers

    async def _request(self, method: str, url: str, query: dict | None = None) -> object:
        self.calls.append((method, url, query or {}))
        for fragment, answer in self._answers.items():
            if fragment in url:
                if isinstance(answer, Exception):
                    raise answer
                return answer
        raise RestClientError("HTTP 404", 404)


def test_probe_asks_four_gets_and_records_status_and_shape() -> None:
    client = _Client({
        "/robots/" + BLID + "/imageupload/imagesurl": {"images": [{"url": SIGNED, "category": "socks"}]},
        "/robots/" + BLID + "/imageupload/metadata": RestClientError("HTTP 403", 403),
    })
    results = asyncio.run(tool.probe(client, BLID, 42))

    assert [c[0] for c in client.calls] == ["GET"] * 4
    assert [c[2] for c in client.calls] == [
        {"mission_num": "42"}, {"mission_num": "42"}, {"mssnN": "42"}, {"mssnN": "42"},
    ]
    assert [r["status"] for r in results] == [403, 200, 404, 404]
    assert "deadbeef" not in json.dumps(results)
    assert results[1]["answer"]["images"]["items"][0]["category"] == "socks"


def test_capture_prints_no_blid_no_url_and_asks_only_for_detections() -> None:
    client = _Client({"imagesurl": {"url": SIGNED}})
    client.get_mission_history = AsyncMock(return_value=[  # type: ignore[attr-defined]
        {"nMssn": 7, "startTime": 2, "odoaFeats": {"shoes": 1}},
        {"nMssn": 6, "startTime": 1, "odoaFeats": {"shoes": 0}},
    ])
    account = SimpleNamespace(
        robots={BLID: SimpleNamespace(sku="c975840")},
        generation=lambda _b: "classic",
        classic_rest=lambda: client,
        prime_rest=lambda: client,
    )
    with patch.object(tool.CloudAccount, "login", AsyncMock(return_value=account)), \
         patch.object(tool, "ClassicRestClient", _Client):
        result = asyncio.run(tool.capture("u", "p", "DE", BLID))

    text = json.dumps(result)
    assert BLID not in text and "deadbeef" not in text and "ASIAEXAMPLEKEY000000" not in text
    assert list(result["probed"]) == ["7"]
    assert result["robot"] == "…CDEF"
