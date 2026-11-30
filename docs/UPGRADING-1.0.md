# Upgrading from 0.9.x to 1.0

Applies to: every application that uses roombapy-prime 0.9.x.

**Almost nothing has to change.** A form with a better replacement
warns with a `DeprecationWarning` that names the replacement, and keeps
working through 1.x. The one move: the validation program
`roombapy_prime.diagnostics` went to the tools package (table below).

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
has run against a robot.

## Old form → new form

| 0.9.x | 1.0 | Why |
|---|---|---|
| `PrimeFactory(...).create_prime_robot(...)` | `account = await CloudAccount.login(...)`, then `account.prime_robot(blid)` | Two robots built through the factory log in twice and share one MQTT client id; AWS IoT drops the older connection. Deprecated. |
| `robot.send_mission_command(...)` | `send_simple_command()` or `send_routine_command_via_cmd_topic()` | The shadow write behind it does not work for basic commands. Deprecated. |
| `edit_map_v2()`, `edit_map_v2_checked()` | `edit_map()`, `edit_map_checked()` | The app never sends the V2 form. Deprecated. |
| `robot._irbt_topic_prefix` | `robot.irbt_topic_prefix` | Public, typed. |
| `robot._mqtt._token` (to see when it expires) | `robot.token_expires_at`, `robot.token_seconds_remaining()` | The lifetime, never the token. |
| your own "log in again before the token expires" | `await account.ensure_mqtt_token(blid, min_remaining)` | One login for robots asking at the same time; a failed login is not retried for 30 seconds. |
| closing robots and sessions by hand | `await account.close()` or `async with account:` | Disconnects every robot the account built. |
| `get_map_geojson_link()` and reading `["url"]` | `get_map_link()` → `MapLink`, its `url` a `SignedUrl` | Prints without the signature; `download_map_bundle()` takes it as it is. |
| `get_active_map_versions()` and parsing the list | `list_maps()` → `list[P2MapVersion]` | Typed. |
| shadow names as strings (`"ro-currentstate"`) | `models.NamedShadow.CURRENT_STATE` and friends | A member equals its string; both forms keep working. |
| parts and help catalogues through a logged-in client | `roombapy_prime.content.get_parts_catalog(session, sku, language, country)` | No login needed. |
| `robot.get_mission_history(robot_blid)` | `robot.get_mission_history()` | The robot's own BLID is the default. |
| `python -m roombapy_prime.diagnostics`, `from roombapy_prime.diagnostics import Report` | `roombapy-prime-validate`, `from roombapy_prime_tools.diagnostics import Report` (`pip install --pre roombapy-prime-tools`) | Moved to the tools in 1.0.0b3; the old module only says where it went. |
| `from roombapy_prime.models import Any, dataclass, json` | import them from `typing`, `dataclasses`, `json` | `roombapy_prime.models` exports only its own names. |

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
