# Data privacy

Which data the library sends where, what it keeps, and what appears in the log.

**Applies to:** both kinds of robots. For the command-line tools see also
[their README](../tools/README.md).

If something here does not match the code, that is a bug; please open an issue.

## Where data goes

Only to services iRobot uses for its own app. There is no telemetry, no
analytics and no server of this project.

| Service | Gets |
|---|---|
| iRobot's discovery | the country, no user data |
| Gigya, iRobot's login service | user name and password, encrypted by TLS |
| iRobot's cloud (REST) | the login, and what you ask for or change |
| AWS IoT, the MQTT connection of iRobot | the login token, commands and settings |
| signed addresses on Amazon S3 that iRobot hands out | nothing; maps and photos are downloaded from there |
| iRobot's public catalogues | model number and language, no login |

The library asks only when you call it. Two things repeat by themselves: the
login, with `auto_refresh=True` about once an hour, and the request for the live
map while you watch it.

## What is kept

**Nothing is written to disk.** Everything is in memory and gone when the
program ends. If your application stores something, that is its decision.

In memory, as long as the object lives:

| Object | Keeps |
|---|---|
| `CloudAccount` | user name and password, to log in again when the login runs out |
| its login result | tokens, AWS keys, and the local password of each robot |
| a robot built by `PrimeFactory`, deprecated | user name and password, only with `auto_refresh=True` |

The secret fields of the login result are left out when it is printed.

The tools write a file only when you name one, for example with
`--dump-config PATH`.

## What appears in the log

- Never: user name, password, tokens and the secret part of signed addresses.
- A robot id only by its last four characters (`…CDEF`).
- At the level *info* the number of robots, and which part of iRobot's cloud a robot is on.

## Recordings in this repository

The tests use recorded answers of real robots. They are cleaned of
names, ids, addresses and places, and used with the owner's consent. A check
in the CI looks at every file for private data.
