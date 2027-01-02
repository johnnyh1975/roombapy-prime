# Changelog

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
What changed for a user of the library. What robots and the cloud send is in
[`docs/protocol/`](docs/protocol/README.md).

## [Unreleased]

### Added

- `rest.edit_schedule(schedule, edit)` changes what `robot.change_schedule()` has no argument for, such
  as the frequency, and leaves the rest of the schedule and its group as it is. `rest.remove_schedule(schedule)`
  deletes one and keeps the others of its group.
  [`settings.md`](docs/protocol/settings.md#change-a-schedule)

### Fixed

- `update_schedules()` raised `AttributeError` when a schedule of the group had a frequency that the library
  does not know, and a command read from the history when a room had an unknown type. Both are sent
  back as they were.
- `print()` of a mission in the history, an event of its timeline and a part shows the names of 1.3, such as
  `started_at`, `result` and `percent_used`, and leaves out what is None, as that of a state does.

## [1.3.0b3] - 2027-01-02

### Added

- `get_current_settings()`, `watch_current_settings()` and `change_settings()` work on every
  robot, also on a Classic one on the local network. The names say what
  they do: `passes="two"`, `suction_mode="carpet"`, `clean_edges=False`. A setting it does not have, and a value of the wrong type, raise
  `InvalidArgumentError` or `NotSupportedError` and are not sent. [`settings.md`](docs/protocol/settings.md#settings-of-a-classic-robot) has the names.
- `home.discover_local()` looks for the Classic robots of a home on the local network and controls those
  that answer, also at a new address. `discover_robots()` has every robot that answers, without an
  account. [`home.md`](docs/protocol/home.md#find-robots-on-your-network)
- `list_favorites()` and `run_favorite("Evening")` work on every robot: the favorites of the app
  that are for it, by name, id or as listed. A Classic robot gets the command over the local
  network, with the newest version of its map. `run_favorite()` of a `PrimeRobot` still takes a
  `FavoriteV1`. An unknown name raises `InvalidArgumentError` with the new reason
  `ErrorReason.FAVORITE_UNKNOWN`. [`commands.md`](docs/protocol/commands.md#run-a-favorite)
- `list_schedules()` works on every robot: on Prime those of the household that are for it, on
  Classic those that the robot keeps itself. `change_schedule(schedule, enabled=False)` turns one off.
  [`settings.md`](docs/protocol/settings.md#schedules-of-a-classic-robot)
- `add_schedule()`, `change_schedule()` and `remove_schedule()` on every robot plan a cleaning for
  every week, with the days and times of Python and, where the robot knows rooms, for rooms by
  name. What a robot cannot keep is refused before anything is sent.
  [`settings.md`](docs/protocol/settings.md#add-or-delete-a-schedule)
- `list_maps()` on every robot that keeps maps: `RobotMap` has its name, rooms, zones and version
  in the same form for both kinds. `list_rooms()` lists the rooms of a map before its zones now.
  [`maps.md`](docs/protocol/maps.md#list-maps-and-rooms)
- `get_floor_plan()` on every robot that keeps maps, and on both REST clients: `FloorPlan` has the
  outline of each room in metres, in the same form for both kinds.
  [`maps.md`](docs/protocol/maps.md#read-the-floor-plan)
- `PrimeRobot.get_quiet_times()` finds the household of the robot itself and returns `QuietTimes` with a
  `start` and an `end`. Setting them stays on the REST client, because nobody has seen it work yet.
- `clean_rooms()` takes `options=CleaningOptions(mode="mop", passes="two")` on every robot that knows
  rooms, one for all or one for each room, and the schedules do, too. The words are the same for both
  kinds and the same as in the settings. What the robot does not take is refused.
  [`commands.md`](docs/protocol/commands.md#choose-how-to-clean)
- `mop_wetness="wet"` for a room and as a setting, read and written as the same word. `pad_wetness` of 1.2
  has the numbers for each pad.
- `robot.supported_modes` lists the modes that `CleaningOptions` can have for this robot, and a Prime robot
  refuses one that it does not have, as a Classic one does. `robot.software_version` is its software.
  [`commands.md`](docs/protocol/commands.md#choose-how-to-clean)
- `robot.list_parts()` lists its parts with `percent_used` and `minutes_left`, which are None when the
  cloud does not count them. [`parts.md`](docs/protocol/parts.md#read-the-counters)
- `room.room_id` in the timeline of a mission is the id that `list_rooms()` has.
- `print()` of a state or of the settings shows the names to go on with, such as `battery_percent` and
  `passes`, and leaves out what is None. A name of 1.2 in `change_settings()` is answered with the new one.
- The simulated robots bring their types to mypy and pyright.
- `robot.has_cloud_data` says whether history, parts, favorites, maps and rooms can be read.
- `error_code` of a mission in the history is the error that ended it. It was always None until now,
  because robots send it under another name.
- What the calls of a robot take and return can be imported from `roombapy_prime`: `CleaningOptions`,
  `RobotState`, `RobotSettings`, `Schedule`, `FloorPlan`, `MissionHistoryEntry`, `RobotPart`, `QuietTimes`.
- `RobotSettings` has six settings of Classic robots: `stop_when_bin_full`, `clean_edges`,
  `gentle_mode`, `lane_overlap`, `obstacle_avoidance` and `charge_light`; and `passes`, `suction_mode`,
  `schedules_on_hold` beside the names of 1.2.
- Settings of a Prime robot in words, not numbers: `suction_power="high"`, `bin_emptying="every_mission"`,
  `pad_washing="by_area"`, `pad_washing_heat`; areas in square feet, times with their unit in the name.
  [`settings.md`](docs/protocol/settings.md#values)
- `square_metres_covered` for a mission, now or in the history; `mode`, `pause_ends_at` and
  `continues_at` for the mission now; `started_at` and `ended_at` for an event of the timeline.
- `error_text` and `not_ready_text` are an `ErrorText`: `print(text)` shows what it is, `text.advice`
  what to do, and `text.for_robot("Downstairs")` puts the name in. It is still the dictionary of 1.2.
  [`error-texts.md`](docs/protocol/error-texts.md#show-the-text-of-a-state)
- Tools: simulated Classic robots answer a search on the network, and keep schedules.
- Tools: a simulated Max 775 Combo (`775`), which empties its bin and fills its water in the
  middle of a mission.
- Clearer names beside those of 1.2, which all stay valid: `RoombaError` and `ErrorReason` for `CloudError`
  and `CloudErrorReason`, because the errors also come from a robot on the local network; `RobotState` for
  `CurrentStateShadow`, with `battery_percent` and `mission`; `started_at`, `square_feet_covered`,
  `error_code`, `mission_number` and `duration_minutes` for a mission, now or in the history;
  `washing_state`, `drying_state`, `refill_state` and `tank_level` for the dock; `rest.list_missions()` for
  `rest.get_missions()`, with `before=` also as a `datetime`. [`UPGRADING-1.3.md`](docs/UPGRADING-1.3.md#old-call-new-call) has the table.
- A schedule and a favorite say what they clean: `rooms`, as entries of `list_rooms()`, `options`, a
  `CleaningOptions` for each of them, and `cleans_all`. `change_schedule(schedule, options=...)` cleans the
  rooms that it has in another way. [`settings.md`](docs/protocol/settings.md#read-the-schedule)
- `Schedule.stored` is all that the cloud or the robot has for it. In the betas that was `Schedule.options`
  for a Prime robot. `ClassicFavorite.is_deleted`.
- New reasons of errors: `INVALID_ARGUMENT` for every `InvalidArgumentError` without a closer one
  (before `REQUEST_REFUSED`, which is an answer of iRobot), `SCHEDULE_UNKNOWN`, and `ROBOT_OFFLINE`
  for a command to a robot that the cloud does not reach (before `ROBOT_DID_NOT_REACT`).

### Fixed

- A robot that joins the account while a program runs is followed by `watch_current_states()` after the next
  login, and can be controlled. Until now that took a new home.
- `change_settings()` refuses a number that makes no sense, such as a volume of 300, and `timezone="Berlin"`.
  `list_missions()` refuses a negative `limit` and a text as `before`. Before, the robot or the cloud got them.
- `ended_on_dock` of a mission is True or False. Before, it was 1 or 0 as sent.
- The examples end with a message, not with a traceback, when the account has several robots.
- `home.watch_current_states()` of a closed home raises `ShadowConnectionError`, as the watches of a robot do.
  Before, it ended at once, and a program that begins it anew in a loop stood still.
- `robot.name` is the new name after `change_settings(name=...)`, not only after the next login.
- Closing a home leaves no "was never awaited" and no "exception was never retrieved" of its own in the log.
  A failure that repeats is logged as a warning once, and without a traceback when the cloud is down.
- Too many requests at once are `RATE_LIMITED`, and a fault of the cloud `SERVER_ERROR`, also for a state
  or a setting. Before, both were `SHADOW_REJECTED` with "check the names and values you sent".
- A login that is answered with HTTP 4xx and no reason is `REQUEST_REFUSED`, not `RESPONSE_MALFORMED`.
  `AuthError` has `retry_after`, as `RestRateLimitedError` does.
- `change_settings(wait=…)` of a Prime robot that is offline raises `CommandError` with `ROBOT_OFFLINE`,
  as the commands do. Before, it was `ROBOT_DID_NOT_REACT`.
- A setting that only the other kind of robot has raises `NotSupportedError` from `change_settings()`, as
  `clean_rooms()` does. Before, it was `InvalidArgumentError`.
- A closed `aiohttp` session is an `AuthConnectionError` or `RestConnectionError` with `NOT_CONNECTED`.
  Before, aiohttp's `RuntimeError` reached the caller.
- `dock()` right after `start(wait=…)` or `clean_rooms(wait=…)` brings a Classic robot with maps home. Before,
  the start returned with "recharging", and the robot, about to leave, ignored the way home.
- `home.watch_current_states()` reports when iRobot's cloud cannot be reached any more, or refuses a new
  login: each Prime robot with the `error` and `is_online=None`, and with its state when the cloud is back.
  Before, the last report went on saying "online". `robot.watch_online()` yields None meanwhile.
- `home.close()` and leaving `watch_current_states()` leave no task of this library behind. Before, one or two could
  wait up to three seconds for an answer that no longer came, which the test tools of Home Assistant
  report as an error.
- A login that iRobot's servers answer with HTTP 429 or 5xx raises `AuthError` with `RATE_LIMITED` or
  `SERVER_ERROR`. Before, it was `RESPONSE_MALFORMED`.
- `start(wait=60)` on a robot that is cleaning already returns after three seconds. Before, it
  waited the whole minute and then raised `CommandError`.
- Wrong arguments are refused with a message that says what goes:
  `clean_rooms(None)`, `home.robot(0)`, the rooms of another robot, an address with `http://`, and
  `open_home()` with a country that is not two letters.
- A robot comes back when the cloud refuses its login although the login still has time left: it
  logs in again at the next attempt, for this reason at most every 15 minutes. Before, it could
  stay away for up to an hour.
- `watch_live_map()` goes on after a message it cannot read. It is left out and logged; before, a
  single one ended the map with a `ValueError`.
- The error for a refused read or change shows the cloud's text without robot ids and secrets.
- A value the cloud did not send is None: `estimate`, `unit` and `confidence` of a `TimeEstimate`
  (before 0.0 and an empty text), `is_default`, `is_deleted` and `is_hidden` of a favorite that
  was read (before False). A type checker may now ask you to handle None.
- Tools: a simulated Prime robot takes commands also when the same program had a simulated home
  without one before.
- Tools: the dock of the simulated `combo` stops drying the pad when the robot leaves, as the
  recorded one did. Before, it dried through the whole mission.

### Deprecated

- `PrimeRobot.get_settings()`, which has the settings as they were sent: use `get_current_settings()`,
  or `get_named_shadow("rw-settings")`.

### Changed

- Printed answers, such as `print(entry)` or `%s` in a log, no longer show robot ids, serial numbers, the
  signed addresses of maps or the password hash. The fields themselves are as before. The search for
  robots keeps ids and hardware addresses out of the log as well.
- The examples work with every robot that can do it, Prime or Classic. New are `follow_all.py` and
  `floor_plan.py`; `schedules.py` adds and deletes, too. The
  [reference](docs/reference/api.md#what-the-calls-return) has the fields of what the calls return, and
  [`home.md`](docs/protocol/home.md#handle-errors) says which error to catch.
- The warnings of the calls deprecated since 1.0 name the call of the robot that replaces them, such
  as `robot.list_favorites()`.
- The errors of the connection to the cloud say in plain words what happened and what to do next.
  Topics and codes follow in brackets. `reason` is what to check in a program: it is unchanged,
  only the texts are new.

Names of 1.3.0b1 and 1.3.0b2 that are others now; nothing of 1.2.0 is:

- `RoomRobot` is `SmartRobot`: a robot with lasting maps. `ClassicSmartRobot` is a `ClassicRobot` and a
  `SmartRobot`, and a `PrimeRobot` is one, too.
- `robot.get_rooms()` is `list_rooms()` and `robot.get_missions()` is `list_missions()`, like
  `list_schedules()` and `list_favorites()`. Its argument is `include_cancelled`, as in `MissionResult`.
- `robot.get_parts()` is `list_parts()` and returns the list itself, and `robot.has_history` is
  `has_cloud_data`, because it also answers for parts, favorites, maps and rooms.
- `change_settings()` takes `passes` and `suction_mode` in place of two switches each, and words in place
  of numbers, such as `suction_power="high"` for `suction_level=3`.
  [`UPGRADING-1.3.md`](docs/UPGRADING-1.3.md#from-a-beta-of-13) has each old name.
- `rest.get_map_rooms(map_id)` is `rest.list_rooms(map_id)`, and `report.online` is `report.is_online`,
  like `robot.is_online()`.
- `clean_rooms()` of a `PrimeRobot` takes `options=CleaningOptions(mode="vacuum")` in place of
  `params=CommandParams(operating_mode=2)`, as every robot that knows rooms does.
- `SettingsChanges` is `PrimeSettingsChanges`, beside `ClassicSettingsChanges`.
- `add_local("192.0.2.20", blid, password)` is `add_local("192.0.2.20", blid=blid, password=password)`:
  an id and a password given the wrong way round were not noticed.
- `create_prime_robot()` has no `from_classic` any more: Classic robots come from a `Home`.

## [1.3.0b2] - 2027-01-01

### Added

- `robot.has_history` says whether `get_missions()`, `get_parts()` and `get_rooms()` work for a
  robot: not for one that is only known locally, and not for an unknown model.
- `CloudErrorReason.ROOM_UNKNOWN`, for a room that no map of the robot has. `home.robot()` raises
  with `ROBOT_AMBIGUOUS` when several robots fit. Both were `REQUEST_REFUSED`; the exceptions are
  the same.
- Tools: `roombapy-prime-simulate` runs a program without a robot and without an account, against
  twelve simulated robots, iRobot's cloud and AWS IoT with its limits.
  `roombapy_prime_tools.simulator` does the same in a test. What is recorded and what is a guess is
  in [`tools/SIMULATORS.md`](tools/SIMULATORS.md).
- Tools: `roombapy-prime-check --advanced` starts a favorite of a Prime robot that you choose,
  and its long watch covers all Prime robots of the account. `roombapy-prime-validate` reads
  all nine parts of the robot's state.

### Changed

- Several Prime robots of an account are read side by side. Before, each waited for the answer
  to the others.
- Setting `robot.deployment` or `robot.svc_deployment_id` is deprecated: pass them to
  `PrimeRobot()`.
- A login refused for a wrong e-mail address or password now says so, and what to check, in
  place of "Gigya login failed: Invalid LoginID". The exception and its `reason` are the same.
- Tools: `roombapy-prime-check` finds a Classic robot of the account on the network by itself;
  it asks for the address of one that it does not find, for example in another VLAN. Its
  report lists the settings it read. With `--no-account` it says what the local password of a
  robot is and how to get it.

### Removed

- Tools: `verify-commands`, `verify-settings-write`, `verify-region-commands`,
  `verify-region-commands-session`, `verify-shared-connection`, `verify-favorite-write`,
  `verify-schedule-write` and `verify-named-shadows`. `roombapy-prime-check` and
  `roombapy-prime-validate` do most of it; the README of the tools says which for what, and what
  none of them does any more.

### Fixed

- When iRobot's cloud does not answer, several Prime robots of a home say so at the same time.
  They waited one after the other, five of them up to 40 seconds.
- A `wait` that is no number of seconds, such as `wait="30"`, is refused before the command is
  sent. The robot drove off, and the error came after that.
- An address such as `192.0.2..20` is refused. Connecting to it never ended.
- Connecting to a Classic robot ends after 45 seconds at the latest.
- A Roomba 980 that is paused, or charges in the middle of a mission, is `paused` and
  `recharging`, no longer `stopped` and `docked`.
- When one robot of an account gives up on its connection, another one that connects at the same
  time keeps it. It looked connected and was closed for good. `disconnect()` during `connect()`
  wins, for a robot that shares its connection too.
- A robot that nobody holds any more is gone at once, and reports no change of its topics.
- `get_household_id()` of a robot of a closed home says that the home was closed.
- After a read or a change of a Prime robot was cancelled, or got no answer in time, every
  later one of the same shadow could end in a timeout until the next connection. The same
  after a watcher of `…/accepted` had ended.
- Tools: `roombapy-prime-check` waited five seconds at each reading of the settings for those
  that a Classic robot does not have.
- Tools: `verify-map-edit`, `verify-virtual-wall-write` and `verify-mission-timeline` put the map
  back, or send the robot home, also after a second Ctrl+C and when the terminal is closed.
  Until now that left the map changed or the robot driving.
- Tools: `verify-map-edit` sets the room back without asking, also when the keyboard is gone.
  After Ctrl+C `verify-virtual-wall-write` does not send the zones once more in another form.
  Questions without a standard input are a no; a letter that the console does not have no longer
  ends the output. `validate` tries twice to delete its test favorite, and then names it.

## [1.3.0b1] - 2027-01-01

### Added

- **`open_home()`: all robots of an account with the same calls, Prime and Classic.**
  History, rooms and parts, state and commands, one at a time or all at once. A Prime
  robot is controlled over the cloud, a Classic robot on the local network:
  `await robot.use_local("192.0.2.20")`, with the new extra `roombapy-prime[local]`. It needs no session and no robot id, and connects when it has
  to. `CloudAccount` and the clients stay for everything else. The guides and the
  examples start with it now.
- **Each robot of a home is an object of its kind**: `PrimeRobot`,
  `ClassicSmartRobot` (i, j, s, m6) or `ClassicEphemeralRobot` (600, 900, Essentials).
  A kind has only the calls that fit it, so a 980 has no `clean_rooms()`.
  `home.robot("Downstairs", PrimeRobot)` asks for a kind, and `robot.kind` says it as a
  text: `prime`, `classic_smart`, `classic_ephemeral` or `unknown`. `PrimeRobot` is the class
  of 1.2.0 with all its calls; from a home it connects by itself.
- **A home without an iRobot account**: `open_home()` without arguments, and
  `await home.add_local(address, blid, password)` for each Classic robot, with `sku=` and
  `name=` also for one that is switched off. In a home with an account it adds robots that
  are not on it.
- **`home.watch_current_states()`** follows all robots until you leave it. One that cannot be
  reached is tried again, and robots that are added later are followed, too.
- **`robot.get_current_state()` and `robot.get_current_settings()`** read battery,
  dock, mission and settings as objects. Until now the caller had to know the name
  of the shadow and unpack the answer.
- **`robot.clean_rooms(["Kitchen", "Hall"])`** cleans rooms and zones by name and finds
  their map. Capitals in a name do not count. It sends nothing when no room is given or one is in doubt; a hand-built
  command without rooms cleans the whole house. Where two maps
  have the same names it takes the entries of `robot.get_rooms()`, the new `Room`.
- **`rest.get_map_rooms(map_id)`** lists the rooms and zones a Prime map has now. The list on
  the map alone can miss rooms, and keep some that were merged in the app.
- **`robot.start()`, `pause()`, `resume()`, `stop()`, `dock()`, `find()` and
  `run_favorite()`.** With `wait=30` they end when the robot does it, and return its
  state. When it does not, or the cloud did not take the command, they raise the new
  `CommandError`, with the last state of the robot as `state`.
- **`robot.change_settings(child_lock=True)`** takes the names of `RobotSettings`, and
  with `wait` ends when the robot reports the new value. Until now a setting was read
  as `child_lock` and written as `"childLock"`.
- **Three reasons more, `CloudErrorReason.ROBOT_DID_NOT_REACT`, `NOT_SUPPORTED` and
  `LOCAL_PASSWORD_REJECTED`.** A program that translates the reasons needs a text for each. The
  last one is a Classic robot that refuses its local password; `CREDENTIALS_REJECTED` is only
  about the account.
- **`robot.watch_current_state()`** yields the whole state, now and after each
  change, also across a lost connection. Until now the caller had to put the updates
  together. `watch_current_settings()`, `watch_mission()` and `watch_dock()` have
  settings, mission and dock reports as objects, and `watch_shadow(name)` does the same
  for any other shadow.
- **`robot.is_online()` and `robot.watch_online()`** say whether the robot can be reached.
  The cloud keeps the last state of a robot that is switched off, which looks like a
  current one. `watch_current_states()` of a home has it as `report.online`.
- **`roombapy-prime-check`** (tools) tests a Prime or a Classic robot: it reads, changes the
  settings and puts them back, starts the robot and sends it home, and asks before each part.
  `--advanced` adds a room, more settings, response times and a connection of 70 minutes. Its
  report has no names, addresses or ids.
- **The tools run on Windows** with an event loop that can carry an MQTT connection. Before,
  every robot looked unreachable there.
- **`RobotActivity` and `MissionResult`** can be imported from `roombapy_prime`.
- **`state.activity`** says what the robot is doing, as one of the new
  `RobotActivity`: cleaning, paused, returning, docked and so on. A robot that charges
  in the middle of its mission is `recharging`, not `docked`.
- **The state of a Classic robot has Classic error texts.** `error_text` of the mission
  and the dock used the table for Prime robots, where many numbers mean something else.
  New beside it: `not_ready_text` says why the robot does not start. The message of a
  `CommandError` names both. Every error text has a `label`, for a Prime robot the title.
- **`async with` connects and disconnects a robot.**
- **`rest.list_schedules()`** has the schedules of all groups as objects, the new
  `Schedule`, with Python's weekdays and times. **`rest.set_schedule_enabled()`** turns
  one on or off and sends the rest of its group back unchanged; a caller who forgot
  that deleted the others.
- **`rest.set_quiet_times(time(22), time(7, 30))`**, and `start` and `end` of the quiet
  times as clock times. Nobody has reported setting them yet: the one attempt, with the call
  underneath, was refused with HTTP 400.
- **`FavoriteV1.unreadable_commands`** counts the commands of a favorite that could not be
  read. `run_favorite()` does not send such a one.
- **`started_at`, `ended_at` and `error_text` of a mission.** The times are in UTC.
- **`map_id`** of a Prime map, as on a Classic map.
- **`list_favorites()`** of both REST clients has the favorites as objects; those of a
  Classic account are the new `ClassicFavorite`.
- **`MissionHistoryEntry.result`** says how a mission ended, as one of the new
  `MissionResult`.

### Fixed

- A robot from `account.prime_robot(blid, auto_refresh=True)` that connects for the first time
  after its token has run out gets a new one first. Until now every attempt failed. So
  `connect()` can raise an `AuthError` now, when that login fails.
- **A command no longer waits for the answer to a read.** With an unanswered read a `stop()`
  went out up to eight seconds late, also for another robot of the account.
- **A connection that drops during a read is rebuilt at once.** The read waited for its
  whole timeout first. It raises `ShadowConnectionError` with the reason `connection_broken`.
- **Rooms of a Classic map had no id on some accounts.** They send it as `region_id`
  instead of `id`; only the second was read.
- **Registering for obstacle photos** (`roombapy_prime.obstacle_images`, not part of
  the stable API) sends the field names the service takes and reads the certificate
  from its answer, as seen on a j7 (#145). `register_device()` no longer registers a
  robot with the account, a step nobody has tried: it raises `CloudError` with the
  reason `not_supported` when the login does not list the two as registered
  (`user_cert`), and `fetch_epoch` is gone.

## [1.2.0] - 2026-12-29

### Added

- **More of a mission is read**, from Prime and Classic robots:
  `MissionHistoryEntry` has `end_error_code` (the error that ended the mission),
  `number_of_recharges`, `initiator`, `wifi_bars_percent`, `wifi_channel` and `maps`
  (a list of the new `MissionMap`). Until now they were only in `raw`.
- **Missions of Classic robots name their map.** The events of the timeline,
  the plan, the position and the command have `map_id` and `map_version`
  there too; before, only rooms had them.
- **`UnknownRobotError`**, with the reason `robot_unknown`, for an id that is
  not on the account. It is also a `KeyError`, which it was before.
- **Names for three endings of a mission** that robots send: `inc`, `bat` and
  `schErr` are `DoneCode.STOPPED_EARLY`, `BATTERY_EMPTY` and `SCHEDULE_FAILED`.
  They compare equal to the text as before.
- **Objects without a parser call.** `get_missions()` works the same for Prime
  and Classic robots; missions cancelled right after the start only come with
  `include_canceled=True`, as in the app. New for Prime: `get_households()`, `get_clean_score()`,
  `get_room_times()`. New for Classic: `list_maps()`, with the new classes
  `ClassicMap` and `ClassicRoom`; `map_version` is the version a room command needs. The untyped calls stay.
- **`DockCapabilities.detergent`** and **`BinStatus.full`**. An X1 reports its
  detergent in `dock.cap`, where it was not read.

### Fixed

- **`examples/schedules.py` finds the household.** It looked under a key that
  the answer does not have and always said there was none.
- **Without a topic prefix from the login, the error says what to do.** Eight
  calls name it in the same words now.
- **A pad wash with 0 as amount or state reads 0**, not None, and so does a
  time of 0 of a timeline event.
- **`PlanEvent` reads its map on Prime robots too** (`p2mapId`, `p2mapvId`), and
  its type says that `upcoming` can hold objects, as robots send them.
- **`parse_user_households()` takes a single household**, which is what the
  cloud answers, as well as a list.
- **The error of `primary_blid()` for several robots masks their ids**, as
  every other error and log line does. The full ids are the keys of `robots`.
- **A refused login is not repeated every minute.** With `auto_refresh=True` the
  robots went on logging in after "account locked" or a wrong password, which
  can keep the lock. They wait 15 minutes now; `account.relogin()` does not.
- **Errors and log lines no longer show what they should not.** An unexpected
  login answer is described and not quoted: it could hold passwords and tokens.
  Errors of a download keep no signed address, "No response to GET" and the
  debug lines of paho mask the robot id.
- **`get_firmware()` sends no login.** The catalogue is public and on another
  host than the account.
- **A call that is refused for good costs one login, not one each.** When HTTP 403
  stays after a new login, REST calls wait 15 minutes before they cause another.
- **`ensure_mqtt_token()` raises `UnknownRobotError`** for an id that is not on the
  account. It returned a login without a token for it.
- **A login answer of the wrong kind raises `AuthError`** and not TypeError or IndexError.
- **The login and signed requests follow no redirect**, and an id of `.` or `..` is
  refused. Map and photo files are unpacked up to 64 MiB.
- **`RestError.raw_response` has its secrets blanked**, as the login's errors do.
- **MQTT uses the root certificates of `SSL_CERT_FILE`** when it is set. The error
  for a missing certificate says to set it, but only login and REST read it.
- **`PolygonEvent`, `SubRoomEvent` and `PanoramaEvent`** read their map under each of
  its three names, like the other events.
- **`paho-mqtt` 2.1 and `certifi` 2023.7.22** are the oldest versions allowed. paho 2.0
  was named, but aiomqtt never worked with it.
- **Error texts of the library no longer speak of Home Assistant or of scripts**, but
  say what a caller does. The log lines say "favorite", as the names do.
- **`examples/maintenance.py --reset ID`** resets the part you name. `--reset-filter`
  took the first one counted in minutes, whatever it was.
- **The tools:**
  - `verify-virtual-wall-write` sends nothing when `--p2mapv-id` is not the
    current version of the map. Its older list would have deleted every zone
    drawn since.
  - `verify-region-commands` checks before every step that the favorite belongs
    to the robot, not only for `--send-with-initiator`, and the option it names
    for sending it anyway, `--i-know-the-robot-id-differs`, exists now.
  - `verify-region-commands --list-rooms` lists the rooms also when the files of
    the map cannot be read.
  - `verify-writes` ends with an error code when the run failed.
  - `verify-virtual-wall-write` and `verify-map-edit` put the map back also when no
    answer came or after Ctrl+C. Before, the change could stay.
  - `verify-virtual-wall-write` sends nothing when it cannot tell whether the version
    is the current one, or when the map has a zone of an unknown kind. Both could
    have deleted zones.
  - `verify-writes` asks before everything it sends. `set_map_name` needs
    `--new-name` instead of writing a test name, `initiator_mission` needs
    `--i-understand-this-will-move-my-robot`, and an unknown `--p2map-id` is refused.
  - `validate` asks which robot to check when the account has several, instead of
    ending there. `--list-robots` prints their ids.
  - `verify-favorite-write --create-and-delete-test` no longer asks whether the
    favorite shows in the app, where it never does, and names the command that
    deletes it.
  - `obstacle-images register` creates the key file first. In a folder that does not
    exist, the key was registered and then lost.
  - `verify-mission-timeline --start-mission` stops the robot and sends it home also
    after Ctrl+C.
  - `verify-region-commands-session` sends two forms of a favorite, not three: the
    library fills in the initiator when it reads it.
  - `verify-local-channel` shortens ids and addresses, because its output is meant
    for an issue.
  - Reports, issue links and saved answers show only the last four characters of a
    robot id, and no id of the owner or the household's users.

## [1.1.1] - 2026-12-19

### Fixed

- **An idle connection no longer drops every two minutes.** The MQTT
  keepalive is 20 s, the iRobot app's, instead of 60. iRobot's cloud
  closes a connection that has sent nothing for about 60 s, and at 60
  the ping only sometimes came first: outside a mission the connection
  dropped about every two minutes with `[code:128]` and was rebuilt.
  Found and measured by @draculabus69 (johnnyh1975/ha_roomba_plus#297).

## [1.1.0] - 2026-12-15

### Changed

What a caller may notice. All of it follows from answers of an
unexpected shape being read rather than raising; with the answers seen
so far, nothing changes.

- **Other exception types for broken input.** `decode_rawmap_to_png` and
  `parse_map_bundle` raise `ValueError` (was `IndexError`,
  `tarfile.ReadError` or `EOFError`); a login whose connection token
  lacks a key raises `AuthError` (was `KeyError`).
- **`Region.from_json` and `HouseholdSchedule.from_json` return None**
  for what is no object; their return types say so.
- **An empty part of the current state is an empty part.** `bin`,
  `cleanMissionStatus`, `dock`, `runtimeStats` and the dock's `cap` sent
  as `{}` parse to an instance whose fields are None (was None); sent as
  a number or text they are None (was an empty instance). Code that
  tests the part for None should look at the field it needs.
- **A live map position that cannot be read ends `watch_live_map()`'s
  iteration with `ValueError`**, as an answer that is no object already
  did. Before, it raised inside the MQTT callback and was dropped.
- **Error messages name a robot by the last four characters of its id**,
  as the log lines do.

### Fixed

- **A mission history entry whose `timeline` is a list** raised
  `AttributeError` (reading the coverage strategy), failing the whole
  history. A list timeline was already read as the events; it now has no
  strategy instead.
- **A timeline whose events are not a list** (`finEvents: 3`) raised
  `TypeError` in `parse_mission_timeline`; a string was read as one empty
  event per character. Both are no events now.
- **`MissionTimelineReport.from_json`** raised on a `cmd` that is not a
  mapping and on event lists that are not lists; they read as absent, as
  everywhere else in the mission history.
- **Three timeline sub-events read only the jadx property names**, which
  no robot sends, so their fields were always None: `DiscoveryEvent`
  (`mapId`, `mapVersion`, `regionId`), `PadDryEvent` (`padDryState`) and
  `RefillEvent` (`fluidAmount`, `fluidReplenishmentState`). They read the
  app's serializer names first now (`p2mapId`, `p2mapvId`, `rid`;
  `pdState`; `flAmt`, `frState`), the old ones as a fallback -- the
  correction `PadWashEvent` and `RoomEvent` had already had from real
  data.
- **A shadow value of the wrong type** raised `TypeError` and failed the
  whole state: `p2maps` or `cleanMissionStatus.condNotReady` that is not
  a list. Both are empty now.
- **The parts of the current state follow one rule.** `bin`,
  `cleanMissionStatus`, `dock`, `runtimeStats` and the dock's `cap` gave
  an empty part for a number or text and None for an empty object; the
  other parts already gave None for what is no object and parsed an
  empty one. All of them do that now.
- **`get_map_version` raised `TypeError` or `ValueError`** for an answer
  that is not an object, past every `except RestError`, and turned a
  list of pairs into a document. It raises `RestError` now, as
  `get_pmap_umf` does; `get_map_region_names` and `get_map_region_ids`
  follow.
- **`get_favorites` raised `TypeError`** when the wrapping object's
  `favorites` was not a list. That is no favourites now, as for any
  other answer it cannot read.
- **Twelve models raised `TypeError` or `KeyError`** for an answer of the
  wrong shape, `get_live_map_stream` and `list_maps` among their callers.
  `LiveMapStreamInit`, `P2MapVersion`, `RoomMetadataEntry`, `CatalogPart`
  and `TimeEstimate` have defaults now and parse to an empty instance;
  `Region` and `HouseholdSchedule` return None for what is no object (as
  `SignedUrl`, `CommandPolygonMetadata`, `BoundingBox` and `ObstaclePose`
  already did), and lists of them skip such entries. A live map position
  that cannot be read raises `ValueError`, the error `watch_live_map()`
  passes on -- before, a `pos_update` of the wrong shape raised in the
  MQTT callback. An estimate that is no number is 0.0 instead of
  raising.
- **A value of the wrong kind at one key took a whole answer down** in
  some two dozen parsers: a number or text where a list belongs was
  iterated, a list where an object belongs got `.get`. Households, parts,
  robot status and settings, routines, schedules, time estimates, map
  bundle manifests and features, plans in the mission history, among
  others. They read it as nothing now (`models/_shape.py`), as an answer
  that is no object already was. GeoJSON coordinates skip what is no
  list of numbers, and a furniture type this library does not know
  stays a number instead of raising `ValueError`.
- **Errors of the documented kind.** `decode_rawmap_to_png` raised
  `IndexError` for a truncated payload and read a field running past the
  end as whole; both are `ValueError` now, as documented.
  `parse_map_bundle` raises `ValueError` for bytes that are no readable
  tar archive instead of `tarfile.ReadError` or gzip's `EOFError`. A
  connection token without one of its keys fails the login with
  `AuthError` instead of `KeyError`, and credentials whose `Expiration`
  is no text have none instead of failing the login. `parse_user_households`,
  `parse_robot_status_v2`, the map version region helpers and
  `parse_livemap_message_data` take an answer that is no object or list
  as nothing (or, for the live map, as a `ValueError`).
- **Robot ids in error messages.** A failed MQTT publish named its topic
  with the full robot id, and so did three `CloudAccount` errors (a robot
  not on the account, one in neither SKU table, a Classic robot asked
  for as Prime). Applications log these errors and users paste them into
  public issues; the id is masked as in every log line of the library
  (`…CDEF`).
- **A SUBSCRIBE that was never sent** named its topics but not the paho
  error codes its message announced; it names both now.

### Added

- **Property tests** (Hypothesis): the mission history parsers read any
  shape a field can take, and every model is checked against the first
  parser rule of `docs/API_REFERENCE.md` (an empty instance for what is no
  mapping). Pushes run 200 examples, a nightly CI run 20 000.
- **The mission history against the app's serializers**: every field
  must read a name the serializer of its object declares, or be listed
  with what the parser's notes say of it. And a table of which wire key
  fills which field. Mutation testing (`docs/MUTATION_TESTING.md`) of
  `mission_history.py`: 72 % of the changes caught before, 98 % after.
- **The shadow parsers**: a table of every key they read and the field
  it fills, properties that give each key any value, and mutation
  testing of `shadow_state.py`: 75 % caught before, all after.
- **Every parser against any value at every key it reads** (Hypothesis,
  `test_parser_contract.py`): 60 examples per parser on a push, 1 000 at
  night.
- **The Prime REST client**: what each call sends (method, address,
  query, body), every favourite key and its field, and the log lines that
  tell an empty account from an unreadable answer. Mutation testing of
  `rest/prime.py`: 69 % caught before, 95 % after; the rest are
  equivalent.
- **Mutation testing of the whole library** (`docs/MUTATION_TESTING.md`),
  and tests for what it found unpinned:
  - a table of every wire key and the field it fills, for every parser
    (`test_wire_keys.py`);
  - every write body sent exactly: commands, schedules, favourites, map
    edits and their zones, the obstacle image registration, the two
    login requests;
  - the MQTT client on a shared connection (each robot's topics and
    commands), QoS 1, the subscription trimming at its limit, the
    connection settings;
  - boundaries: token freshness, a failed login reused for 30 s, the
    discovery cached for an hour, the live map keep-alive backoff, the
    image bundle size limits, help ids, five minutes of drops;
  - the certificate diagnosis, the login's error messages and the
    answer they keep;
  - code no test ran: the old map edit commands, `parse_automations`,
    `watch_dock_reports`.
- **The models outside the mission history against the app's
  serializers**, each field reading a declared name or listed with its
  evidence.

## [1.0.1] - 2026-12-05

Against iRobot app 3.4.1. Summary: `release-notes/v1.0.1.md`.

### Added

- **`Initiator.MATTER`**: app 3.4.1 names a start over the robot's Matter
  link (Apple Home, Google Home, Home Assistant's Matter integration)
  `matter`.

### Fixed

- **The live map answers again right after a reconnect.** The robot stops
  publishing when the connection drops; `watch_live_map()` resumed the
  subscription but asked for the stream only at its next keep-alive, up
  to a whole interval later. It now asks at once, as the app does since
  3.4.1. A keep-alive that is backing off after failures or a rate limit
  still waits.

### Changed

- **`vendor_reference.json` carries the app 3.4.1 changes** in the Kotlin
  code: `matter`, the reset body without `robot_password`, the routine
  fields `id_multipolys` and `type`, and the mission feedback. It is not
  a new full extract; `_note_3_4_1` says what was brought forward.
- **`reset_robot()`'s docstring**: app 3.4.1 no longer sends
  `robot_password`. The parameter stays and is sent only when given.

### Security

- Releases publish to PyPI from the `pypi` environment through trusted
  publishing, with build provenance for the GitHub release assets
  (`gh attestation verify`). Vulnerabilities are reported privately
  (`SECURITY.md`).

## [1.0.0] - 2026-12-05

The first stable release, together with ha_roomba_plus 4.7.0. It is
1.0.0rc3 under its final number; nothing changed since. Summary:
`release-notes/v1.0.0.md`; what to change when upgrading from 0.9.x:
`docs/UPGRADING-1.0.md`; every pre-release (1.0.0b1 to 1.0.0rc3) in
`docs/archive/CHANGELOG-1.0-prereleases.md`.

### Changed

- **The public API follows semantic versioning**: `roombapy_prime.__all__`,
  `roombapy_prime.models.__all__`, `roombapy_prime.content` and the lookup
  functions of `roombapy_prime.vendor_errors` and
  `roombapy_prime.vendor_errors_classic`. A minor release adds, only a
  major release removes or changes, and what goes away warns with a
  `DeprecationWarning` first.
- **REST calls belong to the REST client** (`account.prime_rest()`,
  `account.classic_rest()`); `PrimeRobot` is the robot's cloud MQTT side.
  The REST passthroughs Roomba+ uses on `PrimeRobot` warn and name the new
  form.
- The REST client is one package with one `send()`; `models.robot_info`
  is split into topic modules and still exports every name.
- `roombapy_prime.diagnostics` moved to the tools package.

### Added

- `CloudAccount.close()` and `async with account`; the examples and the
  quick start start from `CloudAccount`.
- The obstacle image review for Classic robots with a camera
  (`ClassicRestClient.get_mission_image_review()`, `MissionImageReview`,
  `ReviewStatus`).
- `roombapy_prime.content` (parts and help catalogue without a login),
  `SignedUrl`, `MapLink`, `get_map_link()`, `list_maps()`,
  `ensure_mqtt_token()`, token expiry on `PrimeRobot`,
  `MissionHistoryEntry.odoa_features`, `RobotNotReadyError`,
  `InvalidArgumentError`.
- `roombapy_prime.obstacle_images` and the extra `[images]`, outside the
  stable API until it has run against a robot.

### Deprecated

- `PrimeFactory.create_prime_robot()`, in favour of `CloudAccount`.
- The REST passthroughs on `PrimeRobot` that Roomba+ calls, in favour of
  `account.prime_rest()`.

### Removed

- What neither ha_roomba_plus nor a known outside user called: the
  unused REST passthroughs on `PrimeRobot`, `send_mission_command()`,
  `edit_map_v2()` and `edit_map_v2_checked()`. `docs/UPGRADING-1.0.md`
  names each with its replacement.

### Fixed

- A country without iRobot's login settings in the endpoint discovery
  logs in with those of the United States.
- A live map update without `livemap_url` is read instead of raising.
- A write's answer arrives once when a watcher already subscribes the
  shadow's updates.
- `roombapy-prime-name-clean-zone` reads the zones and takes no
  `--password`.

## Before 1.0

Every release from the first alpha to 0.9.6 is in
[`docs/archive/CHANGELOG-0.x.md`](docs/archive/CHANGELOG-0.x.md).
