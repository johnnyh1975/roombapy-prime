# roombapy-prime

[![PyPI](https://img.shields.io/pypi/v/roombapy-prime)](https://pypi.org/project/roombapy-prime/)
[![Python](https://img.shields.io/pypi/pyversions/roombapy-prime)](https://pypi.org/project/roombapy-prime/)
[![Downloads](https://img.shields.io/pypi/dm/roombapy-prime)](https://pypi.org/project/roombapy-prime/)
[![CI](https://github.com/johnnyh1975/roombapy-prime/actions/workflows/ci.yml/badge.svg)](https://github.com/johnnyh1975/roombapy-prime/actions/workflows/ci.yml)
[![License](https://img.shields.io/pypi/l/roombapy-prime)](https://github.com/johnnyh1975/roombapy-prime/blob/main/LICENSE)

An independent, async Python library for **iRobot's robots of both generations**, with one set of
calls for all of them:

- **Prime/V4 robots** — the successor line to the Classic devices — are
  reached entirely through it: login, cloud MQTT (state, commands, live
  map) and the REST API (maps, favorites, schedules, mission history).
- **Classic robots** (900 series, i/s/j series) are controlled on the local
  network, through [roombapy](https://github.com/pschmitt/roombapy). The cloud
  adds what the robot itself does not have: maps and the names of rooms,
  mission history, part counters, favorites and automations.

`open_home()` logs in once and has every robot of the account. **Which one is yours?** Prime are
the models sold since 2025, such as the Roomba Mini, 105, 205, 405, 505 and Max 705; Classic the
older 600, 900, e, i, j and s series, the Essentials and the Braava m6. `robot.kind` says it, see
[Which kind of robot](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md#which-kind-of-robot).

> **Status: v1.3.0-beta.** Used by the Home Assistant integration
> [Roomba+](https://github.com/johnnyh1975/ha_roomba_plus) and tried on the
> robots of about a dozen owners. `open_home()` and the robots it gives are new in 1.3.0: they ran
> on a Roomba 980 and against [simulated robots](https://github.com/johnnyh1975/roombapy-prime/blob/main/tools/SIMULATORS.md)
> of thirteen models. What they use below, the login, the connection and the commands, is the part that Roomba+ uses.

**Applies to:** both kinds of robots. Which part is for which is said in each
document and in [What it can do](#what-it-can-do).

## Contents

- [What it can do](#what-it-can-do)
- [Installation](#installation)
- [Quick start](#quick-start)
- [Documentation](#documentation)
- [What to know before you use it](#what-to-know-before-you-use-it)
- [Stability](#stability)
- [Testing](#testing)
- [Contributing](#contributing)
- [Data privacy & security](#data-privacy--security)
- [Why not just extend roombapy?](#why-not-just-extend-roombapy)
- [Credits](#credits)
- [License](#license)

## What it can do

| | Prime | Classic | Read more |
|---|---|---|---|
| log in once for all robots of an account, and use them with the same calls | yes | yes | [All robots of a home](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md) |
| battery, dock, state; be told of changes | yes | locally, with `[local]` | [Status](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/status.md) |
| start, stop, pause, dock, find | yes | locally, with `[local]` | [Commands](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md) |
| clean single rooms and zones by name | yes | locally, with `[local]` | [Commands](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#clean-rooms) |
| say how: vacuum or mop, passes, suction, water | yes | what the robot can do | [How to clean](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#choose-how-to-clean) |
| past missions | yes | yes | [Missions](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md) |
| follow a mission and the position live | yes | no | [Missions](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/missions.md#follow-it-live), [Maps](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#follow-the-robot) |
| read maps, rooms and floor plans | yes | yes | [Maps](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md) |
| change rooms, zones and virtual walls | yes | no | [Maps](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#edit-commands) |
| settings; read, add and change schedules | yes | locally, with `[local]` | [Settings](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md) |
| quiet times | read; nobody has set them yet | no | [Settings](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/settings.md#set-quiet-times) |
| list and run favorites | yes | locally, with `[local]` | [Favorites](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md) |
| change favorites | yes | no | [Favorites](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/favorites.md#change-a-favorite) |
| find the robots on the local network | no | with `[local]` | [Find robots](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md#find-robots-on-your-network) |
| parts and how worn they are | yes | yes | [Parts](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/parts.md) |
| photos of obstacles | no | with a camera | [Obstacle photos](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/obstacle-images.md) |
| error texts in eight languages | yes | yes | [Error texts](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/error-texts.md) |

## Installation

```bash
pip install "roombapy-prime>=1.3.0b3"   # with Classic robots: "roombapy-prime[local]>=1.3.0b3"
```

Python 3.11 or newer. Three extras: `[local]` to control Classic robots on the
local network (roombapy), `[map]` for pictures of the floor plan (Pillow),
`[images]` to decrypt obstacle photos (`cryptography`).

This is the library only, without any command. The command-line tools are a
package of their own, because some of them move a robot:

```bash
pip install "roombapy-prime-tools>=1.3.0b3"
```

It brings the library with it. **If you have the tools, upgrade the tools**
(`pip install --upgrade roombapy-prime-tools`), not the library alone, so that
both keep the same version. What each tool does: [`tools/README.md`](https://github.com/johnnyh1975/roombapy-prime/blob/main/tools/README.md).

## Quick start

This only reads. It needs the e-mail address and the password of the iRobot app, and the country
of the account:

```python
import asyncio
from roombapy_prime import open_home

async def main():
    async with open_home("you@example.com", "hunter2", "US") as home:
        for robot in home.robots:  # Prime and Classic
            print(robot.name, robot.kind)
            if robot.has_cloud_data:
                for mission in await robot.list_missions(limit=3):
                    print("  ", mission.started_at, mission.result)
            if robot.can_control:
                state = await robot.get_current_state()
                print("  ", state.battery_percent, state.activity)

asyncio.run(main())
```

No robot at hand, or not this one? The same program runs against simulated ones, whose account is
`user@example.com` with the password `password`:
`roombapy-prime-simulate i7 max -- quickstart.py`
([guide](https://github.com/johnnyh1975/roombapy-prime/blob/main/tools/SIMULATORS.md)).

`can_control` is True for a Prime robot at once. A Classic one is controlled on the local network,
with `roombapy-prime[local]`, so look for it there or give its address:

```python
from roombapy_prime import ClassicRobot

await home.discover_local()
await home.robot("Upstairs", ClassicRobot).use_local("192.0.2.20")  # when it was not found
```

Commands and changes are the same for both. **These move your robot:**

```python
from roombapy_prime import CleaningOptions, SmartRobot

robot = home.robot("Downstairs", SmartRobot)  # one that knows rooms
await robot.clean_rooms(["Kitchen"], wait=60)  # until it starts, at most a minute
await robot.clean_rooms(["Hall"], options=CleaningOptions(passes="two"))  # and how
await robot.dock(wait=30)

async for report in home.watch_current_states():  # all robots, until cancelled
    if report.state:
        print(report.robot.name, report.state.battery_percent, report.state.activity)
```

Settings, favorites, schedules and maps are at the robot, too, for both kinds:

```python
await robot.change_settings(eco_charge=True, wait=10)
await robot.run_favorite("Evening", wait=60)  # a favorite of the app
for schedule in await robot.list_schedules():
    print(schedule.weekdays, schedule.start, schedule.enabled)
for one in await robot.list_maps():  # a robot that keeps maps
    print(one.name, [room.name for room in one.rooms])

rest = home.account.prime_rest()  # what changes maps and favorites
```

A Classic robot works without an iRobot account, too. Where its id and its password come from:
[A robot without an account](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md#a-robot-without-an-account).

```python
async with open_home() as home:
    robot = await home.add_local("192.0.2.20", blid=blid, password=password)
    print((await robot.get_current_state()).battery_percent)
```

Does another program use the same account? Give each one a name of its own: `open_home(app_id="my_program")`.

More: [All robots of a home](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/home.md).
A program that manages the login itself starts with
[`CloudAccount`](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md).

Runnable programs are in [`examples/`](https://github.com/johnnyh1975/roombapy-prime/tree/main/examples/). They read the account from
environment variables, and those that change something ask for a flag.

| Example | Covers |
|---|---|
| `home.py` | All robots of an account, both kinds: rooms, history, state |
| `classic_local.py` | A Classic robot on the local network, without an iRobot account |
| `follow_all.py` | All robots live, with what is wrong with one that stops |
| `basic_usage.py` | One robot: read the state, watch for updates |
| `classic_cloud.py` | Classic robots' cloud side: maps, mission history, part counters |
| `clean_regions.py` | List the rooms and zones of a robot, and clean or mop some of them by name |
| `mission_control.py` | Start, pause, resume, dock |
| `schedules.py` | The cleanings of every week: list, add, turn off, delete |
| `favorites_and_history.py` | Saved favorites and past missions |
| `settings.py` | Robot settings |
| `floor_plan.py` | The rooms of a map as a picture (SVG) |
| `maps.py` | The map data of a Prime robot in detail: versions, layers |
| `maintenance.py` | Consumable part counters, and resetting them |
| `do_not_disturb.py` | Quiet times |
| `watching.py` | Live position and dock reports |
| `error_handling.py` | Which failures are worth retrying, and which are not |

If your program logs in unattended, start with `error_handling.py`: a rejected
login must not be repeated, each attempt counts towards locking the account.

## Documentation

| I want to … | |
|---|---|
| find the call for a task | [API guide](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/API_REFERENCE.md) |
| know what robots and the cloud send, by topic, with examples | [docs/protocol/](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/README.md) |
| try a program without a robot and without an account | [Simulated robots and cloud](https://github.com/johnnyh1975/roombapy-prime/blob/main/tools/SIMULATORS.md) |
| test my program in a CI | [In your CI](https://github.com/johnnyh1975/roombapy-prime/blob/main/tools/SIMULATORS.md#in-your-ci) |
| look up a signature | [Reference](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/reference/api.md), generated from the code |
| understand how the parts fit together | [Architecture](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/ARCHITECTURE.md) |
| move a program from 1.2 to `open_home()` | [Upgrading from 1.2 to 1.3](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/UPGRADING-1.3.md) |
| see what changed | [Changelog](https://github.com/johnnyh1975/roombapy-prime/blob/main/CHANGELOG.md) |

## What to know before you use it

- **A confirmed command is not an obeyed one.** The cloud confirms that it took
  a message, not that the robot acts on it. `wait=` waits for the robot:
  [Know whether it worked](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md#know-whether-it-worked).
- **Some writes replace a whole list.** Keep-out zones and virtual walls you
  leave out are deleted: [Change keep-out zones](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#change-keep-out-zones).
- **Not every value was seen on a robot.** The tables say where each is known from:
  *seen* on a robot or in an answer of the cloud, or *app* when it was only read
  in iRobot's app.
- **A robot bought second-hand:** one owner's Plus 505 disappeared from the Roomba
  Home app three times, each time after a login by the validation tool, until
  they signed out of the app everywhere and in again. The cause was not found;
  the login sends nothing that moves a robot, and it was seen on no other account.
- **Examples found elsewhere are mostly for Classic robots.** They use `pmap_id` and
  `user_pmapv_id`; a Prime robot needs `p2map_id` and another kind of command.

## Stability

From 1.0 the public API follows semantic versioning: a minor release
adds, only a major release removes or changes, and what goes away is
deprecated with a `DeprecationWarning` at least one minor release
before. The public API is `roombapy_prime.__all__`,
`roombapy_prime.models.__all__`, `roombapy_prime.content` and the
lookup functions of `roombapy_prime.vendor_errors` and
`roombapy_prime.vendor_errors_classic`. One call is provisional, because nobody has seen it work yet:
`set_quiet_times()` of the REST client may change in a minor release.
Lists of values grow in minor releases, too: `ErrorReason`, `RobotActivity`, `MissionResult`,
`RobotKind`, `OperatingMode` and what `robot.connection` says. Keep a branch for one you do not know.
Anything else may change in any release,
including where a name lives inside the package and how the robots of a home are
built: get those from `home.robots`.

## Testing

```bash
pip install -e ".[test]"
pytest roombapy_prime/tests/
```

4670+ tests for the library, and more for the tools. They compare what the
library sends and reads with recorded answers and with iRobot's app; whether a
robot obeys can only be tried on a robot, for which there are the tools. A few
run the MQTT connection against a real broker; they are skipped unless
[Mosquitto](https://mosquitto.org) is installed. How the
tests are checked themselves: [`docs/MUTATION_TESTING.md`](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/MUTATION_TESTING.md).

## Contributing

[`CONTRIBUTING.md`](https://github.com/johnnyh1975/roombapy-prime/blob/main/CONTRIBUTING.md) says how to contribute and how names, errors
and docs are written; [`AGENTS.md`](https://github.com/johnnyh1975/roombapy-prime/blob/main/AGENTS.md) has the working rules.

**You own a Prime robot?** Run `roombapy-prime-validate` from the
[tools](https://github.com/johnnyh1975/roombapy-prime/blob/main/tools/README.md). It only reads, and its report shows what your model does
differently. Send the whole output, not a summary: what helped most so far was
in lines that looked unimportant.

Still open, and worth a try on a robot:

- adding a new keep-out zone, and sending an empty list of zones
- whether settings other than the child lock change what the robot does
- several robots cleaning together
- any model that no report is about yet

## Data privacy & security

Everything goes to iRobot's cloud, or to your Classic robot on the local network, and
nowhere else. The library writes nothing to disk unless you ask for it.

- [`docs/DATA_PRIVACY.md`](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/DATA_PRIVACY.md): which data goes where, and what
  is kept
- [`SECURITY.md`](https://github.com/johnnyh1975/roombapy-prime/blob/main/SECURITY.md): how credentials and certificates are handled, and
  how to report a problem

## Why not just extend roombapy?

roombapy does one thing: it controls a Classic robot on the local network, with its own password
and no account. This library uses it for exactly that. Everything else here needs iRobot's cloud:
a login, state kept in documents on AWS, and a REST API for maps, schedules and favorites. A
program that only controls a Classic robot at home needs nothing but roombapy.

## Credits

- **[roombapy](https://github.com/pschmitt/roombapy)** by pschmitt and
  contributors, the client for Classic robots, from whose design this one learned.
- **[Ader](https://github.com/lvigilantecorreo-commits)**, whose
  **[roomba-v4](https://github.com/lvigilantecorreo-commits/roomba-v4)** was the
  first public work on the commands of Prime robots and the reason for this
  library.
- **[samm-git/irobot-explore](https://github.com/samm-git/irobot-explore)**, an
  independent look at the same protocol, against which this one was checked.
- **chairstacker**, **jadestar1864** and all others who ran the tools on their
  robots and reported back. What is marked as seen is known because of them.

## License

MIT, see [`LICENSE`](https://github.com/johnnyh1975/roombapy-prime/blob/main/LICENSE).
