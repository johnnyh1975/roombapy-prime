"""roombapy-prime-capture-obstacle-review: shape only, read only."""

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


def test_recent_missions_newest_first_with_their_odoa_feats() -> None:
    history = [
        {"nMssn": 10, "startTime": 100, "odoaFeats": {"cables": 0}},
        {"nMssn": 12, "startTime": 300, "odoaFeats": {"pet_waste": 2, "socks": 2}},
        {"nMssn": 11, "startTime": 200},
    ]
    rows = tool.recent_missions(history)
    assert [r["mission_number"] for r in rows] == [12, 11, 10]
    assert rows[0]["odoaFeats"] == {"pet_waste": 2, "socks": 2}
    assert rows[1]["odoaFeats"] is None
    assert "detections" not in rows[0]


class TestErrorMessage:
    """0.9.6 recorded only the reason, and jamd-pt's run came back with
    400 on one path form and 403 on the other -- which say different
    things (a route that rejects its parameters; a route API Gateway
    does not know), but only the server's message tells which."""

    def test_the_message_of_a_json_answer(self) -> None:
        assert tool.error_message('{"message": "Missing Authentication Token"}') == (
            "message: Missing Authentication Token"
        )

    def test_ids_urls_and_addresses_are_masked_words_are_not(self) -> None:
        body = (
            '{"message": "mission_num 685 invalid for robot 0123456789ABCDEF, '
            'see https://api.example.invalid/x?sig=1 or ask user@example.com"}'
        )
        text = tool.error_message(body)
        assert text is not None
        assert "0123456789ABCDEF" not in text and "sig=1" not in text and "user@" not in text
        assert "mission_num 685 invalid" in text and "<url host=api.example.invalid>" in text

    def test_a_plain_text_answer_is_cut(self) -> None:
        text = tool.error_message("x " * 200)
        assert text is not None and len(text) <= 160

    def test_nothing(self) -> None:
        assert tool.error_message(None) is None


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


APP_ID = "roombapy-prime"
#: Shaped like the Classic app's own sample answer (7.18.0,
#: res/raw/ruby_pmap_umf_responses.json): placeholders only.
METADATA = {
    "creation_time": 1_000_000,
    "approval_status": "unapproved",
    "manifest": {
        "schema_version": 1,
        "error": "SUCCESS",
        "files": [
            {"name": "edek_list", "type": "edek_list"},
            {"name": "ANDROID-00000000-0000-0000-0000-000000000001", "type": "edek_list_kek",
             "edek_list_kek": {"association_id": "ANDROID-00000000-0000-0000-0000-000000000001"}},
            {"name": "IOS-00000000-0000-0000-0000-000000000002", "type": "edek_list_kek",
             "edek_list_kek": {"association_id": "IOS-00000000-0000-0000-0000-000000000002"}},
            {"name": "img_0", "type": "image", "image": {
                "image_id": "0123456789ABCDEF-img-0", "event_id": "ev-0", "event_type": "ODOA_KOZ",
                "class_label": "shoes", "taxonomy_name": "irobot_objects_odoa_v3", "confidence": 0.91,
                "bounding_box": {"x": 10, "y": 20, "w": 30, "h": 40}, "pose": {"x": 1.25, "y": -0.5, "theta": 0.1},
                "region_id": "7", "pmap_id": "0123456789ABCDEF", "timestamp_us": "1000000000000"}},
            {"name": "img_1", "type": "image", "image": {"event_type": "ODOA_KOZ", "class_label": "cables"}},
        ],
    },
}


class TestSummarizeMetadata:
    """The answer the review is built from: what it holds, nothing that
    names a phone or places an obstacle (7.18.0 research, F4)."""

    def test_types_categories_state_and_age(self) -> None:
        summary = tool.summarize_metadata(METADATA, APP_ID, now=1_000_000 + 3 * 86400)
        assert summary == {
            "files_by_type": {"edek_list": 1, "edek_list_kek": 2, "image": 2},
            "class_labels": ["cables", "shoes"],
            "event_types": ["ODOA_KOZ"],
            "approval_status": "unapproved",
            "manifest_error": "SUCCESS",
            "age_days": 3.0,
            "key_holders": 2,
            "this_app_id_holds_a_key": False,
        }

    def test_the_shape_names_no_phone_and_places_nothing(self) -> None:
        text = json.dumps(tool.describe(METADATA))
        for private in ("ANDROID-", "IOS-", "0123456789ABCDEF", "1.25", "ev-0", "1000000000000"):
            assert private not in text
        assert '"ODOA_KOZ"' in text and '"SUCCESS"' in text and '"shoes"' in text


def test_probe_asks_as_the_app_does() -> None:
    """0.9.6 sent no association_id, and jamd-pt's j9+ answered 400; the
    Classic app sends its app id and the mission number, in that order,
    on the robots path only."""
    client = _Client({
        "/robots/" + BLID + "/imageupload/imagesurl": {"images_url": SIGNED},
        "/robots/" + BLID + "/imageupload/metadata": METADATA,
    })
    results = asyncio.run(tool.probe(client, BLID, 42, APP_ID))

    assert [(c[0], c[1].split("/imageupload/")[1]) for c in client.calls] == [
        ("GET", "metadata"), ("GET", "imagesurl"),
    ]
    assert all("/v1/robots/" + BLID + "/" in c[1] for c in client.calls)
    assert [list(c[2].items()) for c in client.calls] == [
        [("association_id", APP_ID), ("mission_num", "42")],
    ] * 2
    assert [r["status"] for r in results] == [200, 200]
    assert results[0]["summary"]["class_labels"] == ["cables", "shoes"]
    assert results[1]["answer"] == {
        "images_url": "<url host=images.example.invalid query=X-Amz-Credential,X-Amz-Expires,X-Amz-Signature>",
    }
    assert "deadbeef" not in json.dumps(results)


def test_a_refusal_is_asked_again_with_an_app_id_never_used() -> None:
    client = _Client({
        "/imageupload/metadata": RestClientError(
            "HTTP 400", 400, '{"message": "Bad request for robot 0123456789ABCDEF"}',
        ),
    })
    results = asyncio.run(tool.probe(client, BLID, 42, APP_ID))

    assert [c[2]["association_id"] for c in client.calls] == [
        APP_ID, tool.OTHER_ASSOCIATION_ID, APP_ID,
    ]
    assert [r["status"] for r in results] == [400, 400, 404]
    assert results[0]["message"] == "message: Bad request for robot <id>"
    # imagesurl: a 404 there is no reading of "no images" (jamd-pt's j9+
    # answered it for an app id without a key, metadata listing an image).
    assert results[2]["meaning"].startswith("no image bundle for this app id")


def test_only_a_metadata_404_reads_as_no_images() -> None:
    results = asyncio.run(tool.probe(_Client({}), BLID, 42, APP_ID))

    assert [(r["endpoint"], r["meaning"]) for r in results] == [
        ("metadata", "no images (the app's reading of a 404)"),
        ("imagesurl", "no image bundle for this app id; not a sign of no images"),
    ]


def test_capture_prints_no_blid_no_url_and_asks_about_the_newest() -> None:
    client = _Client({"imagesurl": {"images_url": SIGNED}})
    client.get_mission_history = AsyncMock(return_value=[  # type: ignore[attr-defined]
        {"nMssn": 7, "startTime": 2, "odoaFeats": {"shoes": 1}},
        {"nMssn": 6, "startTime": 1, "odoaFeats": {"shoes": 0}},
    ])
    account = SimpleNamespace(
        robots={BLID: SimpleNamespace(sku="c975840")},
        generation=lambda _b: "classic",
        classic_rest=lambda: client,
        prime_rest=lambda: client,
        app_id=APP_ID,
    )
    with patch.object(tool.CloudAccount, "login", AsyncMock(return_value=account)), \
         patch.object(tool, "ClassicRestClient", _Client):
        result = asyncio.run(tool.capture("u", "p", "DE", BLID))

    text = json.dumps(result)
    assert BLID not in text and "deadbeef" not in text and "ASIAEXAMPLEKEY000000" not in text
    assert list(result["probed"]) == ["7", "6"]
    assert {c[2]["association_id"] for c in client.calls} == {APP_ID}
    assert result["odoaFeats_same_in_every_mission"] is False
    assert result["robot"] == "…CDEF"
