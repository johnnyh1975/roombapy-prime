"""iRobot's text for a number that a robot reports.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/error-texts.md
"""
from __future__ import annotations

__all__ = ["ErrorText"]


class ErrorText(dict[str, str]):
    """What a fault is called and what to do about it, in English: `print(text)` shows its
    `label`. It is also a dictionary, as it was before 1.3.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/error-texts.md#show-the-text-of-a-state"""

    def __str__(self) -> str:
        return self.label

    @property
    def label(self) -> str:
        """Its name, in a few words: "Bumper stuck"."""
        return self.get("label") or self.get("title") or self.get("content") or ""

    @property
    def content(self) -> str | None:
        """What happened and what to do. None when iRobot has no more than the name."""
        return self.get("content")

    def for_robot(self, name: str) -> ErrorText:
        """The same with this name where iRobot's texts have `@val`."""
        return ErrorText({key: text.replace("@val", name) for key, text in self.items()})


def _as_text(found: dict[str, str] | None) -> ErrorText | None:
    return None if found is None else ErrorText(found)
