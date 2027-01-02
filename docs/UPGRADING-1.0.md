# Upgrading from 0.9.x to 1.0

Applies to: every application that uses roombapy-prime 0.9.x.

**Most code keeps working.** A form with a better replacement warns
with a `DeprecationWarning` that names the replacement, and keeps
working through 1.x.

1.0 removes what neither ha_roomba_plus nor a known outside user
calls. That decision came with 1.0.0b3; b1 and b2 still said nothing
would be removed. What is gone:

- the REST passthroughs on `PrimeRobot` listed under
  [REST calls](#rest-calls-move-to-the-rest-client) below;
- `robot.send_mission_command()`, which does not work for basic
  commands;
- `edit_map_v2()` and `edit_map_v2_checked()`, a form the app never
  sends;
- the program `roombapy_prime.diagnostics`, which moved to the tools.

What follows is what is worth changing when you touch the code anyway.

## The public API

From 1.0 the library follows semantic versioning for:

- `roombapy_prime.__all__`
- `roombapy_prime.models.__all__`
- `roombapy_prime.content`
- the lookup functions of `roombapy_prime.vendor_errors` and
  `roombapy_prime.vendor_errors_classic`

Anything else may change in any release: other names in the
submodules, names starting with an underscore, where a name lives
inside the package. Import from the top level or from
`roombapy_prime.models` where you can.

`roombapy_prime.obstacle_images` (1.0.0b2) is outside this API until it
has run against a robot. So is `GigyaSession`, which exists for it:
1.0.0b2 to 1.0.0b5 exported it from the package root, 1.0.0rc1 no
longer does. Import it from `roombapy_prime.auth`; `LoginResult.gigya`
stays, outside the stable API in the same way.

[`reference/api.md`](reference/api.md) lists all of it with every
signature, generated from the code.

## Old form → new form

| 0.9.x | 1.0 | Why |
|---|---|---|
| `PrimeFactory(...).create_prime_robot(...)` | `account = await CloudAccount.login(...)`, then `account.prime_robot(blid)` | Two robots built through the factory log in twice and share one MQTT client id; AWS IoT drops the older connection. Deprecated. |
| `robot.send_mission_command(...)` | `send_simple_command()` or `send_routine_command_via_cmd_topic()` | The shadow write behind it does not work for basic commands. Removed in 1.0. |
| `edit_map_v2()`, `edit_map_v2_checked()` | `rest.edit_map()`, `rest.edit_map_checked()` | The app never sends the V2 form. Removed in 1.0. |
| `robot._irbt_topic_prefix` | `robot.irbt_topic_prefix` | Public, typed. |
| `robot._mqtt._token` (to see when it expires) | `robot.token_expires_at`, `robot.token_seconds_remaining()` | The lifetime, never the token. |
| your own "log in again before the token expires" | `await account.ensure_mqtt_token(blid, min_remaining)` | One login for robots asking at the same time; a failed login is not retried for 30 seconds. |
| closing robots and sessions by hand | `await account.close()` or `async with account:` | Disconnects every robot the account built. |
| `get_map_geojson_link()` and reading `["url"]` | `rest.get_map_link(map_id, map_version)` → `MapLink`, its `url` a `SignedUrl` | Prints without the signature; `download_map_bundle()` takes it as it is. |
| `get_active_map_versions()` and parsing the list | `rest.list_maps(blid)` → `list[P2MapVersion]` | Typed. |
| shadow names as strings (`"ro-currentstate"`) | `models.NamedShadow.CURRENT_STATE` and friends | A member equals its string; both forms keep working. |
| parts and help catalogues through a logged-in client | `roombapy_prime.content.get_parts_catalog(session, sku, language, country)` | No login needed. |
| `python -m roombapy_prime.diagnostics`, `from roombapy_prime.diagnostics import Report` | `roombapy-prime-validate`, `from roombapy_prime_tools.diagnostics import Report` (`pip install roombapy-prime-tools`) | Moved to the tools in 1.0.0b3; the old module only says where it went. |
| `from roombapy_prime.models import Any, dataclass, json` | import them from `typing`, `dataclasses`, `json` | `roombapy_prime.models` exports only its own names. |
| `from roombapy_prime.models import *` | the same, now limited to `roombapy_prime.models.__all__` (1.0.0b3) | The submodule names (`robot_info`, `map_bundle`, ...) no longer come along; import a submodule by its path. |

## REST calls move to the REST client

Until 1.0 `PrimeRobot` passed every REST call through to its REST
client. In 1.0 the calls live on the client, `rest = account.prime_rest()`,
which needs no robot connection. A call about one robot takes its BLID
first; calls about a map, a household or the account do not.
`PrimeRobot` is the robot's cloud MQTT side.

**Still on `PrimeRobot`, deprecated** (ha_roomba_plus 4.7 calls them; they
warn and work through 1.x):

`get_active_map_versions`, `get_map_metadata`, `get_map_region_names`,
`get_map_geojson_link`, `download_map_bundle`, `get_favorites`,
`get_favorites_raw`, `get_mission_history`, `get_schedules`,
`get_schedules_raw`, `create_schedules`, `update_schedules`,
`delete_schedule`, `get_dnd_settings`, `set_dnd_settings`,
`get_clean_score_raw`, `get_robot_parts`, `reset_robot_parts`,
`get_serial_number_data`, `get_time_estimates`.

**Removed from `PrimeRobot`** (call them on `rest`):

`set_map_name`, `set_map_orientation`, `delete_map`, `get_map_region_ids`,
`get_map_raw_link`, `get_map_link`, `list_maps`, `edit_map`,
`edit_map_checked`, `get_live_map_stream`, `create_favorite`,
`update_favorite`, `delete_favorite`, `order_favorite`,
`get_dnd_settings_raw`, `get_automations_raw`, `get_firmware_raw`,
`get_firmware`, `get_user_households`, `get_cleaning_profiles`,
`get_default_routines`, `poll_echo_value`, `reset_robot`,
`get_notifications`.

| On `PrimeRobot` | On `rest` |
|---|---|
| `robot.get_robot_parts()` | `rest.get_robot_parts(blid)` |
| `robot.get_mission_history()` | `rest.get_mission_history(blid, ...)` |
| `robot.list_maps()` | `rest.list_maps(blid)`; from 1.3.0 on the robot has `list_maps()` again, with the rooms of each map |
| `robot.get_favorites()` | `rest.get_favorites()` |
| `robot.get_schedules(household_id)` | `rest.get_schedules(household_id)` |

`get_map_region_names`, `get_map_region_ids`, `edit_map_checked` and
`get_firmware`, typed forms that existed only on `PrimeRobot`, are on
`PrimeRestClient` now.

## Errors

Every error the library raises is a `CloudError`.

- A robot without its topic prefix raises `RobotNotReadyError`, which
  is also a `RuntimeError` and a `ValueError`.
- An argument that cannot be sent raises `InvalidArgumentError`, which
  is also a `ValueError`.

An existing `except RuntimeError` or `except ValueError` still matches.
New code can catch `CloudError` alone.

## Mission history

- `MissionHistoryEntry.mission_number` is the robot's own mission
  counter; the obstacle image calls are keyed by it.
- `MissionHistoryEntry.odoa_features` holds the mission's `odoaFeats`
  for robots with a camera, a value per category. **They are not
  detection counts.** Do not add them up.

## Optional extras

| Extra | For |
|---|---|
| `[map]` | rendering maps |
| `[images]` | `roombapy_prime.obstacle_images` (`cryptography`) |
| `[tools]` | the command-line tools |
