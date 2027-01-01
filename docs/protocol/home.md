# All robots of a home

How to reach every robot of an account with the same calls, whether it is a Prime or a
Classic robot.

**Applies to:** both. History, rooms and parts work for every robot. State and commands
work for Prime robots; a Classic robot is controlled on the local network with
[roombapy](https://github.com/pschmitt/roombapy).

| I want to … | |
|---|---|
| log in and see which robots there are | [Open a home](#open-a-home) |
| read history, rooms and parts | [Read any robot](#read-any-robot) |
| start, stop or send one to a room | [Control a robot](#control-a-robot) |
| follow all robots at once | [Follow all robots](#follow-all-robots) |
| do what only one kind can | [Go deeper](#go-deeper) |
| find out why it fails | [When it goes wrong](#when-it-goes-wrong) |

In the sections after the first, `home` is the one opened there. A complete program is
[`examples/home.py`](../../examples/home.py).

## Open a home

```python
from roombapy_prime import open_home

async with open_home("user@example.com", "hunter2", "DE") as home:
    for robot in home.robots:
        print(robot.name, robot.sku, robot.generation, robot.can_control)
```

The country is that of the iRobot account, as two letters. At the end of `async with`
all connections are closed.

`home.robot("Rosie")` finds one by its name or id. With one robot on the account
`home.robot()` is enough.

**Do not repeat a refused login**: each attempt counts towards locking the account. What
to tell the user is in [Log in](connection.md#log-in).

A program that has an `aiohttp.ClientSession` passes it as `session=`. One that has a
`CloudAccount` uses `Home(account)`.

## Read any robot

```python
for robot in home.robots:
    missions = await robot.get_missions(limit=3)
    for mission in missions:
        print(robot.name, mission.started_at, mission.result)
    for room in await robot.get_rooms():
        print(robot.name, room.map_name, room.name)
    parts = await robot.get_parts()
    print(robot.name, len(parts.parts), "parts")
```

The answers are the same objects for both kinds. They come from iRobot's cloud, so the
robot may be switched off.

## Control a robot

```python
rosie = home.robot("Rosie")
state = await rosie.get_current_state()
print(state.bat_pct, state.activity)

await rosie.clean_rooms(["Kitchen"], wait=60)
await rosie.dock(wait=30)
```

The connection is made at the first such call and kept until the home is closed. There
are `start()`, `pause()`, `resume()`, `stop()`, `dock()`, `find()` and `clean_rooms()`;
`wait` and the errors are explained in [commands.md](commands.md#know-whether-it-worked).

Ask `robot.can_control` first. Where it is False these calls raise `NotSupportedError`.

## Follow all robots

```python
async for report in home.watch_current_states():
    if report.error:
        print(report.robot.name, "cannot be watched:", report.error)
    else:
        print(report.robot.name, report.state.bat_pct, report.state.activity)
```

It yields the state of each robot that `can_control`: as it is now, and again whenever
something changes. One that cannot be watched reports its error once, and the others go
on. `home.get_current_states()` asks all of them once, at the same time.

## Go deeper

```python
prime = await home.robot("Rosie").prime()
settings = await prime.change_settings(child_lock=True, wait=10)

schedules = await home.account.prime_rest().list_schedules()
```

`prime()` gives the connected [`PrimeRobot`](../API_REFERENCE.md#state-and-changes) of a
Prime robot. `home.account` is the [`CloudAccount`](connection.md#choose-a-robot): its
REST clients have maps, favorites, schedules and quiet times. Do not log in a second
time for them.

## When it goes wrong

| What you see | Why | What to do |
|---|---|---|
| `AuthError` from `open_home()` | the login was refused or did not arrive | look at `reason`, see [Log in](connection.md#log-in) |
| `NotSupportedError` | this kind of robot does not have it here | ask `can_control`; for Classic robots use roombapy |
| `generation` is None, and every call raises `NotSupportedError` | the model is not in the library's tables | [tell us the model](https://github.com/johnnyh1975/roombapy-prime/issues) |
| `UnknownRobotError` | no robot has this name or id | the message lists the names |
| `InvalidArgumentError` from `home.robot()` | several robots fit | use the id, `robot.blid` |
| `CommandError`, `ShadowError` | the robot or the cloud did not answer | [commands.md](commands.md#when-it-goes-wrong), [connection.md](connection.md#when-it-goes-wrong) |

## Where this comes from

It is built from the calls of the other documents and sends nothing of its own. Nobody
has tried it with a mixed account on real robots yet.
