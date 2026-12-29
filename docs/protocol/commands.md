# Commands, rooms and zones

What a robot does with a command, and what it needs in it. The calls are
[`send_simple_command()`](../API_REFERENCE.md) for the whole house and for
start, stop and dock, and `send_routine_command_via_cmd_topic()` for rooms
and zones. The markers are those of
[API_REFERENCE.md](../API_REFERENCE.md).

## The way a command takes

- **Commands go to `{prefix}/things/{blid}/cmd`**, not through the device
  shadow. 🟢 confirmed live. A command written to the shadow gets no answer
  at all, not even a rejection. Source: tests on several robots, the topic
  in the app's native library.
- **A simple command is `{"command", "time", "initiator"}`**, `time` in Unix
  seconds. A room command has the same keys and more. 🟢 confirmed live.
- **The broker's confirmation (PUBACK) says that the command was delivered,
  not that the robot did it.** There is no answer topic for commands. No
  rejection is no proof either: a command that never arrived is not rejected
  by the robot. 🟢 confirmed live.
- **`{prefix}/things/{blid}/rejected/report`** is where a rejection would
  arrive. 🟡 The topic is in the app's native library; no message on it has
  been recorded, so its content is unknown.
- **`{"do": "get", "args": ["pose"], "id": 1}`**, a request form of an older
  protocol, is in the app's native library. 🔴 Sent to the command topic it
  brought no recognisable answer. It is not needed for the position: robots
  send that on their own during a mission.

## Simple commands

- **`start`, `stop`, `pause`, `resume`, `dock` and `find` work.** 🟢
  confirmed live. `find` makes the robot chime without moving; the REST
  call and the shadow write that look like they do the same have no effect.
- **All command names are lowercase**, several words included: `washpad`,
  `stopevac`, `flrefill`, `point_clean`, `start_dnd`. 🟢 Source: the function
  of the app that builds the command (3.0.0). The camelCase names in the app
  are names of constants and are never sent.
- **`reset` restarts the robot.** It is offline for about a minute. 🟢 from
  the app 3.0.0 and 1.6.0; not sent from here.
- **`start_dnd` and `stop_dnd` switch Do Not Disturb on and off at once** and
  carry no times. The times are set with
  `PUT /v1/households/{id}/settings/dnd`. 🟢 from the app; not sent from
  here.
- **A simple `start` carries no cleaning settings.** The app sends the
  account's current settings with its start button; a robot started here uses
  its own. A robot may therefore clean with a different suction than when it
  is started from the app. 🟢 from the app; the effect was not measured.

## Rooms and zones

This form cleaned only the named room, confirmed live on two Combo 105
(Y311240 and G284020):

```python
RoutineCommand(
    command_type=MissionCommandType.START,
    asset_id=robot.blid,
    map_id="<active p2map_id>",
    regions=[Region(region_id="11", region_type=RegionType.RID,
                    params=CommandParams(operating_mode=2))],
)
```

On the G284020 the area proves it: 234 sq ft, against 644 in each of two
runs of the whole house.

- **A non-empty `regions` list limits the command to those rooms. Without it
  the robot cleans the whole house.** `command_type` does not limit
  anything. 🟢 from the app, which leaves the key out when the list is
  missing or empty. `to_json()` does the same.
- **`map_id` is required.** `CLEAN` without a map cleaned the whole house
  although a room was asked for, with a normal PUBACK. confirmed live.
- **The room's key is `region_id`.** With `id` the robot does nothing.
  confirmed live.
- **`initiator` is required, its value is not checked.** Without it the
  command is confirmed and ignored; `localApp` and `rmtApp` work alike.
  confirmed live for room commands. A stored favorite does not carry it, the
  app adds it when sending. The library sends `localApp`, so that the app's
  activity log does not name the iRobot app for a start that came from
  elsewhere.
- **A map version is not required**, and an old one does no harm: a robot
  changes the version several times a minute while it cleans. confirmed live.
- **`select_all` (`clean_all`) has no effect**, with `regions` left out or
  empty. confirmed live. For the whole house send
  `send_simple_command("start")`. The search for another form in the app and
  in firmware 3.8.126 found none.
- **`robot_id` and `select_all` are not in the app's command model.** They
  are still sent, because the confirmed commands contained them. Leaving
  them out has not been tried.
- **Some robots need the older map keys** `pmap_id` and `user_pmapv_id`
  beside the new ones; the app decides that per device. 🟡 Which devices is
  not known. `to_json(legacy_map_keys=True)` writes both.
- **`ordered: 1` cleans the rooms in the listed order**, 0 leaves the order
  to the robot. 🟡 known from Classic robots.
- **`region_name` is where a zone's name is.** The robot repeats it in the
  mission timeline; the map has no name for a zone. 🟢 from the app 3.0.0.
  The purpose of the second new key,
  `region_type`, is unknown.
- **A favorite is sent with its complete commands**, not with its
  `favorite_id` alone. 🟢 from the app.

### Region types

| Value | Is | Known from |
|---|---|---|
| `rid` | a room of the map | recorded missions |
| `zid` | a zone of the map | recorded missions |
| `tid` | a temporary zone, for example around a piece of furniture | the app; never sent from here |

A temporary zone takes an id from 160 to 199 and needs a `CommandPolygon`
with the same id, whose metadata names the piece of furniture. The word
"furniture" in the app is part of an internal key, not a region type.

Firmware 0.7.12 of the Classic j9 also knows `wid` and `tag`, and does not
list `tid`. The Prime app sends neither of the two, so `RegionType` leaves
them out. Source:
[vendor_schemas_ruby_0_7_12.json](../internal/vendor_schemas_ruby_0_7_12.json).

## When a correct command does nothing

A robot can ignore every command although all are delivered. A Y351020 did
so for 61 hours: after a mission with error 48 its state was stuck at
`phase: "run"`. Only switching the robot off and on again helped; the iRobot
app could not end that mission either. confirmed live.

The sign: `cleanMissionStatus.phase` is `run` for longer than a mission
takes, while `batPct` rises. A robot does not charge and clean at once.

## Cleaning parameters

`CommandParams` holds them, for the whole mission or for one region. Where
nothing else is said, the source is the app (3.0.0 or later).

- **The wire names come from the app's serializer**, not from its property
  names. The server drops an unknown key without an error, so a wrong name
  makes a setting disappear silently.
- **`noAutoPasses` and `noPP` are two different settings.** The first is
  missing in the app's serializer and was seen in a recorded schedule.
- **`swScrub`** is the key of `scrub`, seen in recorded missions.
- **`suctionLevel`**: 1 low, 2 medium, 3 high, 4 turbo. 0 marks an error; it
  does not mean "automatic".
- **`carpetBoost`** is a yes/no. The robot itself raises suction while it is
  on carpet. The app's three-way setting (`CarpetBoostSettings`) is unused.
- **`edgeOnly`, `quiet`, `heatedWater`, `sealForce`, `spray`** are 0 or 1.
  `quiet` exists only for the whole mission. `sealForce` and `spray` came
  with app 3.2.0; `cap.sealForce` and `cap.waterSpray` say whether a robot
  has them. `sealForce` is not among the robot's settings, only here.
- **`routine_modified` is calculated by the app**: whether the command
  differs from the favorite it comes from, in the number, the order or the
  settings of its regions. Sending a favorite's command unchanged avoids the
  question.
- **`routine_type`** is sent as a word (`REPLAY`, `CLEAN_ALL`). The app also
  numbers the same six types internally; the numbers are not sent.
  `FIRST_RUN` and `CLEAN_DIRTY` have not been seen in a recording.
- **`schedHold`**: the app never sets it in a command.
- Not known: what `noKOZ`, `odoaMode`, `rankOverlap` and `gentleMode` do.

### Operating mode

The same name stands for three things. Recorded from robots: the commands 2,
32 and 512, the states 2, 4 and 6, and 550. The command 4 is from the app.
The app also checks for 1024, which has no name there.

| Where | Means | Values |
|---|---|---|
| in a command, `operatingMode` | the job asked for | 2 vacuum, 4 mop, 32 both at once, 512 vacuum, then mop |
| `cleanMissionStatus.operatingMode` | what the robot is doing now | 2 vacuuming, 4 mopping, 6 both |
| `cap.oMode` | the modes the robot has, added up | 550 = 2 + 4 + 32 + 512 |

The app sends 6 for "both at once"; robots accept 32 as well and answer with
status 6. A job "vacuum, then mop" (512) reports 4 in its second half. A
docked robot reports 2, so read the status only together with `phase`.

### Pad wetness

`padWetness` has one level per kind of pad: `disposable`, `reusable` and
`padPlate`. The scales differ:

| | 0 | 1 | 2 | 3 |
|---|---|---|---|---|
| `disposable`, `reusable` | damp | moderate | wet | invalid |
| `padPlate` | invalid | damp | moderate | wet |

- `{"disposable": 3, "reusable": 1, "padPlate": 1}` was recorded on a Combo
  (G185020) with a pad plate: damp, and no disposable pad.
- The app changes one level and sends all three back.
- `ppWetLvl` is the number of levels the robot offers. 🟡 Two Combo robots
  sent 3 and 0, so 0 means no choice, not "cannot mop".
- A room command can carry a level of its own, so a control for the robot's
  setting alone can show a value that the command does not use. In a
  recording the setting was 3 and all four regions had 2.
- Not known: how the ten pad categories of the app belong to the three keys.

## Pads

- **`detectedPad` says what is fitted.** On a Combo 405 it is `padPlate`:
  the plate without a pad. The values of `PadCategory` come from the app.
- **Classic robots use other words** (`reusable`, `wet`) that are not in
  `PadCategory`.
- **`MopInstallDetails`** says how many of the two pads are mounted. No
  field that carries it has been found.

## Why a robot refuses to start

`cleanMissionStatus.notReady` and `condNotReady` say why.
`RobotReadinessState` names the reasons that are known; there are 80 in the
app.

- **The numbers in `RobotReadinessState` are positions in the app's list.** A
  Classic robot sends a value above 10 raised by 3: position 22 (map version
  does not match) is 25 on the wire.
- **Which form Prime sends is not known.** One recording has 234, and the
  app's error list has 231, 251 and 284. They fit neither.
