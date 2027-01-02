# API guide

Which call does what, grouped by task, and where its examples are.

**Applies to:** both. Each table says for which kind of robot it is.

This page is a map, not the whole story. Signatures of every public name are in
[`reference/api.md`](reference/api.md), generated from the code. What robots and
the cloud send, with examples you can run, is in
[`protocol/`](protocol/README.md).

| I want to … | |
|---|---|
| use all robots of an account, both kinds, with the same calls | [Home](#home) |
| keep the login yourself | [Account](#account) |
| read the state, or be told of changes | [State and changes](#state-and-changes) |
| start, stop or send it to a room | [Commands](#commands) |
| read or change what lies in the cloud | [REST calls for Prime robots](#rest-calls-for-prime-robots) |
| read the cloud data of a Classic robot | [Classic robots (REST)](#classic-robots-rest) |
| get an answer as it was sent | [Raw answers](#raw-answers) |
| explain an error to a user | [Errors](#errors) |
| find the class for an answer | [Models](#models) |
| know what a parser does with a strange answer | [Two rules the parsers follow](#two-rules-the-parsers-follow) |
| try or test a program without a robot, also in a CI | [Simulated robots and cloud](../tools/SIMULATORS.md) |
| know what is not covered | [Not in this library](#not-in-this-library) |

In the tables, `account`, `robot`, `rest` and `classic` are:

```python
async with open_home(username, password, "DE") as home:
    account = home.account
    robot = home.robot("Downstairs", PrimeRobot)  # the name from the app
    rest = account.prime_rest()       # for Prime robots, needs no connection
    classic = account.classic_rest()  # for Classic robots
```

A Classic robot is controlled on the local network: in a [home](#home) after
`robot.use_local(address)`, or outside of one with [roombapy](https://github.com/pschmitt/roombapy) itself.

**Tried** in the tables: *yes* means that somebody ran the call against a real robot
or account and it did what it says. *no* means that it is built as iRobot's app
builds it and nobody has reported trying it.

## Home

For both kinds of robots; the place to start. Examples: [home.md](protocol/home.md).

| Call | What it does | Tried |
|---|---|---|
| `async with open_home(username, password, country_code) as home` | logs in, and closes everything at the end | yes, with a 980 |
| `async with open_home() as home`, `await home.add_local(address, blid=blid, password=password)` | a [home without an account](protocol/home.md#a-robot-without-an-account), and a Classic robot for it | yes, with a 980 |
| `home.robots`, `home.robot("Downstairs")`, `home.robot("Downstairs", PrimeRobot)` | all robots, or one by name or id, and of this [kind](protocol/home.md#which-kind-of-robot); `robot.kind` says it as a text | no |
| `await robot.list_missions()`, `list_parts()` | history and parts of any robot | yes, with a 980 |
| `await robot.list_maps()`, `get_floor_plan()`, `list_rooms()`, `clean_rooms()` | the [maps](protocol/maps.md#list-maps-and-rooms), the outlines of their rooms and the rooms, for a `SmartRobot` | the reads and the command behind them, yes |
| `await robot.start()` and the other [commands](#commands) | the same for every robot, where `robot.can_control` | yes, with a 980; on Prime the commands they send |
| `await robot.get_current_settings()`, `watch_current_settings()`, `change_settings(...)` | the [settings](protocol/settings.md) of any robot, where `robot.can_control` | on Prime, yes; on Classic no |
| `await home.get_current_states()`, `home.watch_current_states()` | the state of all robots at once | no |
| `await home.discover_local()` | looks for the Classic robots of the home [on the network](protocol/home.md#find-robots-on-your-network), and controls those that answer | no |
| `await discover_robots()` | every robot that answers there, as `DiscoveredRobot`; needs no home | no |
| `await robot.use_local("192.0.2.20")` | controls a `ClassicRobot` on the local network; needs the extra `[local]` | yes, with a 980 |
| `home.account` | the [account](#account) behind the home | no |

## Account

For both kinds of robots: what a home uses, and a program that keeps the login itself.
Examples: [connection.md](protocol/connection.md).

| Call | What it does | Tried |
|---|---|---|
| `await CloudAccount.login(session, username, password, country_code)` | one login for all robots of the account | yes |
| `account.robots` | the robots by id, with name, model and local password | yes |
| `account.generation(blid)` | `"prime"`, `"classic"`, or None when the model is unknown | yes |
| `await account.prime_robot(blid, auto_refresh=True)` | a Prime robot that you connect yourself; several share one connection | yes |
| `account.prime_rest()`, `account.classic_rest()` | the REST client of a kind | yes |
| `account.rest(blid)` | the REST client that fits the robot | yes |
| `await account.ensure_mqtt_token(blid)` | the login, renewed first when the token of this robot runs out soon; for a program that hands a token to a robot itself | the login behind it, yes |
| `await account.relogin()` | a fresh login; the clients do it themselves when the old one has run out | yes |
| `await account.close()` | ends all connections | yes |
| `await account.get_associated_robots_raw()` | the robots as the Prime app lists them; tells "has none" from "the login did not name them" | no |

`PrimeFactory` still works through 1.x and is deprecated.

A `PrimeRobot` from a [home](#home) is the same object, and connects at its first call.

Ids of missions: `is_valid_id(value)`, `normalise_id(value)` for comparing, and
`id_problem(value)`, which says what is wrong with one. Ids of robots and maps have
another form; do not check those with it.

## State and changes

For both kinds of robots: `get_current_state()`, `watch_current_state()`, `is_online()`,
`watch_online()`, and the calls for settings, schedules and favorites. The rest is for Prime
robots. Examples: [connection.md](protocol/connection.md#connect-and-read),
[status.md](protocol/status.md) and [settings.md](protocol/settings.md).

| Call | What it does | Tried |
|---|---|---|
| `await robot.get_current_state()` | [battery, dock, mission](protocol/status.md#read-battery-and-state), as an object | yes, with a 980; on Prime the read |
| `await robot.get_current_settings()` | the [settings](protocol/settings.md#settings), as an object | the read, yes |
| `await robot.get_named_shadow(name)` | reads one of the [shadows](protocol/connection.md#shadows) | yes |
| `await robot.get_state()`, `await robot.get_named_shadow("rw-settings")` | the unnamed shadow, and `rw-settings`, as they were sent | yes |
| `await robot.change_settings(child_lock=True)` | changes [settings](protocol/settings.md#change-a-setting); `wait=10` waits until the robot reports them | the change it sends, yes |
| `await robot.list_schedules()`, `await robot.change_schedule(schedule, enabled=False)` | the [schedules](protocol/settings.md#read-the-schedule) of this robot, and one of them on or off | the calls behind it for Prime, yes; on a Classic robot no |
| `await robot.add_schedule([5], time(9, 30), rooms=["Hall"])`, `change_schedule()`, `remove_schedule()` | [plans a cleaning](protocol/settings.md#add-or-delete-a-schedule), changes or deletes it | no; the form for Prime, yes |
| `await robot.list_favorites()` | the [favorites](protocol/favorites.md#list-favorites) for this robot | the read behind it, yes |
| `await robot.set_setting(key, value)` | the same by the key on the wire, unchecked | yes |
| `robot.watch_current_state()` | [the whole state](protocol/status.md#follow-the-state), now and after each change | yes, with a 980 |
| `robot.watch_current_settings()` | the same for the settings | no |
| `robot.watch_shadow(name)` | the same for any [shadow](protocol/connection.md#watch-for-changes), as the robot reports it | no |
| `robot.watch_mission()` | the [mission](protocol/missions.md#follow-it-live) while it runs, as objects | no; the messages behind it, yes |
| `robot.watch_dock()` | [reports of the dock](protocol/status.md#dock-reports), as objects | no; the messages behind it, yes |
| `robot.watch_named_shadows_updates()` | every change of every shadow, as it was sent | yes |
| `robot.watch_state()` | only what differs between asked and reported; no battery | yes |
| `robot.watch_mission_timeline()` | the mission reports as they were sent | yes |
| `await robot.request_mission_timeline()` | asks for that report now | yes; a robot at rest did not answer |
| `robot.watch_live_map()` | [position and map](protocol/maps.md#follow-the-robot) while it drives | yes |
| `robot.watch_dock_reports()` | the dock reports as they were sent | yes, drying |
| `robot.watch_rejected_commands()` | commands the robot refused | no |
| `robot.watch_raw_topic(topic)` | any other topic, for research | yes |
| `robot.reconnect_log` | the last 20 reconnects: when, why, and how long each step took | yes |

A `watch_*()` loop goes on by itself after the connection was lost, and ends when
you leave it. Slow work belongs in a task of its own.

## Commands

For both kinds of robots: the commands, `run_favorite()`, and `clean_rooms()` where the robot knows
rooms. The calls with `send_` are for Prime robots. Examples: [commands.md](protocol/commands.md).

| Call | What it does | Tried |
|---|---|---|
| `await robot.start()`, `pause()`, `resume()`, `stop()`, `dock()` | what they say | yes, with a 980; on Prime the command they send |
| `await robot.find()` | makes the robot chime | yes, with a 980; on Prime the command it sends |
| `await robot.clean_rooms(["Kitchen"])` | cleans [rooms or zones](protocol/commands.md#clean-rooms) | the command it sends, yes |
| `await robot.run_favorite("Evening")` | runs a [favorite](protocol/commands.md#run-a-favorite) by its name or id, or one of `list_favorites()` | the command it sends, on Prime yes |
| `await robot.send_simple_command(command)` | any `MissionCommandType`, for example `reset`, which restarts the robot, or `start_dnd` | not with these two |
| `await robot.send_routine_command_via_cmd_topic(command)` | sends a command you built | yes |

The cloud took the command when the call ends, which is not yet that the robot obeys.
`wait=30`, for all but `find()` and the `send_…` calls, waits until
[it does](protocol/commands.md#know-whether-it-worked); that was tried on a Roomba 980, not yet on a
Prime robot.

`robot.trigger_echo_via_shadow()` and `rest.poll_echo_value()` do not make the robot
chime, and nothing is known to answer `robot.send_umi_get_request()`.

## REST calls for Prime robots

| Topic | Read | Change | Examples |
|---|---|---|---|
| missions | `list_missions()` | | [missions.md](protocol/missions.md) |
| maps | `list_maps()`, `list_rooms()`, `get_map_metadata()`, `get_map_region_names()`, `get_map_region_ids()` | `set_map_name()`, `set_map_orientation()`, `delete_map()` | [maps.md](protocol/maps.md) |
| floor plan | `get_map_link()`, `download_map_bundle()` with `parse_map_bundle()` | | [maps.md](protocol/maps.md#read-the-floor-plan) |
| rooms, zones, furniture | | `edit_map_checked()` with a command ending in `V1` | [maps.md](protocol/maps.md#edit-commands) |
| dirt per room | `get_clean_score()` | | [maps.md](protocol/maps.md#find-dirty-rooms) |
| favorites | `list_favorites()` | `create_favorite()`, `update_favorite()`, `delete_favorite()`, `order_favorite()` | [favorites.md](protocol/favorites.md) |
| suggestions and times | `get_default_routines()`, `get_room_times()`, `get_cleaning_profiles()` (untyped) | | [favorites.md](protocol/favorites.md#read-the-suggestions) |
| schedules | `list_schedules()`; `get_schedules()` in groups | `set_schedule_enabled()`, `edit_schedule()`, `remove_schedule()`, `create_schedules()`, `update_schedules()`, `delete_schedule()` | [settings.md](protocol/settings.md#read-the-schedule) |
| quiet times (also `get_quiet_times()` at a `PrimeRobot`) | `get_dnd_settings()` | `set_quiet_times()`, the one attempt was refused | [settings.md](protocol/settings.md) |
| parts | `get_robot_parts()`, `get_parts_catalog()` | `reset_robot_parts()` | [parts.md](protocol/parts.md) |
| device | `get_serial_number_data()`, `get_notifications()` | `reset_robot()`: may erase the robot, never tried | [parts.md](protocol/parts.md#other-calls) |
| firmware | `get_firmware()` | | [status.md](protocol/status.md#look-for-new-firmware) |

What was tried of the changes is in the linked documents.

`PrimeRobot` has some of these calls too. Those are deprecated and name their
replacement.

## Classic robots (REST)

| Call of `classic` | What it does | Tried |
|---|---|---|
| `list_missions(blid, limit=…, before=…)` | [the missions](protocol/missions.md#read-the-history-of-a-classic-robot) | yes |
| `list_maps(blid)` | [maps with their rooms](protocol/maps.md#read-the-maps-of-a-classic-robot) | yes |
| `get_pmap_umf(blid, pmap_id, version_id)` | the shapes of the rooms, untyped; `get_floor_plan()` has them as objects | yes |
| `list_favorites()` | [favorites](protocol/favorites.md#favorites-of-a-classic-account) as objects | the read, yes |
| `get_favorites()`, `get_automations()` | favorites and rules of other services, as they were sent | yes |
| `get_robot_parts(blid)`, `get_parts_catalog(sku)` | [parts](protocol/parts.md) | yes |
| `set_robot_part_counter(blid, part_id, counter)` | sets a counter; 0 is new | yes, with 0 |
| `get_mission_image_review(blid, mission_number)` | [what the robot photographed](protocol/obstacle-images.md) | yes |
| `get_mission_images_url()`, `download_mission_images()` | the encrypted photos | no |

`list_missions()` takes the same arguments for Prime and Classic robots, so
`account.rest(blid).list_missions(blid)` works for both.

## Raw answers

A call that ends in `_raw` returns what the server sent. Use it for a field this
library does not know yet, and please report the field. The calls beside them return objects
with attributes; `get_schedules_raw()` for example belongs to `get_schedules()`.

Many models have the answer they were read from in `raw`.

## Errors

Every error of this library is a `RoombaError` (in 1.2 `CloudError`, which stays valid):

```python
from roombapy_prime import ErrorReason, RoombaError

try:
    maps = await rest.list_maps(blid)
except RoombaError as err:
    if err.reason is ErrorReason.RATE_LIMITED:
        wait = getattr(err, "retry_after", None) or 60
    print(err.reason)       # a fixed name, made for translating
```

| Question | Answer |
|---|---|
| which class means what, and is it worth trying again? | [Errors](protocol/connection.md#errors) |
| what do I tell the user? | [When it goes wrong](protocol/connection.md#when-it-goes-wrong), by `reason` |
| what does the error number of a **robot** mean? | [error-texts.md](protocol/error-texts.md) |

A REST call and each request of the login end after 30 seconds without a complete
answer; `request_timeout=` changes that. When a REST login has run out,
the client logs in once more by itself and repeats the call.

## Models

All in `roombapy_prime.models`. The names by module are in
[`reference/api.md`](reference/api.md#roombapy_primemodels); the fields and their meaning
are in the documents.

| Answer | Classes | Fields |
|---|---|---|
| a mission, its timeline | `MissionHistoryEntry` | [missions.md](protocol/missions.md#reference) |
| battery, dock, counters, firmware | `RobotState`, `StatsShadow`, `SoftwareStatusShadow` | [status.md](protocol/status.md#reference) |
| settings, schedules, quiet times | `RobotSettings`, `Schedule`, `QuietTimes` | [settings.md](protocol/settings.md#reference) |
| a command | `RoutineCommand`, `Region`, `CommandParams` | [commands.md](protocol/commands.md#reference) |
| maps, floor plan, live map | `P2MapData`, the classes ending in `Feature`, `PositionUpdateMessage` | [maps.md](protocol/maps.md#reference) |
| favorites, suggestions | `FavoriteV1`, `ClassicFavorite`, `RoutinesDefaultsResponse` | [favorites.md](protocol/favorites.md#reference) |
| parts | `RobotPartsInfo`, `PartsCatalog`, `RobotSerialInfo` | [parts.md](protocol/parts.md#reference) |
| photos of obstacles | `MissionImageReview` | [obstacle-images.md](protocol/obstacle-images.md) |

`RobotStatusV2` is a class of the app that no robot sends; the state is in
`RobotState`.

## Two rules the parsers follow

**1. A `from_json` returns an empty object rather than raising** when it gets
something that is no object, such as a server's error page or None. One strange
answer must not end the caller's program.

There are three exceptions:

- **The features of a floor plan raise.** A room without an id and a shape is not an
  empty room.
- **None instead of an empty object**: `Region`, `HouseholdSchedule`,
  `CommandPolygonMetadata` and `SignedUrl`, which are also sent and cannot do without an id or address, and
  `BoundingBox`, `ObstaclePose` and `OdoaFeatures`, where None means "there is none".
- **`PositionUpdateMessage.from_json` raises `ValueError`** for a position it cannot
  read. `watch_live_map()` leaves such a message out and logs it.

**2. A command without a target is not sent.** `Region.to_json()` raises when the id
of the region is empty. A robot that gets a target it does not know may clean
everything instead.

`roombapy_prime/tests/test_parser_contract.py` checks every model and lists the
exceptions.

## Not in this library

iRobot's cloud has these too. They are known from the app's configuration and
have not been called.

**Several robots cleaning together.** Nobody with two suitable robots has tried it.

| Purpose | Method | Path |
|---|---|---|
| read the team | GET | `/v1/{blid}/team`, `…/team/report`, `…/team/status` |
| set it up, switch it on | POST | `/v1/{blid}/team/config`, `…/team/config/enable` |
| end it, delete it | POST | `/v1/{blid}/team/cancel`, `…/team/delete` |
| command to the other robot | POST | `/v1/{blid}/team/command` |
| demonstration | POST | `/v1/{blid}/team/configDemo` |

**Left out on purpose:**

| Purpose | Method | Path | Why |
|---|---|---|---|
| add a robot to the account | POST | `/v1/user/associations/robots/{blid}?change_ownership=0` | done once, in the app |
| answer, mark or delete messages | POST, PUT, DELETE | `/v1/user/timeline/events/{id}` | part of the app |
| surveys | GET, POST | `/v1/insights/surveys/{blid}`, `/v1/robots/{blid}/timeline/surveys/{id}/response` | part of the app |
| release photos of obstacles | POST | `/v1/robots/{blid}/imageupload/approval` | sends iRobot the keys to photos from the owner's home |

`roombapy_prime.mqtt_client.PrimeMqttClient` is the transport. It can be reached, but is
not part of the public API and may change at any time.
