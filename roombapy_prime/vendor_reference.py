"""Value sets read in iRobot's app, for checking the library against them.

`vendor_reference.json` holds the enums, setting keys, command values and
capability checks of the Prime app (3.2.0, with what 3.4.1 changed). A set
of values in this library names the enum it comes from, and
`scripts/check_vendor_value_sets.py` compares the two.

The name has to be stated: small sets such as {0, 1, 2} fit several enums,
so a match of the values alone proves nothing.

For the library and its tests; not part of the public API.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, cast

_REFERENCE = Path(__file__).with_name("vendor_reference.json")


@lru_cache(maxsize=1)
def _data() -> dict[str, Any]:
    return cast("dict[str, Any]", json.loads(_REFERENCE.read_text(encoding="utf-8")))


# Read while importing: a lookup in an event loop must not wait for a file.
# If it cannot be read, the first lookup raises.
try:
    _data()
except (OSError, ValueError):
    pass


class VendorReferenceError(LookupError):
    """There is no such name in the extract.

    Raised rather than returning None, so that a typing error in a name
    cannot pass a check.
    """


def enum_values(name: str) -> dict[str, Any]:
    """Member name -> wire value, for one vendor enum.

    >>> enum_values("DryDurType")["four"]
    4
    """
    enums = _data()["enums"]
    if name not in enums:
        raise VendorReferenceError(
            f"{name!r} is not in the vendor extract (app 3.2.0, 3.4.1 changes). Check the spelling "
            f"against vendor_reference.json before assuming the enum is absent -- "
            f"'not found where I looked' has been wrong here before."
        )
    return dict(enums[name])


def wire_values(name: str) -> set[Any]:
    """Just the values of one vendor enum, for set comparison."""
    return set(enum_values(name).values())


def capability_gate(name: str) -> dict[str, Any]:
    """One entry of the vendor's capability table: key path, type, shadow."""
    gates = _data()["capability_gates"]
    if name not in gates:
        raise VendorReferenceError(f"{name!r} is not a known capability gate")
    return dict(gates[name])


def writable_settings() -> dict[str, Any]:
    """The setting keys the app writes one by one."""
    return dict(_data()["writable_settings"])


def command_wire_values() -> dict[str, str]:
    """Command constant name -> the value that goes on the wire."""
    return dict(_data()["command_wire_values"])


def has_enum(name: str) -> bool:
    """Whether the extract has an enum of this name."""
    return name in _data()["enums"]
