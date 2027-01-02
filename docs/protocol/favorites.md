# Favorites, suggestions and cleaning times

How to read and change the favorites of the app, how to get iRobot's cleaning
suggestions, and how to find out how long a room takes.

**Applies to:** listing and [running](commands.md#run-a-favorite) favorites: both kinds. What only
a Classic account has is [below](#favorites-of-a-classic-account). The rest is for Prime only.

| I want to … | |
|---|---|
| list the favorites | [List favorites](#list-favorites) |
| list those of a Classic account | [Classic](#favorites-of-a-classic-account) |
| run one | [Run a favorite](commands.md#run-a-favorite) |
| change or delete one | [Change a favorite](#change-a-favorite) |
| create one | [Create a favorite](#create-a-favorite) |
| know how long a room takes | [Ask how long a room takes](#ask-how-long-a-room-takes) |
| get iRobot's suggestions and the usual settings of a room | [Read the suggestions](#read-the-suggestions) |
| find out why something is missing | [When it goes wrong](#when-it-goes-wrong) |
| look up a field | [Reference](#reference) |

The examples need the robot or the REST client, and no connection to the robot:

```text
async with open_home(username, password, "DE") as home:
    robot = home.robot("Downstairs")
    rest = home.account.prime_rest()
    blid = robot.blid
```

A complete program: [`favorites_and_history.py`](../../examples/favorites_and_history.py).

## List favorites

```python
for favorite in await robot.list_favorites():
    if not favorite.is_hidden:
        print(favorite.name, favorite.favorite_id)
```

These are the favorites for this robot, without the deleted ones and those that do not say for
which robot they are. They come from the account,
also for a Classic robot, and `robot.run_favorite("Evening")` [runs one](commands.md#run-a-favorite).
`favorite.rooms` are the rooms it cleans, as entries of `list_rooms()`, and `favorite.options` says how,
with a `CleaningOptions` for each. `favorite.cleans_all` is True for the whole house, and None when the
library cannot read what it cleans.

`favorite.stored` has everything the account knows about it: a `FavoriteV1` for a Prime robot, a
`ClassicFavorite` for a Classic one.

The favorites of all robots of the account are in `rest.list_favorites()`;
`command_defs[0].asset_id` says which robot one is for.

## Favorites of a Classic account

```python
classic = home.account.classic_rest()
for favorite in await classic.list_favorites():
    for command in favorite.commands:
        rooms = [region.region_id for region in command.regions]
        print(favorite.name, command.robot_id, command.map_id, rooms)
```

The list is for all robots of the account; `command.robot_id` says which one a
command is for. To run one, take it from [`robot.list_favorites()`](#list-favorites).
`is_hidden` is None when the answer does not say.

## Change a favorite

```python
from dataclasses import replace

favorites = await rest.list_favorites()
favorite = next(f for f in favorites if f.name == "Evening")
await rest.update_favorite(favorite.favorite_id, replace(favorite, color="#FF0000"))
```

**Start from the favorite as you read it**: the request replaces the whole
favorite, not one field. `rest.delete_favorite(favorite.favorite_id)` deletes
it, `rest.order_favorite(favorite.favorite_id, insert_at=0)` moves it.

## Create a favorite

```python
from roombapy_prime.models import (
    FavoriteV1,
    MissionCommandType,
    Region,
    RegionType,
    RoutineCommand,
)

maps = await rest.list_maps(blid)
command = RoutineCommand(
    command_type=MissionCommandType.START,
    asset_id=blid,
    map_id=maps[0].p2map_id,
    regions=[Region("11", RegionType.RID)],
)
created = await rest.create_favorite(FavoriteV1(name="Kitchen", command_defs=[command]))
print(created["favorite_id"])
```

**Give it a command.** The cloud stores a favorite without one, but the app
does not show it, so nobody can delete it there. How to find the room ids is in
[maps.md](maps.md#list-maps-and-rooms).

## Ask how long a room takes

```python
from roombapy_prime.models import TimeEstimates

estimates = await rest.get_room_times(blid)
kitchen = estimates.by_region.get("11", [])
best = TimeEstimates.best(kitchen, operatingMode=2, twoPass=False)
if best is not None and best.seconds is not None:
    print("kitchen:", round(best.seconds / 60), "minutes")
```

There is one estimate for each combination of settings, up to 44 for one room,
so say which settings you mean. The names are those on the wire, as in
[commands.md](commands.md#cleaning-parameters). `best()` is None when nobody
estimated that combination.

**There is no time for a whole mission.** Add up the rooms.

## Read the suggestions

```python
suggestions = await rest.get_default_routines(map_id)
for routine in suggestions.routines:
    print(routine.name, routine.time_estimate_seconds)

defaults = suggestions.routine_builder_defaults
if defaults is not None:
    for room_id, room in defaults.regions.items():
        usual = room.by_operating_mode.get(str(room.operating_mode))
        print(room_id, room.operating_mode, usual.params if usual else None)
```

`routines` are cleanings iRobot suggests for this map. `routine_builder_defaults`
holds the settings the app starts with for each room.

## When it goes wrong

| What you see | Why | What to do |
|---|---|---|
| no favorites on a Classic account | the Prime form of the request answers with nothing there | use `account.classic_rest()` |
| no favorites, and a warning in the log | the answer had another shape | `get_favorites_raw()`, and report it |
| one favorite is missing | it could not be read; the log names it | the same |
| a new favorite is not in the app | it has no command | [delete it](#change-a-favorite), create it with one |
| a favorite starts and nothing happens | see there | [commands.md](commands.md#when-it-goes-wrong) |
| `time_estimates` of a favorite is None | the library does not read it | [Ask how long a room takes](#ask-how-long-a-room-takes) |
| `best()` is None | no estimate for that combination | leave out a setting |
| an estimate for a room of another map | room ids repeat between maps | `by_map_region[(map_id, room_id)]` |

## Reference

*Seen* means: seen in an answer of the cloud. *App* means: read from iRobot's
app and not seen in an answer.

### Fields of a favorite

| Attribute | Key | Is | Known from |
|---|---|---|---|
| `favorite_id` | `favorite_id` | its id | seen |
| `name`, `color`, `icon` | the same | how the app shows it; a color is `#RRGGBB` | seen |
| `command_defs` | `commanddefs` | the [commands](commands.md#reference). Each can come as an object or as JSON in a text; both are read | seen |
| `is_default`, `is_deleted`, `is_hidden` | `default`, `deleted`, `hidden` | yes or no; None when not sent | seen |
| `order`, `display_order` | `order`, `display_order` | place in the list | app |
| `creation_timestamp`, `last_modified`, `last_user_modified` | the same | seconds since 1970 | app |
| `modification_secs`, `version` | the same | not known | app |
| `time_estimates` | `time_estimates` | is written, not read | app |

`order_favorite()` takes `insert_at`, `insert_before` or `insert_after`.
Presumably only one of them; that was not tried.

### Fields of an estimate

| Attribute | Key | Is |
|---|---|---|
| `estimate`, `unit`, `seconds` | `value`, `unit` | the number, its unit (`seconds` seen), and the time in seconds; None when it was not sent, `seconds` also for an unknown unit |
| `params` | `params` | the settings it is for: `operatingMode`, `suctionLevel`, `swScrub`, `twoPass` seen |
| `deviation` | `deviation` | always 0.0 so far |
| `confidence`, `is_confident` | `confidence` | not in any answer. The app knows `good`, `partial` and `poor`; a confident one is `good`, `partial` or says nothing |

| Attribute of `TimeEstimates` | Holds |
|---|---|
| `by_region`, `by_map_region`, `by_zone` | estimates by room, by map and room, by zone |
| `cleaning_rates` | a number for each of `deep`, `light` and `standard`; what it measures is not known |
| `mission`, `by_map` | empty: they are for a form of the answer only the app's test data has |

The untyped call `get_time_estimates()` can be narrowed with `smart_map_id`, `region_id` and
`zone_id`. The app knows these; only the request without them was seen to work.

### Fields of a suggestion

| Attribute | Key | Is |
|---|---|---|
| `Routine.name`, `name_loc_key`, `name_loc_args` | the same | the name, and the parts from which the app builds a translated one |
| `Routine.command_defs` | `commanddefs` | the commands, as sent |
| `Routine.last_run`, `time_estimate`, `time_estimate_seconds` | the same | last run, time |
| `RegionDefaults.region_type` | `type` | `rid` for a room |
| `RegionDefaults.operating_mode` | `operating_mode` | the usual [mode](commands.md#cleaning-parameters) |
| `RegionDefaults.by_operating_mode` | `by_operating_mode` | settings for each mode; the key is the mode as a text, such as `"512"` |
| `OperatingModeProfile.profile_type`, `params`, `updated_at` | the same | the level (`light`, `normal`, `deep`, `smart`), its settings, when changed |

### Cleaning profiles

`rest.get_cleaning_profiles(blid, map_id)` returns what `light`, `normal`,
`deep` and `smart` mean on this robot, as the cloud sent it.
`CleaningProfile.from_json()` reads one entry: `profile`, `command_params` (key
`params`) and `regions`. Without a map id the answer has no `smart`.

## Where this comes from

- **Favorites:** read on several accounts. Resending one, changing its color and
  deleting it were seen in the app; create and delete were tried with a Combo
  405. The other fields are from `FavoriteV1` in the app.
- **Classic:** a 980 (R980040) and an i7 (i755840) got their favorites only
  without `app_edition=1`, which the Prime client sends.
- **Estimates:** an N185240 and one more account. The test data in the app
  (`base_apigw_sim_responses.json`) has another form, with a time for the
  mission; no robot sent it.
- **Suggestions:** a Combo 405; `routines` came as a list from the app's class
  and as an object keyed by id in the answer. Both are read.
- **Profiles:** a Combo 405. The names in small letters are from the app 3.0.0.
