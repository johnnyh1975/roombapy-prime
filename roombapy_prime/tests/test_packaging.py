"""What goes into the wheel (0.9.6).

Package discovery put roombapy_prime/tests/ into every installation,
857 KB without its fixtures. The build configuration keeps it out; the
wheel built from it was checked to hold no test module.
"""
from __future__ import annotations

import tomllib
from pathlib import Path

_PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"


def test_the_tests_stay_out_of_the_wheel() -> None:
    config = tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))
    find = config["tool"]["setuptools"]["packages"]["find"]
    assert "roombapy_prime.tests*" in find["exclude"]
    assert find["include"] == ["roombapy_prime*"]


def test_the_runtime_data_files_go_in() -> None:
    config = tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))
    data = config["tool"]["setuptools"]["package-data"]["roombapy_prime"]
    assert {"py.typed", "vendor_errors_classic.json"} <= set(data)
