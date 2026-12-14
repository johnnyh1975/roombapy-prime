"""The first of the two rules the parsers follow (docs/API_REFERENCE.md,
"Two rules the parsers follow"): a `from_json` returns an empty instance
rather than raising when handed something that is not a mapping -- a
truncated download, a server error body, a `None` where an object was
expected. Checked here for every model, not one by one, so a new model
is held to it the day it is added.
"""
from __future__ import annotations

import dataclasses
import importlib
import inspect
import pkgutil

import pytest

import roombapy_prime.models as models

#: What is not a mapping, as a response can bring it.
NOT_A_MAPPING = (None, [], [{}], "", "error", 0, 1.5, True)

#: The documented exception: GeoJSON map features have required fields
#: and cannot construct an empty instance. They raise.
FEATURES = {
    f"map_bundle.{name}" for name in (
        "AdHocCleanZoneFeature", "BorderFeature", "CleanZoneFeature", "CoverageFeature",
        "DockFeature", "FloorPlanFeature", "FloorTypeFeature", "FurnitureFeature",
        "HazardFeature", "PolicyZoneFeature", "RoomFeature", "TrajectoryFeature",
    )
}

#: Documented in the model itself: None for "the mission carries none".
RETURNS_NONE = {"obstacle_review.OdoaFeatures"}

#: Models with required fields that are no map feature. Most guard with
#: `return cls()`, which then raises TypeError for the missing fields:
#: the rule was meant and does not hold. Whether they get defaults or
#: join the documented exception is open; each is a strict xfail, so a
#: change either way shows here.
REQUIRED_FIELDS_OPEN = {
    "links.SignedUrl", "livemap.LiveMapStreamInit", "livemap.PositionUpdateMessage",
    "mission_control.CommandPolygonMetadata", "mission_control.Region",
    "obstacle_review.BoundingBox", "obstacle_review.ObstaclePose",
    "p2map_info.P2MapVersion", "p2map_info.RoomMetadataEntry", "parts.CatalogPart",
    "schedules_dnd.HouseholdSchedule", "time_estimates.TimeEstimate",
}


def _parsers() -> list[tuple[str, type]]:
    found = []
    for module in pkgutil.iter_modules(models.__path__):
        loaded = importlib.import_module(f"roombapy_prime.models.{module.name}")
        for name, obj in vars(loaded).items():
            if (inspect.isclass(obj) and obj.__module__ == loaded.__name__
                    and "from_json" in vars(obj)):
                found.append((f"{module.name}.{name}", obj))
    return sorted(found, key=lambda item: item[0])


def _cases() -> list:
    """A list, not a generator: a runner that collects twice in one
    process (mutmut does) finds a generator empty the second time."""
    cases = []
    for name, cls in _parsers():
        if name in FEATURES:
            continue
        marks = ()
        if name in REQUIRED_FIELDS_OPEN:
            marks = pytest.mark.xfail(strict=True, raises=TypeError,
                                      reason="required fields, no empty instance (open)")
        cases.append(pytest.param(cls, id=name, marks=marks))
    return cases


@pytest.mark.parametrize("cls", _cases())
def test_what_is_no_mapping_parses_to_an_empty_instance(cls) -> None:
    name = f"{cls.__module__.rsplit('.', 1)[-1]}.{cls.__name__}"
    for value in NOT_A_MAPPING:
        parsed = cls.from_json(value)
        if name in RETURNS_NONE:
            assert parsed is None
        elif dataclasses.is_dataclass(cls):
            assert parsed == cls(), f"{name}.from_json({value!r})"


@pytest.mark.parametrize("name", sorted(FEATURES))
def test_a_map_feature_raises_as_documented(name) -> None:
    module, cls_name = name.split(".")
    cls = getattr(importlib.import_module(f"roombapy_prime.models.{module}"), cls_name)
    with pytest.raises(TypeError):
        cls.from_json(None)


def test_every_exception_still_exists() -> None:
    """A name in one of the sets above that no longer names a model is a
    stale exception."""
    names = {name for name, _cls in _parsers()}
    assert (FEATURES | RETURNS_NONE | REQUIRED_FIELDS_OPEN) - names == set()
