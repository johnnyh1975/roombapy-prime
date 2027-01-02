# All robots of a home

How to reach every robot with the same calls, whether it is a Prime or a Classic robot.

**Applies to:** both. History, rooms and parts come from the cloud for every robot. State
and commands go over the cloud to a Prime robot, and over the local network to a Classic
robot, as soon as its address is known: [the library finds it](#find-robots-on-your-network), or
you give it. A Classic robot works without an iRobot account,
too.

| I want to … | |
|---|---|
| log in and see which robots there are | [Open a home](#open-a-home) |
| use it in a program that runs for long | [Keep it open](#keep-it-open) |
| know what a robot can do | [Which kind of robot](#which-kind-of-robot) |
| read history, rooms and parts | [Read any robot](#read-any-robot) |
| start, stop or send one to a room | [Control a robot](#control-a-robot) |
| do the same with a Classic robot | [Control a Classic robot](#control-a-classic-robot) |
| find out where the robots are | [Find robots on your network](#find-robots-on-your-network) |
| use a Classic robot without an iRobot account | [A robot without an account](#a-robot-without-an-account) |
| follow all robots at once | [Follow all robots](#follow-all-robots) |
| do what only one kind can | [Go deeper](#go-deeper) |
| catch what can fail | [Handle errors](#handle-errors) |
| find out why it fails | [When it goes wrong](#when-it-goes-wrong) |

In the sections after the first, `home` is the one opened there. A complete program is
[`examples/home.py`](../../examples/home.py).

## Open a home

```python
from roombapy_prime import open_home

async with open_home("user@example.com", "hunter2", "DE") as home:
    for robot in home.robots:
        print(robot.name, robot.sku, robot.kind, robot.can_control)
```

The country is that of the iRobot account, as two letters. At the end of `async with`
all connections are closed.

`open_home()` raises `AuthError` when the login fails, and `InvalidArgumentError` when the
user name, the password or the country is missing or empty: without any of the three it opens
a [home without an account](#a-robot-without-an-account).

```python
robot = home.robot("Downstairs")  # its name in the iRobot app, or its id
```

Capitals do not count. With one robot on the account `home.robot()` is enough.

**Do not repeat a refused login**: each attempt counts towards locking the account. What
to tell the user is in [Log in](connection.md#log-in).

A program that has an `aiohttp.ClientSession` passes it as `session=`. One that has a
`CloudAccount` uses `Home(account)`, and closes the account itself.

## Keep it open

A program that runs for days cannot always stay within an `async with`. Keep the objects
then, and close both at the end, the home first:

```python
from roombapy_prime import CloudAccount, Home

account = await CloudAccount.login(session, "user@example.com", "hunter2", "DE")
home = Home(account)
...
await home.close()
await account.close()
```

Build one home for each account and keep it: its robots hold the connection. It renews the
login by itself, about once an hour. Calls after `close()` raise `ShadowConnectionError`.

**A home belongs to the event loop it was opened in.** Code without asyncio, or in another thread,
hands its calls to that loop: `asyncio.run_coroutine_threadsafe(robot.start(), loop).result()`.

**The login needs iRobot's cloud, also when all your robots are Classic ones.** A program
that has to control those while the cloud is down opens a
[home without an account](#a-robot-without-an-account).

## Which kind of robot

Each robot is an object of its kind, and has only the calls that fit this kind:

| Class | `robot.kind` | Robots | Over | More than the others |
|---|---|---|---|---|
| `PrimeRobot` | `prime` | Prime | the cloud | `list_maps()`, `list_rooms()`, `clean_rooms()`, live map, quiet times, more settings |
| `ClassicSmartRobot` | `classic_smart` | Classic with maps: i, j and s series, Braava m6 | the local network | `list_maps()`, `list_rooms()`, `clean_rooms()`, `use_local()` |
| `ClassicEphemeralRobot` | `classic_ephemeral` | Classic without a lasting map: 600 and 900 series, e series, Essentials | the local network | `use_local()` |
| `Robot` | `unknown` | a model this library does not know | nothing | |

`kind` is a text (`RobotKind`), for a program that stores or shows it.

Two more classes stand for several of them: `SmartRobot` for every robot that knows rooms,
`ClassicRobot` for both Classic ones. Ask for the one you need, and your editor and the
type checker know its calls:

```python
from roombapy_prime import SmartRobot

robot = home.robot("Downstairs", SmartRobot)
for robot in home.robots:
    if isinstance(robot, SmartRobot):
        print(robot.name, "can be sent to a room")
```

A robot that keeps maps is a `ClassicSmartRobot` from the start, also before it has
learned one; `list_rooms()` is empty then. A robot of an unknown model is a plain
`Robot`, and its calls raise `NotSupportedError`. If you know that it is a Classic one,
[`add_local()`](#a-robot-without-an-account) makes it controllable all the same.

## Read any robot

```python
from roombapy_prime import SmartRobot

for robot in home.robots:
    if not robot.has_cloud_data:
        continue
    missions = await robot.list_missions(limit=3)
    for mission in missions:
        print(robot.name, mission.started_at, mission.result)
    if isinstance(robot, SmartRobot):
        for room in await robot.list_rooms():
            print(robot.name, room.map_name, room.name)
    for part in await robot.list_parts():
        print(robot.name, "part", part.part_id, part.percent_used, "% used")
```

The answers are the same objects for every robot. They come from iRobot's cloud, so the
robot may be switched off. One that is not [on the account](#a-robot-without-an-account), and one
of an unknown model, has none: `has_cloud_data` is False and these calls raise `NotSupportedError`.

## Control a robot

```python
from roombapy_prime import SmartRobot

robot = home.robot("Downstairs", SmartRobot)
state = await robot.get_current_state()
print(state.battery_percent, state.activity)

await robot.clean_rooms(["Kitchen"], wait=60)
await robot.dock(wait=30)
```

The connection is made at the first such call and kept until the home is closed. There
are `start()`, `pause()`, `resume()`, `stop()`, `dock()` and `find()`, and `clean_rooms()`
for a `SmartRobot`; `wait` and the errors are explained in
[commands.md](commands.md#know-whether-it-worked).

`get_current_settings()`, `watch_current_settings()` and `change_settings()` work on every
robot, too; which settings there are differs: [settings.md](settings.md).

Ask `robot.can_control` first. Where it is False these calls raise `NotSupportedError`.
`robot.connection` says which way they take: `"cloud"`, `"local"` or None.

## Control a Classic robot

It needs [roombapy](https://github.com/pschmitt/roombapy), which comes with an extra:

```bash
pip install "roombapy-prime[local]>=1.3.0b2"
```

Tell the robot of the home where it is. From then on it takes the same calls:

```python
from roombapy_prime import ClassicSmartRobot

robot = home.robot("Upstairs", ClassicSmartRobot)
await robot.use_local("192.0.2.20")

await robot.clean_rooms(["Kitchen"], wait=60)
await robot.dock(wait=30)
```

The password for the local connection comes from the account. The address is in your
router, or in the iRobot app, or the library [finds it](#find-robots-on-your-network). Give the
robot a fixed address in the router, or call `use_local()` again with a new one.

**`dock()` takes longer than on a Prime robot.** A Classic robot that cleans is paused
before it is sent home, for up to ten seconds, and only then `wait` begins.

**A Classic robot takes one local connection at a time.** While your program is connected,
the iRobot app goes over the cloud, and a second program throws the first one out. Is
there a connected `RoombaClient` already? Pass that one instead of the address:
`await robot.use_local(client=client)`. You keep connecting and disconnecting it.

Is the robot in another network than your program? `use_local()` does not reach it there.
Combo Essentials took commands over the cloud; that way is
`await home.account.prime_robot(robot.blid, allow_classic=True)`, and for some of them the cloud
refused to report the state.

Once the home is open, `start()`, settings and schedules reach the robot without the internet.
`clean_rooms()` asks the cloud for the map first, because the robot only understands
numbers, and raises `RestError` without it. Favorites are in the account, so `list_favorites()` and
`run_favorite()` ask the cloud, too.

## Find robots on your network

Both ways need the extra `[local]`, as [above](#control-a-classic-robot).

**The robots of your home.** Afterwards those that answered can be controlled:

```python
found = await home.discover_local()
for robot in home.robots:
    if not robot.can_control:
        print(robot.name, "cannot be controlled")
```

It ends when all have answered, at the latest after five seconds; `wait=10` gives them longer.
Call it again when a robot has a new address: a robot whose connection stands keeps it, and the
others are taken where they answer now. A robot whose local password is not known is not looked for;
[`add_local()`](#a-robot-without-an-account) takes one that you have.

**In a home without an account** there are no robots to look for yet: add them with
[`home.add_local()`](#a-robot-without-an-account). Afterwards `discover_local()` finds them at a new
address, too.

**Whatever is there.** This needs no account and no password, for example to let somebody choose:

```python
from roombapy_prime import discover_robots

for robot in await discover_robots():
    print(robot.name, robot.sku, robot.address, robot.kind)
```

It does not tell the password, and no connection is made. With `robot.address`, `robot.blid` and
the password goes [`add_local()`](#a-robot-without-an-account).

**Search only in a network that you trust.** A Classic robot signs its certificate itself, so nobody can
check that the one who answers is your robot. The connection is encrypted, but a device that pretends to
be the robot gets its local password at the first command. This holds for an address you type, too. The
password is good for this robot alone, not for the account.

- **A search does not reach another network**, such as a VLAN of its own. Ask the robot there
  directly with `discover_robots("192.0.2.20")`, or give its address to `use_local()`.
- **One search at a time on a computer**: they all need UDP port 5678. When another program has
  it, the calls raise `ShadowConnectionError`. In a container, a search only works in the network
  of the host.
- No answer does not mean that the robot is off: it can be asleep or in another network.

**Tried:** the calls have run against simulated robots only. The search itself is that of roombapy.

## A robot without an account

A home needs no iRobot account when all its robots are Classic ones on your network:

```python
from roombapy_prime import open_home

async with open_home() as home:
    robot = await home.add_local("192.0.2.20", blid="0123456789ABCDEF", password=":1:1234567890:abcdefgh")
    state = await robot.get_current_state()
    print(robot.name, robot.sku, state.battery_percent)
```

After the address come the robot's id (BLID) and its local password, which is not the one of the
iRobot account. To get both once:

1. Look up the robot's address in your router.
2. Put the robot on its dock and hold its HOME button until it plays tones.
3. At once, run this. It prints the id and the password:

```bash
pip install "roombapy[cli]"
roombapy discover 192.0.2.20
```

Some models give the password only to the account; `home.robot(…).use_local()` in a home with that
account then needs none. A program that asks the robot itself uses
[`discover_robots()`](#find-robots-on-your-network), and `RoombaPassword` of roombapy.

`add_local()` connects, and the robot says itself what it is called and whether it keeps
maps. It has to be switched on for that. A connected `RoombaClient` of yours does as well:
`await home.add_local(client=client)`.

**A program that starts by itself stores the model and the name**, and gives them the next
time. Then nothing is asked, and a robot that is switched off is in the home all the same:

```python
async with open_home() as home:
    await home.add_local(
        "192.0.2.20", blid="0123456789ABCDEF", password=":1:1234567890:abcdefgh", sku="R980040", name="Garage")
    for report in await home.get_current_states():
        print(report.robot.name, "online:", report.is_online)
```

**What comes from iRobot's cloud is missing**: `list_missions()`, `list_parts()`, `list_maps()`,
`list_rooms()` and `clean_rooms()` raise `NotSupportedError`. `robot.has_cloud_data` says so before.
`robot.on_account` says whether the account has this robot, and `home.has_account` whether the home
has an account at all.

Both go together: in a home with an account, `add_local()` adds a robot that is not on it. One
that is on it stays one robot and is then controlled locally, as after `use_local()`.

A complete program is [`examples/classic_local.py`](../../examples/classic_local.py).

## Follow all robots

```python
async for report in home.watch_current_states():
    if report.error:
        print(report.robot.name, "cannot be watched:", report.error)
    elif report.is_online is False:
        print(report.robot.name, "is offline")
    elif report.state is not None:
        print(report.robot.name, report.state.battery_percent, report.state.activity)
```

It yields a `RobotReport` with the state of each robot that `can_control`: as it is now, and again whenever
something changes or the robot goes on or offline. iRobot's cloud keeps the last state of a Prime robot
that is offline. The library keeps that of a Classic robot for as long as you follow it. So for both kinds
`report.is_online is False` means offline, and `report.state` is the last one, or None when there was none;
`report.error` says why then.

`report.is_online` is None when nobody knows: a few seconds after iRobot's cloud cannot be reached any more,
each Prime robot reports the error, without a state, and its state again when the cloud is back. A complete
program is [`examples/follow_all.py`](../../examples/follow_all.py).

The loop goes on until you leave it or close the home. A robot that cannot be reached, now or later,
reports its error once and is tried again, at first after five seconds, later every
minute; the others go on meanwhile. Not tried again are a refused login, a locked account,
too many sessions and a refused local password; begin a new loop when that is solved. Robots that you add or give an address later are followed, too.

**When the account gets a robot, loses one or renames one**, `home.robots` shows it after the next login,
about once an hour, or after `await home.account.relogin()`. The loop then follows the new robot and
leaves out the lost one. It sends no report for the lost one: compare `home.robots` with the robots that
you show.

`home.get_current_states()` asks all of them once, at the same time.

## Go deeper

```python
from roombapy_prime import PrimeRobot

robot = home.robot("Downstairs", PrimeRobot)
settings = await robot.change_settings(eco_charge=True, wait=10)
maps = await robot.list_maps()
```

Every robot has its [settings, schedules](settings.md) and [favorites](favorites.md#list-favorites).
A [`PrimeRobot`](../API_REFERENCE.md#state-and-changes) also has mission and dock reports and the
live map. `home.account` is the [`CloudAccount`](connection.md#choose-a-robot): its REST clients
change maps and favorites. Do not log in a second time for them.

## Handle errors

```python
from roombapy_prime import AuthError, CommandError, InvalidArgumentError, NotSupportedError, RoombaError

try:
    await home.robot("Downstairs", SmartRobot).clean_rooms(["Kitchen"], wait=60)
except (InvalidArgumentError, NotSupportedError) as err:
    print("Nothing was sent:", err)
except CommandError as err:
    print("The robot did not do it:", err)
except AuthError as err:
    print("Log in again:", err.reason)
except RoombaError as err:
    print("Try again later:", err.reason)
```

Every error of the library is a `RoombaError`, also for a robot on the local network. Any call to a Prime
robot can need a new login, and then raise an `AuthError`. The text is for
people and can change; a program asks for the class or for `err.reason`, an `ErrorReason`.

| Class | What happened | What a program does |
|---|---|---|
| `InvalidArgumentError`, `NotSupportedError` | the call cannot work like this; nothing was sent | tells the user what to change |
| `CommandError` | the command went out, and the robot did not do it; `err.state` is what it reports instead | shows the reason, such as a robot that is stuck |
| `AuthCredentialsError` | the login was refused | asks for the password; does **not** try again, each attempt counts towards a lock |
| another `AuthError` | the login did not arrive, or a login service is busy | tries again after minutes, or after `retry_after` |
| `ShadowError`, `RestError` and their kinds | the cloud or the robot could not be reached | tries again later; `RestRateLimitedError` has `retry_after` |
| `SubscriptionRejectedError`, `RobotNotReadyError` | the login does not cover this robot, or said too little about it | opens the home again |

A missing extra, such as `roombapy-prime[local]`, is an `ImportError` that names the command to install it.

## When it goes wrong

| What you see | Why | What to do |
|---|---|---|
| `AuthError` from `open_home()` | the login was refused or did not arrive | look at `reason`, see [Log in](connection.md#log-in) |
| `NotSupportedError` | a Classic robot has no address yet, or `home.robot()` was asked for [another kind](#which-kind-of-robot) | ask `can_control`; [`discover_local()`](#find-robots-on-your-network) or [`use_local()`](#control-a-classic-robot) |
| `discover_local()` does not find a robot that is there | it is in another network, or the program runs in a container without the network of the host; or its local password is not known, which the log says | `use_local()` with its address; without a known password `add_local()` |
| `AttributeError` for `clean_rooms` or `use_local` | this [kind of robot](#which-kind-of-robot) cannot do it | `isinstance(robot, SmartRobot)` before the call |
| `ShadowConnectionError` from a Classic robot | it does not answer at this address, or another program took the connection | check the address; close the other program |
| `ShadowError` with `LOCAL_PASSWORD_REJECTED` from a Classic robot | its local password is another one, for example after a factory reset | open the home again, the account has the new one |
| `ShadowConnectionError` with `NOT_CONNECTED`, "was closed" | the home was closed, or the robot got another address, while the call was busy | call it again on an open home |
| a Classic robot takes the room command, and `error` is 224 | the map has changed since it was last saved in the app | save the map in the app once |
| `kind` is `unknown`, and every call raises `NotSupportedError` | the model is not in the library's tables | [tell us the model](https://github.com/johnnyh1975/roombapy-prime/issues) |
| `NotSupportedError` "reads iRobot's cloud" | the robot was added with `add_local()` and is not on the account | open the home with its account; `robot.has_cloud_data` says so before |
| `ShadowError` with `TIMEOUT` from `add_local()` | something answers at the address and does not say what it is | check the address and the id |
| `InvalidArgumentError` with `ROOM_UNKNOWN` | no map of this robot has a room of this name; or the rooms come from `list_rooms()` of another robot | the message lists the names; ask this robot for its rooms |
| `ShadowError` with `TIMEOUT` right after the start, and another program uses the account | both have the same `app_id`, and the cloud keeps one of them | `open_home(..., app_id="my_program")` |
| `UnknownRobotError` | no robot has this name or id | the message lists the names |
| `InvalidArgumentError` "No local password is known" from `use_local()` | the account did not give one for this robot | `home.add_local(address, blid=blid, password=password)`, with the password from the robot |
| `InvalidArgumentError` with `ROBOT_AMBIGUOUS` from `home.robot()` | several robots fit | use the id, `robot.blid` |
| a state that does not change, and commands without effect | the robot is offline; the cloud keeps its last state | look at `report.is_online`, or ask `robot.is_online()` |
| `CommandError`, `ShadowError` | the robot or the cloud did not answer | [commands.md](commands.md#when-it-goes-wrong), [connection.md](connection.md#when-it-goes-wrong) |

## Where this comes from

It is built from the calls of the other documents. A Roomba 980 in a home with an
account did all it can: state, history, parts, and each command with `wait`. Without an account it
was read. Nobody has tried a Classic robot
with rooms, a Prime robot or a mixed account this way yet.

What goes to a Classic robot is what Roomba+ sends, which many Classic robots take: the
keys of a room command are those of the iRobot app in a recording of a j7, the version of
the map is left out for zones, and a robot that cleans is paused before it is sent home.
That a room command of this library arrives has been checked against roombapy, not on a robot.

Whether a Classic robot keeps maps is `pmaps` in its `cap`. *Seen* on an i7, i8, j7, j9 and
Braava m6, not yet on an s9, and in the *app* for every platform with maps; a 980, a 600 and a Combo Essential do
not have it. Where the login says nothing, the model decides; that the e series keeps none is
from iRobot's description.
