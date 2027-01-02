# Upgrading from 1.2 to 1.3

How to move a program from `CloudAccount` and the untyped calls to `open_home()`.

**Applies to:** both, Prime and Classic robots.

**You need not change anything.** Every call of the public API of 1.2 goes on working in 1.x and
does the same. Look at two places:

- A program that has a text for each `CloudErrorReason` needs [more texts](#new-reasons-of-errors).
- `estimate`, `unit` and `confidence` of a `TimeEstimate` are None when the cloud did not send
  them. Before they were 0.0 and an empty text, so check for None before you add them up.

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
| a command with regions for `send_routine_command_via_cmd_topic()` | `clean_rooms(["Kitchen"])` | takes names and finds the map |
| the command of a favorite, sent by you | `run_favorite("Evening")` | takes the name, and refuses one that could clean something else |
| `get_named_shadow("ro-currentstate")` | `get_current_state()` | an object; `state.activity` says what the robot does |
| `get_settings()`, `set_setting("childLock", True)` | `get_current_settings()`, `change_settings(child_lock=True)` | one name for reading and changing |
| `watch_named_shadows_updates()` | `watch_current_state()`, `watch_current_settings()`, `watch_shadow(name)` | begins with the state now, and each step has all of it |
| one loop for each robot | `home.watch_current_states()` | all robots, and which of them is offline |
| `watch_mission_timeline()`, `watch_dock_reports()` | `watch_mission()`, `watch_dock()` | objects |
| `rest.get_mission_history(blid)`, `rest.get_robot_parts(blid)` | `robot.get_missions()`, `robot.get_parts()` | the same for both kinds of robots |
| a guess from the age of the state | `is_online()`, `watch_online()` | |

On `account.prime_rest()`:

| 1.2 | 1.3 |
|---|---|
| `get_schedules()`, and writing back a whole group to turn one off | `list_schedules()`, `set_schedule_enabled()`; both on the robot, too, and there for both kinds |
| `create_schedules()`, `update_schedules()`, `delete_schedule()` | on the robot `add_schedule()`, `change_schedule()`, `remove_schedule()` |
| `set_dnd_settings()` with minutes | `set_quiet_times()` with times of day, on the robot too |
| `get_active_map_versions()`, `get_map_metadata()` and `get_map_version()` for the rooms | `robot.list_maps()` |
| `get_map_link()` and `parse_map_bundle()` for the outlines of the rooms | `robot.get_floor_plan()` |
| `get_favorites()` | `list_favorites()`, for Classic accounts too |

## Classic robots

With 1.2 a Classic robot had its maps, history and parts here, and a second library controlled it.
Now `robot.use_local("192.0.2.20")` does both in one object, with the extra `[local]`. A robot
takes one local connection: close the one your program has with roombapy, or hand it over as
`use_local(client=client)`. `await home.find_local()` finds the addresses by itself. More in
[Control a Classic robot](protocol/home.md#control-a-classic-robot).

## New reasons of errors

`CloudErrorReason` has eight more than in 1.2: `not_supported`, `robot_did_not_react`, `robot_offline`,
`local_password_rejected`, `room_unknown`, `favorite_unknown`, `schedule_unknown` and
`invalid_argument`. An `InvalidArgumentError` had `request_refused` in 1.2, which now means a refusal
by iRobot alone. A program that shows a text for each reason needs
these, and one for a reason it does not know: every minor release may add some.

## Something does not work

The [changelog](../CHANGELOG.md) has every change. A call of 1.2 that behaves differently is a bug:
please [report it](https://github.com/johnnyh1975/roombapy-prime/issues).
