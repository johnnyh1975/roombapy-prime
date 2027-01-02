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
_TOOL = "tools/roombapy_prime_tools/x.py"


@pytest.mark.parametrize(("path", "text", "rule"), [
    (_LIBRARY, "def f():\n" + "    x = 1\n" * 100, "long function"),
    (_LIBRARY, "class C:\n" + "    x = 1\n" * 500, "large class"),
    (_LIBRARY, "try:\n    f()\nexcept Exception:  # noqa: BLE001\n    pass\n", "except Exception"),
    (_LIBRARY, "try:\n    f()\nexcept:\n    pass\n", "except Exception"),
    (_LIBRARY, "try:\n    f()\nexcept BaseException:\n    pass\n", "except Exception"),
    (_LIBRARY, "try:\n    f()\nexcept (OSError, Exception):\n    pass\n", "except Exception"),
    (_LIBRARY, 'def f():\n    """Seen."""\n    """Not seen."""\n', "loose string"),
    ("roombapy_prime/models/x.py", "from ..rest import errors\n__all__ = []\n", "layers"),
    ("roombapy_prime/models/x.py", "from roombapy_prime.auth import login\n__all__ = []\n", "layers"),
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
    (_TEST, "tree = ast.parse(path.read_text())\n", "reads source"),
    (_TEST, "files = folder.glob('*.py')\n", "reads source"),
    (_LIBRARY, 'raise ShadowError("x")\n', "error without a reason"),
    (_LIBRARY, 'raise mqtt_client.ShadowError("x") from exc\n', "error without a reason"),
    (_LIBRARY, 'raise ShadowError("x", reason=ErrorReason.UNKNOWN)\n', "error without a reason"),
    (_LIBRARY, 'raise ValueError("x")\n', "plain error"),
    (_LIBRARY, "async def f():\n    await asyncio.wait_for(done.wait(), 5)\n", "lossy wait"),
    (_LIBRARY, "from roombapy_prime_tools import diagnostics\n", "layers"),
    (_LIBRARY, "def f():\n    import roombapy_prime_tools.diagnostics\n", "layers"),
    ("roombapy_prime/models/x.py", "def f():\n    pass\n", "exports"),
    (_TOOL, 'name = getattr(region, "label", None)\n', "getattr on wire data"),
    (_TOOL, 'name = getattr(anything, "p2map_id", None)\n', "getattr on wire data"),
    (_TOOL, "async with connected_robot(a) as robot:\n    await robot.get_settings()\n",
     "no MQTT connection"),
    (_TOOL, "from roombapy_prime import PrimeFactory\n", "deprecated"),
    ("examples/x.py", "robot = roombapy_prime.PrimeFactory.create_prime_robot()\n", "deprecated"),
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
    (_LIBRARY, 'raise ShadowError("x", reason=reason)\n'),
    (_LIBRARY, 'raise RestError("x")\n'),
    ("roombapy_prime/models/x.py", '__all__ = ["f"]\nraise ValueError("x")\n'),
    (_TOOL, 'label = getattr(self, "label", None)\n'),
    (_TOOL, "async with connected_robot(a, connect_mqtt=True) as robot:\n"
            "    await robot.get_settings()\n"),
    (_TEST, "code = compile(example, 'README.md', 'exec', flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)\n"),
    (_TEST, "def __new__(cls, value):\n    pass\n"),
])
def test_what_is_allowed_is_not_reported(check, path, text):
    assert check.check_text(path, text) == []
