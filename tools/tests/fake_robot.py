"""A robot for the tests of the tools that takes only the names and arguments the library
has. A mock takes any, which is how a wrong name or argument reaches a tester's home."""

import inspect

from roombapy_prime.prime_robot import PrimeRobot
from roombapy_prime.rest_client import PrimeRestClient


def _signature(name):
    """What the tools call as `robot.<name>`: a REST call without its robot id, which
    `_cli.RobotWithRest` fills in, else a method of the robot. Raises for an unknown name."""
    rest = getattr(PrimeRestClient, name, None)
    if rest is None:
        return inspect.signature(getattr(PrimeRobot, name))
    signature = inspect.signature(rest)
    params = list(signature.parameters.values())
    if len(params) > 1 and params[1].name == "blid":
        params.pop(1)
    return signature.replace(parameters=params)


class FakeRobot:
    """Takes only the names and arguments the library has, and writes down every call."""

    blid = "0123456789ABCDEF"

    def __init__(self, **answers):
        self.answers = answers
        self.calls: list[tuple[str, dict]] = []

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        signature = _signature(name)

        async def call(*args, **kwargs):
            args = args[1:] if args[:1] == (self.blid,) else args
            bound = signature.bind(self, *args, **kwargs)
            self.calls.append((name, dict(list(bound.arguments.items())[1:])))
            answer = self.answers.get(name, {})
            if isinstance(answer, Exception):
                raise answer
            return answer

        return call

    def sent(self):
        return [name for name, _ in self.calls if not name.startswith("get_")]
