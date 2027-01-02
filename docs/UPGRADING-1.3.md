# Upgrading from 1.2 to 1.3

How to move a program from `CloudAccount` and the untyped calls to `open_home()`.

**Applies to:** both, Prime and Classic robots.

**You need not change a call.** Every name of the public API of 1.2 is there and takes the same
arguments. What calls return or raise differs in a few places. Look for these in your program:

| You use | New in 1.3 | What to do |
|---|---|---|
| a text for each `ErrorReason` | eight more reasons, and another one for wrong arguments | [add the texts](#new-reasons-of-errors) |
| `PrimeRobot.connect()` with `auto_refresh=True`, and `except ShadowError` | it can raise an `AuthError` when the login has to be renewed and is refused; before, that came as a `ShadowError` | catch `RoombaError`, or `AuthError` too |
| `estimate`, `unit`, `confidence` of a `TimeEstimate` | None when the cloud did not send them; before 0.0 and an empty text | check for None before you add them up |
| `is_default`, `is_deleted`, `is_hidden` of a `FavoriteV1` | None when the cloud did not say; before False | `if favorite.is_hidden:` stays right, `is False` does not |
| `str(status.error_text)`, or all keys of it | `str()` is the name of the error, and there is one key more, `label` | take `text["title"]` and `text["content"]` as before |
| `watch_live_map()` with `except ValueError` | a message it cannot read is left out and logged | nothing; the branch is never reached |
| `PrimeRobot.get_settings()` | warns; it is `get_current_settings()` now | change the name, above all when your tests turn warnings into errors |
| `ended_on_dock` of a mission in the history | True or False; before 1 or 0 | nothing, unless you store it or send it on |
| `print()` or `repr()` of an entry, a state or the settings | have no robot id any more, show the names of 1.3 and leave out what is None | read the attributes, not the text |
| `reason` of an `AuthError` after HTTP 429, 5xx or 4xx | `RATE_LIMITED`, `SERVER_ERROR` or `REQUEST_REFUSED`; before `RESPONSE_MALFORMED` | adapt a branch on `RESPONSE_MALFORMED` |
| `rest.get_missions()` with a negative `limit` or a text as `before` | raises `InvalidArgumentError`; before an empty list | give a number, or `started_at` |
| a class of your own based on `PrimeRobot` | about 40 more names, `name` and `sku` among them as read-only properties | rename yours where they are the same |
| setting `robot.deployment` or `robot.svc_deployment_id` | warns; they are for reading | leave it out |

Move the rest when you touch the code anyway.

## From an account to a home

With 1.2:

```python
async with aiohttp.ClientSession() as session:
    account = await CloudAccount.login(session, username, password, "DE")
    async with account:
        robot = await account.prime_robot(blid, auto_refresh=True)
        await robot.connect()
        await robot.send_simple_command(MissionCommandType.START)
```

With 1.3:

```python
async with open_home(username, password, "DE") as home:
    await home.robot("Downstairs", PrimeRobot).start(wait=30)
```

`home.robot()` takes the name in the app or the id. A robot of a home connects at its first call,
renews its login by itself and is closed with the home. `open_home(…, session=session)` uses your
session, and `app_id=` is the same as before.

Your program keeps the login itself, such as Roomba+? `Home(account)` takes your `CloudAccount`,
and closing the account stays yours. `home.account` is the account of any home.

## Old call, new call

On the robot. The old calls stay, for what the new ones leave out.

| 1.2 | 1.3 | What is better |
|---|---|---|
| `send_simple_command(MissionCommandType.START)` and the like | `start()`, `pause()`, `resume()`, `stop()`, `dock()`, `find()` | `wait=30` ends when the robot does it, and raises `CommandError` when it does not; not for `find()` |
| a command with regions for `send_routine_command_via_cmd_topic()` | `clean_rooms(["Kitchen"])` | takes names and finds the map; `options=CleaningOptions(mode="mop")` says how |
| the command of a favorite, sent by you | `run_favorite("Evening")` | takes the name, and refuses one that could clean something else |
| `get_named_shadow("ro-currentstate")` | `get_current_state()` | an object; `state.activity` says what the robot does |
| `get_settings()`, `set_setting("childLock", True)` | `get_current_settings()`, `change_settings(child_lock=True)` | one name for reading and changing |
| `settings.no_auto_passes` with `two_pass`, `carpet_boost` with `vac_high` | `settings.passes`, `settings.suction_mode` | one value for one thing: `"auto"`, `"one"`, `"two"` |
| `watch_named_shadows_updates()` | `watch_current_state()`, `watch_current_settings()`, `watch_shadow(name)` | begins with the state now, and each step has all of it |
| one loop for each robot | `home.watch_current_states()` | all robots, and which of them is offline |
| `watch_mission_timeline()`, `watch_dock_reports()` | `watch_mission()`, `watch_dock()` | objects |
| `rest.get_mission_history(blid)`, `rest.get_robot_parts(blid)` | `robot.list_missions()`, `robot.list_parts()` | the same for both kinds of robots |
| a guess from the age of the state | `is_online()`, `watch_online()` | |

Names of 1.2 with a clearer one beside them. The old ones stay valid, as the same class or the same
value:

| 1.2 | 1.3 |
|---|---|
| `CloudError`, `CloudErrorReason` | `RoombaError`, `ErrorReason`: they also come from a robot on the local network |
| `CurrentStateShadow` | `RobotState` |
| `state.bat_pct`, `state.clean_mission_status` | `state.battery_percent`, `state.mission` |
| `error`, `n_missions`, `sqft`, `mission_start_time` of the mission now | `error_code`, `mission_number`, `square_feet_covered`, `started_at`, as in the history |
| `error`, `pw_state`, `pd_state`, `fr_state`, `tank_lvl` of the dock | `error_code`, `washing_state`, `drying_state`, `refill_state`, `tank_level` |
| `settings.sched_hold` | `settings.schedules_on_hold` |
| `settings.autoevac_freq`: 0, 15 | `settings.bin_emptying`: `"every_mission"`, `"by_area"` with `bin_emptying_square_feet` 150 |
| `settings.suction_level`: 3 | `settings.suction_power`: `"high"` |
| `settings.pad_wash_return`, `pad_wash_heat` | `settings.pad_washing`, `pad_washing_heat`, in words |
| `settings.pad_wash_area_interval`, `pad_wash_time_interval`, `pad_dry_duration` | `settings.pad_washing_square_feet`, `pad_washing_minutes`, `pad_drying_hours` |
| `settings.pad_wash_allowed`, `pad_dry_allowed`: 1 | `settings.pad_washing_allowed`, `pad_drying_allowed`: True |
| `settings.spray_mode`, `dry_debris_mode`, `sanitization_mode` | `settings.stain_mode`: `"ignore"`, `"avoid"`, `"clean"`; `boost_on_dirt`, `sanitize_next_mission`: True or False |
| `operating_mode`, `expire_time`, `recharge_time` of the mission now | `mode`, `pause_ends_at`, `continues_at` |
| `start_time`, `end_time` of an event in the timeline | `started_at`, `ended_at` |
| `last_updated_ts` of a part | `last_updated_at`, a `datetime` |
| `counter`, `minutes_remaining` of a part: -1 when it is not counted | `percent_used`, `minutes_left`: None |
| `settings.pad_wetness`, a `PadWetnessParam` with numbers | `settings.mop_wetness`: `"damp"`, `"moderate"`, `"wet"` |
| `end_error_code` of a mission in the history: 0 without an error | `error_code`: None |
| `duration_m` of a mission in the history | `duration_minutes` |
| `rest.get_missions(blid, include_canceled=True)` | `rest.list_missions(blid, include_cancelled=True)` |

On `account.prime_rest()`:

| 1.2 | 1.3 |
|---|---|
| `get_schedules()`, and writing back a whole group to turn one off | `robot.list_schedules()`, `robot.change_schedule(schedule, enabled=False)`, and there for both kinds |
| `create_schedules()`, `update_schedules()`, `delete_schedule()` | on the robot `add_schedule()`, `change_schedule()`, `remove_schedule()` |
| `set_dnd_settings()` with minutes | `set_quiet_times()` with times of day |
| `get_active_map_versions()`, `get_map_metadata()` and `get_map_version()` for the rooms | `robot.list_maps()` |
| `get_map_link()` and `parse_map_bundle()` for the outlines of the rooms | `robot.get_floor_plan()` |
| `get_favorites()` | `list_favorites()`, for Classic accounts too |

## From a beta of 1.3

These names of 1.3.0b1 and 1.3.0b2 are others now. Nothing of 1.2 went.

| 1.3.0b1, 1.3.0b2 | 1.3.0 |
|---|---|
| `RoomRobot` | `SmartRobot` |
| `robot.get_rooms()`, `robot.get_missions()` | `robot.list_rooms()`, `robot.list_missions()` |
| `rest.get_map_rooms(map_id)` | `rest.list_rooms(map_id)` |
| `report.online` | `report.is_online` |
| `robot.get_parts()`, with `.parts` | `robot.list_parts()`, the list itself |
| `robot.has_history` | `robot.has_cloud_data`: it is also for parts, favorites, maps and rooms |
| `robot.set_quiet_times(start, end)` | `account.prime_rest().set_quiet_times(start, end)`, while nobody has seen it work |
| `schedule.options`, in the form of the cloud, and `schedule.raw` of a Classic robot | `schedule.stored`; `schedule.rooms` and `schedule.options` say what it cleans and how |
| `pad_wetness="wet"` in `change_settings()`, `PadWetness` | `mop_wetness="wet"`, `MopWetness` |
| `firmware` of a `DiscoveredRobot` | `software_version` |
| `text.content` of an error text | `text.advice` |
| `change_settings(no_auto_passes=…, two_pass=…)` | `change_settings(passes="two")` |
| `change_settings(carpet_boost=…, vac_high=…)` | `change_settings(suction_mode="carpet")` |
| `change_settings(open_only=True)` | `change_settings(clean_edges=False)` |
| `change_settings(odoa_mode=2)`, `charge_light=1` | `change_settings(obstacle_avoidance="off")`, `charge_light="docking"` |
| the settings `bin_pause`, `sched_hold`, `rank_overlap` | `stop_when_bin_full`, `schedules_on_hold`, `lane_overlap` |
| `robot.get_missions(include_canceled=True)` | `robot.list_missions(include_cancelled=True)` |
| `change_settings(suction_level=3, scrub=1)` | `change_settings(suction_power="high", scrub=True)` |
| `change_settings(autoevac_freq=15)` | `change_settings(bin_emptying_square_feet=150)` |
| `change_settings(pad_wash_return=2, pad_wash_area_interval=10)` | `change_settings(pad_washing="by_area", pad_washing_square_feet=100)` |
| the settings `spray_mode`, `dry_debris_mode`, `sanitization_mode` | `stain_mode`, `boost_on_dirt`, `sanitize_next_mission` |
| the settings `pad_wash_time_interval`, `pad_wash_heat`, `pad_wash_allowed`, `pad_dry_allowed`, `pad_dry_duration` | `pad_washing_minutes`, `pad_washing_heat`, `pad_washing_allowed`, `pad_drying_allowed`, `pad_drying_hours` |
| `SettingsChanges` | `PrimeSettingsChanges` |
| `home.add_local(address, blid, password)` | `home.add_local(address, blid=blid, password=password)` |

## Classic robots

With 1.2 a Classic robot had its maps, history and parts here, and a second library controlled it.
Now `robot.use_local("192.0.2.20")` does both in one object, with the extra `[local]`. A robot
takes one local connection: close the one your program has with roombapy, or hand it over as
`use_local(client=client)`. `await home.discover_local()` finds the addresses by itself. More in
[Control a Classic robot](protocol/home.md#control-a-classic-robot).

## New reasons of errors

`ErrorReason` has eight more than in 1.2: `not_supported`, `robot_did_not_react`, `robot_offline`,
`local_password_rejected`, `room_unknown`, `favorite_unknown`, `schedule_unknown` and
`invalid_argument`. An `InvalidArgumentError` had `request_refused` in 1.2, which now means a refusal
by iRobot alone. A program that shows a text for each reason needs
these, and one for a reason it does not know: every minor release may add some.

## Something does not work

The [changelog](../CHANGELOG.md) has every change. A call of 1.2 that behaves differently is a bug:
please [report it](https://github.com/johnnyh1975/roombapy-prime/issues).
