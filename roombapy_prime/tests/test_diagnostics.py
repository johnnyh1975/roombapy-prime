"""roombapy_prime.diagnostics moved to roombapy-prime-tools in 1.0; the
core keeps a module that says where it went (review A11)."""
from __future__ import annotations

import importlib
import runpy
import sys

import pytest


def test_a_name_from_it_says_where_it_went() -> None:
    module = importlib.import_module("roombapy_prime.diagnostics")
    with pytest.raises(ImportError, match="roombapy-prime-tools") as caught:
        from roombapy_prime.diagnostics import Report  # noqa: F401
    assert caught.value.name == "roombapy_prime.diagnostics"
    assert "roombapy_prime_tools.diagnostics" in str(caught.value)
    with pytest.raises(ImportError):
        module.run  # noqa: B018
    assert not hasattr(module, "__path__")


def test_running_it_says_where_it_went(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # As `python -m` finds it: not imported yet.
    monkeypatch.delitem(sys.modules, "roombapy_prime.diagnostics", raising=False)
    with pytest.raises(SystemExit) as caught:
        runpy.run_module("roombapy_prime.diagnostics", run_name="__main__")
    assert caught.value.code == 2
    assert "roombapy-prime-validate" in capsys.readouterr().err


def test_the_program_is_in_the_tools() -> None:
    tools = pytest.importorskip("roombapy_prime_tools.diagnostics")
    assert callable(tools.main) and hasattr(tools, "Report")


def test_main_says_where_it_went(capsys: pytest.CaptureFixture[str]) -> None:
    # Called directly as well: under runpy a mutation tool cannot tell
    # which test reached it.
    from roombapy_prime import diagnostics

    with pytest.raises(SystemExit) as caught:
        diagnostics.main()
    assert caught.value.code == 2
    assert capsys.readouterr().err == diagnostics.MOVED + "\n"


def test_a_dunder_probe_is_a_plain_attribute_error_naming_it() -> None:
    module = importlib.import_module("roombapy_prime.diagnostics")

    with pytest.raises(AttributeError, match="^__wrapped__$"):
        module.__wrapped__  # noqa: B018
