"""The examples of README.md, docs/API_REFERENCE.md and tools/SIMULATORS.md run, with the real
client against simulated robots and a simulated cloud."""

from __future__ import annotations

import ast
import asyncio
import re
import sys
from pathlib import Path
from typing import Any

import pytest

from roombapy_prime import ClassicRobot, Home, PrimeRobot, RobotActivity, open_home
from roombapy_prime.models import FavoriteV1, MissionCommandType, RoutineCommand
from roombapy_prime_tools.simulator import SimulatedHome

_ROOT = Path(__file__).resolve().parents[2]


def _examples(document: str) -> list[str]:
    return re.findall(r"```python\n(.*?)```", (_ROOT / document).read_text(encoding="utf-8"), re.S)


def _simulated() -> SimulatedHome:
    """The home of the examples: a Prime robot downstairs, a Classic one upstairs."""
    home = SimulatedHome([], speed=300)
    home.add("max", "Downstairs")
    home.add("i7", "Upstairs")
    return home


async def _run(code: str, simulated: SimulatedHome, /, **names: Any) -> dict[str, Any]:
    """One example, with the account and the address of the simulation in place of its own."""
    for shown, here in (
        ("you@example.com", simulated.username), ("hunter2", simulated.password),
        ("192.0.2.20", simulated.addresses[simulated.robot("Upstairs").blid]),
        ("asyncio.run(main())", "await main()"),
    ):
        code = code.replace(shown, here)
    scope = {"open_home": open_home, "PrimeRobot": PrimeRobot, **names}
    program = compile(code, "example", "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
    running = eval(program, scope)  # noqa: S307 - our own document
    if running is not None:
        await running
    return scope


@pytest.mark.asyncio
async def test_the_first_example_of_the_readme(capsys: pytest.CaptureFixture[str]) -> None:
    async with _simulated() as home:
        await _run(_examples("README.md")[0], home)

    shown = capsys.readouterr().out
    assert "Downstairs prime" in shown and "Upstairs classic_smart" in shown
    assert str(RobotActivity.DOCKED) in shown


@pytest.mark.asyncio
async def test_the_examples_of_the_readme_for_an_open_home(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, local, commands, prime, _ = _examples("README.md")
    async with _simulated() as simulated, open_home(
        simulated.username, simulated.password, "DE"
    ) as home:
        downstairs = home.robot("Downstairs", PrimeRobot)
        await home.account.prime_rest().create_favorite(FavoriteV1(
            name="Evening", command_defs=[RoutineCommand(
                command_type=MissionCommandType.START, asset_id=downstairs.blid)]))

        await _run(local, simulated, home=home)
        assert home.robot("Upstairs", ClassicRobot).can_control

        with pytest.raises(TimeoutError):  # it watches until somebody stops it
            async with asyncio.timeout(8):
                await _run(commands, simulated, home=home)
        assert "Downstairs" in capsys.readouterr().out

        await _run(prime, simulated, home=home, robot=downstairs)
        assert (await downstairs.get_current_settings()).eco_charge is True
        assert (await downstairs.get_current_state()).activity is RobotActivity.CLEANING


@pytest.mark.asyncio
async def test_the_example_of_the_readme_without_an_account(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with _simulated() as simulated:
        upstairs = simulated.robot("Upstairs")
        await _run(_examples("README.md")[4], simulated, blid=upstairs.blid,
                   password=upstairs.password)
    assert 0 < int(capsys.readouterr().out) <= 100


@pytest.mark.asyncio
async def test_the_examples_of_the_api_reference() -> None:
    start, errors = _examples("docs/API_REFERENCE.md")
    async with _simulated() as simulated:
        scope = await _run(start, simulated, username=simulated.username,
                           password=simulated.password)
        assert isinstance(scope["home"], Home)
        async with open_home(simulated.username, simulated.password, "DE") as home:
            robot = home.robot("Downstairs", PrimeRobot)
            scope = await _run(errors, simulated, rest=home.account.prime_rest(), blid=robot.blid)
        assert scope["maps"]


async def _example(
    name: str, robot: str, monkeypatch: pytest.MonkeyPatch, *args: str
) -> None:
    """A program of examples/, for one robot of the simulated home."""
    async with _simulated() as simulated:
        for key, value in (
            ("USERNAME", simulated.username), ("PASSWORD", simulated.password), ("ROBOT", robot)):
            monkeypatch.setenv(f"ROOMBAPY_PRIME_{key}", value)
        monkeypatch.setattr(sys, "argv", [name, *args])
        scope: dict[str, Any] = {"__name__": name}
        exec((_ROOT / "examples" / f"{name}.py").read_text(encoding="utf-8"), scope)  # noqa: S102
        async with asyncio.timeout(20):
            await scope["main"]()


@pytest.mark.asyncio
@pytest.mark.parametrize("robot", ["Downstairs", "Upstairs"])
async def test_the_examples_do_the_same_for_both_kinds(
    robot: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    await _example("schedules", robot, monkeypatch, "--add", "Mon,Thu", "09:30", "Kitchen")
    await _example("floor_plan", robot, monkeypatch, str(tmp_path))
    await _example("clean_regions", robot, monkeypatch, "--clean", "Kitchen")
    monkeypatch.setattr("builtins.input", lambda _text: "yes")
    await _example("mission_control", robot, monkeypatch, "start")
    await _example("settings", robot, monkeypatch)

    shown = capsys.readouterr().out
    assert "Mon,Thu 09:30:00" in shown and "The robot has started" in shown
    assert "The robot reports: " in shown and "Pass --write" in shown
    (plan,) = tmp_path.glob("*.svg")
    assert "Kitchen</text>" in plan.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_the_example_of_the_simulators() -> None:
    scope: dict[str, Any] = {}
    exec(_examples("tools/SIMULATORS.md")[0], scope)  # noqa: S102 - our own document
    await scope["test_my_robot_goes_home_when_it_is_stuck"]()
