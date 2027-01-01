# roombapy-prime-tools

Command-line tools that try what
[roombapy-prime](https://github.com/johnnyh1975/roombapy-prime) does on your own
robot and print a report. Most of what is known about Prime robots comes from such
reports.

**Applies to:** Prime robots, unless the [list](#all-tools) says Classic. `roombapy-prime-check`
is for both.

> **Some of these tools move a robot or change your account.** They say so and ask
> before they send anything; most need a flag for it, too. That is also why they are a
> package of their own: installing the library gives you no commands.

They run on your computer, not in Home Assistant. Home Assistant can go on meanwhile,
unless the [list](#all-tools) says otherwise.

## What do you want to do?

| Task | Tool | Changes something? |
|---|---|---|
| [Check your robot, Prime or Classic](#check-your-robot) | `roombapy-prime-check` | asks before each part that does |
| Help with a report about your robot | [`roombapy-prime-validate`](#your-first-report) | no |
| See everything the robot reports about itself | `roombapy-prime-verify-named-shadows` | no |
| Watch what is reported while the robot cleans | `roombapy-prime-verify-mission-timeline` | no |
| Find out whether starting and stopping works | `roombapy-prime-verify-commands` | moves the robot |
| [Clean one room](#clean-one-room) | `roombapy-prime-verify-region-commands` | moves the robot |
| Try one call nobody has tried on your model | `roombapy-prime-verify-writes --list` | each check says so |

## Install

Python 3.11 or newer:

```bash
python3 -m venv ~/roombapy-test-venv
source ~/roombapy-test-venv/bin/activate
pip install "roombapy-prime-tools>=1.3.0b1"
```

This brings the library with it. In a new terminal, run the `source` line again.

The tools need your iRobot account. Set what does not change once per terminal:

```bash
export ROOMBAPY_PRIME_USERNAME="user@example.com"
export ROOMBAPY_PRIME_COUNTRY="US"                  # the country of your account: DE, FR ...
export ROOMBAPY_PRIME_BLID="0123456789ABCDEF"       # the robot, for all tools but validate
```

The id of your robot is printed by `roombapy-prime-validate --list-robots`. Keep that
output to yourself; everywhere else the tools show only its last four characters.

The country decides which server you log in to; without it, it is `US`. The options
`--username`, `--country-code` and `--blid` win over these. There is no option for the
password, because it would stay in the history of your shell: the tool asks for it, or
takes it from `ROOMBAPY_PRIME_PASSWORD`.

## Check your robot

**Applies to:** Prime and Classic robots.

One command tries what most programs use and ends with a report to share, so that your model
is listed as tested.

| Your robot | Command |
|---|---|
| Prime or Classic, with your account | `roombapy-prime-check` |
| Classic in another network or VLAN | `roombapy-prime-check --address 192.0.2.20` |
| Classic, without an account | `roombapy-prime-check --no-account --address 192.0.2.20 --blid 0123456789ABCDEF` |

The program looks for a Classic robot on your network. The search does not reach another network,
such as a VLAN of its own: then the program asks for the address, which your router shows. `--address` skips the search.

Without an account the program asks for the local password of the robot, which is not the one of
your iRobot account. Put the robot on its dock, hold its HOME button until it plays tones, and run
`pip install "roombapy[cli]"` and `roombapy discover 192.0.2.20`: it prints the id and the
password. Some models give the password only to the account.

A Classic robot takes one local connection: turn its entry in Home Assistant off for the run and
close the iRobot app.

| Part | Basic, about five minutes | `--advanced` adds |
|---|---|---|
| 1. Read | state, online, settings, history, parts, rooms, favorites, and how long each takes | 20 reads for the response times, maps, schedules |
| 2. Settings, on the dock | suction, passes, child lock and a few more: changed, read back and put back; the robot chimes | saving energy, emptying the bin, washing and drying the pad |
| 3. Drive | start, pause, resume, stop, home | a room and a favorite that you choose |
| 4. Hold | | 70 minutes of watching, in which a Prime robot needs a new token; with several Prime robots, all of them |

Parts 2 to 4 name your robot and ask before they begin, each for itself. Press Enter to leave
one out, or give `--only-read` to read only. With several robots the program asks which one.

Ctrl+C ends the run at any time. A changed setting is put back first, the robot is sent home,
and the report is saved, which can take a few minutes: leave the window open until then. In
part 4 Ctrl+C only ends the watching.

What the result means:

| In the report | Meaning |
|---|---|
| `confirmed` | The robot took the setting and reported it. |
| `precondition missing` | The robot does not have the setting, is not on its dock, or has too little battery. |
| `did not report it` | The robot ignored the setting. |
| `put back` with an error, `Not as before` | Set this one back in the iRobot app, or look after the robot. The last lines say which setting, and what it was. |
| `connection lost`, `connected again` | The connection broke during part 4. |

| When it goes wrong | What to do |
|---|---|
| `connection_failed` | Is the address right, and is the robot switched on? It takes one local connection: turn its entry in Home Assistant off and close the iRobot app. |
| `local_password_rejected` | The robot has another local password than the one given, for example after a factory reset. |
| `credentials_rejected` | The name or the password of your iRobot account is wrong, or `--country-code` names another country. |

The report is saved as `robot-check-MODEL.md`, and an earlier one is kept. It has the model and
the firmware, and no names, addresses, ids or passwords. The questions on the screen do name
your robot and its rooms, so share the report and not the screen. The link at the end opens an
issue with it; nothing is sent before you send it.

Nobody has shared a report yet. The tested models will be listed here.

## Your first report

```bash
roombapy-prime-validate --dump-config answers.json
```

It logs in, reads what the library can read and prints a list of what worked. It sends
nothing to the robot. At the end there is a link that opens an issue with the report.
Send the whole output: what helped most so far was in lines that looked unimportant.

`--dump-config` also saves the answers themselves, which help most when something
failed. Passwords, addresses and positions are taken out and the ids of your robots shortened, but an
answer nobody has seen before can hold something else. **Read the file before you share
it.**

## Clean one room

This moves the robot. Stay with it; to stop it, use its button or the app.

```bash
roombapy-prime-verify-region-commands --list-favorites
roombapy-prime-verify-region-commands-session \
    --i-understand-this-will-move-my-robot \
    --i-understand-this-is-experimental-and-unconfirmed
```

The first command only lists your favorites. The second lets you pick one and sends it
twice, as it is and with another suction level, each after a question. Pick a favorite with one or two rooms: when the
robot cleans the whole home, you only know that it got the command. What such a command
has to contain: [commands.md](https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/commands.md).

## All tools

Every tool explains itself with `--help`. Whatever changes something needs a flag that
begins with `--i-understand`; without it the tool says what is missing before it asks for
your password. Four are different: `check` asks
before each part, `validate` changes something only with
`--allow-writes`, `verify-shared-connection` plays a sound only with `--find`, and
`obstacle-images register` lets you type a word first, unless you give `--yes`.

### Only read

| Command | What it does |
|---|---|
| `roombapy-prime-validate` | Reads what the library can read and reports what worked. With `--allow-writes` it also creates a favorite and deletes it again. |
| `roombapy-prime-verify-named-shadows` | Prints the nine parts of the robot's state. |
| `roombapy-prime-verify-mission-timeline` | Prints what is reported about a mission. With `--start-mission` it starts one and **moves the robot**; at the end, or after Ctrl+C, it sends it home. |
| `roombapy-prime-verify-local-channel` | Checks whether the robot answers on the local network. Needs no account. |
| `roombapy-prime-verify-shared-connection` | For two or more robots: does one connection serve them all? Takes 75 minutes; `--token-only` answers the first half at once. Close the iRobot app for the run. |
| `roombapy-prime-capture-obstacle-review` | For robots with a camera: records the form of the answer about obstacle photos, without photos, names or addresses. |

### Move the robot

| Command | What it does |
|---|---|
| `roombapy-prime-check` | [Checks a Prime or a Classic robot](#check-your-robot). Asks before it changes or moves anything. |
| `roombapy-prime-verify-commands` | Start, stop, pause and dock, one after another, with the state before and after. |
| `roombapy-prime-verify-region-commands` | Cleans rooms in single steps. `--list-favorites` and `--list-rooms` only read. |
| `roombapy-prime-verify-region-commands-session` | Sends a favorite as it is and with another suction level, with one login. |

### Change the account or the map

The options that begin with `--list` only read.

| Command | What it does | State |
|---|---|---|
| `roombapy-prime-verify-writes` | One check for each call without a tool of its own. `--list` describes them. | differs, see `--list` |
| `roombapy-prime-verify-map-edit` | Renames a room, or changes its category, and changes it back. | |
| `roombapy-prime-verify-virtual-wall-write` | Sends the keep-out zones back unchanged, without one of them, or with one moved, and restores them. | works; a new zone and an empty list are untested |
| `roombapy-prime-name-clean-zone` | Gives a clean zone a name. Only shows what it would send, unless you give its flag. | nobody has reported whether the app shows the name |
| `roombapy-prime-verify-settings-write` | Changes one setting, such as the child lock. | values are stored; whether the robot obeys is open for most |
| `roombapy-prime-verify-favorite-write` | Sends a favorite back, changes its color, or creates and deletes one. | works |
| `roombapy-prime-verify-schedule-write` | Sends a schedule back or turns it off. | works |

### Classic robots

| Command | What it does |
|---|---|
| `roombapy-prime-verify-classic-cloud` | Checks whether the Prime app's calls for history, favorites and parts also work for a Classic robot. `--compare-reads` only reads; the other step resets the counter of a part, so use it only after you have replaced that part. |
| `roombapy-prime-obstacle-images` | For robots with a camera, a prototype. `register` adds a key for photos to your account and robot, **which cannot be undone**; `fetch` decrypts the photos of a later mission. The robot takes one local connection, so turn off its entry in Home Assistant while `register` runs. |

## When it goes wrong

| What you see | What to do |
|---|---|
| The login fails | Check the country: an account exists only on the server of its region. |
| "No robot chosen" | The account has several robots. Give the id with `--blid`; `roombapy-prime-validate --list-robots` prints it. |
| The tool ends with an error and a traceback | What was printed before still counts. Paste all of it into an [issue](https://github.com/johnnyh1975/roombapy-prime/issues). |
| A command was sent and nothing happened | Look for the confirmation that it arrived. Without one, the robot never got it, and that says nothing about the command. |
| A change shows in the output, but not in the app | Close the app and open it again; it can take a while. |
| A change was not undone | The tool prints what to set in the app. |

## Work on the tools

From a checkout, install the library first and the tools without their dependencies:

```bash
pip install -e .
pip install -e ./tools --no-deps
```

Without `--no-deps`, pip looks for the released library of the same version instead of
using yours. Library and tools always have the same version
(`scripts/check_version_pin.py`). The rules are in [AGENTS.md](https://github.com/johnnyh1975/roombapy-prime/blob/main/AGENTS.md).
