"""scripts/mutation_night.py: which modules a night looks at, and what its list says."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import tomllib
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "mutation_night.py"


@pytest.fixture(scope="module")
def night():
    spec = importlib.util.spec_from_file_location("mutation_night", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_night_looks_at_what_changed_since_the_last_release(night, tmp_path):
    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=user@example.com",
                        "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
                       cwd=tmp_path, check=True, capture_output=True)

    def write(text: str, *names: str) -> None:
        for name in names:
            path = tmp_path / "roombapy_prime" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    git("init")
    write("a = 1\n", "home.py", "gone.py", "same.py", "vendor_errors.py", "models/__init__.py",
          "models/parts.py", "tests/test_home.py")
    git("add", "-A")
    git("commit", "-m", "1")
    git("tag", "v1.0.0")
    write("a = 2\n", "home.py", "vendor_errors.py", "models/__init__.py", "models/parts.py",
          "tests/test_home.py")
    (tmp_path / "roombapy_prime/gone.py").unlink()
    git("add", "-A")
    git("commit", "-m", "2")
    assert night.changed_modules(tmp_path) == ["roombapy_prime/home.py", "roombapy_prime/models/parts.py"]


def test_the_run_is_narrowed_in_the_configuration_we_have(night):
    config = (_SCRIPT.parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    once = night.narrow(config, ["roombapy_prime/account.py"])
    mutmut = tomllib.loads(night.narrow(once, ["roombapy_prime/home.py"]))["tool"]["mutmut"]
    assert mutmut["only_mutate"] == ["roombapy_prime/home.py"]
    assert mutmut["source_paths"] == ["roombapy_prime/"]


def test_the_list_has_gaps_and_no_changed_texts(night, tmp_path):
    """A key is a gap, a sentence is not."""
    bodies = {
        "orig": 'raise ValueError("no such room", data["rid"])',
        "1": 'raise ValueError("XXno such roomXX", data["rid"])',
        "2": 'raise ValueError("no such room", data["RID"])',
        "3": 'raise ValueError("no such room", None)',
    }
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg/a.py").write_text("\n".join(
        f"def xǁRoomǁfind__mutmut_{name}(data):\n    {body}" for name, body in bodies.items()),
        encoding="utf-8")
    key = "pkg.a.xǁRoomǁfind__mutmut_"
    (tmp_path / "pkg/a.py.meta").write_text(json.dumps({
        "exit_code_by_key": {f"{key}1": 0, f"{key}2": 0, f"{key}3": 1},
        "source_span_by_key": {f"{key}2": [7, 4, 7, 9]},
    }), encoding="utf-8")

    rows, counted = night.survivors(tmp_path)

    assert rows == [("pkg/a.py", 7, "Room.find", "raise ValueError('no such room', data['rid'])",
                     "raise ValueError('no such room', data['RID'])")]
    assert counted == {"only a text": 1, "survived": 1, "noticed": 1}
    assert "| 7 | `Room.find` |" in night.report(tmp_path)


def test_a_row_shows_the_place_that_differs(night):
    old = f"return {{{', '.join(f'key{n}: {n}' for n in range(60))}}}"
    before, after = night._around(old, old.replace("key50: 50", "key50: None"))
    assert "key50: 50" in before and "key50: None" in after
    assert len(before) < 150
