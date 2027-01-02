# Commands, rooms and zones

How to make a robot do something, what to check when it does not, and
what each value means.

**Applies to:** the calls of [Simple commands](#simple-commands), [Clean rooms](#clean-rooms), [Choose
how to clean](#choose-how-to-clean), [Run a favorite](#run-a-favorite) and [Know whether it worked](#know-whether-it-worked): both, a Classic robot after
[`use_local()`](home.md#control-a-classic-robot). The rest: Prime robots, for the room
commands of a Classic robot have other keys. One exception: the Vac Essential and Combo Essential count as Classic and
took commands over the cloud, with `account.prime_robot(blid, allow_classic=True)`.
`account.generation(blid)` says which kind a robot is.

> **A room command without rooms, or without a map, can clean the whole
> house.** `clean_rooms()` refuses to send one; a `RoutineCommand` you build
> yourself is sent as it is.

| I want to … | |
|---|---|
| clean everything, stop, dock, find the robot | [Simple commands](#simple-commands) |
| clean one or more rooms | [Clean rooms](#clean-rooms) |
| vacuum only, or mop | [Choose how to clean](#choose-how-to-clean) |
| run a favorite of the app | [Run a favorite](#run-a-favorite) |
| know whether it worked | [Know whether it worked](#know-whether-it-worked) |
| find out why nothing happened | [When it goes wrong](#when-it-goes-wrong) |
| look up a value | [Reference](#reference) |

The examples need a robot and a REST client:

```text
async with open_home(username, password, "DE") as home:
    robot = home.robot("Downstairs", PrimeRobot)  # the name from the app
    rest = home.account.prime_rest()
    blid = robot.blid
```

Complete programs are [`examples/mission_control.py`](../../examples/mission_control.py) and
[`examples/clean_regions.py`](../../examples/clean_regions.py).

## Simple commands

```python
await robot.start(wait=60)
```

| Call | Does | Seen on a robot |
|---|---|---|
| `start()` | cleans the whole house, with the robot's own settings | yes |
| `pause()`, `resume()`, `stop()`, `dock()` | what they say | yes |
| `find()` | chimes, does not move | yes |
| `send_simple_command("reset")` | restarts the robot; offline for about a minute | no, from the app |
| `send_simple_command("start_dnd")`, `"stop_dnd"` | Do Not Disturb on or off now; for times see below | no, from the app |

**Without `wait` the call ends when the cloud took the command.** That is not an
answer of the robot. With `wait` it ends when the robot does it, and returns its
state; see [Know whether it worked](#know-whether-it-worked).

Quiet times would go through [`rest.set_quiet_times()`](settings.md#set-quiet-times); the one
attempt so far was refused with HTTP 400.

`MissionCommandType` has the others, for `send_simple_command()`. They are all
lowercase.

## Clean rooms

```python
await robot.clean_rooms(["Kitchen", "Hall"], ordered=True)
```

The names are those of the app; capitals do not count. Zones work the same way. With `ordered=True` the
robot cleans in this order.

The call looks up the maps of the robot and their rooms. Where two maps have the same
names, or a room was never named in the app, pass the entry from `robot.list_rooms()`
instead of the name; it knows its map:

```python
rooms = await robot.list_rooms()
kitchen = next(one for one in rooms if one.name == "Kitchen" and one.map_name == "Home")
await robot.clean_rooms([kitchen])
```

Names and entries can be mixed. A room is known by its map and its id; the same id on
another map is another room.

**Nothing is sent when a room is in doubt**: `clean_rooms()` raises
`InvalidArgumentError` for an empty list, for rooms that no map or several
maps have, for a name that is on the map twice, and for an entry the map
calls neither room nor zone.

## Choose how to clean

```python
from roombapy_prime.models import CleaningOptions

vacuum = CleaningOptions(mode="vacuum", suction_power="high")
mop = CleaningOptions(mode="mop", passes="two", mop_wetness="moderate")

# the same for all rooms
await robot.clean_rooms(["Kitchen", "Hall"], options=vacuum)
# or one for each room
await robot.clean_rooms(["Kitchen", "Hall"], options=[vacuum, mop])
```

What you leave out, and a room with `None` in the list, is cleaned as the settings of the robot say.
[Schedules](settings.md#add-or-delete-a-schedule) take the same `options`.

| `CleaningOptions` | Values | Prime | Classic |
|---|---|---|---|
| `mode` | `"vacuum"`, `"mop"`, `"vacuum_and_mop"` for both at once, `"vacuum_then_mop"` | yes | yes |
| `passes` | `"one"`, `"two"`; `"auto"` leaves it to the robot | `"one"`, `"two"` | yes |
| `suction_power` | `"low"`, `"medium"`, `"high"`, `"turbo"` | yes | |
| `mop_wetness` | `"damp"`, `"moderate"`, `"wet"`, with whatever pad is on | yes | yes |
| `scrub` | `True`, `False` | yes | yes |
| `gentle_mode` | `True` for less suction and brush | | yes |

**What a kind of robot does not take raises `NotSupportedError`**, and so does a mode that the robot does
not have. Another value raises `InvalidArgumentError`. Nothing is sent then.

`robot.supported_modes` lists the modes to choose from, for example for a menu. It is None when the robot
does not say, as some do that only vacuum; then no mode is refused.

What `clean_rooms()` cannot say goes into a `RoutineCommand` you build, with a `Region` for each room and
its [`CommandParams`](#cleaning-parameters), for `robot.send_routine_command_via_cmd_topic()`; nothing is
checked there.

## Run a favorite

```python
await robot.run_favorite("Evening")
```

The name is that in the app, as people type it. An id or an entry of
[`robot.list_favorites()`](favorites.md#list-favorites) goes, too. It sends the command stored in
the favorite, as the app does; a Classic robot gets it over the local network, with the newest
version of its map. Nothing is sent, and `InvalidArgumentError` is raised,

- for a name that no favorite of this robot has (`reason` is `FAVORITE_UNKNOWN`), or that
  several have;
- for a favorite of another robot of the account, for a deleted one, and for one that does not
  say for which robot it is;
- for one with several commands: whether the app sends those one after the other is not
  known;
- for one that could not be read completely, or that names rooms and not their map. The
  robot would clean the whole house.

A favorite that names no rooms at all cleans the whole house, as in the app.

**Tried:** the command it sends, on a Prime robot. On a Classic robot it has run
against simulated robots only. The recorded start of a favorite there, on an i7, was one for the
whole house; rooms follow the recorded room cleanings of the app.

## Know whether it worked

```python
from roombapy_prime import CommandError, ErrorReason, RoombaError

try:
    state = await robot.dock(wait=30)
    print("the robot is", state.activity)
except CommandError as err:
    if err.reason is ErrorReason.PUBLISH_NOT_DELIVERED:
        print("nobody took it")
    else:
        print("the robot did not react, it is", err.state.activity if err.state else "unknown")
except RoombaError as err:
    print("the robot cannot be reached:", err)
```

`CommandError` is about the command. Before it is sent, connecting and reading the state can
fail, with a `ShadowError`, or with an `AuthError` when the login has to be renewed. Both are
a `RoombaError`, and then nothing was sent.

`wait` is the longest time in seconds. The call ends earlier, as soon as the state shows
what was asked for:

| Call | Ends when the robot |
|---|---|
| `start()` | begins to clean, or its mission has a new number; or cleans already, whatever it cleans |
| `clean_rooms()`, `run_favorite()` | begins to clean, or its mission has a new number |
| `pause()` | is paused or stands still |
| `resume()` | cleans, or drives to the dock within its mission |
| `stop()` | stands still or is on the dock, and the mission is over; emptying the bin between two rooms does not count |
| `dock()` | drives home or is on the dock; one that was there in the middle of its mission has to end that |

If it seems to be there already, the call ends after three seconds without other news: the
state can be older than a `start()` a moment before. When the cloud says that the robot is
offline, its last state does not count, and `CommandError` with `ROBOT_OFFLINE` is raised.

A Classic robot with maps says for half a second after a start that it stands at the dock with its mission
open. `wait` goes on until it drives, three seconds at most, and `dock()` waits for that too: a robot
that is about to leave would not hear it.

While an older mission is open, paused for example, `start()` waits for a new one, and for
that there is `resume()`. `clean_rooms()` and `run_favorite()` need a new mission also when the robot
cleans already: it may be in other rooms. The error then says that it is busy; `stop()` it first.

`wait` counts from the moment the command is sent; connecting and reading the state before
have their own limits. A robot can take its time, for example to
wash the pad before it starts, so wait for `start()` a minute rather than ten seconds.
The message of the error says what the robot reports instead. To follow it longer see
[Follow the state](status.md#follow-the-state).

**These rules come from what the phases mean.** A Roomba 980 followed them for starting, pausing,
going on, stopping and going home. They have not been tried on a Prime robot yet.

## When it goes wrong

| What you see | Why | What to do |
|---|---|---|
| `CommandError` with `PUBLISH_NOT_DELIVERED`, or False from a `send_…` call | the broker did not confirm; the robot may not have got it | check the connection, send again |
| `ShadowError`, `AuthError` | no connection, or no answer to what is read before the command; nothing was sent | `reason` says why, see [connection.md](connection.md#when-it-goes-wrong) |
| `CommandError` with `ROBOT_DID_NOT_REACT` | the cloud took the command, the robot did not do it in time | the rows below; or give it more time |
| `CommandError` with `ROBOT_OFFLINE` | the cloud does not reach the robot | look at its power and its Wi-Fi |
| `CommandError` "is still busy with the mission from before" | it cleans or is paused, and did not take the new rooms | `stop()`, then again |
| the whole house instead of a room | a command built by hand without `regions` or `map_id` | `clean_rooms()`, or set both |
| sent, but nothing moves | the room's id may belong to another map | read the ids again |
| sent, but nothing moves, and you built the JSON yourself | `initiator` is missing, or the room's key is `id` instead of `region_id` | use the library's call, it sets both |
| sent, but nothing moves with `clean_all=True` | robots ignore it | `start()` |
| no command works, not even `find` | the robot is stuck in an old mission: `phase` stays `run` while the battery charges | switch the robot off and on |
| the robot refuses to start | `not_ready` or `cond_not_ready` in its status | [reasons](#why-a-robot-refuses-to-start) |
| a setting is ignored | a wrong key is dropped without an error | use `CommandParams`, not a dict |
| other suction than when started from the app | `start` carries no settings, the app's button does | send a room command with parameters |

An old map version in a command is not a cause. Robots accept it.

## Reference

*Seen* means: seen on a robot or in its recorded answers. *App* means: read
from iRobot's app and not seen on a robot.

### Fields of a room command

| Attribute | Key | Needed | Known from |
|---|---|---|---|
| `command_type` | `command` | yes, `START` | seen |
| `map_id` | `p2map_id` | yes | seen |
| `regions` | `regions` | yes, or the whole house is cleaned | seen |
| `initiator` | `initiator` | yes; the library sends `localApp`, the value is not checked | seen |
| `asset_id` | `robot_id` | sent; whether it is needed was not tried | seen |
| `ordered` | `ordered` | no; 1 keeps the listed order, 0 lets the robot choose | Classic robots |
| `pmap_version_id` | `user_p2mapv_id` | no | seen |
| `favorite_id` | `favorite_id` | no | app |
| `params` | `params` | no | app |
| `clean_all` | `select_all` | no; has no effect | seen |

Some robots need the older keys `pmap_id` and `user_pmapv_id`; which ones is
not known. `to_json(legacy_map_keys=True)` writes both forms.

### Region types

| `RegionType` | Key | Is | Known from |
|---|---|---|---|
| `RID` | `rid` | a room | seen |
| `ZID` | `zid` | a zone | seen |
| `TID` | `tid` | a temporary zone, for example around a sofa | app |

A temporary zone takes an id from 160 to 199 and a `CommandPolygon` with the
same id.

**Names of zones** can be missing in `rooms_metadata`. Try
`rest.get_map_region_names(map_id, map_version)`. The app writes a zone's
name into the command (`region_label`) and the mission timeline takes it
from there.

### Cleaning parameters

What a Prime robot gets for each of the `CleaningOptions`:

| `CleaningOptions` | `CommandParams` | |
|---|---|---|
| `mode` | `operating_mode` | 2 vacuum, 4 mop, 32 both at once, 512 vacuum first, then mop |
| `passes` | `two_pass` | the app has no key for `"auto"` in a command |
| `suction_power` | `suction_level` | 1 to 4 |
| `mop_wetness` | `pad_wetness` | all three pads, [each on its scale](#pad-wetness) |
| `scrub` | `scrub` | 1 or 0 |

And a Classic robot, in the `params` of each region:

| `CleaningOptions` | Key | Known from |
|---|---|---|
| `mode` | `operatingMode`: 2, 4, 6 both at once, 512 | 4 seen on a Braava m6; the others from the app |
| `passes` | `noAutoPasses` and `twoPass`, always both | seen on a j7 |
| `mop_wetness` | `padWetness`: 1 to 3 for `disposable` and `reusable` | Roomba+ sends it |
| `scrub` | `swScrub`: 1 or 0 | Roomba+ sends it |
| `gentle_mode` | `gentleMode`: 1 or 0 | seen in a schedule of a j7+ |

All of a `RoutineCommand`:

| `CommandParams` | Values | Known from |
|---|---|---|
| `operating_mode` | see above | 2, 32, 512 seen; 4 app |
| `suction_level` | 1 low, 2 medium, 3 high, 4 turbo; 0 is an error, not "automatic" | app |
| `carpet_boost` | True raises suction while the robot is on carpet | app |
| `pad_wetness` | [levels](#pad-wetness) | seen |
| `edge_only`, `heated_water`, `seal_force`, `spray` | 0 or 1; `cap.sealForce` and `cap.waterSpray` say whether a robot has the last two | app |
| `quiet` | 0 or 1, only for the whole mission, not for a region | app |
| `scrub` | scrubbing; key `swScrub` | seen |
| `two_pass` | True two passes, False one | seen |
| `no_auto_passes`, `no_persistent_pass` | two different settings | first seen, second app |
| `routine_type` | a word such as `CLEAN_ALL`, never a number | `CLEAN_ALL`, `REPLAY` seen |
| `routine_modified` | whether a favorite was changed; the app calculates it, so leave it as stored | app |

Not known: `no_koz`, `odoa_mode`, `rank_overlap`, `gentle_mode`.

### Operating mode in answers

The same name means something else in what the robot sends:

| Where | Means | Values |
|---|---|---|
| `mission.operating_mode` | what it is doing now; `mission.mode` has it in words | 2 vacuuming, 4 mopping, 6 both |
| `cap.oMode` | what it can do, added up | 550 = 2 + 4 + 32 + 512 |

A command with 32 is therefore answered with 6, and 512 with 4 in its second
half. A robot on the dock reports 2, so look at `activity` as well.

### Pad wetness

`mop_wetness="moderate"` is right for every pad. The numbers on the wire are not: on a Prime robot the
scales differ by one.

| Attribute | 0 | 1 | 2 | 3 |
|---|---|---|---|---|
| `disposable`, `reusable` | damp | moderate | wet | invalid |
| `pad_plate` | invalid | damp | moderate | wet |

A Classic robot counts from 1 to 3 on both of its pads, as Home Assistant and Roomba+ offer it.

The app changes one level and sends all three back. `ppWetLvl` is the number
of levels a robot offers; 0 seems to mean that there is no choice.

### Why a robot refuses to start

`RobotReadinessState` has the reasons that are known. **Its numbers are not
the numbers on the wire:** a Classic robot sends a value above 10 raised by
3, so 25 is reason 22, "map version does not match". Prime robots send
others. One seen is 234, and [`vendor_error(234)`](error-texts.md) has a text
that fits: "Mop not in place". That they all are error numbers is not proven.

### Topics

| Topic | For | Known from |
|---|---|---|
| `{prefix}/things/{blid}/cmd` | all commands. The device shadow does not take them | seen |
| `{prefix}/things/{blid}/rejected/report` | rejected commands; nothing recorded yet | app |

## Where this comes from

For contributors: what the statements above rest on, and what was already
tried.

- **Room commands**: two Combo 105 (Y311240, G284020). On the second one the
  area proves it: 234 sq ft for the room, 644 for the house in each of two
  runs before.
- **Regions decide, not `command_type`**: the function in app 3.0.0 that
  builds the command leaves `regions` out when the list is empty.
- **`clean_all`**: sent twice to a Combo 105 without effect. App and firmware
  3.8.126 hold no other form either; no need to search again.
- **The stuck robot**: a Y351020 ignored every command for 61 hours after a
  mission with error 48. The iRobot app could not end that mission either.
- **Operating modes and pad wetness**: recordings of Combo robots (N185240,
  G185020).
- **Finding the robot**: a REST call and a shadow write look right in the app
  and do nothing.
- **Position requests** (`{"do": "get", "args": ["pose"]}`): no answer was
  seen. Robots send their position on their own during a mission.
- **`wid` and `tag`** are region types in the firmware of a Classic j9
  ([schema](../internal/vendor_schemas_ruby_0_7_12.json)). The Prime app does
  not send them.
- **`robot_id` and `select_all`** are not in the app's own command. The
  commands that worked contained them, so they stay until one without them
  is confirmed.
- **Not connected to a field so far**: `MopInstallDetails`, and how the ten
  pad categories of the app belong to the three wetness levels.
