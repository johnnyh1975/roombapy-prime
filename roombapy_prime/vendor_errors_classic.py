"""iRobot's error texts for Classic robots, as their app shows them.

    text = classic_vendor_error(2, "en", sku="R694020")
    name = text["label"]

Three separate sets of numbers: errors, reasons not to start
(`notReady`) and dock codes. A Prime robot needs `vendor_errors`.

The answers have these keys, each only where the app has a text:

- `title`: the heading. For many codes only "Error" or "Unable to start".
- `content`: what to do.
- `history`: the line in the mission history.
- `label`: the best short name, put together here: `title`, or `history`
  where the title is one of those shared headings.

`@val` in a text stands for the robot's name.

Examples, and where the texts come from:
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/error-texts.md
"""

from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path
from typing import Any, Final, cast

__all__ = [
    "LANGUAGES", "classic_dock_text", "classic_help_id", "classic_not_ready_text",
    "classic_vendor_error",
]

_TABLE: Final = Path(__file__).with_name("vendor_errors_classic.json")

#: The languages of the table. Any other gives English.
LANGUAGES: Final[tuple[str, ...]] = ("de", "en", "es", "fr", "it", "nl", "pl", "pt")

_STATUS_SKU: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    (re.compile(r"^[Rr]69"), "R69"),
    (re.compile(r"^[Qq]0"), "Q0"),
    (re.compile(r"^[Yy]0"), "Y0"),
)
_STATUS_FIELDS: Final = ("title", "content")

#: The code in a dock text: "(%s)" or "%2$s" at the end, in brackets.
_DOCK_CODE: Final = re.compile(r"(?<=\()%s(?=\))|%2\$s")
_NAME: Final = re.compile(r"%1\$s|%s")
#: French writes a code like a quantity: "(Erreur 1 015)".
_GROUPED_CODE: Final = re.compile(r"(?<=\d)[   ](?=\d{3}\))")
_ZERO_WIDTH: Final = "\u200b"


@cache
def _table() -> dict[str, Any]:
    return cast("dict[str, Any]", json.loads(_TABLE.read_text(encoding="utf-8")))


# Read while importing, not at the first lookup: that one may happen in an
# event loop, which must not wait for a file. If the file cannot be read,
# the import still works and the first lookup raises.
try:
    _table()
except (OSError, ValueError):
    pass


def _language(language: str | None) -> str:
    lang = re.split(r"[-_]", str(language or "en"))[0].lower()
    return lang if lang in LANGUAGES else "en"


def _number(code: Any) -> int | None:
    try:
        return int(code)
    except (TypeError, ValueError):
        return None


def _tidy(text: str, code: int | None = None) -> str:
    """`@val` for the robot's name; in a dock text, the code itself."""
    if code is not None:
        text = _DOCK_CODE.sub(str(code), text)
    text = _NAME.sub("@val", text)
    return _GROUPED_CODE.sub("", text.replace(_ZERO_WIDTH, ""))


def _status_variant(sku: str | None) -> str | None:
    if not sku:
        return None
    return next((name for pattern, name in _STATUS_SKU if pattern.match(sku)), None)


def _history_variant(sku: str | None) -> str | None:
    return str(sku).upper()[:3] if sku else None


def _apply_sku(found: dict[str, str], code: int, lang: str, sku: str | None) -> bool:
    """Put the texts of this model into `found`; True if the title stayed.

    For some models the app replaces the explanation and keeps a heading
    that names a part they do not have. The label must not use that heading.
    """
    variants = _table()["sku_overrides"].get(str(code))
    if not variants:
        return False
    status = variants.get(_status_variant(sku) or "", {}).get(lang, {})
    found.update({f: status[f] for f in _STATUS_FIELDS if f in status})
    history = variants.get(_history_variant(sku) or "", {}).get(lang, {})
    if "history" in history:
        found["history"] = history["history"]
    replaced = "history" in history or "content" in status
    return replaced and "title" not in status


def _with_label(found: dict[str, str], generic: bool) -> dict[str, str]:
    label = found.get("history") if generic or "title" not in found else found["title"]
    label = label or found.get("title") or found.get("content")
    if label:
        found["label"] = label
    return found


def classic_vendor_error(
    code: Any,
    language: str = "en",
    *,
    sku: str | None = None,
    clean_base: bool = False,
    imperial: bool = False,
    as_shipped: bool = False,
) -> dict[str, str] | None:
    """The texts for an error code of a Classic robot, or None.

    `sku` is the robot's model, e.g. "R694020"; without it the texts are
    those for most models. `clean_base` is for a robot that empties itself,
    `imperial` for square feet. A language other than the eight gives
    English.

    None means that iRobot has no text for the code. The answer is a new
    dictionary; the module docstring lists its keys. `as_shipped=True`
    returns the app's fields unchanged, without `label`.

    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/error-texts.md#name-an-error-of-a-classic-robot
    """
    number = _number(code)
    if number is None:
        return None
    lang = _language(language)
    table = _table()
    entry = table["robot"].get(str(number))
    if entry is None and str(number) not in table["sku_overrides"]:
        return None
    found: dict[str, str] = dict((entry or {}).get(lang, {}))
    feet = found.pop("history_feet", None)
    unlinked = found.pop("content_unlinked", None)
    if as_shipped:
        if feet is not None:
            found["history_feet"] = feet
        if unlinked is not None:
            found["content_unlinked"] = unlinked
    else:
        if imperial and feet is not None:
            found["history"] = feet
        if "content" not in found and unlinked is not None:
            found["content"] = unlinked
    title_left_behind = _apply_sku(found, number, lang, sku)
    if clean_base:
        evac = table["clean_base_overrides"].get(str(number), {}).get("evac", {})
        found.update(evac.get(lang, {}))
    if not found:
        return None
    if as_shipped:
        return found
    tidy = {key: _tidy(value) for key, value in found.items()}
    generic = number in table["generic_title_codes"] or title_left_behind
    return _with_label(tidy, generic)


def classic_not_ready_text(
    number: Any, language: str = "en", *, sku: str | None = None, as_shipped: bool = False
) -> dict[str, str] | None:
    """Why a Classic robot does not start, or None.

    `number` is `cleanMissionStatus.notReady` as the robot sent it. These
    are no error codes: 15 is a low battery here and a restart there.

    `title` is always "Unable to start"; take `label`.

    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/error-texts.md#say-why-it-does-not-start
    """
    n = _number(number)
    if n is None:
        return None
    lang = _language(language)
    entry = _table()["not_ready"].get(str(n))
    if entry is None:
        return None
    found = dict(entry.get(lang, {}))
    # The app keeps the texts for single models under 200 + n.
    _apply_sku(found, 200 + n, lang, sku)
    if as_shipped:
        return found
    return _with_label({key: _tidy(value) for key, value in found.items()}, True)


def classic_dock_text(
    code: Any, language: str = "en", *, as_shipped: bool = False
) -> dict[str, str] | None:
    """The text for a state or an error of a Classic robot's dock, or None.

    `content` is what the app shows live, `history` its line in the mission
    history, `history_complete` that line when the mission still finished.

    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/error-texts.md#numbers-of-a-classic-dock
    """
    number = _number(code)
    if number is None:
        return None
    entry = _table()["dock"].get(str(number))
    if entry is None:
        return None
    found = dict(entry.get(_language(language), {}))
    if as_shipped:
        return found
    tidy = {key: _tidy(value, number) for key, value in found.items()}
    return _with_label(tidy, False)


def classic_help_id(code: Any = None, *, not_ready: Any = None) -> str | None:
    """The `id` of a Classic robot's error in iRobot's help catalogue.

    Pass an error code, or `not_ready=` for a reason not to start. The
    catalogue is `content.get_help_catalog_raw()`. It does not have an entry
    for every id. None for something that is no code.

    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/error-texts.md#ids-in-the-help-catalogue
    """
    if not_ready is not None:
        n = _number(not_ready)
        return f"Start-Refuse {n}" if n is not None and n > 0 else None
    number = _number(code)
    if number is None or number <= 0:
        return None
    if 101 <= number <= 121:
        return f"Charging Error {number - 100}"
    if 200 <= number <= 299:
        return f"Start-Refuse {number - 200}"
    return f"Error {number}"
