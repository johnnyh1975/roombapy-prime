"""models.obstacle_review and the mission history's odoaFeats (1.0)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from roombapy_prime.models import MissionHistoryEntry, OdoaFeatures, parse_mission_history

_FIXTURES = Path(__file__).parent / "fixtures"

#: @jamd-pt's Combo j9+ (c975840), 29.11.2026: this object, unchanged,
#: in each of 20 missions in a row.
J9_ODOA_FEATS = {
    "bag": 2, "cables": 2, "cat": 2, "cloth": 2, "curtain": 0, "dog": 2, "liquid": 0,
    "litter_box": 2, "person": 2, "pet_bowl": 2, "pet_waste": 2, "robot": 2,
    "robot_dock": 2, "shoes": 2, "socks": 2, "toys": 2, "unknown": 0,
}


def test_the_values_are_kept_as_they_come() -> None:
    features = OdoaFeatures.from_json(J9_ODOA_FEATS)
    assert features is not None
    assert features.levels == J9_ODOA_FEATS


def test_they_are_not_offered_as_a_count() -> None:
    """Read as detection counts at first; the same values in 20 missions
    say otherwise. Nothing adds them up."""
    assert not hasattr(OdoaFeatures, "total")


def test_an_unknown_category_is_kept_and_a_non_number_left_out() -> None:
    features = OdoaFeatures.from_json({"new_thing": 3, "flag": True, "odd": "2"})
    assert features is not None
    assert features.levels == {"new_thing": 3}
    assert features.raw == {"new_thing": 3, "flag": True, "odd": "2"}


def test_no_object_is_none() -> None:
    assert OdoaFeatures.from_json(None) is None
    assert OdoaFeatures.from_json([1]) is None


def test_a_history_entry_carries_its_mission_number_and_odoa_features() -> None:
    entry = MissionHistoryEntry.from_json({"nMssn": 685, "odoaFeats": J9_ODOA_FEATS})
    assert entry.mission_number == 685
    assert entry.odoa_features is not None and entry.odoa_features.levels["curtain"] == 0


def test_a_real_classic_history_has_mission_numbers_and_no_odoa_features() -> None:
    """The i3+ has no camera: no odoaFeats, but every record its nMssn."""
    raw = json.loads((_FIXTURES / "classic_missionhistory_i3plus.json").read_text())
    entries = parse_mission_history(raw)
    assert entries and all(isinstance(e.mission_number, int) for e in entries)
    assert all(e.odoa_features is None for e in entries)


# --- The review (Classic app 7.18.0's reading) ------------------------------

import datetime as _dt

from roombapy_prime.models import MissionImageReview, ReviewStatus

#: Shaped like the app's own sample answer (ruby_pmap_umf_responses.json),
#: placeholders only.
REVIEW = {
    "creation_time": 1_000_000,
    "approval_status": "unapproved",
    "manifest": {
        "schema_version": 1,
        "error": "SUCCESS",
        "files": [
            {"name": "edek_list", "type": "edek_list"},
            {"name": "ANDROID-00000000-0000-0000-0000-000000000001", "type": "edek_list_kek",
             "edek_list_kek": {"association_id": "ANDROID-00000000-0000-0000-0000-000000000001"}},
            {"name": "img_0", "type": "image", "image": {
                "image_id": "img-0", "event_id": "ev-0", "event_type": "ODOA_KOZ",
                "class_label": "shoes", "taxonomy_name": "irobot_objects_odoa_v3",
                "confidence": 0.91, "bounding_box": {"x": 10, "y": 20, "w": 30, "h": 40},
                "width": 640, "height": 480, "timestamp_us": "1000000000000",
                "pmap_id": "PMAP", "pmapv_id": "PMAPV", "region_id": 7,
                "pose": {"x": 1.25, "y": -0.5, "theta": 0.1}}},
            {"name": "ml_0", "type": "ml_bundle", "ml_bundle": {"bundle_id": "b"}},
        ],
    },
}
_NOW = _dt.datetime.fromtimestamp(1_000_000, tz=_dt.UTC) + _dt.timedelta(days=1)


def test_a_review_reads_images_and_key_holders() -> None:
    review = MissionImageReview.from_json(REVIEW, 685)

    assert review.mission_number == 685 and review.schema_version == 1
    assert review.file_types == {"edek_list": 1, "edek_list_kek": 1, "image": 1, "ml_bundle": 1}
    image = review.images[0]
    assert (image.name, image.class_label, image.confidence) == ("img_0", "shoes", 0.91)
    assert image.bounding_box is not None and image.bounding_box.w == 30
    assert image.pose is not None and image.pose.theta == 0.1
    assert image.region_id == "7"
    assert review.holds_key("ANDROID-00000000-0000-0000-0000-000000000001")
    assert not review.holds_key("roombapy-prime")


def test_a_field_answer_reads_the_same() -> None:
    """A j9+ answered with two file types the app's sample lacks
    (`mission`, `telemetry`) and the region as text (jamd-pt, 30 Nov 2026;
    placeholders only)."""
    field_answer = {
        "approval_status": "unapproved",
        "creation_time": 1_000_000,
        "manifest": {
            "error": "SUCCESS",
            "schema_version": 1,
            "files": [
                {"name": "edek_list", "type": "edek_list"},
                {"name": "kek", "type": "edek_list_kek",
                 "edek_list_kek": {"association_id": "ANDROID-OTHER-PHONE"}},
                {"name": "img", "type": "image", "image": {
                    "class_label": "shoes", "confidence": 0.838, "event_type": "ODOA_KOZ",
                    "region_id": "12", "taxonomy_name": "irobot_objects_odoa_v3"}},
                {"name": "ml", "type": "ml_bundle", "ml_bundle": {"bundle_id": "b"}},
                {"name": "mission", "type": "mission"},
                {"name": "telemetry", "type": "telemetry"},
            ],
        },
    }

    review = MissionImageReview.from_json(field_answer, 685)

    assert review.file_types == {
        "edek_list": 1, "edek_list_kek": 1, "image": 1,
        "ml_bundle": 1, "mission": 1, "telemetry": 1,
    }
    assert review.images[0].region_id == "12"
    assert len(review.key_holders) == 1 and not review.holds_key("roombapy-prime")
    assert review.status(_NOW) is ReviewStatus.READY_FOR_REVIEW


def test_repr_carries_no_ids_positions_or_phones() -> None:
    text = repr(MissionImageReview.from_json(REVIEW, 685))
    for private in ("ANDROID-", "img-0", "ev-0", "PMAP", "1.25", "1000000000000"):
        assert private not in text
    assert "shoes" in text


def test_the_status_follows_the_apps_order() -> None:
    def status(**changes: object) -> ReviewStatus:
        data = {**REVIEW, **changes}
        return MissionImageReview.from_json(data).status(_NOW)

    assert status() is ReviewStatus.READY_FOR_REVIEW
    assert status(approval_status="approved") is ReviewStatus.COMPLETED
    assert status(approval_status="error") is ReviewStatus.ERROR
    assert status(manifest={**REVIEW["manifest"], "error": "UPLOAD_FAILED"}) is ReviewStatus.ERROR
    late = _dt.datetime.fromtimestamp(1_000_000, tz=_dt.UTC) + _dt.timedelta(days=8)
    assert MissionImageReview.from_json(REVIEW).status(late) is ReviewStatus.TIME_EXPIRED
    assert status(manifest={"files": []}) is ReviewStatus.NO_IMAGES
    assert MissionImageReview.no_images(3).status(_NOW) is ReviewStatus.NO_IMAGES


def test_odd_values_are_left_out_not_raised() -> None:
    review = MissionImageReview.from_json({
        "creation_time": "soon",
        "manifest": {"files": [
            "x", {"type": "image", "image": {"confidence": True, "bounding_box": {"x": 1},
                                             "pose": {"x": "a"}, "width": 1.5}},
            {"type": "edek_list_kek", "name": "IOS-1"},
        ], "schema_version": True},
    })
    image = review.images[0]
    assert image.confidence is None and image.bounding_box is None
    assert image.pose is None and image.width is None
    assert review.creation_time is None and review.expires_at() is None
    assert review.schema_version is None and review.key_holders == ("IOS-1",)
    assert MissionImageReview.from_json(None).images == ()


# --- Every field of an obstacle image (mutmut: those read through the
# --- helpers and the box's order were unpinned) ------------------------------

def test_an_obstacle_image_reads_every_field() -> None:
    from roombapy_prime.models.obstacle_review import BoundingBox, ObstacleImage, ObstaclePose

    image = ObstacleImage.from_json({
        "image_id": "i1", "event_id": 7, "event_type": "obstacle", "class_label": "shoes",
        "taxonomy_name": "t", "confidence": 0.5, "bounding_box": {"x": 1, "y": 2, "w": 3, "h": 4},
        "width": 640, "height": 480, "timestamp_us": 123, "pmap_id": "p", "pmapv_id": "pv",
        "region_id": 5, "zone_id": "z", "pose": {"x": 1.5, "y": 2.5, "theta": 0.1},
    }, name="a.jpg")
    assert (image.name, image.image_id, image.event_id, image.event_type) == ("a.jpg", "i1", "7", "obstacle")
    assert (image.class_label, image.taxonomy_name, image.confidence) == ("shoes", "t", 0.5)
    assert image.bounding_box == BoundingBox(1, 2, 3, 4)
    assert (image.bounding_box.x, image.bounding_box.y, image.bounding_box.w, image.bounding_box.h) == (1, 2, 3, 4)
    assert (image.width, image.height) == (640, 480)
    assert (image.timestamp_us, image.pmap_id, image.pmapv_id, image.region_id, image.zone_id) == (
        "123", "p", "pv", "5", "z")
    assert image.pose == ObstaclePose(1.5, 2.5, 0.1)


@pytest.mark.parametrize("value", [True, None, 2.5, ["x"], {"a": 1}])
def test_an_obstacle_id_that_is_no_text_or_number_is_none(value) -> None:
    from roombapy_prime.models.obstacle_review import ObstacleImage

    image = ObstacleImage.from_json({"image_id": value, "width": value})
    assert (image.image_id, image.width) == (None, None)


def test_a_pose_needs_both_coordinates() -> None:
    from roombapy_prime.models.obstacle_review import ObstaclePose

    assert ObstaclePose.from_json({"x": 1.0}) is None
    assert ObstaclePose.from_json({"y": 1.0}) is None


def test_the_bundle_counts_its_files_and_names_the_key_holders() -> None:
    review = MissionImageReview.from_json({
        "manifest": {
            "creation_time": 1_700_000_000,
            "files": [
                {"type": "image", "name": "a", "image": {}},
                {"type": "image", "name": "b", "image": {}},
                {"type": "edek_list_kek", "name": "by-name",
                 "edek_list_kek": {"association_id": "app-1"}},
                {"type": "edek_list_kek", "name": "only-a-name"},
            ],
        },
    })

    assert review.file_types == {"image": 2, "edek_list_kek": 2}
    assert review.key_holders == ("app-1", "only-a-name")
    assert review.creation_time == 1_700_000_000


def test_a_review_expires_after_its_last_day_not_at_its_end() -> None:
    review = MissionImageReview.from_json({"creation_time": 1_700_000_000, "manifest": {}}, 1)
    expires = review.expires_at()
    assert expires is not None

    assert review.status(expires) is not ReviewStatus.TIME_EXPIRED
    assert review.status(expires + _dt.timedelta(seconds=1)) is ReviewStatus.TIME_EXPIRED


def test_only_text_is_text() -> None:
    from roombapy_prime.models.obstacle_review import _text

    assert _text(5) is None
    assert _text("a") == "a"
