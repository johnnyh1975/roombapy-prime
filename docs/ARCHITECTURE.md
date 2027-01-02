# Architecture

**Applies to:** Prime and Classic

The map of the library for anyone changing it: which parts there are, who
may use whom, and what happens from login to a robot's answer. It is kept
short. What each method does is in [API_REFERENCE.md](API_REFERENCE.md),
the working rules are in [AGENTS.md](../AGENTS.md).

## Overview

An application opens one `Home` with `open_home()`, with an iRobot account or without. It
has one object for each robot, Prime or Classic, with the same calls. Below it is the
`CloudAccount`, which holds the login and hands out everything else; a program that keeps
the login itself starts there.

```mermaid
flowchart TB
    app["Your application<br/>for example Roomba+"]

    subgraph lib["roombapy-prime"]
        home["Home<br/>one object per robot"]
        account["CloudAccount<br/>optional: one login for its robots"]
        robot["PrimeRobot<br/>one per Prime robot"]
        classicrobot["ClassicRobot<br/>one per Classic robot"]
        mqtt["PrimeMqttClient<br/>one connection per client id"]
        prest["PrimeRestClient"]
        crest["ClassicRestClient"]
    end

    subgraph cloud["iRobot's cloud"]
        login["Discovery and login"]
        iot["AWS IoT<br/>MQTT over WebSocket"]
        api["REST API<br/>signed with AWS SigV4"]
    end

    prime(["Prime robot"])
    classic(["Classic robot"])
    local["roombapy<br/>extra local"]

    app -- "open_home()" --> home
    home --> account
    home --> robot
    home --> classicrobot
    classicrobot --> crest
    app -. "keeps the login itself" .-> account
    account --> login
    account --> robot
    account --> prest
    account --> crest
    robot --> mqtt
    robot --> prest
    mqtt <--> iot
    prest --> api
    crest --> api
    iot <--> prime
    classicrobot --> local
    local <-. "local network" .-> classic
```

| | Prime | Classic |
|---|---|---|
| Live state and commands | `PrimeRobot`, over MQTT | `ClassicRobot`, through roombapy on the local network |
| Rooms, history, parts | `PrimeRobot` | the same calls on `ClassicRobot`; only `ClassicSmartRobot` has rooms |
| Settings | `PrimeRobot` | `ClassicRobot`, on the local network |
| Favorites | list and run: `PrimeRobot`; change: `home.account.prime_rest()` | list and run: `ClassicRobot`; they are stored in the account |
| Maps, photos and the rest of the cloud | `home.account.prime_rest()` | `home.account.classic_rest()` |
| Schedules | list, on and off: `PrimeRobot`; the rest: `home.account.prime_rest()` | list, on and off: `ClassicRobot`, on the robot itself; the rest is not there |

Control goes over the local network where a robot has one, and the cloud adds what the robot
itself does not say. `open_home()` makes an object of its kind for each robot, and a kind has
only the calls it can do:

```mermaid
classDiagram
    Robot <|-- SmartRobot
    Robot <|-- ClassicRobot
    SmartRobot <|-- PrimeRobot
    SmartRobot <|-- ClassicSmartRobot
    ClassicRobot <|-- ClassicSmartRobot
    ClassicRobot <|-- ClassicEphemeralRobot
    Robot : state, online, commands
    Robot : history, parts
    Robot : settings, schedules, favorites
    SmartRobot : list_maps(), get_floor_plan(), list_rooms(), clean_rooms()
    PrimeRobot : live map, quiet times, more settings
    ClassicRobot : use_local()
```

A home has one account or none. A robot added with `add_local()` needs none: what a login would
say about it comes from the robot itself, or from the caller. One that is in both is one object.

A Classic robot takes one local connection. `_classic_local.py` holds it, and there is only ever
one for a robot: a new address closes the old one first, and a closed one never connects
again, whoever still holds it. `open_home()` closes the account it opened; an account given to
`Home()` belongs to the caller.

A `PrimeRobot` of a home opens its connection at the first call and moves to another topic
prefix when a new login has one. One from `account.prime_robot()` does neither by itself. Both
renew a token that has run out before they connect.

Whether a Classic robot keeps maps comes from `cap` in the login or its state, so it is known
before the first map is learned and never changes. Where a robot has no way for a call it says
so (`can_control`, `NotSupportedError`). A model that the library does not know stays a plain
`Robot`; `account.generation()` is `None` for it, and `account.rest()` does not guess.

## Layers

An arrow means "imports". Nothing points upwards;
`scripts/check_code_rules.py` checks it. A module may also use the
layers further down directly; those arrows are left out.

```mermaid
flowchart TB
    subgraph entry["Entry"]
        H["home"]
        A["account"]
        F["prime_factory<br/>builds a PrimeRobot"]
    end
    subgraph device["Robot"]
        R["prime_robot<br/>and its parts _prime_*"]
        C["classic_robot<br/>_classic_local<br/>_classic_settings<br/>_classic_schedule<br/>_discovery"]
        B["robots<br/>what all of them can"]
    end
    subgraph transport["Transport"]
        M["mqtt_client<br/>and its parts _mqtt_*"]
        S["rest/<br/>prime, classic, cloud, content"]
    end
    subgraph base["Login"]
        U["auth"]
    end
    subgraph data["Data"]
        D["models/"]
    end
    E["errors, _redact<br/>used by the layers above"]

    H --> A
    H --> C
    A --> F
    A --> R
    F --> R
    R --> B
    C --> B
    C --> M
    B --> S
    R --> M
    R --> S
    R --> D
    M --> U
    S --> U
    S --> D
    U --> E
    D -->|"_redact only"| E
```

- **`models/` knows no transport.** A model takes a decoded answer and
  returns a typed object. It opens no connection, so a recorded answer is
  enough to test it.
- **`mqtt_client` knows no models.** It delivers a `ShadowResponse` with a
  topic and a payload. `PrimeRobot` applies the model. `_shadow_view` puts
  the updates of a shadow together for `watch_current_state()`.
- **`mqtt_client` puts its parts together:** `_mqtt_connection` opens, closes and repairs the
  one connection, `_mqtt_subscriptions` knows what is subscribed and hands out the messages,
  `_mqtt_requests` reads and changes shadows, `_mqtt_turns` says whose turn it is,
  `_mqtt_topics` names the topics. Each part has its own state. `RobotChannel` is one
  robot's view of the whole.
- **`prime_robot` has the calls, its parts do the lasting work:** `_prime_session` opens the
  connection, renews its token and follows a new topic prefix, `_prime_repair` brings a watcher
  back after a drop, `_prime_watch` hands out the messages of a topic, `_prime_live_map` keeps
  the robot sending its position.
- **`errors` imports nothing from the library**, except the type of a state.
- Beside the layers stand `content` and `obstacle_images` (downloads from
  addresses of their own), `aws_sigv4` (the signature) and the tables from
  iRobot's app: `vendor_reference`, `vendor_errors`,
  `vendor_errors_classic`.
- `rest_client`, `diagnostics`, `_robot_rest_calls` (the REST calls
  `PrimeRobot` had before 1.0) and the class `PrimeFactory` only keep old
  callers going. New code does not go there.
- `tools/` is a package of its own. It uses the library; the library never
  imports it.

## From login to a robot's answer

```mermaid
sequenceDiagram
    participant App as Application or Home
    participant Acc as CloudAccount
    participant Cloud as iRobot login
    participant Bot as PrimeRobot
    participant IoT as AWS IoT

    App->>Acc: login(session, username, password, country)
    Acc->>Cloud: discovery, Gigya login, iRobot login
    Cloud-->>Acc: robots, MQTT tokens, AWS credentials
    App->>Acc: prime_robot(blid, auto_refresh=True)
    Acc-->>App: PrimeRobot
    App->>Bot: connect()
    Bot->>IoT: open the connection with the token
    App->>Bot: get_state()
    Bot->>IoT: request on the shadow topic
    IoT-->>Bot: answer
    Bot-->>App: ShadowResponse
    App->>Bot: watch_state()
    Bot->>IoT: subscribe
    loop until the caller stops
        IoT-->>Bot: report
        Bot-->>App: ShadowResponse
    end
```

A robot is reached over two kinds of topic:

| Topic | For |
|---|---|
| `$aws/things/{blid}/shadow…` | state and settings, unnamed or named shadow |
| `{prefix}/things/{blid}/…` | commands (`cmd`), live map, mission timeline, dock reports, rejected commands |

The prefix comes with the login. The broker's confirmation of a command
means that it was delivered, not that the robot did what was meant: a
command without regions cleans the whole house.

## From a command to a robot that does it

All commands of all kinds go through `send_and_wait()` in `_commands.py`; a robot object only
gives it a way to send and a way to watch.

```mermaid
sequenceDiagram
    participant App as Application
    participant Bot as Robot object
    participant Way as Cloud or local network
    participant Real as Robot

    App->>Bot: pause(wait=60)
    Bot->>Way: watch the state
    Way-->>Bot: the state before
    Bot->>Way: pause
    Way->>Real: pause
    Real-->>Bot: new state
    Bot->>Bot: does it fit the command?
    alt it does within 60 seconds
        Bot-->>App: the state
    else
        Bot-->>App: CommandError with the last state
    end
```

Without `wait` the call ends when the command was taken. What counts as done for each command
is one function beside `send_and_wait()`, such as `resumed()`; the robot's answers it goes by
are in [missions.md](protocol/missions.md).

## Staying connected

An MQTT token lasts about an hour, and AWS IoT drops the older of two
connections with the same client id. Three rules follow from that.

**One login for everyone.** Clients and robots log in again through the
account, one at a time. Whoever asks while a login runs gets its result. A
failed login answers for `FAILURE_REUSE_SECONDS`, a refused one for
`REFUSAL_REUSE_SECONDS`, because each attempt on a locked account extends the
lock. When the cloud refuses a token that has time left, the next attempt to connect
logs in again; if it refuses the new one too, no further login comes for 15 minutes.

**One connection per client id.** Robots with the same token share a
`PrimeMqttClient`; each holds a `RobotChannel` of it. The connection closes
with the last robot.

**One repair at a time.** Token renewal and reconnecting run under the lock
of the shared connection (`ConnectionShare`).

```mermaid
flowchart TB
    due["Token is about to expire"] --> lock
    drop["Connection dropped"] --> lock
    lock["Wait for the connection's lock"] --> check{"Already repaired<br/>by another robot<br/>or watcher?"}
    check -- yes --> go["Carry on with<br/>the new connection"]
    check -- no --> token{"Token due<br/>or refused?"}
    token -- yes --> relogin["Fresh token<br/>from the account"]
    token -- no --> reconnect["Reconnect with<br/>the same token"]
    relogin --> reconnect2["Reconnect with<br/>the new token"]
    reconnect --> ok{"Connected?"}
    reconnect2 --> ok
    ok -- yes --> go
    ok -- "no: wait, then again" --> check
```

The `watch_*()` methods go through this without their caller noticing: the
loop gets its next message once the connection is back. After
`disconnect()` nothing reconnects until `connect()` is called again.
Renewal ahead of expiry needs `auto_refresh=True`; the robots of a home have it.

Each robot has one request at a time on the connection; robots that share it do not wait for
each other (`_mqtt_turns`). A renewal waits until all are answered, and a dropped
connection ends the request at once (`ShadowConnectionError`, `CONNECTION_BROKEN`). A command
does not wait for it: `stop()` goes out while a request is still open.

A `Home` follows each robot with two tasks, one for its state and one for the connection, and
starts them again after an error, with growing pauses. It does not do so after a refused login
or a refused local password: trying again could lock the account. `close()` ends every watch.

A REST client that gets HTTP 403 asks the account for a new login and sends
the request once more. The REST client inside a `PrimeRobot` does so only
with `auto_refresh=True`. When the 403 stays after the new login, the account
does not log in for another one for 15 minutes, so that a call refused for good
does not cost a login each time.

## Errors

What goes wrong with iRobot's cloud is a `CloudError` with a `reason` from
the fixed set `CloudErrorReason`. The class says which part failed: login
(`AuthError`), REST (`RestError`) or MQTT (`ShadowError`,
`SubscriptionRejectedError`). A command that nobody took, or that the robot did not do, is a
`CommandError`. The local network uses the same classes, so one `except CloudError` is enough
for both kinds of robot. The library states the reason; the
application says it in its user's language. A failed request becomes
its `RestError` in `rest/_transport.py`, whichever client sent it.

What the caller did wrong is an `InvalidArgumentError`, and a call that this robot does not
have a `NotSupportedError`. Nothing was sent then.

## Where to put something new

| New | Goes to |
|---|---|
| A field in an answer | the model in `models/`, with a recorded answer as its test |
| A REST call | `rest/prime.py` or `rest/classic.py`, `rest/cloud.py` if both have it; it returns a model |
| A call for every robot | `robots.py`, then each kind; a kind that cannot do it inherits the refusal |
| An MQTT topic | the topic in `_mqtt_topics.py`, publishing in `mqtt_client.py`, the method for callers in `prime_robot.py` |
| A cause of failure | `CloudErrorReason`; names are added, never changed |
| A command-line check | `tools/` |

## Known weaknesses

- `auth.py` is large.
- A schedule of a Classic robot can be switched on and off, not added or changed.
- Some REST calls return only the untyped answer: cleaning profiles,
  notifications, the shapes of Classic maps, and the automations of a Classic account.
