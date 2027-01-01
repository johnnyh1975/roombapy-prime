"""The simulated home: an account with robots, and the way to them."""
from __future__ import annotations

import asyncio
import contextlib
import threading
from collections.abc import Iterator, Sequence
from types import TracebackType

from aiohttp import web

from . import _network, _search
from .aws_iot import AwsLimits
from .classic import SimulatedClassicRobot
from .cloud import HOSTS, IRobotCloud
from .prime import SimulatedPrimeRobot
from .robots import Clock, Profile, Room, SimulatedRobot

_NAMES = ("Rosie", "Alfred", "Hazel", "Jarvis", "Marvin", "Robbie", "Dusty", "Bolt", "Otto",
          "Ruby", "Pixel", "Sunny")


class SimulatedHome:
    """Robots of these models (`models()` has all) on one account.

    `async with` starts it in the event loop it is used in; `in_thread()` starts it beside a
    program. `speed` makes the time of the robots run faster: with 60 an hour takes a minute.
    The time of the cloud stays what it is, and so do the limits of AWS."""

    username = "user@example.com"
    password = "password"

    def __init__(
        self, robots: Sequence[str] = ("980", "i7", "combo"), *, speed: float = 60.0,
        aws: AwsLimits | None = None,
    ) -> None:
        self.clock = Clock(speed)
        self.cloud = IRobotCloud(username=self.username, password=self.password, aws=aws)
        #: The address of each Classic robot on the simulated network.
        self.addresses: dict[str, str] = {}
        self._only_local: list[SimulatedRobot] = []
        self._stack = contextlib.AsyncExitStack[bool | None]()
        self._ports: dict[tuple[str, int], int] = {}
        for model in robots:
            self.add(model)

    def add(
        self, model: str, name: str | None = None, *, rooms: list[Room] | None = None,
        on_account: bool = True,
    ) -> SimulatedRobot:
        """One more robot, before the home is started. Without `on_account` a Classic robot is
        only known on the local network."""
        number = len(self.robots) + 1
        profile = Profile.load(model)
        blid = f"{number:016X}" if profile.kind == "classic" else f"{number:032X}"
        known: dict[str, str] = {
            "blid": blid, "name": name or _NAMES[(number - 1) % len(_NAMES)],
            "password": f":1:1700000000:simulated{number}"}
        robot: SimulatedRobot
        if profile.kind == "prime":
            robot = SimulatedPrimeRobot(
                profile, **known, clock=self.clock, rooms=rooms, aws=self.cloud.aws,
                prefix="v011-irbthbu")
        else:
            robot = SimulatedClassicRobot(profile, **known, clock=self.clock, rooms=rooms)
            self.addresses[blid] = f"192.0.2.{20 + number}"
            if not on_account:
                self._only_local.append(robot)
                return robot
        self.cloud.robots[blid] = robot
        return robot

    @property
    def robots(self) -> list[SimulatedRobot]:
        """All robots, in the order they were added."""
        everybody = [*self.cloud.robots.values(), *self._only_local]
        return sorted(everybody, key=lambda one: int(one.blid, 16))

    def robot(self, name: str) -> SimulatedRobot:
        """A robot by its name or its model."""
        for one in self.robots:
            if name in (one.name, one.profile.model):
                return one
        raise KeyError(name)

    def address(self, robot: SimulatedRobot) -> str:
        """Where a Classic robot is on the simulated network."""
        return self.addresses[robot.blid]

    # -- start and end ----------------------------------------------------------------------

    async def _serve(self, stack: contextlib.AsyncExitStack[bool | None]) -> None:
        certificates = stack.enter_context(_network.certificates(HOSTS))
        server = web.Server(self.cloud.handle)
        runner = web.ServerRunner(server, shutdown_timeout=0.1)
        await runner.setup()
        stack.push_async_callback(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0, ssl_context=certificates.server)
        await site.start()
        port = runner.addresses[0][1]
        self._ports = {(host, 443): port for host in HOSTS}
        stack.callback(self.cloud.aws.drop_all)
        for robot in self.robots:
            stack.push_async_callback(robot.close)
            if isinstance(robot, SimulatedClassicRobot):
                self._ports[self.address(robot), 8883] = await robot.listen(certificates.server)
        self._authority = certificates.authority

    async def __aenter__(self) -> SimulatedHome:
        async with contextlib.AsyncExitStack[bool | None]() as stack:
            await self._serve(stack)
            stack.enter_context(_network.redirected(self._ports, self._authority))
            stack.enter_context(_search.answered_by(self))
            self._stack = stack.pop_all()
        return self

    async def __aexit__(
        self, kind: type[BaseException] | None, error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        await self._stack.aclose()

    @contextlib.contextmanager
    def in_thread(self) -> Iterator[SimulatedHome]:
        """Start it in a thread of its own, for a program that has its own event loop or none.

        Its robots and its cloud live in that thread. To change them in a test, use
        `async with`."""
        started, loop = threading.Event(), asyncio.new_event_loop()
        end = asyncio.Event()
        failed: list[BaseException] = []

        async def live() -> None:
            try:
                async with contextlib.AsyncExitStack[bool | None]() as stack:
                    await self._serve(stack)
                    started.set()
                    await end.wait()
            # Whatever it is, the caller in the other thread raises it.
            except BaseException as error:
                failed.append(error)
            finally:
                started.set()

        def run() -> None:
            with contextlib.closing(loop):
                loop.run_until_complete(live())

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        started.wait()
        if failed:
            raise failed[0]
        try:
            with _network.redirected(self._ports, self._authority), _search.answered_by(self):
                yield self
        finally:
            loop.call_soon_threadsafe(end.set)
            thread.join(10)
