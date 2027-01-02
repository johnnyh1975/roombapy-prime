# Login and connection

How to log in, reach a robot over the cloud, keep the connection for days,
and what to do when one of these fails.

**Applies to:** the login, the choice of a robot and the REST clients:
Prime and Classic robots. Everything about MQTT (connecting, reading state,
watching): Prime robots. A Classic robot is read and controlled on the
local network with [roombapy](https://github.com/pschmitt/roombapy); the login
here gives you the password for that.

**Most programs do not need this page**: [`open_home()`](home.md#open-a-home) logs in,
connects and closes by itself, and `home.account` is the `CloudAccount` used here. Log in
with `CloudAccount` when your program keeps the login itself.

| I want to … | | For |
|---|---|---|
| log in, and tell a wrong password from a bad moment | [Log in](#log-in) | both |
| find a robot and know which kind it is | [Choose a robot](#choose-a-robot) | both |
| connect and read the state once | [Connect and read](#connect-and-read) | Prime |
| be told when something changes | [Watch for changes](#watch-for-changes) | Prime |
| stay connected for longer than an hour | [Stay connected](#stay-connected) | Prime |
| run more than one robot or program | [Several robots, several programs](#several-robots-several-programs) | Prime |
| find out why it fails | [When it goes wrong](#when-it-goes-wrong) | both |
| look up a reason, topic, shadow or limit | [Reference](#reference) | both |

## Log in

```python
from roombapy_prime import AuthError, CloudAccount, ErrorReason

try:
    account = await CloudAccount.login(session, username, password, "DE")
except AuthError as err:
    if err.reason is ErrorReason.ACCOUNT_LOCKED:
        advice = "wait ten minutes, do not enter the password again"
    elif err.reason is ErrorReason.CREDENTIALS_REJECTED:
        advice = "check user name and password"
    elif err.reason is ErrorReason.TOO_MANY_SESSIONS:
        advice = "close the iRobot app"
    else:
        advice = "try again later"
    print(advice)
    raise
```

`session` is your `aiohttp.ClientSession`; the library does not close it. The
country is that of the iRobot account, as two letters.

**Do not retry a rejected login.** Each attempt counts towards the lock, and
an attempt on a locked account can extend it. Timeouts and connection errors may be
retried, with a growing pause; [`examples/error_handling.py`](../../examples/error_handling.py)
does that. With `auto_refresh=True` the library itself waits 15 minutes after a
refused login; `account.relogin()` tries at once.

`err.reason` is made for translating: a fixed name for each cause. The English
message is for the log.

## Choose a robot

```python
for blid, robot_entry in account.robots.items():
    print(robot_entry.name, robot_entry.sku, account.generation(blid))
```

`account.generation(blid)` returns `"prime"`, `"classic"` or None. None means
that the model is not in the library's tables. Handle it as its own case:
do not take it for either kind.

| Kind | Maps and missions | State and commands |
|---|---|---|
| Prime | `account.prime_rest()` | `await account.prime_robot(blid)` |
| Classic | `account.classic_rest()` | roombapy, with the address of the robot, `blid` and `account.robots[blid].password` |
| None | the one you know to be right | the same |

The password is a secret of that robot. It is left out when the entry is
printed; keep it out of your logs too.

With exactly one robot on the account, `account.login_result.primary_blid()`
names it. It raises when there are several, instead of picking one.

## Connect and read

```python
async with await account.prime_robot(blid) as robot:
    print("robot is online:", await robot.is_online())
```

What a robot last reported lies in the cloud as documents, called *shadows*.
[Shadows](#shadows) lists which one holds what; battery and mission are in
`ro-currentstate`. The cloud can answer with an old state while the robot is
away, so ask `is_online()` before you trust the rest.

`async with` connects the robot and ends its connection afterwards. In a program
that keeps the robot, call `await robot.connect()` and `await robot.disconnect()`
yourself; `await account.close()` ends the connections of all robots.

## Watch for changes

For battery, state and settings use [`watch_current_state()`](status.md#follow-the-state)
and `watch_current_settings()`, which yield objects. Every other shadow:

```python
from roombapy_prime.models import NamedShadow

async for reported in robot.watch_shadow(NamedShadow.SOFTWARE):
    print(sorted(reported))
```

It yields everything the robot reports in this shadow: at once, and again after each
update. After a drop it reads again by itself. Several loops share one subscription, so
one for each shadow costs no more than one.

**The messages behind it** come from `robot.watch_named_shadows_updates()`, for all
shadows together. A message holds only what the robot sent with it. Read the shadows
first, merge the messages into them, and read again after each drop, which
`robot.reconnect_log` shows.

`robot.watch_state()` is not a substitute. It delivers only the difference
between what was asked for and what the robot reports, so a battery level
never appears there. For the course of a mission see
[Follow it live](missions.md#follow-it-live).

A loop ends when you leave it, not when the connection drops. If you are too slow, the
oldest of 100 waiting messages is dropped and a warning is logged.

## Stay connected

A connection token lasts about an hour. There is no way to renew it other than
a new login. Let the robot do that:

```python
robot = await account.prime_robot(blid, auto_refresh=True)
await robot.connect()
```

Five minutes before the token expires the robot logs in through the
account and moves the connection over. Running loops do not notice. Without
`auto_refresh`, the connection cannot be rebuilt once the token has expired.

After `disconnect()` nothing reconnects until you call `connect()` again. Running loops
wait for it. A robot of a [home](home.md) connects again with its next call, too.

## Several robots, several programs

One login gives all robots on it the same client id, and the cloud keeps one
connection per client id: a second one throws out the first. Therefore:

- **Use one `CloudAccount` per account.** Its robots share one connection,
  one login and one renewal.
- **Give each program its own `app_id`** in `CloudAccount.login()`, for example a
  script beside Home Assistant. The app id is part of the client id
  (`app-{app_id}-…`).
- `PrimeFactory`, deprecated, opens a connection per robot. Two of them on one
  account throw each other out.

## When it goes wrong

| What you see | Why | What to do |
|---|---|---|
| `ACCOUNT_LOCKED` | too many attempts | wait about ten minutes; a new password does not help |
| `TOO_MANY_SESSIONS` | too many programs use the account | close the iRobot app, try again |
| `RATE_LIMITED`, `SERVER_ERROR` | iRobot's cloud or its login is busy or has a fault; your password is not the reason | try again after minutes, each time later |
| `SSL_LOCAL_TRUST_STORE` | this computer has no usable root certificates; common with Python from python.org on a Mac | run `Install Certificates.command`, or point `SSL_CERT_FILE` at the file `python -m certifi` prints; waiting does not help |
| `SSL_CERTIFICATE_EXPIRED` | iRobot's certificate has expired | wait some hours |
| `NO_ROBOTS` | the account has none, or they belong to another account | look at `login_result.has_ownership_conflict()` |
| `ROBOT_AMBIGUOUS` | several robots fit, or none was named | pass the id, a key of `account.robots` |
| `LOCAL_PASSWORD_REJECTED` | a Classic robot has another local password | see [home.md](home.md#when-it-goes-wrong) |
| `ROBOT_UNKNOWN` | the account has no robot with this id | use a key of `account.robots` |
| `ROOM_UNKNOWN` | no map of this robot has this room | the message lists the names it knows |
| `FAVORITE_UNKNOWN` | no favorite of this robot has this name or id | the message lists the names it knows |
| `SCHEDULE_UNKNOWN` | the schedule was deleted or changed meanwhile | read them again with `list_schedules()` |
| `INVALID_ARGUMENT` | an argument cannot be used; nothing was sent | the message says what it takes |
| `ROBOT_OFFLINE` | the command was sent, and the cloud does not reach the robot | look at its power and its Wi-Fi |
| `NOT_CONNECTED` | `connect()` was not called, or the robot or the home was closed | call it, or open the home again |
| `CONNECTION_BROKEN` on a shadow | the connection dropped before the answer | ask again; the next call reconnects |
| `TIMEOUT` on a shadow | the robot has no such shadow, or the answer was lost; the two look the same | ask once more, then go on without it |
| `SUBSCRIPTION_REJECTED` | the cloud does not let this account listen there; Classic robots built with `allow_classic=True` do this | do without that watch |
| the connection drops every few seconds | another program uses the same client id | [Several robots, several programs](#several-robots-several-programs) |
| it drops at once after subscribing to a topic of your own | the cloud closes the connection over a topic it does not allow | leave out `#` below `$aws`; `+` for a shadow name is fine |
| state works, but commands, live map and mission timeline raise `RobotNotReadyError` | the login gave no topic prefix | log in again |
| commands are confirmed and nothing happens | the robot moved to another part of iRobot's cloud and has another topic prefix now | build the robot again. `robot.topic_prefix_changed` tells after a new login; `robot.set_topic_prefix_changed_callback()` calls you |
| "the new token is due for refresh at once" in the log | the clock of this computer is wrong | set it |
| "no SUBACK within 3.0s" in the log | the cloud did not confirm a subscription in time; some sessions never do and still deliver | nothing, unless the watch stays silent |

## Reference

*Known from:* **seen** means on a robot or in an answer of iRobot's cloud,
**app** means read in iRobot's app and not seen since.

### Errors

Everything that can go wrong is a `RoombaError` with a `reason`. In 1.2 they were `CloudError` and
`CloudErrorReason`; these names stay valid.

| Class | Means | Try again? |
|---|---|---|
| `AuthCredentialsError` | the login was refused, or the account is locked | no |
| `AuthRateLimitedError` | too many programs use the account | later |
| `AuthTimeoutError`, `AuthConnectionError` | no answer from the login, or no connection | yes, with a growing pause |
| `RestTimeoutError`, `RestConnectionError` | the same for a REST call | yes, with a growing pause |
| `ShadowConnectionError` | the same for MQTT | yes, with a growing pause |
| another `AuthError` | `reason` says it: `RATE_LIMITED` or `SERVER_ERROR` is a busy login service, `REQUEST_REFUSED` a request it does not take | the first two after `retry_after` seconds, if it is given |
| `AuthSSLError`, `RestSSLError`, `ShadowSSLError` | iRobot's certificate could not be checked | see the reason |
| `ShadowError` with the reason `CONNECT_REFUSED` | the cloud refuses the token of the login, although its time is not over | yes: a robot of `open_home()`, or one with `auto_refresh=True`, logs in again at the next attempt, for this reason at most every 15 minutes. Without, log in again |
| `RestClientError` | the request was refused; `status` says how. A 403 comes only after a new login did not help | not unchanged |
| `RestRateLimitedError` | too many requests | after `retry_after` seconds, if it is given |
| `RestServerError` | a fault on iRobot's side | later |
| `RestError` itself | the answer had another form than expected | later |
| `ShadowError` | reading or writing a shadow, or sending, failed | with `RATE_LIMITED`, `SERVER_ERROR` or `TIMEOUT` later; `SHADOW_REJECTED` means that the robot does not have it, or not this value |
| `SubscriptionRejectedError` | a `watch_*()` call may not listen there | no |
| `RobotNotReadyError` | the login gave no topic prefix | after a new login |
| `UnknownRobotError` | the account has no robot with this id | no |
| `InvalidArgumentError` | an argument cannot be sent | no |
| `CommandError` | a command was not confirmed, or the robot did not do it in time | look at the state first |

`AuthError`, `RestError` and `ShadowError` are the bases of their groups. When
you catch several, put the base last.

The reasons are described at
[`ErrorReason`](../../roombapy_prime/errors.py).

| `errorCode` of the login service | Means | Raised as | Known from |
|---|---|---|---|
| 403041 | locked for some time | `AuthCredentialsError`, `ACCOUNT_LOCKED` | seen |
| 403042 | wrong user name or password | `AuthCredentialsError`, `CREDENTIALS_REJECTED` | Gigya's documentation |
| text contains "mqtt slot" | too many sessions | `AuthRateLimitedError`, `TOO_MANY_SESSIONS` | seen |

A locked account is an `AuthCredentialsError` on purpose. An application
retries what looks temporary, and here each retry makes it worse.

### The login

Three requests, one after the other:

| Step | Address | Gives |
|---|---|---|
| discovery | `disc-prod.iot.irobotapi.com/v1/discover/endpoints?country_code=DE` | addresses, topic prefixes; no user data goes out, kept for an hour |
| Gigya | `accounts.{datacenter_domain}/accounts.login` | proof of the login |
| iRobot | `{httpBase}/v2/login` | robots, connection tokens, credentials for REST |

The discovery has login settings only for the countries iRobot serves. For any
other the library takes those of `US`, which work for accounts of
served countries. The country has to be in capitals on the wire; the library
sees to that.

| Attribute of `LoginResult` | Wire key | Holds | Known from |
|---|---|---|---|
| `robots` | `robots` | one entry per robot, by id | seen |
| `connection_tokens` | `connection_tokens` | the MQTT tokens; one covers up to five robots | seen |
| `credentials` | `credentials` | AWS keys that sign REST requests | seen |
| `http_base_auth` | `httpBaseAuth` | address of the REST calls; `http_base` is for the login only | seen |
| `mqtt_endpoint` | `mqtt` | address of the MQTT connection | seen |
| `irbt_topic_prefix_for(blid)` | `irbtTopics` | the topic prefix of that robot | seen |
| `conflicted_robots` | `conflicted_robots` | robots owned by another account | app |
| `conflicted_user_count` | `conflicted_user_count` | how many other accounts are involved | app |

The library never takes a robot over from another account. The Classic app can
do that; it sends `assume_robot_ownership: "1"`.

### Prime, Classic or unknown

The first two characters of the SKU decide, in capitals or not. One is too
few: `R285020` is Prime, `R980040` is Classic. Three are too many: the variants
sold differ from the ones the apps list.

The tables are `PRIME_SKU_PREFIXES` and `CLASSIC_SKU_PREFIXES`.
`sku_generation(sku)` returns `"prime"`, `"classic"`, `"dock"` or `"unknown"`.
`is_prime_sku()` returning False does not mean Classic.

`auth.prime_product_mode(sku)` names a Prime model as the app does, for example
`Roomba® ProClean Max 725`.

The Vac Essential (`Q0…`) and Combo Essential (`Y0…`) are Classic, although
their names sound like Prime.

### The MQTT connection

| | |
|---|---|
| Address | `wss://{mqtt}:443/mqtt`, MQTT 3.1.1 |
| Headers | `x-amz-customauthorizer-name`, `x-amz-customauthorizer-signature`, `x-irobot-auth`; the app sends no others |
| Client id | given by the login; must not be changed |

| Limit | Value | Known from |
|---|---|---|
| life of a token | about an hour; renewed 300 s before the end | seen |
| idle time before the cloud closes the connection | about 60 s; the library pings every 20 s, as the app does | seen |
| subscriptions per connection | 50 | AWS documentation, seen |
| waiting for an answer to a shadow request | 8 s, `timeout=` changes it | library |
| waiting for one HTTP request | 30 s, `request_timeout=` changes it | library |
| pause between attempts to reconnect | 1 s, doubling up to 60 s | library |
| a failed renewal of the login answers for all robots | 30 s | library |

### Topics

| Topic | Carries | Known from |
|---|---|---|
| `$aws/things/{blid}/shadow/…` | the unnamed shadow | seen |
| `$aws/things/{blid}/shadow/name/{name}/…` | a named shadow; ends in `get`, `update`, `update/accepted`, `update/delta` | seen |
| `{prefix}/things/{blid}/cmd` | [commands](commands.md) | seen |
| `{prefix}/things/{blid}/rejected/report` | commands the robot refused | app |
| `{prefix}/things/{blid}/mission/timeline/report` | the [mission](missions.md#follow-it-live); `…/request` asks for it | seen |
| `{prefix}/things/{blid}/livemap/update` | position and map | seen |
| `{prefix}/things/{blid}/dock/{type}/report` | what the dock does; `type` is `paddry`, `padwash` or `refill` | `paddry` seen, the others in the robot's firmware |
| `{prefix}/things/{blid}/evac/report` | emptying of the bin; only through `watch_raw_topic()` | the robot's firmware |

`prefix` belongs to the part of iRobot's cloud a robot lives in
(`svcDeplId`), not to the account: `v011-irbthbu` for `v011`. Two robots of one account can
differ. With the wrong prefix commands are confirmed and ignored.

A message arrives once for each subscription that matches it. Whoever
subscribes to a topic both directly and with `+` gets it twice.

### Shadows

`robot.get_state()` reads the unnamed shadow, `robot.get_named_shadow("rw-settings")` reads
`rw-settings`, `robot.get_named_shadow(name)` any of them. Names starting with
`ro` can only be read. What is in them: [status.md](status.md#reference) and
[settings.md](settings.md#reference).

| Name | Model | Holds | Known from |
|---|---|---|---|
| (unnamed) | `ClassicShadowState` | identity and capabilities; the same whether the robot cleans or not | seen |
| `ro-currentstate` | `RobotState` | battery, dock, bin, mission state | seen |
| `ro-stats` | `StatsShadow` | lifetime counters | seen |
| `ro-services` | `ServicesShadow` | optional features | seen |
| `ro-configinfo` | `ConfigInfoShadow` | hardware revisions, a password hash: do not log it | seen |
| `rw-settings` | `RobotSettings` | settings | seen |
| `rw-constatus` | `ConnectionStatusShadow` | whether the robot is connected to the cloud | seen |
| `rw-schedule` | `ScheduleShadow` | schedule state | seen |
| `rw-software` | `SoftwareStatusShadow` | firmware and updates | seen |
| `na-irbtfeatures` | none | feature flags, named in another project's work on the app | not seen |

## Where this comes from

- **Login:** used by Roomba+ for Classic accounts (900, i7) and confirmed on
  several Prime accounts. The names `irbtTopics` and `iotTopics` were read in an
  answer and in the Prime app 3.0.0. Countries were tried on 30 November 2026:
  among others AU, US, CA, BR, GB, JP and the EU have login settings; NC, VU,
  SB, FJ, NF, PF and CN do not.
- **Topic prefix:** a Combo 105 moved to `v011` while the account's prefix
  still said `v007`. `start` under the old prefix was confirmed and ignored,
  under the new one it began at once. Seen so far: v007, v011, v028, v029, v030.
- **One connection per client id:** two Prime robots on one account dropped
  each other every few seconds until they shared a connection.
- **Idle limit:** Roomba+ issue 297. With pings every 60 s the cloud closed the
  connection.
- **Watching:** Roomba+ issue 279, a Max 600; it also showed the double
  delivery.
- **SKU tables:** `SkuUtils` of the Classic app 7.18, `ProductMode` of the Prime
  app 3.2.0, and real robots. The Essentials were moved to Classic after three
  Combo Essentials (`y014020`, firmware congo 1.1.22) worked on the local
  connection and not on the cloud's status topics.
- **Tried without result:** a `User-Agent` header changes nothing. Setting `echo`
  in `rw-constatus` does not make the robot chime. Subscribing to `#` below
  `$aws` breaks the connection.
- **Dock topics:** the list of subscriptions in firmware 3.8.126 has these four
  and no others, so there is none for charging. The app 3.0.0 uses none of
  them.
- **Local connection of a Prime robot:** the robots still have one, although the apps
  since 3.0.0 do not use it, nor does this library. It opens while Wi-Fi is being
  set up over Bluetooth and closes with a restart. On firmware
  p25-705+9.3.6 (SKU W155020) the search and port 8883 answered, and the
  TLS handshake failed: the robot's signature does not fit its own certificate,
  with TLS 1.2 and 1.3. The author of
  [irobot-explore](https://github.com/samm-git/irobot-explore) connects with a
  changed TLS library. It needs the password from the cloud login. Not tried: a
  cipher without a signature of the server.
  `roombapy-prime-verify-local-channel` from the [tools](../../tools/README.md)
  repeats this test; it only looks.
- **Open:** whether the 900 series answers named shadows; it did not on
  the one tried. Whether `na-irbtfeatures` exists. Whether a robot's prefix can change during a session.
