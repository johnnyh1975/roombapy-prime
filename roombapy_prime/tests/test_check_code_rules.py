"""scripts/check_code_rules.py: the rules about the code itself."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_code_rules.py"


@pytest.fixture(scope="module")
def check():
    spec = importlib.util.spec_from_file_location("check_code_rules", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_repository_follows_its_rules(check, capsys):
    assert check.main() == 0, capsys.readouterr().out


_LIBRARY = "roombapy_prime/account.py"
_TEST = "roombapy_prime/tests/test_x.py"


@pytest.mark.parametrize(("path", "text", "rule"), [
    (_LIBRARY, "def f():\n" + "    x = 1\n" * 100, "long function"),
    (_LIBRARY, "class C:\n" + "    x = 1\n" * 500, "large class"),
    (_LIBRARY, "try:\n    f()\nexcept Exception:  # noqa: BLE001\n    pass\n", "except Exception"),
    (_LIBRARY, "try:\n    f()\nexcept:\n    pass\n", "except Exception"),
    (_LIBRARY, "try:\n    f()\nexcept BaseException:\n    pass\n", "except Exception"),
    (_LIBRARY, "try:\n    f()\nexcept (OSError, Exception):\n    pass\n", "except Exception"),
    (_LIBRARY, 'def f():\n    """Seen."""\n    """Not seen."""\n', "loose string"),
    ("roombapy_prime/models/x.py", "from ..rest import errors\n", "layers"),
    ("roombapy_prime/models/x.py", "from roombapy_prime.auth import login\n", "layers"),
    ("roombapy_prime/mqtt_client.py", "from . import models\n", "layers"),
    ("roombapy_prime/new_part.py", "x = 1\n", "layers"),
    ("roombapy_prime/prime_robot.py",
     "class PrimeRobot:\n    def maps(self):\n        return self._rest.list_maps()\n", "passthrough"),
    ("roombapy_prime/prime_robot.py",
     "class PrimeRobot:\n    def maps(self):\n        warn_deprecated('a', 'b')\n"
     "        return self._rest.list_maps()\n", "passthrough"),
    (_TEST, "robot = object.__new__(PrimeRobot)\n", "constructor bypassed"),
    (_TEST, "client = PrimeRestClient.__new__(PrimeRestClient)\n", "constructor bypassed"),
    (_TEST, "text = inspect.getsource(auth)\n", "reads source"),
    (_TEST, "assert 'x' in login.__doc__\n", "reads source"),
    (_TEST, "assert 'x' in inspect.getdoc(login)\n", "reads source"),
])
def test_what_breaks_a_rule_is_found(check, path, text, rule):
    assert [name for _, name, _ in check.check_text(path, text)] == [rule]


@pytest.mark.parametrize(("path", "text"), [
    (_LIBRARY, "def f():\n" + "    x = 1\n" * 99),
    (_LIBRARY, 'class C:\n    """C.\n\n    More."""\n' + "    x = 1\n\n    # Why.\n" * 499),
    (_LIBRARY, "try:\n    f()\n# A caller's callback.\nexcept Exception:\n    pass\n"),
    (_LIBRARY, "try:\n    f()\nexcept Exception:  # noqa: BLE001 - a callback\n    pass\n"),
    (_LIBRARY, "try:\n    f()\nexcept (OSError, ValueError):\n    pass\n"),
    (_LIBRARY, "try:\n    f()\nexcept BaseException:\n    g()\n    raise\n"),
    (_LIBRARY, 'class C:\n    X = 1\n    """What X is."""\n'),
    ("roombapy_prime/rest/prime.py", "from ..models import P2MapData\nfrom .cloud import x\n"),
    (_TEST, "def __new__(cls, value):\n    pass\n"),
])
def test_what_is_allowed_is_not_reported(check, path, text):
    assert check.check_text(path, text) == []
