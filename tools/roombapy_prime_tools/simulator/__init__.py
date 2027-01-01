"""A simulated home: robots, iRobot's cloud and AWS IoT, for tests without a robot.

    async with SimulatedHome(["i7", "max"]) as home:
        async with open_home(home.username, home.password, "DE") as real:
            robot = real.robots[1]
            await robot.start(wait=10)

Nothing but the addresses differs for the library: it talks TLS, MQTT and signed HTTP. What is
recorded, what is documented and what is a guess: tools/SIMULATORS.md"""

from .aws_iot import AwsLimits
from .cloud import CloudLimits, IRobotCloud
from .classic import SimulatedClassicRobot
from .home import SimulatedHome
from .prime import SimulatedPrimeRobot
from .robots import Room, SimulatedRobot, models

__all__ = [
    "AwsLimits", "CloudLimits", "IRobotCloud", "Room", "SimulatedClassicRobot", "SimulatedHome",
    "SimulatedPrimeRobot", "SimulatedRobot", "models",
]
