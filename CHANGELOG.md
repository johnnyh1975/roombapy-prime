# Changelog

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
For the detailed, session-by-session reverse-engineering trail behind
any of this (what was tried, what's still uncertain, why), see
[`docs/internal/PRIME_APP_GAP_ANALYSIS_2026-07-11.md`](docs/internal/PRIME_APP_GAP_ANALYSIS_2026-07-11.md).
This file only tracks what changed from a user's point of view.

## [Unreleased]

## [1.0.0rc3] - 2026-12-04

Third release candidate. Summary: `release-notes/v1.0.0rc3.md`.

### Fixed

- **A write's answer arrives once.** With a persistent subscription on
  `…/shadow/name/+/update/accepted`, a write also subscribed the
  concrete `…/update/accepted` of its shadow and kept it, and AWS IoT
  delivered every later report on that shadow once per matching
  subscription. A request no longer subscribes a topic a persistent
  subscription already matches.

## [1.0.0rc2] - 2026-12-03

Second release candidate. Summary: `release-notes/v1.0.0rc2.md`.

### Fixed

- **A live map update without `livemap_url` is read.** A Prime robot
  sends map updates without it, about every ten seconds; each raised
  `KeyError`, was logged as an error by the watcher and was lost.
  `MapUpdateMessage.livemap_url` is now `None` when the update has no
  such url, and the update's keys (not its urls) are logged at debug
  level.

## [1.0.0rc1] - 2026-12-02

The release candidate: what 1.0.0 will be, unless the field finds
something. Summary for upgraders: `release-notes/v1.0.0rc1.md`.

### Changed

- **`GigyaSession` is no longer exported from the package root.** It
  exists for the obstacle-image registration, which is outside the
  stable API until it has run against a robot; exported, it would have
  been frozen by 1.0. Import it from `roombapy_prime.auth`.
  `LoginResult.gigya` stays, outside the stable API in the same way.

### Fixed

- **`roombapy-prime-name-clean-zone` reads the zones.** It never got
  past reading them: it called a bundle parser `PrimeRobot` has never
  had, passed the link's whole answer as the URL, and read an attribute
  off a dict of files. Each failed safe, so it refused to send. It now
  reads the bundle's `cleanZones` layer; a map without one has no clean
  zones, and anything unclear still sends nothing.
- **`roombapy-prime-name-clean-zone` takes no `--password`.** Like every
  other tool it reads `ROOMBAPY_PRIME_PASSWORD` or prompts, so the
  password stays out of the shell history and of pasted output.

### Docs

- The changelog before 1.0 moved to `docs/archive/CHANGELOG-0.x.md`.

## [1.0.0b5] - 2026-11-30

The obstacle-photo tools after the first field capture. No API changes.
Summary for upgraders: `release-notes/v1.0.0b5.md`.

### Fixed

- **`roombapy-prime-capture-obstacle-review`: an `imagesurl` 404 is not
  "no images".** The app reads a 404 as "no images" for `metadata`
  only. A j9+ answered `metadata` with an image and `imagesurl` with 404
  for an app id without a key (jamd-pt, 30 Nov 2026); the tool had
  labelled both 404s the same. It now calls the second "no image bundle
  for this app id". `get_mission_images_url()` no longer claims the
  bundle can be fetched without a registration.
- **`roombapy-prime-obstacle-images register` says why the robot
  refused.** A Classic robot takes one local client, which Home
  Assistant holds; the message says to disable the robot's entry and
  close the iRobot app for a minute.

### Tests

- The review model reads the field answer's shape: `mission` and
  `telemetry` files, the region as text, one key holder, status
  `ready_for_review`.

## [1.0.0b4] - 2026-11-30

A login from a country iRobot does not serve. No API changes.
Summary for upgraders: `release-notes/v1.0.0b4.md`.

### Fixed

- **A country without login settings uses those of the US** (field
  report, Roomba+). iRobot's endpoint discovery sends its `gigya` block
  only for the countries it serves; for New Caledonia, Vanuatu, the
  Solomon Islands, Fiji, Norfolk Island, an unknown code and others it
  sends the deployments alone, and `login()` failed with "Unexpected
  discovery response shape, missing 'gigya'". It now asks the discovery
  for `US` as well, logs that at info, and raises "no login settings for
  country …" only when that has none either. Every served country gets
  the same login service and deployments (checked on 30 Nov 2026; RU
  alone gets `eu1`).
- **The country code is normalised** (`strip().upper()`). The discovery
  gives `au` and `AU ` no login settings.

## [1.0.0b3] - 2026-11-30

**Breaking for code that called what is listed under Removed.** 1.0
removes what neither ha_roomba_plus nor a known outside user calls; b1
and b2 said nothing would be removed. `docs/UPGRADING-1.0.md` has the
list and the replacements.

### Removed

- **REST passthroughs on `PrimeRobot`** that nobody known calls (24 of
  46): the map, favourite-write, firmware, household, cleaning-profile,
  routine, echo, reset and notification calls. They are on
  `PrimeRestClient` (`account.prime_rest()`), with the BLID first where
  the call is about one robot.
- `PrimeRobot.send_mission_command()`: the shadow write does not work for
  basic commands.
- `edit_map_v2()` and `edit_map_v2_checked()` on `PrimeRobot` and
  `PrimeRestClient`: the app never sends V2.

### Deprecated

- **The 20 REST passthroughs on `PrimeRobot` that ha_roomba_plus 4.7
  calls.** Each warns, naming its `account.prime_rest()` form, and works
  through 1.x. `PrimeRobot` is the robot's cloud MQTT side.

### Added

- `PrimeRestClient.get_map_region_names()`, `get_map_region_ids()`,
  `edit_map_checked()` and `get_firmware()`: the typed forms that were
  only on `PrimeRobot`.
- **`roombapy_prime.models.__all__`**, which the package docstring
  already named as public: the submodules' own lists, 278 names. A star
  import or a strict type checker saw 300 before, the submodule names
  among them.
- **`docs/reference/api.md`**, generated from the code by
  `scripts/build_reference.py`: every public name, the clients' methods
  with their signatures and first docstring sentence, a deprecated
  method's replacement, the content and vendor-error functions, the
  models by module. A test fails when it is out of date.

### Changed

- The REST layer is a package, `roombapy_prime.rest`: `errors`, a shared
  `_transport`, `cloud` (`CloudRestClient`), `prime`, `classic` and
  `content`. `roombapy_prime.rest_client` re-exports every name it held,
  private ones included, so imports from there keep working, without a
  warning. The log lines keep the logger name `roombapy_prime.rest_client`.
- Every REST request goes through one `send()`: the signed calls, the
  presigned and content-host downloads and the certificate requests of
  `obstacle_images` share one timeout block and one mapping of what
  goes wrong to a `RestError`. Before, each had its own copy.
- **`roombapy_prime.diagnostics` moved to the tools**
  (`roombapy_prime_tools.diagnostics`, command `roombapy-prime-validate`
  as before). It is a command-line program that can write to the
  account (`--allow-writes`), and the tools imported its `Report` and
  private helpers from the core. The core keeps a module of that name
  until 2.0: importing a name from it, or running it with `python -m`,
  says where it went. Nothing that Roomba+ uses changes.
- `models/robot_info.py` (4309 lines) is split into `routines`,
  `p2map_info`, `parts`, `households`, `robot_settings`, `shadow_state`,
  `shadow_stats`, `shadow_config` and `robot_status`. `robot_info` still
  exports all 94 names it did, as the same objects.
- Examples and the README use `account.prime_rest()` for REST calls.
- tools: the scripts' `robot.<call>()` sites route REST calls to the
  robot's REST client (`_cli.RobotWithRest`). `roombapy-prime-name-clean-zone`
  logs in through `CloudAccount` (it called `PrimeFactory().create_robot()`,
  which never existed) and takes `--country-code`.
- **Docstrings and comments say what the code does, not when it was
  found out.** The "Session N", "this session", "NEW (...)" and "review
  finding" markers are gone from the library (329 lines); the evidence
  notes stay. `scripts/check_history_markers.py` keeps them out, in CI.
  The deprecated passthroughs say what replaces them and nothing else;
  `watch_mission_timeline()` says it is confirmed live.

### Fixed

- Four examples could not run as written. `schedules.py` read the raw
  schedule dicts as models and assigned to a frozen dataclass;
  `error_handling.py` read `clean_mission_status` off the classic
  shadow answer; `maps.py` and `clean_regions.py` passed values that
  may be None, or an unknown region type, straight on. CI now runs
  `mypy --strict` over the examples and holds them at zero findings,
  and holds the tools at their 209 (`scripts/check_typing_baseline.py`).

### Tests

- No test builds an object around its constructor any more (14 did),
  and a test keeps it that way. The robot tests scale the reconnect
  waits down; the suite takes about 14 s instead of 24.

## [1.0.0b2] - 2026-11-29

Obstacle images for Classic robots with a camera, read from the Classic
app and not yet run against a robot. Summary for upgraders:
`release-notes/v1.0.0b2.md`; from 0.9.x to 1.0: `docs/UPGRADING-1.0.md`.

### Added

- Obstacle images, Classic robots with a camera (read from the Classic
  app 7.18.0; not yet run against the live service):
  - `ClassicRestClient.get_mission_image_review()` (`_raw`),
    `get_mission_images_url()`, `download_mission_images()`; the
    review's query is `association_id` (the client's `app_id`) and
    `mission_num`, a 404 is "no images".
  - Models `MissionImageReview`, `ObstacleImage`, `BoundingBox`,
    `ObstaclePose`, `ReviewStatus`, `REVIEW_DAYS` (7, the app's limit).
  - `roombapy_prime.obstacle_images`: `DeviceKey`, `register_device()`
    (writes to the account: `CreateAppCertificate`,
    `AssociateUserToRobot`), `read_bundle()`,
    `decrypt_mission_images()`, `ImageBundleError`. Needs the new
    optional extra `[images]` (`cryptography`). Outside the stable API
    until it has run against a robot.
  - `GigyaSession` and `LoginResult.gigya`: the Gigya login, kept for
    the registration (uid and signature out of repr).
- tools: `roombapy-prime-obstacle-images`, a prototype with `register`
  (writes to the account, no undo) and `fetch` (decrypts one later
  mission's photos; writes them only to `--save-dir`).
- `docs/UPGRADING-1.0.md`: what changes from 0.9.x to 1.0, old form to
  new.

## [1.0.0b1] - 2026-11-29

The first beta of 1.0: nothing removed or renamed, in this release or
in 1.x; forms with a better replacement warn instead. Summary for
upgraders: `release-notes/v1.0.0b1.md`.

### Added

- The public API is stated (package docstring, README "Stability"):
  `roombapy_prime.__all__`, `roombapy_prime.models.__all__`,
  `roombapy_prime.content`, the vendor error lookups; semantic
  versioning with a deprecation release before any removal.
- Top level: `is_prime_sku`, `is_classic_sku`, `sku_generation`,
  `PRIME_SKU_PREFIXES`, `CLASSIC_SKU_PREFIXES`, `CloudCredentials`,
  `ConnectionToken`, `RobotNotReadyError`, `InvalidArgumentError`,
  `SubscriptionRejectedError`.
- `errors.RobotNotReadyError(CloudError, RuntimeError, ValueError)` for
  a robot without its topic prefix, `errors.InvalidArgumentError
  (CloudError, ValueError)` for an argument that cannot be sent.
- `roombapy_prime.content`: `get_parts_catalog()`,
  `get_parts_catalog_raw()`, `get_help_catalog_raw()`, no login.
- `CloudAccount.close()`, `async with account`,
  `CloudAccount.ensure_mqtt_token()`.
- `PrimeRobot.irbt_topic_prefix`, `token_expires_at`,
  `token_seconds_remaining()`, `get_map_link()`, `list_maps()`;
  `PrimeRestClient.get_map_link()`, `list_maps()`;
  `download_map_bundle()` accepts a `SignedUrl`.
- Models: `NamedShadow`, `SignedUrl`, `MapLink`, `OdoaFeatures`;
  `MissionHistoryEntry.mission_number` and `.odoa_features` (a value per
  category, not a count of detections).
- tools: `roombapy-prime-capture-obstacle-review` asks as the Classic
  app 7.18.0 does: `/v1/robots/{blid}/imageupload/{metadata,imagesurl}`
  with `association_id` (the login's app id) and `mission_num`. 0.9.6
  sent no `association_id` and also tried a path the app never uses. It
  asks about the newest missions (0.9.6 chose by adding up `odoaFeats`,
  which are no counts), summarizes a metadata answer, reads a 404 as
  "no images", and for a refusal records the server's message (ids and
  URLs masked) and asks once more with an app id never used.

### Deprecated

- `PrimeFactory.create_prime_robot()` (use `CloudAccount`; the builder
  is `prime_factory.build_prime_robot()`), `PrimeRobot.send_mission_command()`,
  `edit_map_v2()` and `edit_map_v2_checked()` on robot and REST client.
  Each warns with a `DeprecationWarning` and works as before.

### Changed

- `PrimeRobot.get_mission_history()` defaults `blid` to the robot's.
- Examples use `CloudAccount`; `clean_regions.py` sends through
  `send_routine_command_via_cmd_topic()` with an initiator.
- Every models module has an `__all__`; `roombapy_prime.models` no
  longer exports the names its modules import (`Any`, `dataclass`,
  `json` ...).
- The prefix checks of `PrimeRobot` raise `RobotNotReadyError`, the
  argument checks of `CloudAccount` and `reset_robot_parts()`
  `InvalidArgumentError` (both keep the old base classes).
- README quick start uses `CloudAccount`.

## Before 1.0

Every release from the first alpha to 0.9.6 is in
[`docs/archive/CHANGELOG-0.x.md`](docs/archive/CHANGELOG-0.x.md).
