"""How the library retires a name.

Nothing public is removed within 1.x. What has a better replacement, or is known not
to work, warns with a DeprecationWarning that names the replacement."""

from __future__ import annotations

import warnings


def warn_deprecated(old: str, instead: str, *, stacklevel: int = 3) -> None:
    """Warn that `old` is deprecated, and what to use instead."""
    warnings.warn(
        f"{old} is deprecated since roombapy-prime 1.0; {instead}",
        DeprecationWarning,
        stacklevel=stacklevel,
    )
