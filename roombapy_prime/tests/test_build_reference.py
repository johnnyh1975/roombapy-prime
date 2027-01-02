"""scripts/build_reference.py: docs/reference/api.md matches the code."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "build_reference.py"


@pytest.fixture(scope="module")
def ref():
    spec = importlib.util.spec_from_file_location("build_reference", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_generated_reference_is_up_to_date(ref, capsys):
    """Fails when a public name, a signature or a docstring's first line
    changed without `python scripts/build_reference.py`."""
    assert ref.main(["--check"]) == 0, capsys.readouterr().out


def test_every_public_name_and_client_method_is_on_the_page(ref):
    import roombapy_prime
    import roombapy_prime.models as models

    page = ref.build()
    for name in roombapy_prime.__all__:
        assert f"| `{name}` |" in page, name
    for name in models.__all__:
        assert f"`{name}`" in page, name
    for method in ("prime_robot", "ensure_mqtt_token", "list_maps", "get_pmaps"):
        assert f".{method}(" in page, method


def test_a_loop_is_shown_as_a_loop_and_an_answer_with_its_fields(ref):
    page = ref.build()
    for name in ("watch_current_state", "watch_live_map", "watch_state"):
        assert f"`async for … in .{name}(" in page, name
    assert "| `.version: str \\| None` | The one to read the floor plan with" in page
    assert "| `.blid: str` |" in page
    # Out of the constructor's positions: the library's own.
    assert "from_classic: bool" not in page.split("## What the calls return")[1].split("from_json")[0]


def test_a_deprecated_method_shows_its_replacement(ref):
    page = ref.build()
    row = next(line for line in page.splitlines() if "`await .get_map_metadata(" in line
               and "Deprecated" in line)
    assert "account.prime_rest().get_map_metadata(" in row


def test_the_summary_is_the_first_sentence_without_internal_pointers(ref):
    assert ref._summary("Does a thing. Then more.\n\nDetail.") == "Does a thing."
    assert ref._summary("Fails -- see _raise_it(). Rest.") == "Fails."
    assert ref._summary("Keeps e.g. this in one sentence. Next.") == (
        "Keeps e.g. this in one sentence."
    )
    assert ref._summary("ShadowResponse(topic: 'str')") == ""
    assert ref._summary("a | b.") == "a \\| b."


def test_a_stale_page_fails_the_check(ref, tmp_path, monkeypatch, capsys):
    stale = tmp_path / "api.md"
    stale.write_text("# old\n", encoding="utf-8")
    monkeypatch.setattr(ref, "OUT", stale)
    monkeypatch.setattr(ref, "ROOT", tmp_path)
    assert ref.main(["--check"]) == 1
    assert "out of date" in capsys.readouterr().out


def test_the_calls_of_a_prime_robot_are_in_groups(ref):
    page = ref.build()
    section = page.split("### `PrimeRobot`\n")[1].split("\n### ")[0]
    daily, rest = section.split("**For special cases:**")
    special, deprecated = rest.split("**Deprecated**, gone in 2.0:")
    assert ".get_current_settings(" in daily and ".watch_live_map(" in daily
    assert ".watch_state(" in special and ".watch_state(" not in daily
    assert ".get_favorites(" in deprecated and ".get_settings(" in deprecated
    assert "**Deprecated:**" not in daily + special
    # A name that is gone from the class does not stay in the list.
    import roombapy_prime
    assert [n for n in ref.SPECIAL["PrimeRobot"] if not hasattr(roombapy_prime.PrimeRobot, n)] == []
