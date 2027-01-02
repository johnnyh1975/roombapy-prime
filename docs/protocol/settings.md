# Settings, schedules and quiet times

How to read and change what a robot remembers: its settings, the cleaning
schedule and the times it stays quiet. And how to find out what one robot can
do at all.

**Applies to:** both kinds: settings, schedules and [Automations](#automations). A Prime robot has them in the cloud, a Classic robot
itself, over the [local network](home.md#control-a-classic-robot). What is special about Classic
is in [Settings](#settings-of-a-classic-robot) and
[Schedules of a Classic robot](#schedules-of-a-classic-robot). Quiet times: Prime.

| I want to … | |
|---|---|
| read the settings | [Read the settings](#read-the-settings) |
| change one | [Change a setting](#change-a-setting) |
| choose one or two passes, and more suction | [Choose passes and suction](#choose-passes-and-suction) |
| change one of a Classic robot | [Settings of a Classic robot](#settings-of-a-classic-robot) |
| know what this robot can do | [Ask what a robot can do](#ask-what-a-robot-can-do) |
| read the cleaning schedule | [Read the schedule](#read-the-schedule) |
| turn a scheduled cleaning on or off | [Turn a schedule on or off](#turn-a-schedule-on-or-off) |
| know what a Classic robot can store | [Schedules of a Classic robot](#schedules-of-a-classic-robot) |
| give one another time, other days or rooms | [Change a schedule](#change-a-schedule) |
| add or delete one | [Add or delete a schedule](#add-or-delete-a-schedule) |
| set quiet times | [Set quiet times](#set-quiet-times) |
| find out why nothing changed | [When it goes wrong](#when-it-goes-wrong) |
| look up a key or a value | [Reference](#reference) |

The examples need a robot and a REST client:

```text
async with open_home(username, password, "DE") as home:
    robot = home.robot("Downstairs", PrimeRobot)  # the name from the app
    rest = home.account.prime_rest()
    blid = robot.blid
```

Complete programs: [`settings.py`](../../examples/settings.py),
[`schedules.py`](../../examples/schedules.py) and
[`do_not_disturb.py`](../../examples/do_not_disturb.py).

## Read the settings

```python
settings = await robot.get_current_settings()
print(settings.name, settings.child_lock, settings.audio_volume)
```

A setting the robot does not have is None. That is not the same as off, which
is False or 0.

## Change a setting

```python
before = (await robot.get_current_settings()).child_lock

if before is not None:
    settings = await robot.change_settings(child_lock=not before, wait=10)
    print("child lock:", settings.child_lock)
```

The names are those you read. Several settings can go into one call. A name that
cannot be changed raises `InvalidArgumentError`, and nothing is sent. So does a number that makes no
sense, such as a volume of 300; whether a robot takes one that does, only the robot says:
[Values](#values) has those of the app.

**With `wait` the call ends when the robot reports the new value**, and raises
`CommandError` when it did not within that many seconds. Without it the call ends when
the cloud took the change. A value the robot reports need not have an effect;
[the table](#settings) says what was seen to work.

`watch_current_settings()` has them as they are now, and again after each change, also
one in the app.

For a key that has no name here a Prime robot has `set_setting(key, value)`, with the key
on the wire. Some keys have a dot, such as `padWetness.padPlate`: send it as it is, it
is one key. Nothing is checked there.

## Choose passes and suction

On every robot:

```python
await robot.change_settings(passes="two", suction_mode="carpet")
```

| `passes` | The robot goes over the floor |
|---|---|
| `"auto"` | as often as it decides, more where it is dirty |
| `"one"`, `"two"` | once, twice |

| `suction_mode` | More suction |
|---|---|
| `"normal"` | never |
| `"carpet"` | on carpet |
| `"high"` | always |

They are the values of `Passes` and `SuctionMode` in `roombapy_prime.models`. Each goes out as two
keys, because a Classic robot drops one that comes alone. A Prime robot has `suction_power`, too:
`"low"`, `"medium"`, `"high"` or `"turbo"`. These are the settings for every cleaning; for a single one use
[`clean_rooms()`](commands.md#choose-how-to-clean).

## Settings of a Classic robot

The same calls, after [`use_local()`](home.md#control-a-classic-robot):

```python
from roombapy_prime import ClassicRobot

robot = home.robot("Upstairs", ClassicRobot)
settings = await robot.get_current_settings()

if settings.stop_when_bin_full:
    await robot.change_settings(stop_when_bin_full=False, wait=10)
```

- **A robot has only the settings that it reports.** One that it does not report is None, and
  raises `NotSupportedError` when you change it.
- **Use `wait`.** A Classic robot can drop a change without an answer, and only `wait`
  shows it.

Every name is in [the reference](#settings-for-classic).

## Ask what a robot can do

```python
from roombapy_prime.models import ClassicShadowState

answer = await robot.get_state()
state = ClassicShadowState.from_json(answer.payload["state"]["reported"])
if state.cap is not None:
    print("can clean a spot:", state.cap.d_spot)
    print("emptying at the dock, level:", state.cap.autoevac)
```

`cap` describes this one robot, not its series. 0 means that it cannot do it.
Many values are levels, not yes or no, so do not compare with 1 or True unless
[the table](#capabilities) says so. None means that the robot did not say.

`digi_cap` is a second, shorter list of the same kind, about features of the
app.

## Read the schedule

```python
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

for schedule in await robot.list_schedules():
    days = [DAYS[day] for day in schedule.weekdays]
    rooms = "whole house" if schedule.cleans_all else [room.name for room in schedule.rooms or []]
    print(schedule.name, schedule.enabled, days, schedule.start, rooms)
```

`weekdays` counts as Python does: 0 is Monday. `start` is a `datetime.time` on the
robot's clock. `name` is None for a Classic robot, which keeps no names.

`rooms` are entries as in `list_rooms()`, and `options` has for each of them a `CleaningOptions` with
its mode, passes and more. Both can go back into `clean_rooms()` or `change_schedule()`. `cleans_all`
is True for the whole house, and None when the library cannot read what it cleans: then `rooms` is
None, too, and `schedule.stored` has what was sent. The names of the rooms come from the account.
Without it, or while the cloud is down, a Classic robot's schedule has them with `name=None`.

The schedules of a Prime robot belong to its household. `rest.list_schedules()` has those of
all its robots, and `schedule.robot_id` says for which one each is. With several households on
the account, say which: `rest.list_schedules(household_id)`.
`await robot.get_household_id()` gives that of a robot, `rest.get_households()` lists
all.

**On the wire the week starts on Sunday**: in `schedule.stored` 0 is Sunday and 6 is
Saturday. `(weekday + 1) % 7` makes one of Python's number.

## Turn a schedule on or off

```python
for schedule in await robot.list_schedules():
    if 5 in schedule.weekdays:  # Saturday
        await robot.change_schedule(schedule, enabled=False)
```

Nothing else about the schedule changes. The cloud and a Classic robot take schedules only
together, and delete what is missing: the call reads them again and sends all of them back with
this one change. Changes through one home wait for each other. One that somebody makes in the
app at the same moment can be lost.

On Prime this is also the way to pause a schedule: `schedHold` does not do it there.

## Schedules of a Classic robot

The calls are the same, after [`use_local()`](home.md#control-a-classic-robot). A Classic robot
keeps its schedule itself, in one of two forms:

| | 600 and 900 series | i, s and j series |
|---|---|---|
| key on the wire | `cleanSchedule` | `cleanSchedule2` |
| holds | one time for each weekday | up to 21 entries: days, time, weekly or once, and what to clean |
| a schedule here | one day | one entry |
| one that is off | is not listed, and the robot does not say what it was | stays listed with `enabled` False |

- **`schedule.stored` is the entry as the robot has it.** What it cleans is in its `cmd`, on
  some robots (j7, j9, m6 and S9+) as JSON text in `cmdStr`; `schedule.rooms` reads both.
- **On the 600 and 900 series keep the schedule that you turn off.** With it you can turn the
  day on again at its old time; it is not in the list any more.
- **A schedule has no name and no lasting id.** `schedule_id` is made of its days and its
  time, such as `mon-wed-0755`. When somebody changed it in the app meanwhile, the call raises
  `InvalidArgumentError` and writes nothing.
- The call ends when the robot reports the change, and raises `CommandError` when it did not
  within ten seconds.
- **A schedule that you add can have several days**, also on the 600 and 900 series. There
  `list_schedules()` has each of its days as one afterwards.

**Tried:** Roomba+ writes both forms this way. These calls have run against simulated robots and
recorded states, not yet on a robot.

## Change a schedule

Other days, another time, another name or other rooms, together with `enabled` if you like:

```python
from datetime import time

hall = next(one for one in await robot.list_schedules() if one.name == "Hall")

hall = await robot.change_schedule(hall, start=time(10, 30))
print(hall.weekdays, hall.start)
```

What you do not give stays as it is, and so do all other schedules. The answer is the schedule
as it is now; take that one for the next change.

`rooms` is the whole new list, as in [`clean_rooms()`](commands.md#clean-rooms), and `ordered`
goes with it. A room that was in the schedule before is cleaned as before, mopping and passes
included, unless you give `options`; a new one as the robot is set. That holds for what the
schedule says about each room, the only form that was seen. Anything else in its command goes.

`options` alone cleans the rooms that it has in another way, one for all or one for each:

```python
from roombapy_prime.models import CleaningOptions

hall = await robot.change_schedule(hall, options=CleaningOptions(mode="mop", passes="two"))
```

A Classic robot has no names, so find it by its days and time there. A schedule of a Prime robot
that cleans once has a date: remove it and add another one.

For what has no argument here, a Prime robot's REST client has `edit_schedule()`. It gives your
function the schedule as the cloud has it now, and changes what differs in the answer:

```python
from dataclasses import replace

from roombapy_prime.models import ScheduleFrequency

await rest.edit_schedule(
    hall, lambda now: replace(now, frequency=ScheduleFrequency.MONTHLY))
```

The function is called while other changes of the schedules wait, so it only computes.

## Add or delete a schedule

This makes the robot clean at that time.

```python
from datetime import time

saturday = await robot.add_schedule([5], time(9, 30), rooms=["Hall"])
print(saturday.schedule_id)

await robot.remove_schedule(saturday)
```

`weekdays` counts from 0, Monday. The schedule runs every week on the robot's clock. `rooms`,
`ordered` and `options` are those of [`clean_rooms()`](commands.md#clean-rooms).

| | Prime | Classic i, s and j series | Classic 600 and 900 series |
|---|---|---|---|
| rooms | needed, of one map | yes; without them the whole house | no |
| `name` | yes, "Regular Schedule" without one | no | no |
| `enabled=False` | yes | yes | no: the robot forgets a day that is off |
| several on one day | yes | three hours apart, as the app has it | no |
| how many | not known | 21 | one for each day |

What the robot cannot keep raises `NotSupportedError`, and what has no place on it
`InvalidArgumentError`. Nothing is sent then. `rooms` and what goes with it exist only on a robot
with rooms (`SmartRobot`).

**Tried:** the form for Prime is one that the cloud took on a Y351020, in three rounds of create,
read and delete. There each room had its `params`; whether the cloud takes rooms without them is
not known. Roomba+ writes the forms for Classic. The calls themselves have run against
simulated robots, not yet on a robot. A Prime robot has not been seen to start by itself from a
schedule made this way; if yours does, [tell us](https://github.com/johnnyh1975/roombapy-prime/issues).

**With the REST client** there are the calls behind it, for what the robot's calls do not have,
such as a new one with another frequency: `create_schedules()`, `update_schedules()` and `delete_schedule()`.

- **Start from a schedule that exists**, `replace(known.stored, …)`. One with too few fields is
  answered with HTTP 500, which does not say which are missing.
- **One schedule per call.** With several, the server answers 200 and keeps only the last. The
  library logs a warning.
- **`remove_schedule()` deletes one**, `delete_schedule()` its whole group.
- **Two ids look alike.** Delete a group with `household_schedule_id`. The `schedule_id` inside has a
  suffix more, and deleting with it gives HTTP 500.
- **`update_schedules()` replaces the whole group.** Send every entry of it back; what is missing
  is deleted. What the library does not know in an entry (`options.unknown_fields`) is sent too.

## Set quiet times

```python
from datetime import time

await rest.set_quiet_times(time(22), time(7, 30))

quiet = await robot.get_quiet_times()
print(quiet.start, quiet.end)
```

**Nobody has set them successfully yet.** So `set_quiet_times()` is provisional and may change in a
minor release. The form comes from the app; the
only attempt sent both forms at once and was refused with HTTP 400. If it works
for you, [tell us](https://github.com/johnnyh1975/roombapy-prime/issues).

It applies to every robot of the household, every day. With several households on the account the call
takes the id of one, `await robot.get_household_id()`. For once, until a moment, there is `DNDEndsAt`
for `rest.set_dnd_settings()`; never send both forms.

## When it goes wrong

| What you see | Why | What to do |
|---|---|---|
| a setting is written, read back and does nothing | some keys are stored and used by nobody, `schedHold` for one | look at [the table](#settings) |
| the app shows "not set" for a value you wrote | the app has no name for that value; the robot keeps it | use a value the app offers for this model |
| a setting times out | another program uses the same connection, or the robot has no `rw-settings` | close other programs, see [connection.md](connection.md#several-robots-several-programs) |
| a level or an interval is not offered in the app | models differ in what they accept | [Values](#values), and the capability beside it |
| a schedule runs a day late or early | in `options` the week starts on Sunday | `(weekday + 1) % 7` |
| `NotSupportedError`, "reports no schedule" | this Classic robot sends neither of the two keys | the app; and [tell us the model](https://github.com/johnnyh1975/roombapy-prime/issues) |
| a schedule is gone after `update_schedules()` | only some entries of its group were sent | send all of them, or use `robot.change_schedule()` or `rest.edit_schedule()` |
| "The cloud took the schedule, and could not be read after it" | the connection failed between the two | look with `list_schedules()` before you add it again |
| "Only some days of the schedule … are still on" | somebody turned one day of several off, on a 600 or 900 | `list_schedules()`, and change each day |
| "Another cleaning is planned for …" | a Classic robot needs three hours between two cleanings of a day | another time or another day |
| `create_schedules()` or `delete_schedule()` gives HTTP 500 | too few fields; or `schedule_id` instead of `household_schedule_id` | [Add or delete a schedule](#add-or-delete-a-schedule) |
| the app still shows the old schedule | its page does not always refresh | read it again with `get_schedules()` |
| no schedules, but the app shows some | the answer has another shape | `get_schedules_raw()`, and report it |
| `get_household_id()` is None | no household lists this robot | look at `rest.get_households()` |

## Reference

*Seen* means: seen on a robot or in its recorded answers. *App* means: read
from iRobot's app and not seen on a robot.

### Settings

The attributes of `RobotSettings`. *Writing* says how far a write was
followed: *works* means the effect was seen, *stored* that the value came back,
*app* that the app writes this key and nobody has tried it here.
`change_settings()` takes the attributes with one of these, except `schedules_on_hold`. In brackets
stand the fields of 1.2, which are still there to read.

| Attribute | Key | Is | Known from | Writing |
|---|---|---|---|---|
| `child_lock` | `childLock` | child lock | seen | works: in the app, and the robot said so |
| `eco_charge` | `ecoCharge` | save energy while charging | seen | stored |
| `passes` (`no_auto_passes`, `two_pass`) | `noAutoPasses`, `twoPass` | [the passes](#choose-passes-and-suction) | seen | `noAutoPasses` stored; `twoPass` app |
| `suction_mode` (`carpet_boost`, `vac_high`) | `carpetBoost`, `vacHigh` | [more suction](#choose-passes-and-suction) | seen | `vacHigh` stored; `carpetBoost` app |
| `suction_power` (`suction_level`), `scrub`, `mop_wetness` (`pad_wetness`) | `suctionLevel`, `swScrub`, `padWetness` | as in [commands.md](commands.md#choose-how-to-clean); what a room says wins over them. `pad_wetness` has the numbers, as a `PadWetnessParam`, and can be written, too | seen | app; `padWetness.padPlate` only |
| `audio_volume` | `audio.volume` | volume in percent; read inside `audio` | seen | app |
| `bin_emptying`, `bin_emptying_square_feet` (`autoevac_freq`) | `autoevacFreq` | [when the dock empties the bin](#values) | seen | stored |
| `pad_washing` (`pad_wash_return`) | `pwReturn` | [when the pad is washed](#values) | seen | stored |
| `pad_washing_square_feet`, `pad_washing_minutes` (`pad_wash_area_interval`, `pad_wash_time_interval`) | `pwAreaInterval`, `pwTimeInterval` | the interval for `"by_area"` and `"by_time"` | seen | stored |
| `pad_washing_heat` (`pad_wash_heat`) | `pwHeat` | [heat for washing](#values) | app | app |
| `pad_drying_hours` (`pad_dry_duration`) | `padDryDur` | hours of drying | seen | stored |
| `pad_washing_allowed`, `pad_drying_allowed` (`pad_wash_allowed`, `pad_dry_allowed`) | `padWashAllowed`, `padDryAllowed` | washing and drying at the dock | seen | `padWashAllowed` stored |
| `schedules_on_hold` (`sched_hold`) | `schedHold` | hold the schedule | seen | stored, **no effect** |
| `evac_allowed` | `evacAllowed` | emptying at the dock | seen | the app does not write it |
| `languages` | `langs2` | [languages](#languages); `languages_raw` has it as sent | seen | `langs2.sLang` and others: app |
| `map_upload_allowed` | `mapUploadAllowed` | send maps to iRobot | seen | app |
| `name`, `timezone` | the same | name, which `robot.name` is then, too; time zone | seen | app |
| `country` | `country` | country | seen | not tried |
| `cloud_env`, `svc_deployment_id` | `cloudEnv`, `svcEndpoints.svcDeplId` | which part of iRobot's cloud: `prod`, `int-test`, `prod-cn`, `stage-cn` | seen: `prod` | do not |
| `stain_mode`, `boost_on_dirt`, `sanitize_next_mission` (`spray_mode`, `dry_debris_mode`, `sanitization_mode`) | `sprayMode`, `dryDMode`, `sanitizationMode` | [newer models](#values) | app 3.2.0 | app |
| `filter_pack` | `filterStatus` | filter life left in percent, last reset | app | |
| `precheck` | `precheck` | whether the robot could start now | app | |
| `cut_height` | `cutHeight` | cutting height in millimetres; for a mower | app | |
| `nsmip` | `nsmip` | not known | seen | |

The app also writes `detergent` and `odoaMode`, and neither has been seen in an answer of a Prime
robot. There is no attribute for `detergent`; `obstacle_avoidance` is [for Classic](#settings-for-classic).

### Settings for Classic

What `ClassicRobot.change_settings()` takes. *Works* means that Roomba+ writes it and
somebody saw the robot report it back, *written* that Roomba+ writes it.

| Attribute | Key | Is | Known from | Writing |
|---|---|---|---|---|
| `passes` | `noAutoPasses`, `twoPass` | [the passes](#choose-passes-and-suction); the robot takes the two keys only together | seen | works, on an i3 |
| `suction_mode` | `carpetBoost`, `vacHigh` | [the suction](#choose-passes-and-suction), only together, too; an i3 dropped each one alone | seen | written |
| `stop_when_bin_full` | `binPause` | a full bin ends the cleaning | seen | works, on an i3 |
| `clean_edges` | `openOnly`, the other way round | cleans the edges, too | seen | works, on an i3 |
| `child_lock`, `eco_charge` | `childLock`, `ecoCharge` | child lock, save energy on the dock | seen | written |
| `schedules_on_hold` | `schedHold` | no schedule starts a cleaning; the app does not show it | seen | written; the firmware asks for it before a scheduled start |
| `gentle_mode` | `gentle` on an i7, `gentleMode` on an S9+ | less suction and brush; the library writes the name this robot uses | seen | written |
| `lane_overlap` | `rankOverlap` | how far the lanes overlap: 15 seen on vacuums, 85 on a Braava; Roomba+ offers 25, 67 and 85 there | seen | written |
| `mop_wetness` (`pad_wetness`) | `padWetness` | `"damp"`, `"moderate"` or `"wet"` for both pads; None when they differ. `pad_wetness` has each by itself: `PadWetnessParam(disposable=, reusable=)` with 1 to 3, both go out. For a robot that reports only `padPlate` it takes `pad_plate=` | seen | written, but `padPlate` is not tried |
| `obstacle_avoidance` | `odoaMode` | avoiding things: `"auto"` 0, `"docks_only"` 1, `"off"` 2 | Roomba+ | written |
| `charge_light` | `chrgLrPtrn` | the light ring: `"docking_and_charging"` 0, `"docking"` 1, `"off"` 2 | seen | written |

### Values

What you read and write, and the number for it on the wire. A number that is not here reads as it
was sent.

| Attribute | Values | On the wire |
|---|---|---|
| `pad_washing` | `"every_room"`, `"by_time"`, `"by_area"` | `pwReturn`: 0, 1, 2 |
| | `"every_mission"`: before and after it; `"every_refill"`: also when filling up; `"every_refill_and_room"`: also between rooms | 100, 101, 102 |
| `pad_washing_square_feet` | 60, 80, 100, 150, 200 | `pwAreaInterval`: a tenth |
| `pad_washing_minutes` | 10, 15, 20, 25 | `pwTimeInterval`: the same |
| `pad_drying_hours` | 2, 3, 4, 5, 6 | `padDryDur`: the same |
| `pad_washing_heat` | `"off"`, `"normal"`, `"high"` | `pwHeat`: 0, 1, 2 |
| `bin_emptying` | `"every_mission"`, `"every_second_mission"`, `"every_third_mission"`, `"every_return"` to the dock | `autoevacFreq`: 0, 1, 2, 4 |
| `bin_emptying_square_feet` | 100, 150, 250, 300, 500; `bin_emptying` is `"by_area"` then | `autoevacFreq`: a tenth |
| `suction_power` | `"low"`, `"medium"`, `"high"`, `"turbo"` | `suctionLevel`: 1 to 4 |
| `stain_mode` | `"ignore"`, `"avoid"`, `"clean"` | `sprayMode`: 0, 1, 2 |
| `boost_on_dirt` | True: more suction on dirt | `dryDMode`: 1 |
| `sanitize_next_mission` | True: on for one mission, then off by itself | `sanitizationMode`: 1 |

The six of `pad_washing` replace each other. The interval counts only while the matching one is set.

**Not every model takes every value.** `cap.autoevac` decides for
`autoevacFreq`:

| `cap.autoevac` | Offers | Known from |
|---|---|---|
| 0 | nothing | app |
| 1 | 0, 1, 2 | seen on a G185020 |
| 2 | by area | seen on a W155020: 0, 15, 25 |
| 3 | also 4 | app |

The app narrows these for some series, by the first two characters of the
model:

| Model | `pwAreaInterval` | `pwTimeInterval` | `padDryDur` |
|---|---|---|---|
| G2 | 6, 8, 10 | | 2, 3, 4 |
| N2, R2 | 10, 15, 20 | | 2, 3, 4 |
| V1, Z1 | | 10, 15, 20 | 4, 5, 6 |

### Languages

`Langs2Status`: `s_lang` is the language in use, such as `en-US`; `d_langs`
holds those the robot offers, under `langs`. Both are texts, not the numbers
the app uses inside.

### Capabilities

`CapabilityFlags`, the object `cap` in the unnamed shadow. The attribute is
the key in snake case (`dSpot` is `d_spot`); exceptions are named.

| Attribute | Is | Known from |
|---|---|---|
| `d_spot` | cleaning a spot; decides it alone, not `digi_cap.digital_spot_clean` | seen |
| `autoevac` | [emptying at the dock](#values) | seen |
| `suction_lvl`, `carpet_boost`, `floor_type_detect` | levels of suction, carpet boost, floor detection | seen: 4, 3, 4 |
| `o_mode` | [modes](commands.md#choose-how-to-clean) as a sum of bits | seen: 550 |
| `scrub`, `pp_wet_lvl`, `mop_lift` | scrubbing, wetness, lifting pad | seen |
| `pw` | washing the pad | seen |
| `pose` | reports its position | seen |
| `maps`, `p2maps`, `map_max` | maps, and how many | seen |
| `p2maps_editv2_feats` | map edits, a sum of bits | seen: 3423 |
| `bin_full_detect`, `multi_pass`, `sched`, `dnd`, `matter`, `ota`, `lang` | what the name says; not checked | seen |
| `wifi_5ghz` | 5 GHz Wi-Fi, key `5ghz` | seen |
| `water_spray`, `dry_debris_mode`, `sanitize`, `seal_force` | 1 means the matching setting or parameter works; keys `waterSpray`, `dryDMode`, `sanitize`, `sealForce` | app 3.2.0 |
| `default_capabilities` | key `defCaps`, 1 "in use" | app 3.2.0 |
| all others | not known | seen |

`DigiCap`, the object `digiCap`. A robot sends only those it has:

| Attribute | Key | Known from |
|---|---|---|
| `app_ver`, `timeline` | `appVer`, `timeline` | seen |
| `cleaning_profiles` | `cleaningProfiles`; seen as 2, which the app ignores. Ask `rest.get_cleaning_profiles()` | seen |
| `dirt_detective_automation`, `rendering_3d_maps` | `ddAutomation`, `perspective3DMap` | seen |
| `clean_while_away`, `cleaning_time_estimates`, `digital_spot_clean`, `furniture`, `keep_out_zone_recommendations`, `smart_clean`, `matter` | `cwia`, `cte`, `digiSpot`, `petFurniture`, `kozRecommendations`, `smartClean`, `matter` | app |
| `sanitize_tabs` | `sanitizeTabs` | app 3.2.0 |

### Fields of a schedule

`ScheduleOptions`:

| Attribute | Key | Is | Known from |
|---|---|---|---|
| `asset_id` | `robot_id` | the robot | seen |
| `name`, `enabled` | the same | name; on or off | seen |
| `frequency` | `frequency` | `WEEKLY`, `BI_WEEKLY`, `MONTHLY`, `ONCE` | seen |
| `start`, `end` | the same | `day` (a list, 0 is Sunday), `hour`, `min` | seen |
| `commands`, `end_commands` | the same, each inside `{"command": …}` | what to do, as in [commands.md](commands.md); kept as sent | seen |
| `created_time`, `deleted`, `force_cloud` | the same | | seen |
| `after`, `until`, `append`, `exclude`, `reminder` | the same | first and last day, exceptions, reminder; no longer in app 3.0.0 | app |
| `unknown_fields` | everything else | sent back unchanged, for example `is_smart_clean_fav` | seen |

`Schedule`, from `list_schedules()`, has the first ones with Python's weekdays and times,
and all of them as `stored`. `HouseholdSchedule` is one entry as it is sent:
`schedule_id` and `options`. App 3.0.0 has
the id inside `options`; both places are read.

### Fields of quiet times

`QuietTimes`, from `robot.get_quiet_times()`, has `start` and `end` as a `datetime.time`, both None
when no time is set, and the rest as `stored`. That is a `DNDStatusResponse`, as from
`rest.get_dnd_settings()`, all known from the app; the accounts that were read had none set:

| Attribute | Key | Is |
|---|---|---|
| `daily_start`, `daily_end` | `dailyStart`, `dailyEnd` | minutes since midnight: 22:00 is 1320 |
| `start`, `end` | the same two | as a `datetime.time` |
| `ends_at` | `endsAt` | a moment, probably in milliseconds since 1970 |
| `status` | `status` | not known |

### Automations

"When I leave, start cleaning": rules with a place or another service, such as
August, Ecobee, Leviton, MyQ or Wyze. They are not schedules.

`rest.get_automations_raw()` asks for them, on both REST clients.
`models.parse_automations()` and `Automation` read the keys the app knows.
**Only an empty list has been seen**, from accounts without such rules, so what a
rule looks like is known from the app only.

### Addresses

| What | Address |
|---|---|
| settings (MQTT) | shadow `rw-settings`, written as `{"state": {"desired": {key: value}}}` |
| households | `GET /v1/user/households` |
| schedules | `GET`, `POST /v1/households/{household}/settings/schedule` |
| one group | `PUT`, `DELETE …/settings/schedule/{household_schedule_id}` |
| quiet times | `GET`, `PUT /v1/households/{household}/settings/dnd` |
| automations | `GET /v1/user/automations` |

A new schedule is sent as `{"schedules": [{"options": {…}}]}`, without
`schedule_id`; a changed one as
`{"schedules": [{"schedule_id": …, "options": {…}}]}`.

## Where this comes from

For contributors: what the statements above rest on, and what was already
tried.

- **One key, one value** is how app 3.0.0 writes: `updateSetting(keyPath,
  value, assetId)`, with a list of 24 keys, and three more in
  3.2.0 (`writable_settings` in `vendor_reference.json`). `padWetness.padPlate` and
  `langs2.sLang`, `.uLangs`, `.dLangs`, `.aSlots`, `.sVer` are in it with their
  dots. `audio` and `evacAllowed` are not.
- **Written and read back** on an N185240: `padDryDur`, `pwAreaInterval`,
  `autoevacFreq`, `padWashAllowed`, `pwReturn`, `pwTimeInterval`; before that
  `childLock`, `ecoCharge`, `noAutoPasses`, `vacHigh`, `schedHold`. It held
  `pwAreaInterval` 8, which its app shows as "not set".
- **`schedHold` on Prime**: the app kept the schedule active. In the firmware
  the key appears once, in the table of known keys; nothing reads it. The
  unnamed shadow has a `schedHold` of its own, which stayed False. On Classic
  robots the firmware does use it.
- **Values** are read from the lists in app 3.0.0 (`ReturnByMode`,
  `ReturnByArea`, `ReturnByTime`, `DryDurType`, `HeatType`, `ClearFreqType`,
  `CapAutoEvac`, `getListBySKU`). A G185020 with `pwReturn` 2 and
  `pwAreaInterval` 10 fits them. Lists per series from app 2.2.4 are out of
  date.
- **What allows `pwHeat`** is not known. The library's users offer it by the
  washing level of the dock, which is a guess from the names there.
- **What allows the three newer settings** is read from their names, too; in
  the app they stand next to the capabilities. No robot has sent any of them.
- **`cap.d_spot`**: a W155020 with `dSpot` 1 and no `digiSpot` cleaned a spot
  from the app.
- **Schedules**: sending one back unchanged and turning one off worked;
  creating and deleting worked on a Combo. HTTP 500 came back for a missing
  `options` object, for a schedule with only `name` and `enabled`, and for the
  id with the suffix (such as `…_s_K452`).
- **Quiet times** have two forms in app 2.2.4 that exclude each other. App
  3.0.0 has neither as a class. Minutes since midnight are read from its check
  for overlapping times, not from the code that sends them.
- **`echo`** in the shadow `rw-constatus` can be written and does not make the
  robot sound. `send_simple_command("find")` does.
- **Automations**: the address stands in the app's library with no code that
  reads it. The server answers it, with `[]` on the accounts that were read.
