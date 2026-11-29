"""How the library retires a name (1.0).

Nothing public is removed within 1.x. A form that has a better
replacement, or that is known not to work, warns with a
DeprecationWarning naming the replacement, and stays until a major
release has a reason to remove it.
"""

from __future__ import annotations

import warnings


def warn_deprecated(old: str, instead: str, *, stacklevel: int = 3) -> None:
    """Warn that `old` is deprecated, and what to use instead."""
    warnings.warn(
        f"{old} is deprecated since roombapy-prime 1.0; {instead}",
        DeprecationWarning,
        stacklevel=stacklevel,
    )
