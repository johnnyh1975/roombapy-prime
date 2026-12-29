"""Check the ids of missions and deployments.

These are ULIDs: 26 characters, digits and capitals without I, L, O and U. **Ids of
robots and maps have other formats**; do not check them here.

Nothing in the library rejects an id because of its form. This is for
diagnostics, to notice one that is empty, cut off or in small letters."""

from __future__ import annotations

#: Crockford base32: no I, L, O, U. Uppercase is the wire form.
_CROCKFORD = frozenset("0123456789ABCDEFGHJKMNPQRSTVWXYZ")

_ULID_LENGTH = 26


def is_valid_id(value: object) -> bool:
    """True if `value` is a well-formed id of a mission or deployment.

    Small letters count as wrong; use `normalise_id()` first to accept them."""
    return (
        isinstance(value, str)
        and len(value) == _ULID_LENGTH
        and all(char in _CROCKFORD for char in value)
    )


def id_problem(value: object) -> str | None:
    """What is wrong with an id of a mission or deployment, None if nothing is."""
    if not isinstance(value, str):
        return f"not a string ({type(value).__name__})"
    if not value:
        return "empty"
    if len(value) != _ULID_LENGTH:
        return f"wrong length ({len(value)}, expected {_ULID_LENGTH})"
    if value.upper() != value and all(c in _CROCKFORD for c in value.upper()):
        return "lowercase (wire form is uppercase)"
    stray = {c for c in value if c not in _CROCKFORD}
    if stray:
        return f"characters outside Crockford base32: {sorted(stray)}"
    return None


def normalise_id(value: str) -> str:
    """The id in capitals, as robots send it, for comparing. Checks nothing."""
    return value.upper()
