# Maps: rooms, the live map and editing

How to read a robot's maps and rooms, draw them, follow the robot while it
drives, and change a map.

**Applies to:** [List maps and rooms](#list-maps-and-rooms): every robot that keeps maps. The
rest: Prime robots, and the [floor plan](#read-the-floor-plan) for both. Classic robots have
another map system (`pmaps` instead of `p2maps`), see
[Classic robots](#read-the-maps-of-a-classic-robot).

| I want to … | |
|---|---|
| list maps and rooms | [List maps and rooms](#list-maps-and-rooms) |
| read the maps of a Classic robot with the REST client | [Classic robots](#read-the-maps-of-a-classic-robot) |
| draw the floor plan | [Read the floor plan](#read-the-floor-plan) |
| know where the robot is now | [Follow the robot](#follow-the-robot) |
| know which room is dirty | [Find dirty rooms](#find-dirty-rooms) |
| rename a room | [Rename a room](#rename-a-room) |
| change keep-out zones | [Change keep-out zones](#change-keep-out-zones) |
| find out why a name or a zone is missing | [When it goes wrong](#when-it-goes-wrong) |
| look up a value | [Reference](#reference) |

The examples need an [open home](home.md#open-a-home):

```text
async with open_home(username, password, "DE") as home:
    robot = home.robot("Downstairs", PrimeRobot)
    rest = home.account.prime_rest()
    blid = robot.blid
```

`map_id` and `version` come from
[List maps and rooms](#list-maps-and-rooms). Only [Follow the
robot](#follow-the-robot) needs a connected robot; the rest are calls to
iRobot's cloud. A complete program is
[`examples/maps.py`](../../examples/maps.py).

## List maps and rooms

```python
for one in await robot.list_maps():
    for room in one.rooms:
        print(one.name, "room", room.room_id, room.name)
    for zone in one.zones:
        print(one.name, "zone", zone.room_id, zone.name)
```

Rooms and zones have separate numbers: room 5 and zone 5 can be on one map. Each of them can go
into [`clean_rooms()`](commands.md#clean-rooms) as it is. It is the same for Prime and Classic.

A map has an id that stays and a version that changes with every edit. Other calls need both:

```python
map_id, version = one.map_id, one.version
```

`one.stored` has what only one kind knows: a `P2MapData` or a `ClassicMap`, with the fields of
[the reference](#fields-of-a-map).

**With the REST client** use `get_map_rooms()`, not `rooms_metadata` of the map. The list on the
map can miss rooms, and keep rooms that were merged in the app. The document of the map's version
has the rooms there are, but no zones. `get_map_rooms()` and `robot.list_maps()` read both. Robots
differ in which of three fields they fill with the version; `current_map_version` takes the right one.

## Read the maps of a Classic robot

```python
classic = home.account.classic_rest()
for entry in await classic.list_maps(blid):
    rooms = {room.region_id: room.name for room in entry.rooms}
    print(entry.name, rooms)

    plan = await classic.get_pmap_umf(blid, entry.map_id, entry.map_version)
    for part in plan["maps"]:
        walls, regions = part["points2d"], part["regions"]
```

`map_version` is the one to use, here and in a command: the last version a user
made. The robot saves its own after each mission, and on many robots the cloud
makes that the active one. A command for rooms with it ends with error 224.

`list_maps()` has the [names](#fields-of-a-classic-map), `get_pmap_umf()` everything about the
shapes as iRobot sends it, in metres. The outlines of the rooms come ready to draw from
`robot.get_floor_plan()`, or from `classic.get_floor_plan(blid, map_id, map_version)`.

## Read the floor plan

The outlines of the rooms, for Prime and Classic:

```python
for one in await robot.list_maps():
    plan = await robot.get_floor_plan(one)
    for room in plan.rooms:
        print(room.room_id, room.name, room.corners)
```

`corners` are the corners of the outer wall in order, as `(x, y)` in metres: x grows to the right
and y upwards, while images count downwards, so turn y around when you draw. `room_id` is that of
[the room](#list-maps-and-rooms). `plan.borders` has the border of the whole map, and `plan.raw`
everything that came.

A program that draws it as an SVG is [`examples/floor_plan.py`](../../examples/floor_plan.py).

A room of which a corner is missing is left out, for it would have another shape; compare the ids
with `one.rooms`. Zones have no outline in `rooms`: on Prime they are the layer `cleanZones` in
`raw`. How a Classic plan has them is not known: the list was empty in the recorded one.

**Tried:** the form for Classic is a recording of an i3+. The one for Prime is that of
[the layers](#layers-of-the-floor-plan), which were read on robots.

The floor plan of a Prime robot has more layers:

```python
from roombapy_prime.models import RoomFeature, parse_map_bundle

link = await rest.get_map_link(map_id, version)
layers = parse_map_bundle(await rest.download_map_bundle(link.url))

outlines = {}
for feature in layers["rooms"]["features"]:
    room = RoomFeature.from_json(feature)
    outlines[room.properties.name] = room.geometry.coordinates[0]
```

The download is an archive with one GeoJSON file per layer.
`parse_map_bundle()` returns the layers by name;
[the table below](#layers-of-the-floor-plan) has the class for each. Which
layers there are differs from map to map, so use `layers.get("borders")` for
everything but `rooms`.

## Follow the robot

```python
from roombapy_prime.models import PositionUpdateMessage, parse_map_bundle

async for message in robot.watch_live_map():
    if isinstance(message, PositionUpdateMessage):
        for sample in message.updates:
            print("at", sample.point, "facing", sample.orientation)
    elif message.livemap_url:
        layers = parse_map_bundle(await rest.download_map_bundle(message.livemap_url))
        print("new map with", sorted(layers))
```

Positions come every 1 to 10 seconds while the robot drives, each message with
one or more points. A parked robot sends nothing. The robot only sends while
somebody asks for it; `watch_live_map()` does that in the background, slows
down when the server refuses, and asks again after a lost connection.

`message.livemap_url` is a signed address: do not log it.

## Find dirty rooms

```python
answer = await rest.get_clean_score(map_id)
limit = answer.clean_score_ranges[0] if answer.clean_score_ranges else 0.7
dirty = [
    region.region_id
    for scores in answer.clean_scores
    for region in scores.regions
    if region.clean_score is not None and region.clean_score >= limit
]
```

**A high `clean_score` means dirty**, against what the name suggests: 0.0 is
just cleaned, and the value grows with the time since. It is an estimate that
runs on, not the result of a mission.

## Rename a room

This changes the map in the app, for everyone in the household.

```python
from roombapy_prime.models import SetRoomMetadataV1

result = await rest.edit_map_checked(
    map_id, SetRoomMetadataV1(room_id="11", name="Kitchen")
)
if result.is_error:
    print("refused:", result.error or result.error_code, result.error_message)
else:
    version = result.map_version_id or version
```

Every edit creates a new map version. Read the map again with that version;
the old one still shows the state before. A request the server rejects raises
`RestError`.

## Change keep-out zones

**This replaces the whole list**: keep-out zones, no-mop zones and virtual
walls together. What you leave out is deleted. So read the current list, change
it and send all of it.

```python
from roombapy_prime.models import (
    PolicyZoneFeature, SetVirtualWallsV1, parse_map_bundle, policy_zones_to_virtual_walls,
)

link = await rest.get_map_link(map_id, version)
layers = parse_map_bundle(await rest.download_map_bundle(link.url))
zones = [PolicyZoneFeature.from_json(f) for f in layers["policyZones"]["features"]]

walls = policy_zones_to_virtual_walls(zones)
remaining = [wall for wall in walls if wall.wall_id != "3"]
result = await rest.edit_map_checked(map_id, SetVirtualWallsV1(remaining))
```

Keep a copy of `walls` until you have seen the result in the app: sending it
again brings a zone back. A new zone needs an id that is not used yet; the
server gives none. An empty list was never tried.

`roombapy-prime-verify-virtual-wall-write` from the
[tools](../../tools/README.md) does this step by step and restores the list.

## When it goes wrong

| What you see | Why | What to do |
|---|---|---|
| a room or zone has no name | it was never named, or `rooms_metadata` is behind | ask `get_map_rooms()`; for zones also the layer `cleanZones` |
| a keep-out or no-mop zone has no name | they have none, in the app neither | show its kind, `zone.category` |
| a new zone is missing in the floor plan | the address was asked for an old version | use `current_map_version`, or `map_version_id` of your edit |
| `KeyError: 'policyZones'` | this map has no such layer | `layers.get("policyZones")` |
| a virtual wall shows up as a keep-out zone | both have the type `KeepOutZone`; a wall is a line | use `zone.category` |
| a doorway drawn as a wall | the layer `floorPlan` may hold inner walls, outer walls and doors | look at `floor_type` |
| `floor_type` finds nothing in the file | the key is `type` | use `FloorTypeFeature` |
| the live map stays empty | the robot is parked, or the server refuses the requests (log: "keep-alive ping failed") | wait; with HTTP 429, watch fewer robots of this account at once |
| `InvalidArgumentError`, "has no version yet" from `get_floor_plan()` | the cloud names no version of this map | skip it, or wait until the robot has learned it |
| `RestError` from `get_floor_plan()` | the cloud has no floor plan for this version, or it cannot be read | read `list_maps()` again; go on with the other maps |
| an update without `livemap_url` | some robots send them about every ten seconds | skip it |
| the picture is upside down | y grows upwards | turn it around; `decode_rawmap_to_png()` does it already |
| an edit is refused with "not found" | the map changed in the meantime | read it again and repeat |
| `EDIT_APPLIED_MAP_NOT_READY` | by its name, the edit was made and the new map is not ready yet | do not send it again; wait and read the map |

## Reference

*Seen* means: seen on a robot or in its recorded answers. *App* means: read
from iRobot's app and not seen on a robot.

### Fields of a map

| Attribute | Key | Is | Known from |
|---|---|---|---|
| `p2map_id` | `p2map_id` | the id of the map | seen |
| `map_id` | `p2map_id` | the same id, by the name it has on a Classic map | |
| `active_p2mapv_id`, `user_p2mapv_id`, `p2mapv_id` | the same | versions; `current_map_version` takes the user's first | seen |
| `name` | `name` | name of the map | seen |
| `robot_id`, `sku` | the same | which robot it belongs to | seen |
| `create_time`, `last_p2mapv_ts` | the same | created, last version | seen |
| `state`, `visible`, `entity_type` | the same | a deleted map has `visible` false | seen; meaning of `visible` app |
| `user_orientation_rad` | `user_orientation_rad` | how the user turned the map, radians; often left out | app; seen on Classic |
| `rooms_metadata` | `rooms_metadata` | [rooms and zones](#fields-of-a-room) | seen |

A version looks like `260719T200542.799`: date and time in UTC.

### Fields of a room

An entry of `rooms_metadata`, on the wire inside `room_metadata`:

| Attribute | Key | Is | Known from |
|---|---|---|---|
| `room_id` | `room_id` | the id, unique only on this map | seen |
| `name` | `name` | only when the user gave one | seen |
| `region_type` | `region_type` | [room or zone](commands.md#region-types) | seen |
| `category` | `type` | what kind of room | seen |
| `last_operating_mode` | `last_operating_mode` | [mode](commands.md#choose-how-to-clean) used last | seen |
| `operating_mode_defaults` | `operating_mode_defaults` | cleaning parameters per mode | seen |

In the version document and on Classic robots, `region_type` is something
else: the kind of room, such as `livingRoom` or `living_room`.

### Fields of a Classic map

A `ClassicMap`, from the answer of `/v1/{blid}/pmaps`. Seen on an i3+.

| Attribute | Key | Is |
|---|---|---|
| `map_id` | `pmap_id` | the id, stays the same |
| `map_version` | from the three below | the version to use: the active one, unless the robot made it (`creator` in `active_pmapv_details.active_pmapv`), else the user's |
| `active_map_version` | `active_pmapv_details.active_pmapv.pmapv_id`, `active_pmapv_id` | the version the cloud calls active |
| `user_map_version` | `user_pmapv_id`, or `last_user_pmapv_id` in `active_pmapv` | the last version a user made |
| `robot_map_version` | `robot_pmapv_id` | the last version the robot saved |
| `name` | `active_pmapv_details.map_header.name` | the name in the app |
| `rooms`, `zones` | `regions`, `zones` in `active_pmapv_details` | a `ClassicRoom` each, with `region_id` (`region_id` or `id`, depending on the account), `name` and `region_type` (the kind of room). No zone was in the recorded answer; a zone with neither takes its id from `zone_id`, and its kind from `zone_type`, two keys that Roomba+ knows |
| `visible`, `state` | the same | shown in the app; `active` |
| `create_time` | `create_time` | seconds since 1970 |
| `learning_percentage` | in `map_header` | 100 when the robot knows the map |
| `user_orientation_rad` | in `map_header` | how the app turns the map, in radians |
| `raw` | | the whole answer about this map |

### Kinds of rooms

The same nine kinds are written in three ways:

| Kind | `RoomCategory` | `RoomType` | `RoomTypeValue` |
|---|---|---|---|
| not known | `unknown` | 2100 | 0 |
| bedroom | `bedroom` | 2101 | 1 |
| dining room | `dining_room` | 2102 | 2 |
| bathroom | `bathroom` | 2103 | 3 |
| hallway | `hallway` | 2104 | 4 |
| kitchen | `kitchen` | 2105 | 5 |
| living room | `living_room` | 2106 | 6 |
| balcony | `balcony` | 2107 | 7 |
| other | `other` | 2120 | 8 |

Use `RoomCategory` with `SetRoomMetadataV1`. `RoomType` belongs to the older
`SetRoomTypeV1`; `RoomTypeValue` is only used inside the app.

### Layers of the floor plan

| Layer | Class | Shape | Attributes of `properties` | Known from |
|---|---|---|---|---|
| `rooms` | `RoomFeature` | polygon | `name`, `room_type`, `adjacent_room_ids`, `simplified_geometry`, `visibility` | seen |
| `borders` | `BorderFeature` | several polygons | | seen |
| `dockPose` | `DockFeature` | point | `orientation`, radians | seen |
| `floorTypes` | `FloorTypeFeature` | polygon | `floor_type`; only `carpet` seen | seen |
| `policyZones` | `PolicyZoneFeature` | polygon or line | [below](#keep-out-zones) | seen |
| `cleanZones` | `CleanZoneFeature` | polygon | `name` | seen |
| `adHocCleanZones` | `AdHocCleanZoneFeature` | polygon | | app |
| `floorPlan` | `FloorPlanFeature` | polygon | `floor_type`, `room_id` | app |
| `furniture` | `FurnitureFeature` | polygon | `furniture_type`, `source`, `orientation`, `cleaning_area` | app |
| `hazard` | `HazardFeature` | point | `hazard_type`, for example `CABLES` or `PET_WASTE` | app |
| `coverage` | `CoverageFeature` | several polygons | `operating_modes` | app |
| `trajectories` | `TrajectoryFeature` | line | `index`, `operating_modes` | app |

Every class also has `feature_id` and `geometry`. The archive holds two more
files: `manifest` (`BundleManifest`, the list of the layers) and `metadata`
(`BundleMetadataSource`, when the map was made).

`from_json()` of these classes needs an object. Everything else in this module
returns an empty instance for a strange answer.

### Keep-out zones

| `zone.category` | `zone_type` | Shape | Class for sending | Known from |
|---|---|---|---|---|
| `KEEP_OUT_ZONE` | `KeepOutZone` | polygon | `VirtualWallRectangleV1` (1) | seen |
| `VIRTUAL_WALL` | `KeepOutZone` | line | `VirtualWallLinearV1` (2) | app |
| `NO_MOP_ZONE` | `NoMopZone` | polygon | `VirtualWallNoMopZoneV1` (6) | seen |
| `THRESHOLD` | `Threshold` | polygon | none | app |

The coordinates go back exactly as they were read. Only the first four corners
are sent. A threshold also has `threshold_status`: found by the robot, seen,
accepted or deleted by the user, or drawn by the user.

### Live map

| Attribute | Key | Is | Known from |
|---|---|---|---|
| `sequence_number` | first number of `cur_path` | number of the first point; counts on without gaps within about a minute, not beyond | seen |
| `updates` | groups of four in `cur_path` | [points](#a-point) | seen |
| `last_update_timestamp` | last number of `cur_path` | time of the message | seen |
| `expires_at` | `update_expire_ts` | when the robot stops sending unless asked again; about a minute, the same in several messages | seen |
| `livemap_url` | `map_update.livemap_url` | address of the floor plan so far | seen |
| `livemap_url_raw` | `map_update.livemap_url_raw` | address of a grid; `decode_rawmap_to_png()` turns it into a picture | seen |

### A point

| Attribute | Is |
|---|---|
| `point` | x and y in metres |
| `orientation` | direction in radians, as the robot sends it |
| `operating_modes` | 0 in the first seconds of a room, then 5, in the two captures there are |

### Dirt per room

| Attribute | Is | Known from |
|---|---|---|
| `clean_score` | 0.0 clean to 1.0 dirty | seen |
| `clean_score_ranges` | the limit for "needs cleaning"; 0.7 seen | seen |
| `mission_last_cleaned`, `mission_last_unfinished` | the mission that cleaned the room last, or left it unfinished | seen |
| `last_updated_by` | `rt_mission` after a mission, `batch_decay_skipped` when the room was just cleaned | seen |
| `high_traffic_enum` | `normal` | seen |
| `smart_clean_prefs` | the settings the robot would use | seen |
| `mission_last_processed`, `smart_clean_id` | how far the values are counted | seen; app |

### Edit commands

For `rest.edit_map_checked(map_id, command)`:

| Command | Does | Known from |
|---|---|---|
| `SetRoomMetadataV1` | name and kind of a room; the app uses this one | name seen, kind app |
| `SplitRoomV1` | divides a room along a line; look at the result in the app | seen |
| `MergeRoomsV1` | joins rooms; on the wire it is really `arrange_room` | seen |
| `SetVirtualWallsV1` | [replaces all zones and walls](#change-keep-out-zones) | seen |
| `SetPermanentAreasV1`, `DeletePermanentAreasV1` | cleaning zones; a new name for a zone is the same id with another name. Read as replacing the whole list | app |
| `AdjustFurnitureV1` | furniture | app |
| `RenameRoomV1`, `SetRoomTypeV1` | older forms of `SetRoomMetadataV1` | app |

For the map itself, without a new version:

| Call | Does | Known from |
|---|---|---|
| `rest.set_map_name(map_id, name)` | renames the map | app |
| `rest.set_map_orientation(map_id, radians)` | turns it in the app | app |
| `rest.delete_map(map_id)` | hides it: sets `visible` to false | app |

### Answer to an edit

`edit_map_checked()` returns a `MapEditResult`:

| Attribute | Is |
|---|---|
| `is_error` | the answer carries a code or a message |
| `error` | the name of the code (`MapEditingError`), None when unknown |
| `is_partial` | a new version without an address: the edit was made. Do not repeat it |
| `map_version_id` | the new version |
| `map_url` | address of the new floor plan |
| `status` | `success` seen |
| `raw` | the whole answer |

| `MapEditingError` | What to do |
|---|---|
| ends in `_NOT_FOUND` | read the map again; what you wanted to change is gone |
| `INVALID_…`, `UNEXPECTED_ROOM_TYPE` | correct the request |
| `EDIT_APPLIED_MAP_NOT_READY` | wait and read the map; by its name the edit was made |

The names are from the app; no refusal with a code has been seen.
`MapEditRejectionReason` and `MapVerifyResult` list what the app checks before
it sends, for example `room_too_small`. The library does not check it.

### Addresses

| What | Address |
|---|---|
| maps of a robot | `GET /v1/p2maps?robotId={blid}&visible=true` |
| one map | `GET /v1/p2maps/{map}` |
| names of a version | `GET /v1/p2maps/{map}/versions/{version}`, in `geojson_details.regions` |
| link to the floor plan | `GET …/versions/{version}/geojson?response_type=link` |
| iRobot's own format | `GET …/versions/{version}/raw` (`get_map_raw_link()`); nobody has read it yet |
| edit | `POST /v1/p2maps/{map}/versions` |
| name, orientation, hide | `POST /v1/p2maps/{map}/settings` |
| keep the live map going | `GET /v1/p2maps/livemap?robotId={blid}` |
| dirt per room | `GET /v1/p2maps/clean-score?p2map_id={map}` |
| Classic maps | `GET /v1/{blid}/pmaps?visible=true&activeDetails=2` |
| Classic floor plan | `GET /v1/{blid}/pmaps/{map}/versions/{version}/umf?activeDetails=2` |
| live map (MQTT) | `{prefix}/things/{blid}/livemap/update` |

The link to a download is signed already. It is fetched without the account's
signature; adding one would break it.

## Where this comes from

For contributors: what the statements above rest on, and what was already
tried.

- **Units and directions**: a keep-out zone moved by 1.4176 on both axes
  through `set_virtual_wall` went a quarter of its width to the right and half
  its height up in the app. Its longest side read 5.67, which is only
  plausible in metres.
- **Zones**: writing was seen on two accounts, with four zones of two kinds,
  one zone moved, and one left out and restored.
- **`virwall` starts with the number of walls**: `[2, [...], [...]]`. Without
  it the server answers HTTP 500. Only this command has such a number.
- **Rename**: done and undone on a robot, checked in the app. **Split and
  merge**: a Combo 105 (G284020) accepted three splits and one merge and
  returned a new map. Nobody measured whether the new border is where it was
  drawn. Firmware 3.8.126 knows `service.arrange_room` too.
- **Two lists of rooms**: Roomba+ saw a Combo Y351020 with five named rooms, none of them
  in `rooms_metadata`, and rooms there that had been merged in the app. The version
  document listed none of ten zones of another account.
- **Names in the version document**: first described by
  [irobot-explore](https://github.com/samm-git/irobot-explore) and read from
  firmware p25-705 9.3.6: rooms 10 to 16. The app does not show this call, so
  not finding it there proves nothing. Nine zone names came from `cleanZones`
  on a G185020; another map had no such layer.
- **`visibility`** of a room: only the key was seen, not its values.
- **`clean_score`**: an account with eleven rooms. Rooms cleaned by the latest
  mission read 0.0, the one cleaned 21 missions ago 0.6973.
- **Live map**: 29 position messages of one mission, in two windows of a
  minute. Between the windows the point number jumped. Commands
  `{"operation": "start", "start": {"duration": 60}}` were seen beside them and
  probably open the window. In a second capture the fourth number of a point
  was 0 for five seconds and then 5.
- **How often to ask**: the app asks ten seconds before `update_expire_ts`.
  The limit of the server counts per account: two robots asked every ten
  seconds got HTTP 429.
- **The grid** (`livemap_url_raw`) is a Protocol Buffers message, sometimes
  compressed with zlib. Field 3 holds width, height and 0.05, the metres per
  cell; field 4 holds the grid, one byte per cell. The picture was compared
  with the app. Its first row is the bottom one.
- **Update without `livemap_url`**: about 1.7 KB, on one Prime robot. Its keys
  are logged at debug level; nobody has reported them yet.
- **The robot uploads its map** with `uploadP2MapLive` during a mission and
  `uploadP2MapMission` at its end. The cloud answers with a signed address and
  announces the finished map with `NEW_P2MAP_AVAILABLE`, type `CLEANMAP`. The
  library does not take part in this.
- **Sending a map to a robot** is not built; no message for it has been seen.
  Classic firmware ruby-0.7.12 has a command `downloadPMap` with map, version
  and format, so a robot may fetch the map itself.
- **App 3.0.0 edits over MQTT**: `editv3_req` and `editv3_resp` under
  `{prefix}/things/{blid}/`, with
  `{"method": "service.mapedit", "msgId", "params": {"map_id", "data": {"value"}}}`.
  The operations are `setRenameRoomReq`, `setVirtualWallReq`,
  `setPermanentAreaReq`, `delPermanentAreaReq`, `setFurnitureReq`,
  `setSillReq`, `setCarpetReq`, `getSchemDataReq` and `setSchemDataReq`.
  Answers end in `Rsp`, only `delPermanentAreaRes` does not. What `value`
  holds is not known. The calls on this page still work; thresholds and
  carpets can only be changed over MQTT.
- **The commands without `V1`** (`SetRoomMetadata`, `MergeRooms`,
  `SetFloorTypes` and others) are a second form the app never sends. Nothing
  in the library sends them either. `SetFloorTypes` and `SetThresholds` are no
  longer in app 3.0.0.
- **Zones a robot suggests**: the app's own model has `detected`,
  `detectedAccepted`, `detectedDeleted`, `detected_viewed` and `user_created`.
  They were not found in a floor plan.
- **`response_type=binary`** would return the archive directly. The library
  does not support it.
