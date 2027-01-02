# Missions: history, timeline and status

How to find out what a robot did, which rooms it cleaned, why it stopped and
what it is doing now.

**Applies to:** the history: Prime and Classic robots, with the differences
named below. The live timeline and the status: Prime robots; a Classic robot
reports its status on the local network
([roombapy](https://github.com/pschmitt/roombapy)).

| I want to … | |
|---|---|
| read the last missions of a Prime robot | [Read the history](#read-the-history) |
| read the last missions of a Classic robot | [Classic robots](#read-the-history-of-a-classic-robot) |
| know whether a mission finished | [Did it finish?](#did-it-finish) |
| know which rooms were cleaned | [Rooms of a mission](#rooms-of-a-mission) |
| follow a mission while it runs | [Follow it live](#follow-it-live) |
| find out why a value is missing or odd | [When it goes wrong](#when-it-goes-wrong) |
| look up a value | [Reference](#reference) |

`account`, `rest` and `robot` come from the
[start of commands.md](commands.md); reading the history needs no connected
robot. A complete program is
[`examples/favorites_and_history.py`](../../examples/favorites_and_history.py).

## Read the history

```python
missions = await rest.list_missions(blid, limit=10)
for mission in missions:
    print(mission.started_at, mission.result, mission.duration_minutes, "min",
          mission.square_feet_covered, "sq ft")
```

`started_at` and `ended_at` are times in UTC; `.astimezone()` makes them local. With `before=missions[-1].started_at` you
get older ones. Missions cancelled right after the start are left out, as in
the app, unless a schedule started them; `include_cancelled=True` asks for them
too. The list as iRobot sends it is `get_mission_history()`;
`parse_mission_history()` turns it into the same objects.

## Read the history of a Classic robot

```python
classic = home.account.classic_rest()
missions = await classic.list_missions(blid, limit=10)
older = await classic.list_missions(blid, limit=10, before=missions[-1].started_at)
```

The call, its arguments and the objects are the same as for Prime. Without `limit` you get all
recent missions. Of the untyped calls, `get_mission_history_page()` goes back in
time; in `get_mission_history()` the server ignores `count` and `before`. Treat an error on a later page as "no more missions".

## Did it finish?

```python
from roombapy_prime.models import MissionResult

mission = missions[0]
finished = mission.result is MissionResult.COMPLETED
stopped_by_user = mission.result is MissionResult.CANCELLED_BY_USER
errors = [event.error.value for event in mission.timeline if event.error]
```

`result` says how it ended, None for an ending the library does not know.
`done_code` and `done_raw` have what was sent. `error_code` is the error that ended the mission, and
`error_text` [iRobot's text](error-texts.md#show-the-text-of-a-state) for it. It is None when there was
none, and on some missions that got stuck, too: the errors are in the timeline. All values:
[below](#how-a-mission-ended).

## Rooms of a mission

```python
from roombapy_prime.models import RoomStatus

events = sorted(mission.timeline, key=lambda event: event.start_time or 0)
visits = [event.room for event in events if event.room]
cleaned = {
    (room.map_id, room.room_id) for room in visits
    if room.status in (RoomStatus.FINISHED, RoomStatus.FINISHED_WITH_MORE_PASSES)
}
names = [room.name for room in await robot.list_rooms() if (room.map_id, room.room_id) in cleaned]
```

Sort first: the newest event usually comes first, and not strictly. A room can
appear several times, once for each pass or visit. An id counts only within its map, so compare both.

## Follow it live

```python
async for report in robot.watch_mission():
    now = report.event[0].event_type if report.event else None
    print(now, "after", len(report.fin_events), "earlier events")
    if now == "fin":
        break
```

`event` holds the current event. `fin_events` holds everything before it and
is sent in full with every message. The robot reports when something changes;
`await robot.request_mission_timeline()` asks for a report now. A robot answers
during a mission. An idle one took the request and sent nothing within 35 seconds.

**When it gets stuck**, `phase` is `stuck`, `cycle` stays `clean` and `error` has the
number. In the timeline an `error` and a `pause` are open until it goes on. The number can
change meanwhile: a robot that was stuck with error 2 showed error 1 and `not_ready` 22 each
time it was lifted, and 2 again on the floor. So show the newest number, and do not take a
change for a second fault. After `resume` the error is 0 in the same second and the mission
goes on in the same room. Its history says `completed`, and `minutes_paused` 0.

For the state at one moment read `ro-currentstate`, as in
[status.md](status.md#read-battery-and-state).

## When it goes wrong

| What you see | Why | What to do |
|---|---|---|
| every attribute is missing | the untyped list was used | `list_missions()` |
| `mission_id` is None | some Combo robots leave it out (seen on p25 firmware 10.7.1) | `mission.raw["timeline"]["mission_id"]` has it |
| the minutes do not add up | time for washing pads, emptying the bin and driving is not in `minutes_running`; it can be far shorter than `duration_minutes` | show `duration_minutes` as the length of the mission |
| a mission of 0 minutes with an area | only the bin was emptied: `command.command` is `evac`, and a Roomba Mini repeats the area of the mission before | leave it out of statistics |
| a room of 10 sq ft that cleaned 129 | `area` is not reliable as the size of a room; a Roomba Mini sends 10 for all | use `total_area` for what was cleaned |
| a room with an area of millions | seen once on a cancelled visit | ignore a `total_area` far above the mission's own area |
| `total_area` and `status` are None | the visit was still open when the robot reported it | not an error |
| `number_of_dirt_detects` is None | Prime robots do not send it; Classic robots do | show "unknown", not 0 |
| a room has no `total_area` on a Classic robot | it sends `pass_area` instead | add up `pass_area` of the room's visits |
| the same room id means two rooms | ids only count within one map | compare `room.map_id`, or `mission.maps` |
| a mission is missing, or the history is empty | it was cancelled right after the start, or no mission is recent enough | `list_missions(blid, include_cancelled=True)` |

## Reference

*Seen* means: seen on a robot or in its recorded answers. *App* means: read
from iRobot's app and not seen on a robot.

### Fields of a mission

| Attribute | Key | Is | Known from |
|---|---|---|---|
| `mission_id` | `missionId` | id; its first 10 characters hold the start time (ULID) | seen |
| `mission_number` | `nMssn` | the robot's own counter | seen |
| `start_time`, `timestamp` | `startTime`, `timestamp` | start and end, seconds since 1970; `started_at` and `ended_at` are the same as a `datetime` in UTC | seen |
| `duration_minutes` (`duration_m`) | `durationM` | minutes from start to end | seen |
| `minutes_running`, `minutes_paused`, `minutes_charging` | `runM`, `pauseM`, `chrgM` | minutes cleaning, paused, charging | seen |
| `minutes_done` | `doneM` | always 0 so far | seen |
| `square_feet_covered`, `square_metres_covered` | `sqft` | cleaned area; the robots count in square feet | seen |
| `o_mode_stats` | `oModeStats` | minutes and area per mode, `vac` or `vacmop`; the area was 0 on Combo robots | seen on Prime |
| `number_of_evacuations` | `evacs` | how often the bin was emptied | seen |
| `docked_at_start`, `ended_on_dock` | `dockedAtStart`, `eDock` | on the dock at the start and at the end, True or False | seen |
| `command` | `cmd` | the command it was started with | seen |
| `timeline` | `timeline.finEvents` | [events](#timeline-events) | seen |
| `error_code`, `end_error_code` | `pauseId` | number of the error that ended the mission; for none the first is None and the second 0 | 0 seen on both; errors on Classic |
| `number_of_recharges` | `chrgs` | how often it charged and went on | seen |
| `initiator` | `initiator` | [who started it](#who-started-it); None when the robot did not say (it sends `none`) | seen |
| `wifi_bars_percent` | `wlBars` | share of time for each number of bars, 4 to 0, in percent; on very short missions they do not add up to 100. Sent as a list, strongest first | seen |
| `wifi_channel` | `wifiChannel` | Wi-Fi channel; None for the 0 that Prime robots always send | seen |
| `maps` | `p2maps`; on Classic `pmaps_info`, `pmaps` | the maps it ran on, each with its version; often empty on Prime | seen |
| `odoa_features` | `odoaFeats` | objects seen by a Classic camera robot | app |
| `coverage_strategy`, `rank_overlap`, `pad_category` | `covStrat`, `rankOverlap`, `padCategory` | no meaning known; Classic sends `rankOverlap` as a number | app |

Only in `raw`: `softwareVer`, `startEndWlBars` (bars at the start and the end),
`p2maps_robot` and `pmaps_robot` (the robot's own map versions).

### How a mission ended

| `result` | `done` | Means | Known from |
|---|---|---|---|
| `COMPLETED` | `ok` | finished | seen |
| | `dndEnd`, `returnHomeEnd`, `timeboxEnd`, `busy` | the app counts them as finished | app |
| `CANCELLED_BY_USER` | any, with `usrEnd` in `done_raw` | the user ended it | seen |
| `CANCELLED` | `cncl` | cancelled | seen |
| | `usrSlp`, `plcDoc`, `usrSpt`, `batcncl` | the app counts them as cancelled | app |
| `STUCK` | `stuck` | got stuck | seen |
| `STOPPED_EARLY` | `inc` | stopped before it was finished | seen |
| `BIN_FULL` | `full` | the bin was full | seen on Classic |
| `BATTERY_EMPTY` | `bat` | the battery was empty | seen on Classic |
| `NOT_STARTED` | `schErr` | could not start as scheduled | seen on Classic |

Leave `supported_done_codes` out, or send `dndEnd,returnHomeEnd` as the apps
do: it tells the server which newer codes the caller knows.

### Who started it

`initiator` of the mission and of its `command`: `localApp` and `rmtApp` are apps (Roomba+ sends the
first), `schedule` and `cloud` a schedule, `manual` the button on the robot.
`Initiator` lists 26 values, among them `alexa`, `google`, `siri`, `matter`
and `dockBtn`; most are known from the app only.

### Timeline events

`event_type` says which attribute is set. An event without an attribute only
has its time. `started_at` is when it began, `ended_at` when it ended, as a `datetime` in UTC
(`start_time` and `end_time` in seconds since 1970); an open event has no end. Events can overlap.

| `event_type` | Attribute | Is | Known from |
|---|---|---|---|
| `start`, `fin` | | begin and end of the mission; `fin` only in `event` | seen |
| `travel` | `travel` | drives to a room, a zone or the dock | seen |
| `room`, `zone` | `room`, `zone` | cleans there | seen |
| `reloc` | `relocalizing` | finds its position | seen |
| `disc`, `traversal` | `discovery`, `traversal` | drives through a room | seen |
| `cmd` | `command` | a command during the mission: pause, resume, skip, dock | seen |
| `pause` | | paused; also what a `stop` command causes | seen |
| `charge` | | charges | seen |
| `evac` | `evac` | empties the bin | seen |
| `padWash` | `pad_wash` | washes the pads | seen |
| `error` | `error` | `value` is the number of the error | seen |
| `kidnap`, `oClean` | | picked up; cleans without rooms | seen |
| `plan` | `plan` | the rooms it is going to clean, in `upcoming` | seen on Classic |
| `tentativeLoc` | `tentative_location` | is not sure yet where it is | seen on Classic |
| `refill` | `refill` | takes water from the dock | seen |
| `poly`, `subRoom`, `padDry`, `wetOut`, `waypoint`, `panorama`, `liveView` | the same name in Python's style; `poly` is `polygon` | | app |

`future_events` of a live report would hold what the robot still plans. No
robot has sent it.

### Status of a room or zone

`RoomStatus` names the numbers, for zones too.

| Number | Means | Known from |
|---|---|---|
| 0 | finished | seen |
| 1 | this pass is finished, another follows | seen |
| 2 | partly cleaned | app |
| 3 | partly cleaned, skipped | seen on Classic |
| 4 | the robot was picked up | app |
| 5 | the user ended it | seen |
| 6 | the robot gave up; also a room still open at the end | seen |
| 7 | skipped | seen |
| 8 | skipped, comes back later | app |

`pass_count` counts from 0 or 1, depending on the robot. `coverage`,
`pass_area` and `con_passes` were not in any recording of a Prime robot. A
Braava jet m6 sends `pass_area`, the area of this visit, and no `total_area`.

### Why it drives somewhere

`travel.reason` is only sent for drives to the dock. `TravelReason` has all
names. **A drive to the dock is not the end of a mission.**

| Number | Means | Known from |
|---|---|---|
| 0 | charges and continues | seen |
| 1 | mission ended | seen |
| 2 | empties the bin; a Roomba Mini also sends it at the normal end | seen |
| 6 | the user ended it | seen |
| 11 | a stop at the dock, then it continues: washes the pads, or empties the bin and takes water | seen |
| others | `TravelReason` | app |

`travel.status`: 0 arrived, 1 failed (both seen); 2 to 4 are known from the
app (`TravelStatus`).

### Pads and bin

`pad_wash.pad_wash_state` and `evac.state` are numbers of `DockState`: 601 is
"washed", 600 and 300 are "unknown" and still come from normal runs.
`pad_wash.reason` was always 0, although the app knows three reasons
(`PadWashReason`). The amount of water was always 0.

### Status now

`state.mission`, from `cleanMissionStatus` in `ro-currentstate`. `activity` is the same as
`state.activity`:

| `activity` | `phase` | Means | Known from |
|---|---|---|---|
| `cleaning` | `run`, `room`, `zone` | cleans | seen |
| `paused` | `stop` while a mission is open; `pause` | paused | seen |
| `stopped` | `stop` otherwise | stands still without a mission | seen |
| `docked` | `charge`; also `hmUsrDock`, `hmPostMsn`, `hmMidMsn` while `cycle` is `none` | on the dock, charging or full | seen |
| `recharging` | `charge` while a mission is open | on the dock in the middle of a mission, which goes on afterwards | seen |
| `emptying_bin`, `washing_pad`, `refilling_tank` | `evac`, `padWash`, `refill` | at the dock | seen |
| `drying_pad` | `padDry` | at the dock | app |
| `returning` | `hmUsrDock`, `hmPostMsn` otherwise | drives home: sent by the user, or done | seen |
| `returning` | `hmMidMsn` otherwise | drives home to continue later | seen on Classic |
| `stuck` | `stuck` | stuck | seen |
| None | any other | look at `phase` | |

A mission is open while `cycle` is `clean`, `quick` or `spot`. `clean` is what nearly all
recordings have; a Roomba 980 (2.4.17) said `quick` for a whole mission that was started locally,
its pause included. `spot` is not seen yet.

`cycle` has the last word, because Roomba+ saw the phase alone mislead on Prime robots: one
that charged during its mission looked docked, and another looked as if it drove home while
it stood on its dock.

| Attribute | Is |
|---|---|
| `started_at` | when the mission started, a `datetime` in UTC; None without a mission |
| `square_feet_covered`, `square_metres_covered` | cleaned so far |
| `mission_number` | the robot's own counter |
| `error_code`, `error_text` | the number, and iRobot's text for it; None when iRobot has none |
| `not_ready`, `cond_not_ready` | [why it refuses to start](commands.md#why-a-robot-refuses-to-start) |
| `mode` (`operating_mode`) | `"vacuum"`, `"mop"` or `"vacuum_and_mop"`; [look at `activity` first](commands.md#operating-mode-in-answers) |
| `pause_ends_at`, `continues_at` (`expire_time`, `recharge_time`) | when a pause ends, when it continues after charging; a `datetime` in UTC or None. Seen on Classic, not on Prime |
| `mission_minutes`, `expire_minutes`, `recharge_minutes` | the same as minutes; always 0 on Classic, not seen on Prime |

The app shows an error differently for each task, for example washing or
emptying. `FaultScene.scene_for(command, cycle, phase)` names the task for the
five tasks of the dock.

### Topics

| Topic | For | Known from |
|---|---|---|
| `{prefix}/things/{blid}/mission/timeline/report` | the live timeline | seen |
| `{prefix}/things/{blid}/mission/timeline/request` | asks for a report; the answer carries the same `timelineRequestId` | seen: answered during a mission, not by an idle robot |

## Where this comes from

For contributors: what the statements above rest on, and what was already
tried.

- **Prime**: 32 missions of a Roomba Mini (firmware ss-mini 2.9.4), two Combo
  robots (p25-415 and p25-515, 10.7.1) and one more robot (p25-705, 9.3.6),
  recorded by users of Roomba+
  ([its recordings](https://github.com/johnnyh1975/ha_roomba_plus/tree/main/tests/fixtures/recordings)).
  The live timeline: a capture of a running Combo mission.
- **Errors and room status 6**: 49 missions of a Y351020. `error_code` was
  empty on all of them, although 16 ended `stuck`; the timelines held 111
  errors, 93 of them 48.
- **`stuck` and `inc` on Prime**: 32 missions of a 405 Combo, 14 and 6 of them.
- **Getting stuck on Prime, and `refill`**: one mission of a 775 Combo (p25-775, 10.4.2) with
  something caught in its brushes, recorded by its owner on 2027-01-01. That error 1 with
  `not_ready` 22 means lifted is concluded: a `kidnap` event began and ended with it, twice.
- **Classic**: an i3+ ([recording](../../roombapy_prime/tests/fixtures/classic_missionhistory_i3plus.json)),
  and paging measured on a Roomba 980 and an i7: 10 asked, 10 returned, the
  next page only older ones. Page sizes other than 10 were not measured.
- **Rooms on Classic**: one mission of a Braava jet m6 with two rooms
  ([recording](https://github.com/johnnyh1975/ha_roomba_plus/blob/main/tests/fixtures/roomba_plus_export_braava_m6.json)).
  Its events name the map `pmapId`, `pmapvId`, `confPmapId` and `confPmapvId`;
  firmware ruby-0.7.12 has the same names. It named two maps in `pmaps_info`,
  the one it cleaned first.
- **Order of `wlBars`**: compared with `startEndWlBars` in 42 missions of both
  kinds. A robot with `[1, 1]` sent `[0, 0, 0, 100, 0]`, one with `[4, 4]` mostly
  `[100, 0, 0, 0, 0]`: the first place is the strongest.
- **Which codes the app counts as finished or cancelled**:
  `isMissionHistorySuccess` and `isMissionHistoryCancelled` in app 3.0.0.
  Firmware 3.8.126 has the same six for cancelled.
- **`DoneCode.BATTERY`, `EMPTY`, `INCOMPLETE`, `NONE_`, `SCHEDULE_ERROR` and
  `USER_REBOOT`** come from names in an old app. No robot, app 3.0.0 or
  firmware 3.8.126 has them; no need to search again. They stay because the
  public API does not lose names within 1.x.
- **`CoverageStrategy`**: its values are names from the app's code. App 3.0.0
  does not contain them.
- **The answer is a plain list.** The app declares no object around it; the
  keys `missions` and `history` are read only in case that changes.
- **`end_time`** was the same for every event of a mission, its end, in one
  older Classic answer.
- **Map versions in events** (`260719T174414.994`) are the time of the last
  localisation. They change from event to event on an unchanged map.
- **`map_version` 99998 and 99999** in the app are markers for the kind of
  map, not versions. Not seen on a robot.
