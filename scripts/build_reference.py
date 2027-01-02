#!/usr/bin/env python3
"""Write docs/reference/api.md from the code.

The page lists the public API as the package declares it: the names in
`roombapy_prime.__all__`, the methods of the clients, the catalogue
functions in `roombapy_prime.content` and the names in
`roombapy_prime.models.__all__`. Signatures come from the source (AST),
so the page reads the same on every Python version. A deprecated
method shows the replacement its warning names.

    python scripts/build_reference.py           # write the page
    python scripts/build_reference.py --check   # fail when it is out of date

A test runs the check; edit the code, never the page.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import re
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "reference" / "api.md"
sys.path.insert(0, str(ROOT))

#: The classes whose methods the page lists, in this order.
CLIENTS = (
    "Home",
    "Robot",
    "SmartRobot",
    "PrimeRobot",
    "ClassicRobot",
    "ClassicSmartRobot",
    "ClassicEphemeralRobot",
    "CloudAccount",
    "CloudRestClient",
    "PrimeRestClient",
    "ClassicRestClient",
    "LoginResult",
    "PrimeFactory",
)
#: What callers get and read, with their fields, in this order.
ANSWERS = (
    "Room", "RobotMap", "Favorite", "RobotReport", "DiscoveredRobot", "RobotState",
    "CleanMissionStatus", "ErrorText", "MissionHistoryEntry", "Schedule", "RobotSettings", "FloorPlan",
    "RoomOutline", "QuietTimes",
)
#: What few programs need: raw data, single topics, and what a login says. The page lists it
#: apart, so that `watch_state()` does not stand beside `watch_current_state()`.
SPECIAL = {
    "PrimeRobot": frozenset({
        "irbt_topic_prefix", "svc_deployment_id", "deployment", "token_expires_at",
        "token_seconds_remaining", "topic_prefix_changed", "set_topic_prefix_changed_callback",
        "get_state", "get_named_shadow", "set_setting", "trigger_echo_via_shadow",
        "send_simple_command", "send_routine_command_via_cmd_topic", "send_umi_get_request",
        "get_household_id", "watch_shadow", "watch_state", "request_mission_timeline",
        "watch_mission_timeline", "watch_dock_reports", "watch_rejected_commands",
        "watch_raw_topic", "watch_named_shadows_updates", "reconnect_log",
    }),
}
#: Methods kept for the language, not for callers.
_SKIP = {"__init__", "__aenter__", "__aexit__", "__repr__", "__post_init__"}


def _summary(doc: str | None) -> str:
    """The first sentence of a docstring's first paragraph, on one line."""
    if not doc:
        return ""
    para = inspect.cleandoc(doc).split("\n\n", 1)[0]
    para = " ".join(para.split())
    # internal pointers mean nothing to a reader of the public API
    para = re.sub(r"\s*(?:--\s*)?\(?see _\w+\(\)\)?", "", para)
    if re.fullmatch(r"\w+\(.*\)", para):  # a dataclass's generated docstring
        return ""
    m = re.match(r"(.+?(?<!\be)(?<!\bi)(?<!\be\.g)(?<!\bi\.e)[.!?])(?:\s|$)", para)
    text = m.group(1) if m else para
    if len(text) > 160:
        text = text[:157].rsplit(" ", 1)[0] + " ..."
    return text.replace("|", "\\|")


def _class_node(obj: type) -> ast.ClassDef:
    path = Path(inspect.getsourcefile(obj) or "")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == obj.__name__:
            return node
    raise LookupError(obj.__name__)


def _deprecation(fn: ast.AST) -> str | None:
    """The replacement a `warn_deprecated()` call in `fn` names, if any."""
    for node in ast.walk(fn):
        if (
            isinstance(node, ast.Call)
            and getattr(node.func, "id", "") == "warn_deprecated"
            and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant)
        ):
            return str(node.args[1].value).split(";")[0].strip()
    return None


def _signature(fn: ast.FunctionDef | ast.AsyncFunctionDef, *, method: bool) -> str:
    args = fn.args
    if method and args.args and args.args[0].arg in ("self", "cls"):
        args = ast.arguments(
            posonlyargs=args.posonlyargs,
            args=args.args[1:],
            vararg=args.vararg,
            kwonlyargs=args.kwonlyargs,
            kw_defaults=args.kw_defaults,
            kwarg=args.kwarg,
            defaults=args.defaults[-len(args.args[1:]) :] if args.args[1:] else [],
        )
    text = f"({ast.unparse(args)})"
    if fn.returns is not None:
        text += f" -> {ast.unparse(fn.returns)}"
    return text


def _is_property(fn: ast.AST) -> bool:
    return any(
        isinstance(d, ast.Name) and d.id in ("property", "cached_property")
        for d in getattr(fn, "decorator_list", [])
    )


def _is_classmethod(fn: ast.AST) -> bool:
    return any(
        isinstance(d, ast.Name) and d.id in ("classmethod", "staticmethod")
        for d in getattr(fn, "decorator_list", [])
    )


def _field_rows(obj: type) -> list[str]:
    """The public attributes that a class declares, with the `#:` comment above each."""
    source = Path(inspect.getsourcefile(obj) or "").read_text(encoding="utf-8").splitlines()
    rows = []
    for node in _class_node(obj).body:
        if not isinstance(node, ast.AnnAssign) or not isinstance(node.target, ast.Name):
            continue
        # What is out of the constructor's positions is the library's own.
        if node.target.id.startswith("_") or "kw_only=True" in ast.unparse(node):
            continue
        above, line = [], node.lineno - 2
        while line >= 0 and source[line].strip().startswith("#:"):
            above.insert(0, source[line].strip()[2:].strip())
            line -= 1
        field = f"`.{node.target.id}: {ast.unparse(node.annotation)}`"
        rows.append(f"| {field} | {' '.join(above)} |".replace(
            field, field.replace("|", "\\|")))
    return rows


def _client_section(name: str, obj: type) -> list[str]:
    node = _class_node(obj)
    # A base from a private module is no name of its own: its calls are
    # listed with those of the class.
    private = [b for b in obj.__bases__ if b.__module__.split(".")[-1].startswith("_")]
    bases = [b.__name__ for b in obj.__bases__ if b is not object and b not in private]
    lines = [f"### `{name}`", ""]
    if summary := _summary(ast.get_docstring(node)):
        lines += [summary, ""]
    if bases:
        lines += [f"Inherits: {', '.join(f'`{b}`' for b in bases)}.", ""]
    rows, special, deprecated = _field_rows(obj), [], []
    for fn in [*node.body, *(fn for b in private for fn in _class_node(b).body)]:
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if fn.name.startswith("_") and fn.name not in ("__aenter__",):
            continue
        if any(isinstance(d, ast.Name) and d.id == "overload" for d in fn.decorator_list):
            continue
        if fn.name in _SKIP:
            continue
        # A call that only does what the one of its base says is listed there.
        if ast.get_docstring(fn) is None and any(hasattr(b, fn.name) for b in obj.__bases__):
            continue
        if _is_property(fn):
            call = f"`.{fn.name}`"
            ret = f" -> {ast.unparse(fn.returns)}" if fn.returns else ""
            call = f"`.{fn.name}{ret}` (property)"
        else:
            prefix = "await " if isinstance(fn, ast.AsyncFunctionDef) else ""
            if fn.returns is not None and ast.unparse(fn.returns).startswith(
                    ("AsyncGenerator[", "AsyncIterator[")):
                prefix = "async for … in "
            owner = name if _is_classmethod(fn) else ""
            call = f"`{prefix}{owner}.{fn.name}{_signature(fn, method=True)}`"
        note = _summary(ast.get_docstring(fn))
        if (replacement := _deprecation(fn)) is not None:
            note = f"**Deprecated:** {replacement}."
            group = deprecated
        else:
            group = special if fn.name in SPECIAL.get(name, ()) else rows
        group.append(f"| {call.replace('|', chr(92) + '|')} | {note} |")
    for title, group in (
        ("", rows),
        ("**For special cases:** raw data, single topics and the login. Look above first.", special),
        ("**Deprecated**, gone in 2.0:", deprecated),
    ):
        if group:
            lines += [*([title, ""] if title else []),
                      "| Call | What it does |", "|---|---|", *group, ""]
    return lines


def _kind(obj: object) -> str:
    import enum
    import types

    if isinstance(obj, (types.GenericAlias, types.UnionType)):
        return "type alias"

    if isinstance(obj, type):
        if issubclass(obj, enum.Enum):
            return "enum"
        if issubclass(obj, BaseException):
            return "exception"
        if hasattr(obj, "__dataclass_fields__"):
            return "dataclass"
        return "class"
    if inspect.iscoroutinefunction(obj):
        return "async function"
    if callable(obj):
        return "function"
    return "constant"


def _function_rows(module: object, names: list[str]) -> list[str]:
    rows = []
    for name in names:
        obj = inspect.unwrap(getattr(module, name))
        path = Path(inspect.getsourcefile(obj) or "")
        tree = ast.parse(path.read_text(encoding="utf-8"))
        # The last is the function itself, those before it are its overloads.
        *overloads, fn = (
            n
            for n in tree.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and n.name == obj.__name__
        )
        calls = [("await " if isinstance(fn, ast.AsyncFunctionDef) else "")
                 + name + _signature(fn, method=False)]
        if "asynccontextmanager" in "".join(map(ast.unparse, fn.decorator_list)):
            # What it takes is in the overloads; its own return type is the generator.
            calls = [f"async with {name}{_signature(one, method=False).split(' -> ')[0]}"
                     for one in overloads or [fn]]
        rows += [f"| `{call}` | {_summary(ast.get_docstring(fn))} |".replace(
            call, call.replace("|", "\\|")) for call in calls]
    return rows


def _entry_points(pkg: object) -> list[str]:
    """The functions of the package itself, with what they take."""
    names = [n for n in pkg.__all__ if inspect.isfunction(getattr(pkg, n))]  # type: ignore[attr-defined]
    return ["### Functions", "", "| Call | What it does |", "|---|---|",
            *_function_rows(pkg, names), ""]


def build() -> str:
    pkg = importlib.import_module("roombapy_prime")
    models = importlib.import_module("roombapy_prime.models")
    content = importlib.import_module("roombapy_prime.content")
    out = [
        "# roombapy-prime API reference",
        "",
        "<!-- Generated by scripts/build_reference.py from the code. Do not edit;",
        "     a test fails when this page is out of date. -->",
        "",
        f"**Applies to:** roombapy-prime {pkg.__version__}.",
        "",
        "The public API is what this page lists. Its rules (semantic",
        "versioning from 1.0, deprecation first) are in the package",
        "docstring and the README; the guide with examples is",
        "[`API_REFERENCE.md`](../API_REFERENCE.md).",
        "",
        "## `roombapy_prime`",
        "",
        "| Name | Kind | What it is |",
        "|---|---|---|",
    ]
    for name in sorted(pkg.__all__, key=str.lower):
        obj = getattr(pkg, name)
        doc = inspect.getdoc(obj) if not isinstance(obj, (str, tuple, frozenset)) else ""
        if _kind(obj) == "constant":
            doc = ""
        if isinstance(obj, type) and obj.__name__ != name:
            doc = f"`{obj.__name__}`, by its name in 1.2."
        out.append(f"| `{name}` | {_kind(obj)} | {_summary(doc)} |")
    out += ["", *_entry_points(pkg), "## Clients", ""]
    for name in CLIENTS:
        out += _client_section(name, getattr(pkg, name))
    out += ["## What the calls return", "", "The answers a program meets first, with their fields. "
            "The names of all others are [below](#roombapy_primemodels).", ""]
    for name in ANSWERS:
        out += _client_section(name, getattr(pkg, name, None) or getattr(models, name))
    out += [
        "## `roombapy_prime.content`",
        "",
        "Catalogues that need no login.",
        "",
        "| Call | What it does |",
        "|---|---|",
        *_function_rows(content, list(content.__all__)),
        "",
    ]
    for vendor in ("vendor_errors", "vendor_errors_classic"):
        module = importlib.import_module(f"roombapy_prime.{vendor}")
        names = sorted(
            n
            for n, obj in vars(module).items()
            if not n.startswith("_")
            and inspect.isfunction(obj)
            and obj.__module__ == module.__name__
        )
        out += [
            f"## `roombapy_prime.{vendor}`",
            "",
            "| Call | What it does |",
            "|---|---|",
            *_function_rows(module, names),
            "",
        ]
    out += [
        "## `roombapy_prime.models`",
        "",
        "Every name in `roombapy_prime.models.__all__`, by the module that",
        "defines it. Each module's own docstring explains its models.",
        "",
    ]
    by_module: dict[str, list[tuple[str, str]]] = {}
    for name in models.__all__:
        obj = getattr(models, name)
        module = getattr(obj, "__module__", None) or ""
        if not module.startswith("roombapy_prime.models."):
            module = _defining_module(name)
        by_module.setdefault(module, []).append((name, _kind(obj)))
    for module in sorted(by_module):
        out += [f"### `{module.rsplit('.', 1)[1]}`", ""]
        groups: dict[str, list[str]] = {}
        for name, kind in sorted(by_module[module], key=lambda x: x[0].lower()):
            groups.setdefault(kind, []).append(f"`{name}`")
        for kind in sorted(groups):
            label = {"class": "Classes", "dataclass": "Dataclasses", "enum": "Enums",
                     "function": "Functions", "constant": "Constants",
                     "exception": "Exceptions", "async function": "Async functions",
                     "type alias": "Type aliases"}[kind]
            out.append(textwrap.fill(f"{label}: {', '.join(groups[kind])}.", width=79))
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def _defining_module(name: str) -> str:
    """The models submodule whose `__all__` lists `name` (for constants)."""
    models_dir = ROOT / "roombapy_prime" / "models"
    for path in sorted(models_dir.glob("*.py")):
        if path.name == "__init__.py":
            continue
        module = importlib.import_module(f"roombapy_prime.models.{path.stem}")
        if name in getattr(module, "__all__", ()):
            return module.__name__
    return "roombapy_prime.models.unknown"


def main(argv: list[str]) -> int:
    text = build()
    if "--check" in argv:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != text:
            print(f"{OUT.relative_to(ROOT)} is out of date: run python scripts/build_reference.py")
            return 1
        print(f"{OUT.relative_to(ROOT)} is up to date.")
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
