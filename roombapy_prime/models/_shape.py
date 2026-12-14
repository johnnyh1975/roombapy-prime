"""What a parser does with a value that should be a list or an object.

`data.get(key) or []` is the idiom these parsers grew up with, and it
reads a missing key and an empty value well. It does not read a value of
the wrong kind: a number or text where a list belongs is iterated and
raises TypeError, an object where a list belongs is iterated over its
keys, and anything but an object where one belongs raises
AttributeError on `.get`. One such value took the whole answer down.

These two read the wrong kind as nothing, the way the first parser rule
(docs/API_REFERENCE.md) reads an answer that is no object.
"""

from __future__ import annotations

from typing import Any

#: Private helpers only; nothing here is part of the models namespace.
__all__: list[str]
__all__ = []


def _as_list(value: Any) -> list[Any]:
    """The value if it is a list, else an empty one."""
    return value if isinstance(value, list) else []


def _as_dict(value: Any) -> dict[str, Any]:
    """The value if it is an object, else an empty one."""
    return value if isinstance(value, dict) else {}
