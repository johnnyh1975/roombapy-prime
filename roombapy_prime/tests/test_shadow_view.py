"""A shadow stays complete while updates arrive. All documents SYNTHETIC."""
from __future__ import annotations

from typing import Any

import pytest

from roombapy_prime._shadow_view import ShadowView


def _doc(reported: Any, version: Any = None) -> dict[str, Any]:
    return {"state": {"reported": reported}, "version": version}


def test_an_update_adds_to_the_state_at_every_depth() -> None:
    view = ShadowView()
    view.replace(_doc({"batPct": 80, "dock": {"state": 301, "error": 0}, "list": [1]}))

    view.update(_doc({"dock": {"state": 302}, "list": []}))

    assert view.reported == {"batPct": 80, "dock": {"state": 302, "error": 0}, "list": []}


def test_null_does_not_replace_a_known_value() -> None:
    view = ShadowView()
    view.replace(_doc({"batPct": 80, "dock": {"state": 301}}))

    view.update(_doc({"batPct": None, "dock": None, "new": None}))

    assert view.reported == {"batPct": 80, "dock": {"state": 301}, "new": None}


def test_an_update_older_than_the_document_is_left_out() -> None:
    view = ShadowView()
    view.replace(_doc({"batPct": 79}, version=12))

    view.update(_doc({"batPct": 80}, version=12))
    assert view.reported == {"batPct": 79}

    view.update(_doc({"batPct": 78}, version=14))
    assert view.reported == {"batPct": 78}

    view.update(_doc({"batPct": 80}, version=13))
    assert view.reported == {"batPct": 78}


@pytest.mark.parametrize("odd", [None, "text", [], {}, {"state": None}, _doc(None), _doc([1], "x")])
def test_a_strange_document_changes_nothing(odd: Any) -> None:
    view = ShadowView()
    view.replace(_doc({"batPct": 80}))

    view.update(odd)
    assert view.reported == {"batPct": 80}

    view.replace(odd)
    assert view.reported == {}
