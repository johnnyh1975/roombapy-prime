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

#: None for what is no object, documented in each model. The request
#: objects among them (SignedUrl, Region, CommandPolygonMetadata,
#: HouseholdSchedule) have an id without a default, so there is no empty
#: one to return; the others say "there is none" with None.
RETURNS_NONE = {
    "links.SignedUrl", "mission_control.CommandPolygonMetadata", "mission_control.Region",
    "obstacle_review.BoundingBox", "obstacle_review.ObstaclePose",
    "obstacle_review.OdoaFeatures", "schedules_dnd.HouseholdSchedule",
}

#: A live map message that cannot be read raises ValueError, the one
#: error watch_live_map() catches and hands on as a message.
RAISES_VALUE_ERROR = {"livemap.PositionUpdateMessage"}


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
        cases.append(pytest.param(cls, id=name))
    return cases


@pytest.mark.parametrize("cls", _cases())
def test_what_is_no_mapping_parses_to_an_empty_instance(cls) -> None:
    name = f"{cls.__module__.rsplit('.', 1)[-1]}.{cls.__name__}"
    for value in NOT_A_MAPPING:
        if name in RAISES_VALUE_ERROR:
            with pytest.raises(ValueError):
                cls.from_json(value)
            continue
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
    assert (FEATURES | RETURNS_NONE | RAISES_VALUE_ERROR) - names == set()


# --- Any value at any key a parser reads ------------------------------------
#
# The second half of the rule: a parser handed an object reads what it can
# and never raises for a value of the wrong kind at one of its keys. Each
# parser is given the keys its own source reads, each with any JSON value.
# This found two dozen places that iterated a number or called `.get` on a
# list -- the `data.get(key) or []` idiom (models/_shape.py).

import re  # noqa: E402

from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

_JSON = st.recursive(
    st.none() | st.booleans() | st.integers(-10**6, 10**6)
    | st.floats(allow_nan=False, allow_infinity=False) | st.text(max_size=6),
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=6), inner, max_size=3),
    max_leaves=8,
)


def _keys(cls: type) -> list[str]:
    return sorted(set(re.findall(r'\.get\(\s*"([^"]+)"', inspect.getsource(cls.from_json)))) or ["x"]


_ALL = [(name, cls) for name, cls in _parsers()]


@pytest.mark.parametrize(("name", "cls"), _ALL, ids=[name for name, _cls in _ALL])
def test_any_value_at_any_key_is_read_without_raising(name, cls) -> None:
    keys = _keys(cls)

    # 60 per parser on a push, a twentieth of the profile's count at night
    # (1 000 per parser): there are some 150 parsers.
    @settings(max_examples=max(60, settings().max_examples // 20))
    @given(st.dictionaries(st.sampled_from(keys), _JSON, max_size=len(keys)))
    def check(data) -> None:
        if name in RAISES_VALUE_ERROR:
            try:
                cls.from_json(data)
            except ValueError:
                pass
            return
        cls.from_json(data)

    check()
