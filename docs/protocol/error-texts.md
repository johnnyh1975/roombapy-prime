# Error texts

How to turn the number a robot reports into a sentence that says what to do,
in the words of iRobot's app and in the user's language, and how to find
iRobot's help page for it.

**Applies to:** both, with different tables. A Prime robot needs
`vendor_errors`, a Classic robot `vendor_errors_classic`. The same number can
mean something else in the other one.

| I want to … | | For |
|---|---|---|
| show the fault of a robot I read | [Show the text of a state](#show-the-text-of-a-state) | both |
| show what an error of a Prime robot means | [Name an error of a Prime robot](#name-an-error-of-a-prime-robot) | Prime |
| show what an error of a Classic robot means | [Name an error of a Classic robot](#name-an-error-of-a-classic-robot) | Classic |
| say why a Classic robot does not start | [Say why it does not start](#say-why-it-does-not-start) | Classic |
| link iRobot's help page | [Find the help page](#find-the-help-page) | both |
| find out why there is no text | [When it goes wrong](#when-it-goes-wrong) | both |
| look up which codes there are | [Reference](#reference) | both |

The texts are part of the library: looking one up needs no login and no
network. They are in German, English, Spanish, French, Italian, Dutch, Polish
and Portuguese; any other language gives English.

Errors of the library itself, such as a rejected login, are something else:
see [connection.md](connection.md#errors).

## Show the text of a state

```python
state = await robot.get_current_state()
status = state.clean_mission_status
if status is not None and status.error:
    text = status.error_text
    print(text.for_robot(robot.name).label if text else f"Error {status.error}")
```

`error_text` is there for a fault of the robot, `not_ready_text` for the reason why a Classic robot
does not start, both at `state.clean_mission_status`; `state.dock` and a mission from
`list_missions()` have an `error_text` too. Each is an `ErrorText`:

| | |
|---|---|
| `text.label`, `str(text)` | what it is, in a few words |
| `text.content` | what happened and what to do; None when iRobot has no more |
| `text.for_robot("Downstairs")` | the same with this name where iRobot's texts have `@val` |

They know which kind of robot sent the number. They are in English; for another language look up the
number as below. **None means that iRobot has no text for this number**, not that there is no
error: show the number then.

## Name an error of a Prime robot

```python
from roombapy_prime.vendor_errors import vendor_error

text = vendor_error(46, "de")
if text is None:
    message = "Error 46"
else:
    message = text["title"] + ": " + text["content"].replace("@val", "Downstairs")
```

`@val` stands for the name of the robot; put yours in.

**None means that iRobot has no text for this number**, not that there is no
error. Show the number then. 0 means that there is none.

The dock of a Classic robot has no number of its own for a fault: `DockStatus.error_text` reads its
`state` then.

## Name an error of a Classic robot

```python
from roombapy_prime.vendor_errors_classic import classic_vendor_error

text = classic_vendor_error(2, "en", sku="R694020")
print(text["label"])
```

Pass the `sku` of the robot. The brushes differ between the models, and so do
the texts for them: a 694 has "Main Brushes stuck" where an i7 has "Brushes need
cleaning".

Take `label` as the name of the error. The app's own `title` is for many
errors only "Error" or "Charging error"; `label` is then the line from the
mission history. `content` says what to do; it can be missing.

## Say why it does not start

A Classic robot that refuses to start reports a number of its own in
`cleanMissionStatus.notReady`:

```python
from roombapy_prime.vendor_errors_classic import classic_not_ready_text

text = classic_not_ready_text(15, "en")
print(text["label"])
```

`state.clean_mission_status.not_ready_text` is the same text for a state from
`home.robot()`.

These numbers are no error codes: 15 is a low battery here, and a robot that
restarted among the errors. Pass the number as the robot sent it.

## Find the help page

```python
from roombapy_prime.content import get_help_catalog_raw
from roombapy_prime.vendor_errors import prime_help_id

catalog = await get_help_catalog_raw(session, "G185020", "de-DE", "DE")
help_id = prime_help_id(2)
```

The catalogue lists iRobot's help pages for one model; the entry whose `id` is
`help_id` belongs to the error. It asks for no login and rarely changes, so
fetch it once. For a Classic robot use `classic_help_id(code)`, or
`classic_help_id(not_ready=15)`, from `vendor_errors_classic`.

## When it goes wrong

| What you see | Why | What to do |
|---|---|---|
| None for an error | iRobot's app has no text for it; robots do report such numbers, 236 for example | show the number |
| the text names a part the robot does not have | the table of the other kind, or no `sku` | [Name an error of a Classic robot](#name-an-error-of-a-classic-robot) |
| `@val` in what the user reads | the placeholder was not replaced | replace it with the robot's name |
| the text differs from the one in the app | a few texts are corrected here, see [Corrected texts](#corrected-texts) | `as_shipped=True` gives the app's |
| a refusal text that does not fit | `notReady` was looked up as an error, or decoded first | [Say why it does not start](#say-why-it-does-not-start) |
| no entry in the help catalogue | iRobot has none for this model | leave out the link |

## Reference

### Functions

| Function | Looks up | Codes |
|---|---|---|
| `vendor_error(code, language)` | errors of a Prime robot and its dock | 112 |
| `classic_vendor_error(code, language, sku=, clean_base=, imperial=)` | `cleanMissionStatus.error` | 183, and some for single models |
| `classic_not_ready_text(number, language, sku=)` | `cleanMissionStatus.notReady` | 45 |
| `classic_dock_text(code, language)` | states and errors of a dock | 92 |
| `prime_help_id(code)`, `classic_help_id(code)` | the `id` in the help catalogue | |

The first four return a new dictionary or None, and take `as_shipped=True` for
iRobot's text without any change.

| Key | Holds | In |
|---|---|---|
| `title` | the heading | Prime, Classic |
| `content` | what to do | Prime, Classic |
| `history` | the line in the mission history | Classic |
| `label` | the best short name; put together by the library | Classic |
| `history_complete` | the line in the history when the mission still finished | Classic docks |

`clean_base=True` changes the text of error 36 (bin full) for a robot that
empties itself, `imperial=True` gives error 74 in square feet.

### Where Prime and Classic differ

| Code | Classic | Prime |
|---|---|---|
| 2 | brushes need cleaning | main brush stuck |
| 6 | stuck near a cliff | clean the cliff sensors |
| 47, 228 | reboot required | important update available |
| 106 | battery error, take it off the base | wait for the battery to cool down |

### Numbers of a Classic dock

| Codes | Belong to |
|---|---|
| 301–304, 350–365 | Clean Base |
| 401–406, 449–463 | refilling |
| 500–520 | any dock |
| 601–606, 649–669 | washing the pad |
| 701–707, 749–757 | drying the pad |

On a Classic robot they are looked up with `classic_dock_text()`. A Prime robot
reports the errors among them like any other, for `vendor_error()`.

### Ids in the help catalogue

| Code | Prime | Classic |
|---|---|---|
| 101–121 | `Charging Error 101` | `Charging Error 1` |
| 200–299 | `Start-Refuse 22` for 222 | the same |
| `notReady` 22 | | `Start-Refuse 22` |
| any other | `Error 2` | `Error 2` |

### Corrected texts

| Code | What the app has | What the library returns |
|---|---|---|
| 234 | no word about how to mop again | attach the mop; vacuuming works without it |
| 4003, 4004 | the robot is updating, in all languages but English | the software of the dock is updating |
| 18, 1010 | English without the advice to charge | with it |
| 4001 | Dutch without the blank line between two paragraphs | with it |
| all | French writes a code as `(1 008)` | `(1008)` |

## Where this comes from

- **Prime:** the language files of the app Roomba Home 3.2.0
  (`deviceFault_code<N>_title` and `_content`), copied by
  `scripts/generate_vendor_errors.py`. The app has 29 languages; the eight here
  are those of Roomba+.
- **Classic:** iRobot Home 7.18.0. The texts are in `resources.arsc`, which text
  belongs to which code is in `RobotStatusResolver` and `libcore_jni.so`.
  `scripts/generate_vendor_errors_classic.py` cuts the table out of that
  extraction.
- **Which text for which model:** as in the Classic app. The status text goes by
  `R69`, `Q0` and `Y0` at the start of the SKU, the history line by `R69` and `T72`.
- **Help ids:** `HelpContentId` of the Classic app, and the catalogue's answer for a
  G185020 on 19 October 2026.
- **Classic texts without a place:** for some codes, 1000 and 1001 among them, the
  app has an explanation, but no place where it shows it was found. The library
  returns it as `content`.
