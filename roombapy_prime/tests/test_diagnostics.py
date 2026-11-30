"""roombapy_prime.diagnostics moved to roombapy-prime-tools in 1.0; the
core keeps a module that says where it went (review A11)."""
from __future__ import annotations

import importlib
import runpy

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


def test_running_it_says_where_it_went(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        runpy.run_module("roombapy_prime.diagnostics", run_name="__main__")
    assert caught.value.code == 2
    assert "roombapy-prime-validate" in capsys.readouterr().err


def test_the_program_is_in_the_tools() -> None:
    tools = pytest.importorskip("roombapy_prime_tools.diagnostics")
    assert callable(tools.main) and hasattr(tools, "Report")
