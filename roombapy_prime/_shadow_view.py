"""Keeps the reported state of one shadow complete while updates arrive."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def reported_of(payload: Any) -> Any:
    """What the robot reports in a shadow document, None without it."""
    state = payload.get("state") if isinstance(payload, dict) else None
    return state.get("reported") if isinstance(state, dict) else None


def _merged(known: Mapping[str, Any], update: Mapping[str, Any]) -> dict[str, Any]:
    """`known` with the update on top, at every depth.

    Robots send null for a value they have nothing new about, the battery at the
    start of a mission for one. So null never replaces a known value. An empty
    list does: a list can really become empty."""
    result = dict(known)
    for key, value in update.items():
        before = result.get(key)
        if isinstance(before, dict) and isinstance(value, dict):
            result[key] = _merged(before, value)
        elif value is not None or before is None:
            result[key] = value
    return result


class ShadowView:
    """The reported state of one shadow: read once, then updated."""

    def __init__(self) -> None:
        self.reported: dict[str, Any] = {}
        self._version: int | None = None

    def replace(self, payload: Any) -> None:
        """Take a whole document as it was read."""
        reported = reported_of(payload)
        self.reported = reported if isinstance(reported, dict) else {}
        self._version = self._version_of(payload)

    def update(self, payload: Any) -> None:
        """Merge an update. One that the state already contains, because it was
        waiting while the document was read, would bring back an old value."""
        version = self._version_of(payload)
        if version is not None and self._version is not None:
            if version <= self._version:
                return
        if version is not None:
            self._version = version
        reported = reported_of(payload)
        if isinstance(reported, dict):
            self.reported = _merged(self.reported, reported)

    @staticmethod
    def _version_of(payload: Any) -> int | None:
        version = payload.get("version") if isinstance(payload, dict) else None
        return version if isinstance(version, int) else None
