# Simulated robots and cloud

How to try a program without a robot and without an iRobot account.

**Applies to:** both, Prime and Classic robots.

```bash
pip install roombapy-prime-tools
roombapy-prime-simulate i7 max -- my_program.py
```

`my_program.py` runs unchanged, in a home with a Roomba i7 and a Roomba Max 705. It logs in as
`user@example.com` with the password `password`. All addresses of iRobot lead to this computer
while it runs, and [nothing real can be reached](#what-it-keeps-away).

| I want to … | |
|---|---|
| see which robots there are | `roombapy-prime-simulate --list` |
| try the check program | `roombapy-prime-simulate 980 -- roombapy-prime-check --address 192.0.2.21` |
| let the robots live faster | `--speed 60`: an hour takes a minute |
| see a login expire | `--login-minutes 6`: it is renewed after one minute |
| use it in a test | [In a test](#in-a-test) |
| use it in a CI | [In your CI](#in-your-ci) |
| test a Home Assistant integration | [With Home Assistant](#with-home-assistant) |
| know how far to trust it | [What it rests on](#what-it-rests-on) |

The command prints the address and the local password of each Classic robot. They follow the order
in which you name the robots, Prime ones included: with `i7 max` the i7 is at 192.0.2.21, with
`max i7` at 192.0.2.22. They can be reached only from the program that
runs in the simulation.

## In a test

```python
import pytest
from roombapy_prime import RobotActivity, open_home
from roombapy_prime_tools.simulator import SimulatedHome

@pytest.mark.asyncio  # from pytest-asyncio
async def test_my_robot_goes_home_when_it_is_stuck():
    async with SimulatedHome(["max"], speed=300) as simulated:
        async with open_home(simulated.username, simulated.password, "DE") as home:
            robot, simulated_robot = home.robots[0], simulated.robots[0]
            await robot.start(wait=10)
            simulated_robot.get_stuck(error=9)
            state = await robot.dock(wait=10)
            assert state.activity is RobotActivity.RETURNING
```

One simulated home at a time in a process; put all robots of a test into one.

What a test can change:

| | |
|---|---|
| `robot.get_stuck(error)` | it gets stuck, with one of iRobot's error numbers; 1 is what it says when somebody lifts it |
| `robot.offline = True` | it is switched off, and its connections end; its last state stays in the cloud |
| `robot.hangs = True` | it hangs in an old mission and ignores every command |
| `robot.refuses_with = 15` | it does not start, and says why with this number |
| `robot.commands`, `robot.chimes`, `robot.history` | what arrived, and what it did |
| `home.cloud.expire_logins()` | REST answers 403, new connections are refused |
| `home.cloud.faults.status = 503` | every request and login gets this status; `.retry_after = 30` says for how long |
| `home.cloud.faults.unreachable = True` | every request and login breaks off |
| `home.cloud.aws.faults.unreachable = True` | no new connection of a Prime robot; `home.cloud.aws.drop_all()` ends those that stand |
| `home.cloud.aws.faults.latency = 0.5` | every answer takes that many seconds |
| `home.cloud.aws.faults.lost_answers = 1` | so many of the next requests get no answer |
| `home.cloud.aws.faults.silent_subacks = True` | nobody confirms a subscription |
| `home.cloud.aws.drop_all()` | every connection ends at once |
| `home.cloud.limits`, `SimulatedHome(aws=AwsLimits(...))` | limits that are reached sooner |
| `home.cloud.unanswered` | requests that the simulation does not know |

## In your CI

For every program that uses the library: a web app, a script, a server or an integration. It needs
no robot, no account, no secrets and no network. With GitHub Actions:

```yaml
- run: pip install roombapy-prime-tools pytest pytest-asyncio  # brings the library
- run: pytest  # tests as above
- run: roombapy-prime-simulate max i7 -- my_program.py  # or the program itself
```

| When | What |
|---|---|
| with every change, under a minute | one robot of each kind you support: start, stop, dock and an error |
| at night | all models of `--list`, whole missions, several robots at once, a cloud that is gone, slow, or refuses the login |

Keep the tests that read recorded answers: they say exactly what your program makes of an answer.
These here say whether the parts work together.

### With Home Assistant

Some frameworks look up addresses and check certificates in their own way, and both have to lead
to the simulated home. For Home Assistant this fixture does it; `hass`,
`enable_custom_integrations` and `socket_enabled` come with
`pytest-homeassistant-custom-component`.

```python
import os
import ssl
from unittest.mock import patch

import aiohttp.resolver
import pytest
from roombapy_prime_tools.simulator import SimulatedHome

class Resolver(aiohttp.resolver.ThreadedResolver):
    async def real_close(self) -> None:
        """Home Assistant's own resolver has it."""

@pytest.fixture
async def simulated(hass, enable_custom_integrations, socket_enabled):
    async with SimulatedHome(["max", "i7"], speed=60) as home:
        trusted = ssl.create_default_context(cafile=os.environ["SSL_CERT_FILE"])
        client = "homeassistant.helpers.aiohttp_client"
        with (
            patch("homeassistant.util.ssl.client_context", lambda *_a, **_k: trusted),
            patch(f"{client}._async_make_resolver", lambda _hass: Resolver()),
        ):
            yield home
```

A test then sets up its config entry with `simulated.username`, `simulated.password` and, for a
Classic robot, `simulated.address(robot)` and `robot.password`, and presses start as a user does.
Tried with Roomba+ on Home Assistant 2025.5.2.

## What it keeps away

While a simulated home runs, in this process:

- The addresses of iRobot lead to the simulation.
- Port 8883, where a Classic robot listens, is refused at every other address. A program with the
  address of your own robot in it does not reach it.
- Only the simulated certificates are trusted, so a program that looks up names in its own way, as
  with uvloop, a proxy or aiodns, ends with a certificate error instead of at iRobot. So does a
  request to any other HTTPS address.
- Afterwards everything is as it was, also after an error.

Another program that yours starts is not in the simulation, and iRobot's addresses are the real
ones there.

A report of a tool of this package says that the robots were simulated. Your program can ask for
the variable `ROOMBAPY_PRIME_SIMULATED` in the environment.

## When it goes wrong

| What you see | Why | What to do |
|---|---|---|
| `Not simulated, answered with 404` | nobody has recorded an answer to this request | nothing is wrong with your program; a recording helps |
| the robot is not found on the network | it is no Classic robot, or offline; or the program searches by itself and not through roombapy's `RoombaDiscovery` | give the address |
| `RestClientError` with the status 403 | the program signs a request itself, and wrongly | compare with [connection.md](../docs/protocol/connection.md) |
| `is no robot of the simulated home` | the address is not one of the simulated robots | take the one that the command prints, or `home.address(robot)` |
| `CERTIFICATE_VERIFY_FAILED` | the program asks a real HTTPS address | [nothing real can be reached](#what-it-keeps-away) |
| `async def functions are not natively supported` | pytest-asyncio is missing, or the mark at the test | as in [In a test](#in-a-test) |
| an answer looks older or newer than the robot | `speed` is for the robots only; the cloud and AWS keep the real time | a smaller `--speed` |

## What it rests on

A simulation repeats what we know, also where that is wrong. It shows that the library does the
right thing when a robot behaves like this. It does not show that your robot does.

*Recorded* is a recording of a real robot or cloud. *Documented* is a page of AWS, or a document
in [`docs/protocol/`](../docs/protocol/README.md) that names its source. *Assumed* is a guess.

### Robots

| What | Known from |
|---|---|
| the course of a mission: phases, times, battery, emptying the bin, washing the pad | recorded; `--list` names the recording of each model |
| the mission of the 980 | assumed to be that of the 600; its state and its `cycle` `quick` are seen |
| a Mini that is paused, stopped and sent home | recorded |
| pause, stop and the way home of the other robots | assumed to be as on the Mini |
| a robot that drives home and is told to stop, stops | assumed |
| stuck: the error, its change when somebody lifts the robot, `resume`, the timeline | recorded on a Max 775 Combo; assumed to be the same on the others. It is left out of the mission of the simulated 775: nobody is stuck before a test says so |
| a Prime robot reports its timeline when a phase begins or ends | recorded; of the events only rooms, pauses, errors and commands are simulated |
| when the counters of missions go up, which robot leaves one out, and who tells the cleaned area | recorded; every robot begins with 100 missions |
| a Classic robot that cleans ignores "go home" until it is paused | documented |
| error 224 for an old version of the map; a start that is dropped while the robot saves its map | recorded on Classic robots |
| no reaction to a command without `initiator`, to `id` instead of `region_id`, and to `select_all` | seen on Prime robots |
| a room that the robot does not know | seen on Prime robots; assumed on Classic ones |
| one local connection at a time, the newest wins | documented |
| the search on the network: every Classic robot that is not offline answers, Prime robots do not | the keys are those roombapy reads; nothing goes over UDP, the simulated home answers in place of `RoombaDiscovery` |
| no confirmation of a subscription on firmware 3.5 | seen |
| the name of a 980 arrives 20 seconds after the connection | seen |
| settings in pairs, of which one alone is ignored | seen |
| schedules of Classic robots: the two forms; they are kept, and no cleaning begins by itself | the forms are seen; empty until a test fills them |
| values of settings and capabilities of Prime robots | the keys are documented, the values made up |
| cleaned area, rooms of a visit, positions | made up |

### AWS IoT and iRobot's cloud

| What | Known from |
|---|---|
| 50 subscriptions for a connection, 8 in a request, 128 KB for a message, 7 slashes in a topic | documented by AWS; the 50 were seen too |
| a second connection with the same client id ends the first | documented by AWS, and seen |
| one connection per second for a client id | documented by AWS; that the connection is then closed is assumed |
| 100 messages a second | documented by AWS; that the others are dropped is assumed |
| shadows: versions, differences, refusals, 8 KB, 20 requests a second for a shadow | documented by AWS |
| `#` below `$aws` ends the connection; a topic with the wrong prefix is taken and ignored | seen |
| some sessions never get a confirmation of a subscription | seen |
| a login lasts about an hour; five robots for a token | seen; asked for by the app |
| a locked account, and each further attempt extends the lock | seen; after how many attempts and for how long is made up |
| login, maps, history, parts, schedules, favorites | recorded or documented |
| floor plans: the form of both kinds, and that the rooms of a Classic one have no names | recorded; the rooms are made up, side by side |
| a new schedule: of several at once the cloud keeps the last | seen |
| how many sessions and requests an account may have | not known; off until a test sets it |

Not simulated: asking a robot for its password, pictures of
obstacles, the catalog of parts, map edits other than a new name for a room, setting quiet times, and firmware updates.

## Add a robot

The course of a model comes from a recording that Roomba+ made
([its recordings](https://github.com/johnnyh1975/ha_roomba_plus/tree/main/tests/fixtures/recordings)).
Add it to `ROBOTS` in `scripts/build_simulator_profiles.py` and run the script; it leaves out
ids, times of day and mission numbers. What befell only that one robot, such as being stuck, goes
into `MISHAPS`. Publish a recording only when its owner agreed.
