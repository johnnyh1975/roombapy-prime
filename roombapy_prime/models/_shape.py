"""What a parser does with a value that should be a list or an object.

`data.get(key) or []` reads a missing key and an empty value well, but not a
value of the wrong kind: a number where a list belongs raises TypeError, text
where an object belongs AttributeError, and the whole answer is lost.

These read the wrong kind as nothing, as the first parser rule asks:
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/API_REFERENCE.md#two-rules-the-parsers-follow
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

#: Private helpers only; nothing here is part of the models namespace.
__all__: list[str]
__all__ = []


def _as_list(value: Any) -> list[Any]:
    """The value if it is a list, else an empty one."""
    return value if isinstance(value, list) else []


def _first(data: dict[str, Any], *keys: str) -> Any:
    """The value of the first key that was sent, 0 and False included.

    For a value robots send under more than one name. `data.get("a") or
    data.get("b")` would read a 0 as missing."""
    return next((data[key] for key in keys if data.get(key) is not None), None)


def _as_dict(value: Any) -> dict[str, Any]:
    """The value if it is an object, else an empty one."""
    return value if isinstance(value, dict) else {}


def _moment(seconds: Any) -> datetime | None:
    """Seconds since 1970 as a time in UTC, None for what is none."""
    if type(seconds) is not int or seconds <= 0:
        return None
    try:
        return datetime.fromtimestamp(seconds, UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _square_metres(square_feet: Any) -> float | None:
    """An area as the robots send it, in square metres."""
    return round(square_feet * 0.09290304, 1) if type(square_feet) in (int, float) else None


def _seconds(moment: datetime | int | None) -> int | None:
    """The other way round, for an argument that takes both."""
    return int(moment.timestamp()) if isinstance(moment, datetime) else moment
