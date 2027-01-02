#!/usr/bin/env python3
"""Fail when the code breaks a rule about the code itself (AGENTS.md).

- A function has at most 100 lines, a class 500 without comments and docstrings.
- `except Exception` has a comment that says why; so has every other way to
  catch everything (a bare `except:`, `BaseException`, either in a tuple),
  unless it ends by raising the same error again.
- A text that is not the docstring is a comment, not a loose string.
- Imports follow the layers of docs/ARCHITECTURE.md.
- `PrimeRobot` gets no new method that only calls the REST client.
- Each module of `models/` names what it exports in `__all__`.
- A `ShadowError` names its `reason`, `ErrorReason.UNKNOWN` stays in errors.py,
  and nothing outside the parsers raises a plain RuntimeError or ValueError.
- The library limits a wait with `asyncio.timeout()`, not `asyncio.wait_for()`: on Python 3.11
  that loses a cancellation that comes together with the result.
- The tools read wire data with `field()`, not `getattr()`: on a dict that gives the
  default without a word. A tool that talks over MQTT asks for the connection, and
  neither tools nor examples use the deprecated `PrimeFactory`.
- Tests build objects through their constructors and do not read source code
  or docstrings.

Usage: python scripts/check_code_rules.py
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIBRARY = "roombapy_prime"
TOOLS = "roombapy_prime_tools"
MAX_LINES = 100
#: Without docstrings, comments and blank lines: a class with many small calls is
#: mostly documentation.
MAX_CLASS_LINES = 500

_BASE = {"errors", "_redact", "_deprecation", "ids", "aws_sigv4",
         "vendor_errors", "vendor_errors_classic", "vendor_reference"}
#: What a part of the library may import, by the first part of its name.
#: `__init__` and `rest_client` only pass names on.
LAYERS: dict[str, set[str]] = {
    **{name: set() for name in _BASE}, "diagnostics": set(),
    # For a type only: a CommandError has the last state. `models` must not import it.
    "errors": {"models"},
    "models": {"_redact", "vendor_errors", "vendor_errors_classic"},
    "auth": _BASE,
    "_mqtt_topics": set(), "_mqtt_turns": set(),
    "_mqtt_connection": _BASE | {"auth"},
    "_mqtt_subscriptions": _BASE | {"_mqtt_connection", "_mqtt_turns", "_tasks"},
    "_mqtt_requests": _BASE | {
        "_mqtt_connection", "_mqtt_subscriptions", "_mqtt_topics", "_mqtt_turns"},
    "mqtt_client": _BASE | {
        "auth", "_mqtt_connection", "_mqtt_subscriptions", "_mqtt_requests", "_mqtt_topics",
        "_mqtt_turns"},
    "rest": _BASE | {"auth", "models"},
    "content": _BASE | {"auth", "models", "rest"},
    "obstacle_images": _BASE | {"auth", "models", "rest"},
    "_robot_rest_calls": _BASE | {"auth", "models", "rest"},
    "_commands": _BASE | {"models", "_tasks"}, "_shadow_view": set(),
    "_tasks": set(),
    "_prime_session": _BASE | {"auth", "mqtt_client", "_tasks"},
    "_prime_repair": _BASE | {"auth", "_prime_session", "_tasks"},
    "_prime_watch": _BASE | {
        "mqtt_client", "_prime_session", "_prime_repair", "_shadow_view", "_tasks"},
    "_prime_maps": _BASE | {"models", "rest", "robots"},
    "_prime_schedules": _BASE | {"_commands", "models", "rest"},
    "_prime_live_map": _BASE | {
        "models", "rest", "mqtt_client", "_prime_session", "_prime_repair", "_prime_watch", "_tasks",
    },
    "prime_robot": _BASE | {
        "auth", "models", "rest", "mqtt_client", "_commands", "_robot_rest_calls",
        "_shadow_view", "robots", "_prime_maps", "_prime_schedules", "_cleaning_options",
        "_prime_session", "_prime_repair", "_prime_watch", "_prime_live_map",
    },
    "robots": _BASE | {"auth", "models", "rest", "_commands", "_cleaning_options"},
    "prime_factory": _BASE | {
        "auth", "models", "rest", "mqtt_client", "prime_robot", "robots"},
    "account": _BASE | {"auth", "models", "rest", "mqtt_client", "prime_robot", "prime_factory"},
    "_classic_settings": _BASE | {"models", "_commands"},
    "_classic_heard": set(),
    "_cleaning_options": _BASE | {"models", "_commands"},
    "_classic_schedule": _BASE | {"_commands", "models"},
    "_classic_local": _BASE | {
        "models", "mqtt_client", "_commands", "_classic_heard", "_cleaning_options",
        "_classic_schedule", "_classic_settings"},
    "classic_robot": _BASE | {
        "auth", "models", "rest", "mqtt_client", "_commands", "_classic_local",
        "_classic_schedule", "_cleaning_options", "robots"},
    "_discovery": _BASE | {
        "auth", "mqtt_client", "_commands", "_classic_local", "_mqtt_connection", "robots"},
    "home": _BASE | {
        "auth", "models", "mqtt_client", "prime_robot", "account", "_commands", "_classic_local",
        "_tasks", "_discovery", "classic_robot", "robots",
    },
}
#: These do more than pass a call on.
_REST_IN_ROBOT = {"get_household_id"}

_FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
_BYPASS = re.compile(r"\b(?:object|[A-Z]\w*)\.__new__\(")
_READS_SOURCE = re.compile(
    r"\bget(?:source(?:lines)?|doc|comments)\b|\.__doc__\b|\bast\.(?:parse|walk)\(|\*\.py\b")
#: Parsers and the diagnostics tool may raise a plain error.
_PLAIN_ERRORS = {"diagnostics", "errors", "models"}
#: Names in the tools whose values come from the cloud or the robot, and fields that only
#: such values have.
_WIRE_LOCALS = {"m", "v", "region", "entry", "fav", "favorite", "cmd", "event"}
_WIRE_FIELDS = {
    "p2map_id", "active_p2mapv_id", "user_p2mapv_id", "region_id", "operatingMode", "params",
    "regions", "detectedPad",
}
#: Calls of a robot that go over MQTT.
_MQTT_METHODS = {
    "get_state", "get_settings", "get_named_shadow", "set_setting", "watch_state",
    "watch_mission_timeline", "watch_rejected_commands", "send_simple_command",
    "send_mission_command", "send_routine_command_via_cmd_topic",
}
#: Its examples break the rules on purpose.
_OWN_TEST = "roombapy_prime/tests/test_check_code_rules.py"

Finding = tuple[int, str, str]


def long_functions(tree: ast.Module) -> Iterator[Finding]:
    for node in ast.walk(tree):
        if isinstance(node, _FUNCTION):
            lines = (node.end_lineno or node.lineno) - node.lineno + 1
            if lines > MAX_LINES:
                yield node.lineno, "long function", f"{node.name}() has {lines} lines"


def _docstring_lines(node: ast.AST) -> Iterator[int]:
    for one in ast.walk(node):
        if isinstance(one, (*_FUNCTION, ast.ClassDef)) and ast.get_docstring(one, clean=False) is not None:
            yield from range(one.body[0].lineno, (one.body[0].end_lineno or one.body[0].lineno) + 1)


def large_classes(tree: ast.Module, text: str) -> Iterator[Finding]:
    lines = text.splitlines()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            counted = set(range(node.lineno, (node.end_lineno or node.lineno) + 1))
            code = [
                lines[number - 1] for number in counted.difference(_docstring_lines(node))
                if lines[number - 1].strip() and not lines[number - 1].lstrip().startswith("#")
            ]
            if len(code) > MAX_CLASS_LINES:
                yield node.lineno, "large class", f"{node.name} has {len(code)} lines of code"


def _catches_everything(caught: ast.expr | None) -> bool:
    if caught is None:
        return True
    names = caught.elts if isinstance(caught, ast.Tuple) else [caught]
    return any(isinstance(name, ast.Name) and name.id in ("Exception", "BaseException") for name in names)


def silent_catches(tree: ast.Module, text: str) -> Iterator[Finding]:
    lines = text.splitlines()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.ExceptHandler) and _catches_everything(node.type)):
            continue
        last = node.body[-1]
        if isinstance(last, ast.Raise) and last.exc is None:
            continue
        here = lines[node.lineno - 1].partition("#")[2]
        here = re.sub(r"^\s*noqa(?::\s*[A-Z]+\d+)?\s*-*\s*", "", here).strip()
        above = lines[node.lineno - 2].strip()
        if not here and not above.startswith("#"):
            yield node.lineno, "except Exception", "say in a comment why it catches everything"


def loose_strings(tree: ast.Module) -> Iterator[Finding]:
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, *_FUNCTION)):
            continue
        for before, statement in zip(node.body, node.body[1:], strict=False):
            if (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant)
                    and isinstance(statement.value.value, str)
                    # A text below an assignment documents it (PEP 258).
                    and not isinstance(before, (ast.Assign, ast.AnnAssign))):
                yield statement.lineno, "loose string", "nobody sees it; make it a comment"


def wrong_imports(tree: ast.Module, module: str) -> Iterator[Finding]:
    """`module` is the path below the library, such as "rest.prime"."""
    part, *below = module.split(".")
    if part not in LAYERS:
        if part not in ("__init__", "rest_client"):
            yield 1, "layers", f"{part} is not in LAYERS of {Path(__file__).name}"
        return
    for node in ast.walk(tree):
        targets = []
        if isinstance(node, ast.ImportFrom):
            package = [part, *below][:-node.level] if node.level else []
            if node.level:
                targets = ([".".join([*package, node.module])] if node.module
                           else [".".join([*package, alias.name]) for alias in node.names])
            elif (node.module or "").split(".")[0] == LIBRARY:
                targets = [(node.module or "").partition(".")[2]]
            elif (node.module or "").split(".")[0] == TOOLS:
                targets = [TOOLS]
        elif isinstance(node, ast.Import):
            targets = [a.name.partition(".")[2] for a in node.names
                       if a.name.split(".")[0] == LIBRARY]
            targets += [TOOLS for a in node.names if a.name.split(".")[0] == TOOLS]
        for target in targets:
            first = target.split(".")[0]
            if first != part and first not in LAYERS[part]:
                yield node.lineno, "layers", f"{part} must not import {first or LIBRARY}"


def new_passthroughs(tree: ast.Module) -> Iterator[Finding]:
    for cls in tree.body:
        if not (isinstance(cls, ast.ClassDef) and cls.name == "PrimeRobot"):
            continue
        for method in cls.body:
            if not isinstance(method, _FUNCTION) or method.name.startswith("_"):
                continue
            source = ast.unparse(method)
            if "self._rest." in source and method.name not in _REST_IN_ROBOT:
                yield method.lineno, "passthrough", f"{method.name}() belongs on the REST client"


def _name_of(func: ast.expr) -> str:
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""


def unnamed_exports(tree: ast.Module) -> Iterator[Finding]:
    names = [target.id for node in tree.body if isinstance(node, ast.Assign)
             for target in node.targets if isinstance(target, ast.Name)]
    if "__all__" not in names:
        yield 1, "exports", "name what the module exports in __all__"


def unclear_errors(tree: ast.Module, part: str) -> Iterator[Finding]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and ast.unparse(node).endswith("ErrorReason.UNKNOWN"):
            yield node.lineno, "error without a reason", "ErrorReason.UNKNOWN"
        if (isinstance(node, ast.Call) and _name_of(node.func) == "ShadowError"
                and not any(one.arg == "reason" for one in node.keywords)):
            yield node.lineno, "error without a reason", "ShadowError(...) without reason="
        if (part not in _PLAIN_ERRORS and isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call)
                and _name_of(node.exc.func) in ("RuntimeError", "ValueError")):
            yield node.lineno, "plain error", "raise a RoombaError, such as InvalidArgumentError"


def lossy_waits(tree: ast.Module) -> Iterator[Finding]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _name_of(node.func) == "wait_for":
            yield node.lineno, "lossy wait", "use asyncio.timeout(), not asyncio.wait_for()"


def tool_habits(tree: ast.Module) -> Iterator[Finding]:
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    over_mqtt = {node.func.attr for node in calls if isinstance(node.func, ast.Attribute)} & _MQTT_METHODS
    for node in calls:
        name = _name_of(node.func)
        if name == "getattr" and len(node.args) > 1:
            of, field = node.args[0], node.args[1]
            attribute = field.value if isinstance(field, ast.Constant) else None
            if attribute != "__dict__" and (
                    attribute in _WIRE_FIELDS
                    or (isinstance(attribute, str) and isinstance(of, ast.Name) and of.id in _WIRE_LOCALS)):
                yield node.lineno, "getattr on wire data", "use field() from _cli"
        if (name == "connected_robot" and over_mqtt
                and not any(one.arg == "connect_mqtt" for one in node.keywords)):
            yield node.lineno, "no MQTT connection", f"{', '.join(sorted(over_mqtt))} need connect_mqtt=True"


def old_factory(tree: ast.Module) -> Iterator[Finding]:
    for node in ast.walk(tree):
        if (isinstance(node, ast.ImportFrom) and any(a.name == "PrimeFactory" for a in node.names)) or (
                isinstance(node, ast.Attribute) and node.attr == "PrimeFactory"):
            yield node.lineno, "deprecated", "start with open_home() or CloudAccount, not PrimeFactory"


def test_habits(text: str, path: str) -> Iterator[Finding]:
    if path == _OWN_TEST:
        return
    for number, line in enumerate(text.splitlines(), 1):
        if _BYPASS.search(line):
            yield number, "constructor bypassed", line.strip()
        if _READS_SOURCE.search(line):
            yield number, "reads source", line.strip()


def check_text(path: str, text: str) -> list[Finding]:
    """What is wrong with one file; `path` is relative to the repository."""
    if "/tests/" in path:
        return list(test_habits(text, path))
    tree = ast.parse(text)
    found = [*long_functions(tree), *large_classes(tree, text), *silent_catches(tree, text), *loose_strings(tree)]
    if path.startswith(f"{LIBRARY}/"):
        module = path.removeprefix(f"{LIBRARY}/").removesuffix(".py").replace("/", ".")
        found += [*wrong_imports(tree, module), *lossy_waits(tree)]
        if module != "errors":
            found += unclear_errors(tree, module.split(".")[0])
        if module.startswith("models.") and module != "models.__init__":
            found += unnamed_exports(tree)
        if module == "prime_robot":
            found += new_passthroughs(tree)
    else:
        found += [*tool_habits(tree), *old_factory(tree)]
    return found


def main() -> int:
    failed = False
    for folder in (LIBRARY, "tools", "examples"):
        for file in sorted((ROOT / folder).rglob("*.py")):
            path = file.relative_to(ROOT).as_posix()
            for line, rule, what in check_text(path, file.read_text(encoding="utf-8")):
                failed = True
                print(f"{path}:{line}: {rule}: {what}")
    if not failed:
        print("OK: the code follows its rules.")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
