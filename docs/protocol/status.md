# Status, dock and statistics

How to read the battery, the state of the robot and its dock, its lifetime
counters and its firmware.

**Applies to:** `get_current_state()`, `watch_current_state()` and whether it is online:
both, a Classic robot after [`use_local()`](home.md#control-a-classic-robot). The rest: Prime
robots. Where a table says "Classic", it was seen there under the same name.

| I want to … | |
|---|---|
| read battery and state | [Read battery and state](#read-battery-and-state) |
| know whether the robot is online | [Know whether it is online](#know-whether-it-is-online) |
| be told when something changes | [Follow the state](#follow-the-state) |
| know what the dock does and what it lacks | [Ask the dock](#ask-the-dock) |
| know what the dock can do | [Ask what a dock can do](#ask-what-a-dock-can-do) |
| read lifetime counters | [Read the counters](#read-the-counters) |
| find new firmware | [Look for new firmware](#look-for-new-firmware) |
| find out why a value is missing or odd | [When it goes wrong](#when-it-goes-wrong) |
| look up a key or a value | [Reference](#reference) |

The examples need a robot and a REST client:

```text
async with open_home(username, password, "DE") as home:
    robot = home.robot("Downstairs", PrimeRobot)  # the name from the app
    rest = home.account.prime_rest()
    blid = robot.blid
```

## Read battery and state

```python
state = await robot.get_current_state()
print(state.battery_percent, "%", state.activity)
```

`activity` is a [`RobotActivity`](missions.md#status-now), such as `cleaning`,
`paused` or `docked`, and None for something this library does not know.

**There is no field for "charging".** The robot is `docked` while it stands on
the dock, also when the battery is full.

An offline robot leaves its last state behind, so ask
[whether it is online](#know-whether-it-is-online) too.

## Know whether it is online

```python
if await robot.is_online() is False:
    print("The robot is offline; this is its last state.")
```

It is None when the robot did not say. `robot.watch_online()` yields it at once and
again whenever it changes, and None while iRobot's cloud cannot be reached. For a Prime robot it means the connection to iRobot's cloud,
for a [Classic robot of a home](home.md#control-a-classic-robot) the one on the local
network.

## Follow the state

```python
async for state in robot.watch_current_state():
    print(state.battery_percent, "%", state.activity)
```

The first state comes at once, the next whenever something changed. Each one is
the whole state. After a lost connection the loop goes on by itself and reads
again what it missed. It ends when you leave it, for example with `break`.

`robot.watch_current_settings()` does the same for the [settings](settings.md#settings).

## Make a state for your tests

Build it as the robot sends it, so that your test sees what your program will see:

```python
from roombapy_prime import RobotActivity, RobotState

state = RobotState.from_json({
    "batPct": 5,
    "cleanMissionStatus": {"phase": "stuck", "cycle": "clean", "error": 9},
})
assert state.battery_percent == 5
assert state.activity is RobotActivity.STUCK
print(state.mission.error_text)
```

The constructor takes the names of 1.2, such as `bat_pct`. `from_classic=True` reads the error numbers
of a Classic robot. `RobotSettings.from_json()` and `MissionHistoryEntry.from_json()` work in the same way. For a
whole robot that moves there are [simulated ones](../../tools/SIMULATORS.md).

## Ask the dock

```python
from roombapy_prime.models import DockState
from roombapy_prime.vendor_errors import vendor_error

dock = (await robot.get_current_state()).dock
if dock is not None:
    for part in (dock.state, dock.washing_state, dock.drying_state, dock.refill_state):
        if part is None:
            continue
        text = vendor_error(part)
        name = DockState(part).name if part in list(DockState) else part
        print(name, "-", text["title"] if text else "no text")
```

The four numbers are about emptying, washing the pad, drying it and filling
up water. **A fault shows only in its own number.** With the clean water tank
taken out `washing_state` became 671, while `state` and `error` stayed as they were.

**Expect numbers without a name.** Robots send some that iRobot's app does not
list, 671 among them; the attribute is then a plain number. `vendor_error()`
knows iRobot's text for some of them.

`dock.error_code` is a second place for a fault; `dock.error_text` is its text. On a Classic
robot `error_text` covers the faults in `state` too, which is where its dock has them.

## Ask what a dock can do

```python
from roombapy_prime.models import DockPadDrying, DockPadWashing

dock = (await robot.get_current_state()).dock
if dock is not None and dock.cap is not None:
    print("empties the bin:", bool(dock.cap.evac))
    print("dries with warm air:", dock.cap.pad_dry == DockPadDrying.HEATED_AIR)
    print("washes with warm water:", (dock.cap.pad_wash or 0) >= DockPadWashing.HEATED)
```

The values are levels, not yes or no. 0 means that the dock cannot do it, None
that it did not say.

## Read the counters

```python
from roombapy_prime.models import StatsShadow

answer = await robot.get_named_shadow("ro-stats")
stats = StatsShadow.from_json(answer.payload["state"]["reported"])
if stats.bbmssn is not None:
    print("missions:", stats.bbmssn.n_mssn, "failed:", stats.bbmssn.n_mssn_failed)
if stats.bbsys is not None:
    print("switched on for", stats.bbsys.hours, "hours")
```

**`bbsys.hours` counts the hours the robot was switched on**, not the hours it
cleaned and not its age. For the hours it cleaned there is
`runtime_stats`, but [check it first](#when-it-goes-wrong): some robots send
nonsense there.

## Look for new firmware

```python
from roombapy_prime.models import SoftwareStatusShadow

answer = await robot.get_named_shadow("rw-software")
software = SoftwareStatusShadow.from_json(answer.payload["state"]["reported"])
print("installed:", software.software_version)

for release in await rest.get_firmware(sku):
    print(release.version, release.release_date, release.notes)
```

`sku` is the model number from the login, `robot.sku`.
An empty list means that the catalogue has nothing for this model, as for
Classic robots. The catalogue is public and asks for no login.

The library cannot start an update.

## When it goes wrong

| What you see | Why | What to do |
|---|---|---|
| the battery never changes | you read an old state, or watch with `watch_state()` | ask `is_online()`; watch with [`watch_current_state()`](#follow-the-state) |
| `runtime_stats.hours` is absurd, for example 498,268 | some Combo robots (g28 series) send this from the start | a value above `bbsys.hours` is wrong; leave it out |
| `runtime_stats` is 0 after 170 missions, or `n_mssn_ok` is 0 | the Roomba Mini does not count these | leave them out |
| the parts of `bbmssn` do not add up to `n_mssn` | a mission is running, or it is a Roomba Mini | do not calculate one from the others |
| `n_mssn` differs between `ro-stats` and `ro-currentstate` | they are two counters; on a Mini they are 10 apart | use one of them throughout |
| `hours_on_dock` rises while the robot cleans | on Prime it does not hold hours; its unit is not known | do not show it |
| `tank_level` is None although the dock has a tank | only some docks send it | show it only when it is there |
| a dock state is a number instead of a `DockState` | the robot is newer than iRobot's list | `vendor_error()`, or show the number |
| a dock state is 300, 400, 600 or 700 | "unknown"; robots send it during normal cleaning | wait for the next one |

## Reference

*Seen* means: seen on a Prime robot or in its recorded answers. *Classic*
means: seen on a Classic robot under the same name. *App* means: read from
iRobot's app and not seen on a robot.

### Current state

The attributes of `RobotState`, shadow `ro-currentstate`.

| Attribute | Key | Is | Known from |
|---|---|---|---|
| `battery_percent` (`bat_pct`) | `batPct` | battery in percent | seen |
| `mission` (`clean_mission_status`) | `cleanMissionStatus` | [what the robot does](missions.md#status-now) | seen |
| `dock` | `dock` | [the dock](#dock) | seen |
| `bin.present` | `bin.present` | the bin is in | seen |
| `bin.full` | `bin.full` | the bin is full | Classic |
| `detected_pad` | `detectedPad` | the pad: `padPlate`, `noPad` | seen |
| `tank_present` | `tankPresent` | the water tank of the robot is in; not its level | seen |
| `p2maps` | `p2maps` | map and version ids | seen |
| `runtime_stats` | `runtimeStats` | time spent cleaning, `hours` and `minutes`; `sqft` in units of 100 square feet | seen; `sqft` Classic |
| `reg_date` | `regDate` | registered on, a text such as `2025-09-19` | seen |
| `last_disconnect` | `lastDisconnect` | a number, meaning not known | seen |
| `tz`, `svc_endpoints` | `tz`, `svcEndpoints` | time zone, and [part of the cloud](connection.md#topics), as sent | seen |
| `google_control` | `googleControl` | as sent; not looked at | seen |
| `detergent` | `detergent` | detergent, `DockDetergent`; the robot seen sends it in [`dock.cap`](#what-a-dock-can-do) | app |
| `teaming` | `teaming` | two robots cleaning together | app |
| `pmap_share` | `pmapShare` | sharing maps between robots | app |
| `streaming_video` | `streamingVideoStatus` | state of the camera stream; no pictures | app |
| `hw_debugger`, `raas`, `odoa_lite` | `hwdbgr`, `raas`, `odoaLite` | not known; for `raas` and `odoaLite` not even that they come in this shadow | app |

### Dock

The attributes of `DockStatus`.

| Attribute | Key | Is | Known from |
|---|---|---|---|
| `state` | `state` | the dock and its emptying, `DockState` 300 to 365 | seen |
| `refill_state` (`fr_state`) | `frState` | filling up water, 400 to 464; a plain number | seen |
| `washing_state` (`pw_state`) | `pwState` | washing the pad, 600 to 672 | seen |
| `drying_state` (`pd_state`) | `pdState` | drying the pad, 700 to 757 | seen |
| `error`, `error_text` | `error` | a fault, and iRobot's text | seen |
| `cap` | `cap` | [what the dock can do](#what-a-dock-can-do) | seen |
| `tank_level` (`tank_lvl`) | `tankLvl` | level of the clean water, 100 seen; not from every dock | seen |
| `fw_version` | `fwVer` | firmware of the dock; empty on a Mini | seen |
| `known` | `known` | not known | seen |
| `part_number`, `hardware_revision`, `fw_version_secondary` | `pn`, `hwRev`, `fwVerSec` | part number, revision, second firmware | Classic |
| `variant_id` | `varId` | variant; Classic robots spell it `varID`, which is not read | app |
| `dock_id`, `detergent` | `id`, `detergent` | id; detergent, as in `cap` | app |

`DockState` has all names. Each range starts with "unknown" (300, 400, 600,
700) and "okay" (301, 401, 601, 701); 302, 403, 602 and 702 mean that it is
working. Codes from 350, 450, 650 and 750 are faults.

1 to 3 stand for kinds of washing and drying and have never been seen in a
state. 2 and 3 have two names each; Python shows the one for drying.

### What a dock can do

`DockCapabilities`, inside `dock.cap`.

| Attribute | Key | Levels | Seen |
|---|---|---|---|
| `evac` | `evac` | `DockEvacuation`: 1 empties the bin | 1 |
| `pad_wash` | `pw` | `DockPadWashing`: 1 washes, 2 with warm water, 3 with hot, 4 deep hot water wash | 1, 2, 3 |
| `pad_dry` | `pd` | `DockPadDrying`: 1 basic, 2 unheated air, 3 warm air | 2, 3 |
| `pad_wash_or` | `pwo` | `DockPadWetOut`: 1 wets the pad | 1 |
| `fluid_refill` | `fr` | `DockFluidRefill`: 1 on request, 2 by itself; only 1 is worth a button | 0, 2 |
| `detergent` | `detergent` | `DockDetergent`: 1 adds detergent | 1 |

`pad_wash` limits the setting [`pwHeat`](settings.md#values): below 2 the dock
cannot heat, and only from 3 on it has the highest heat. Level 4 (app 3.2.0)
offers the same three settings as level 3.

Three more levels are about the robot and belong to
[`CapabilityFlags`](settings.md#capabilities):

| Class | Key | Levels |
|---|---|---|
| `ScrubSupport` | `cap.scrub` | 1 in software, 2 for a whole mission, 3 for each room. At 3 the value of a room wins over the setting |
| `PointCleanSupport` | `cap.dSpot` | 1 cleans a spot, 2 also with warm water |
| `MidMissionAdjustments` | `cap.mc` | whether rooms can be skipped: 1 and 2 say in which missions, 3 only the current room. Not a ladder |

### Dock reports

`robot.watch_dock()` yields them as `DockReport`, `robot.watch_dock_reports()` as
they were sent. One kind was seen, `padDry`, right after a mission had started.

| Attribute | Key | Is |
|---|---|---|
| `report_type` | `reportType` | `padDry` |
| `start_time`, `end_time`, `report_time` | `startTime`, `endTime`, `reportTime` | seconds since 1970 |
| `pd_state`, `error` | `pdState`, `error` | as in [Dock](#dock) |
| `capabilities` | `cap` | as sent |
| `dock_id`, `dock_pn`, `dock_ver`, `hw_rev`, `var_id` | `dockId`, `dockPn`, `dockVer`, `hwRev`, `varId` | the dock; `NA` or -1 when it does not know |
| `robot_id` | `robotId` | the robot id: do not log it |
| `bbk` | `bbk` | lifetime numbers such as `totalPadDry`, as sent |

### Counters

`StatsShadow`, shadow `ro-stats`. Every block also has `raw_nested`: a second
block of the same name inside it, mostly zeros, meaning not known.

| Block | Attributes | Is | Known from |
|---|---|---|---|
| `bbmssn` | `n_mssn`, `n_mssn_ok`, `n_mssn_canceled`, `n_mssn_failed` | missions: all, finished, cancelled, failed | seen |
| | `avg_cycle_minutes`, `avg_mission_minutes` | average length | Classic |
| `bbsys` | `hours`, `minutes` | time switched on | seen |
| `bbchg` | `n_chg_ok`, `n_chg_err` | charges, failed charges | seen |
| | `aborts`, `chg_err`, `n_chatters`, `n_knockoffs`, `n_lith_f`, `smberr` | details; the first two are lists | Classic |
| `bbchg3` | `n_avail`, `hours_on_dock` | the second is hours on the dock: on a 775 Combo it rose by 17 between two missions 18 hours apart. The first is not known on Prime | seen |
| | `est_capacity`, `avg_minutes` | estimated capacity, average minutes | Classic |
| | `n_docks`, `n_lith_chrg`, `n_nimh_chrg` | times docked, charges by kind of battery | app |
| `bbpause` | `pauses` | the last ten reasons for a pause, numbers like [`end_error_code`](missions.md#fields-of-a-mission); newest first | seen |
| `bbrstinfo` | `n_nav_rst` | restarts of the navigation | seen |
| | `n_mob_rst`, `n_saf_rst`, `saf_causes`, `n_oom_rst`, `n_map_load_rst` | other restarts; `n_oom_rst` for lack of memory | Classic |
| | `causes` | not known | app |
| `bbrun` | `n_picks`, `n_stuck`, `n_panics`, `n_scrubs`, `n_mb_stll`, `n_w_stll`, `n_cliffs_f`, `n_cliffs_r`, `n_c_bump`, `n_overtemps`, `n_optical_dd`, `n_piezo_dd` | lifted, stuck, panics, dirty spots, blocked brush and wheel, cliffs front and rear, bumps, overheated, dirt found | Classic |
| | `n_d_stll`, `n_lb_stll`, `n_rb_stll`, `n_slips` | other blocked motors, slips | app |
| `bbnav` | `a_expo`, `a_gain`, `a_mtrack`, `n_good_lmrks` | quality of the camera navigation | Classic |
| `bbswitch` | `n_clean`, `n_dock`, `n_spot`, `n_bumper`, `n_lid`, `n_lifts`, `n_drops`, `n_key` | presses of the buttons, and switches | app |
| `bbpanic` | `panics` | kept as sent | app |
| `mssn_nav_stats` | `mission_id`, `n_mssn`, and 15 short names | navigation during one mission; most names are not understood | Classic |
| `runtimestats` | `hours`, `minutes` | as `runtime_stats`, written in small letters here | seen |
| `unprocessed_error` | | a text of the robot about a fault it cannot name, such as `picea unknown fault code:2105` | seen |

### Software

`SoftwareStatusShadow`, shadow `rw-software`.

| Attribute | Key | Is | Known from |
|---|---|---|---|
| `software_version` | `softwareVer` | the installed firmware | seen |
| `sub_module_versions` | `subModSwVer` | versions of the parts: `con`, `linux`, `nav`, `mcu` seen, eight more from the app; `submodule_sw_version` has it as sent | seen |
| `last_sw_update` | `lastSwUpdate` | last update | seen |
| `deployment_id`, `deployment_mpkg` | `deploymentId`, `deploymentMpkg` | the last package. Its name can show an older version than the one installed | seen |
| `deployment_state` | `deploymentState` | state of the update; the app knows 0 to 4, their names are not known | seen |
| `last_command`, `imu_recal` | `lastCommand`, `imuRecal` | as sent | seen |
| `parcel_deployment_id`, `parcel_deployment_state` | `parcelDeploymentId`, `parcelDeploymentState` | update of one part | app |

`FirmwareItem`, from `rest.get_firmware()`:

| Attribute | Is |
|---|---|
| `version`, `release_date`, `notes`, `track` | the release |
| `target_software_ver` | a list: the versions it can be installed on |
| `expected_download_time`, `expected_installation_time` | how long it takes; the unit is not known |
| `fused` | a number, the level of the secure boot. Not yes or no |
| `sku`, `deployment_mpkg`, `download_url`, `metapackage_url`, `signing`, `ota_priority`, `provisioning_priority` | as sent |

`get_firmware_raw()` takes the other parameters the app knows and returns the
answer as it was sent. `DockFirmware` is the same for a dock; no answer has been seen.

### Hardware, features and connection

| Attribute | Shadow, key | Is | Known from |
|---|---|---|---|
| `ConfigInfoShadow.hw_parts_rev` | `ro-configinfo`, `hwPartsRev` | parts and serial numbers; most are empty. `nav_serial_no` is a serial number: do not log it | seen |
| `ConfigInfoShadow.password_hash` | `ro-configinfo`, `passwordHash` | do not log it | seen |
| `ConfigInfoShadow.bat_info` | `ro-configinfo`, `batInfo` | the battery: `m_date` made on (a text), `c_count` charging cycles, `m_life`, `m_data`, `m_name`, `m_day_serial`, `af_count` | Classic; the shadow from the app |
| `ConfigInfoShadow.mira_sw_version` | `ro-configinfo`, `miraSwVer` | not known | app |
| `ServicesShadow.opt_feats` | `ro-services`, `optFeats` | optional features, as sent; seen: `{"carpetBoost": 0}` | seen |
| `ServicesShadow.home_monitoring_allowed` | `ro-services`, `smartHome.homeMonitoringAllowed` | home monitoring allowed | app |
| `ConnectionStatusShadow.connected` | `rw-constatus`, `connected` | the robot is connected to the cloud | seen |
| `ConnectionStatusShadow.connected_v2`, `echo` | `rw-constatus`, `connectedv2`, `echo` | not known; `echo` is not the chime | seen |

### Structures nobody has received

`RobotStatusV2` and `parse_robot_status_v2()` describe an object the app builds
for its own screen out of the shadows above. No robot sends it. Use
`RobotState`.

`ResolvedMissionStatus` is the app's own list of 49 states for that screen. No
key with these numbers has been found.

## Where this comes from

- **Shadows:** a Combo 405 (g185020) answered all of them and gave the values
  of `ro-stats`, `ro-configinfo`, `ro-services`, `rw-software` and
  `rw-constatus`. Its missions add up: 247 finished, 25 cancelled and 4 failed
  are 276.
- **Changes during a mission:** Roomba+ recordings (issue 286) of an X1
  (x185040), a Roomba Plus 416 Combo (g282240), a second Combo (n series) and a
  Roomba Mini (f series). On the X1 `runtime_stats` rose by 16 minutes in a
  cleaning of that length.
- **`bbsys`:** compared with the date of registration on two robots. One was
  hardly ever off: 7,354 of 7,368 hours. The other was off for months: 4,093 of
  9,672 hours. No app reads it.
- **`runtime_stats`:** the Classic app 7.18.0 shows it as time and area; the
  Prime app 3.2.0 reads it and does not use it. Impossible hours came from a
  410 Combo (g284020) and the 416 Combo.
- **`hours_on_dock`:** on the X1 it rose by 3,447 within 12.5 minutes of
  cleaning.
- **671:** a dock with firmware 20, tank taken out and put back.
- **`tank_level`:** a dock with firmware 24 sends it, one with 20 does not, not
  even when water is missing. The app has no rule for it. `gwTankLvl` (grey
  water) is a name in the app only.
- **`detergent`:** the app looks for it at the top and lists it in `dock`; the
  X1 sent `dock.cap.detergent` 1.
- **Classic values:** Roomba+ recordings of an i7 and an i8, local connection.
- **Firmware catalogue:** `content-prod.iot.irobotapi.com/v2/firmware`, found
  by the author of irobot-explore; a real answer for `W155040`. The signed gateway
  of the account answers 403 to the same path. A `+` in `softwareVer` must be
  encoded.
- **Battery:** no message during 300 seconds after docking on any topic below
  `things/{blid}`. It comes only in the shadow, so there is no need to search
  again.
- **Open:** whether 1 to 3 in `DockState` belong to `dock.cap`; the unit of
  `hours_on_dock` on Prime; the names of the five values of `deployment_state`.
