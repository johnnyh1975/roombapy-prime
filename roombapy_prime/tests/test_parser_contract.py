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
# parser is given the keys it asks for, each with any JSON value.
# This found two dozen places that iterated a number or called `.get` on a
# list -- the `data.get(key) or []` idiom (models/_shape.py).

from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from roombapy_prime.models import FloorPlan  # noqa: E402

def _json(keys: list[str]) -> st.SearchStrategy:
    """Any JSON value; objects use `keys` beside made-up ones."""
    names = st.sampled_from(keys) | st.text(max_size=6)
    return st.recursive(
        st.none() | st.booleans() | st.integers(-10**6, 10**6)
        | st.floats(allow_nan=False, allow_infinity=False) | st.text(max_size=6),
        lambda inner: st.lists(inner, max_size=3) | st.dictionaries(names, inner, max_size=3),
        max_leaves=8,
    )


class _Asked(dict):
    """An answer that notes the keys it is asked for, by the parser or by
    a helper the parser hands it to."""

    def __init__(self, data: dict, asked: set[str]) -> None:
        super().__init__(data)
        self._asked = asked

    def get(self, key, default=None):
        self._asked.add(key)
        return super().get(key, default)

    def __getitem__(self, key):
        self._asked.add(key)
        return super().__getitem__(key)

    def __contains__(self, key) -> bool:
        self._asked.add(key)
        return super().__contains__(key)


def _keys(cls: type) -> tuple[list[str], list[str]]:
    """The keys a parser asks its answer for, and the objects inside it."""
    asked: set[str] = set()
    inside: set[str] = set()
    before = None
    # A parser may ask for a key only when another one is there.
    while before != (len(asked), len(inside)):
        before = (len(asked), len(inside))
        leaf = _Asked(dict.fromkeys(inside, "x"), inside)
        for deep in (None, 1, "x", leaf, [leaf]):
            inner = _Asked(dict.fromkeys(inside, deep) if deep else {}, inside)
            for value in (None, inner, [inner], [[inner]], {"x": inner}, "x", 1):
                data = {} if value is None else dict.fromkeys(asked, value)
                try:
                    cls.from_json(_Asked(data, asked))
                except (KeyError, TypeError, ValueError):
                    # Reported by the test below if it breaks the rule.
                    pass
    return tuple(sorted(key for key in keys if isinstance(key, str)) or ["x"]  # type: ignore[return-value]
                 for keys in (asked, inside))


def test_keys_read_in_a_helper_are_found() -> None:
    from roombapy_prime.models import PolygonEvent

    assert {"p2mapId", "pmapId", "mapId", "polyid"} <= set(_keys(PolygonEvent)[0])


#: A floor plan is read from two forms, so its readers have names of their own.
_FLOOR_PLANS = [
    (read.__name__, type(read.__name__, (), {"from_json": staticmethod(read)}))
    for read in (FloorPlan.from_umf, FloorPlan.from_layers)]
_ALL = [*((name, cls) for name, cls in _parsers()), *_FLOOR_PLANS]


@pytest.mark.parametrize(("name", "cls"), _ALL, ids=[name for name, _cls in _ALL])
def test_any_value_at_any_key_is_read_without_raising(name, cls) -> None:
    keys, inside = _keys(cls)

    # 60 per parser on a push, a twentieth of the profile's count at night
    # (1 000 per parser): there are some 150 parsers.
    @settings(max_examples=max(60, settings().max_examples // 20))
    @given(st.dictionaries(st.sampled_from(keys), _json(inside), max_size=len(keys)))
    def check(data) -> None:
        if name in RAISES_VALUE_ERROR:
            try:
                cls.from_json(data)
            except ValueError:
                pass
            return
        cls.from_json(data)

    check()
