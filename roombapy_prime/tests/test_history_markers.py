"""scripts/check_history_markers.py: the library text carries no history."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_history_markers.py"


@pytest.fixture(scope="module")
def check():
    spec = importlib.util.spec_from_file_location("check_history_markers", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_library_has_no_history_markers(check, capsys):
    assert check.main([]) == 0, capsys.readouterr().out


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ('"""NEW (session 41). Reads the map."""', "NEW (...)"),
        ("# a race (review finding: reads timed out)", "review finding"),
        ("# confirmed in this session", "this session"),
        ("# open since the fifth session", "ordinal session"),
        ("# covered by prior sessions", "earlier session"),
    ],
)
def test_each_marker_form_is_found(check, text, name):
    assert [hit[1] for hit in check.find(text)] == [name] + (
        ["session number"] if "session 41" in text else []
    )


def test_a_marker_split_over_a_comment_line_break_is_found_on_its_line(check):
    text = "x = 1\n# was CORRECTED (session\n#   48): the key is `id`\n"
    assert check.find(text) == [(2, "session number", "session 48")]


@pytest.mark.parametrize(
    "text",
    [
        "async with session.get(url) as resp:",
        "# signature, credential and session token included",
        "# the region-command session always does",
    ],
)
def test_ordinary_uses_of_session_pass(check, text):
    assert check.find(text) == []


def test_a_marker_fails_the_check_and_names_the_file(check, tmp_path, capsys, monkeypatch):
    bad = tmp_path / "pkg" / "mod.py"
    bad.parent.mkdir()
    bad.write_text('"""Done in this session."""\n', encoding="utf-8")
    monkeypatch.setattr(check, "ROOT", tmp_path)
    assert check.main([str(bad.parent)]) == 1
    assert "pkg/mod.py:1: this session" in capsys.readouterr().out
