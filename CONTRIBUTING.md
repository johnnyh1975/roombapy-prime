# Contributing to roombapy-prime

Issues, findings from your own robot and pull requests are welcome. For anything larger than a small fix, open an issue first.

- **You own a robot?** Running the tools against it is the most useful thing you can do; [what is still open](README.md#contributing) is in the README.
- [AGENTS.md](AGENTS.md) has the working rules, for people and coding agents alike: layout, checks, tests, private data, releases.
- The [interface standard](#interface-standard) below says how everything callers see is named, reported and explained. It is as binding as the working rules.

Before you open a pull request, run `bash scripts/check_all.sh`.

## Interface standard

A library has no dialogs, but it has users: developers who read its names, errors, log lines and docs, and testers who run its command-line tools. [Roomba+](https://github.com/johnnyh1975/ha_roomba_plus) and its card have twelve UX rules; these are the same twelve under the same numbers, worded for a library.

Everything new follows them. Existing names, texts and docs follow step by step. A public name changes only in a major version and warns at least one minor version before.

### Short

1. **Say what it is for.** The first sentence of a docstring says what the call does for the caller, and whether it moves the robot or changes something at iRobot.
2. **Short, with details elsewhere.** A docstring holds what a caller needs: purpose, arguments, result, errors. What robots and the cloud send goes into [`docs/protocol/`](docs/protocol/README.md), history into git.
3. **Pictures before text.** Does not apply to the library. A tool that asks for a room or a map shows names, not only ids.
4. **Every number has a unit.** The name or the docstring of a number says what it counts and in which unit: minutes, seconds, square feet.

### Clear

5. **Every error names the cause and the next step.** An error from the cloud or for a wrong argument is a `RoombaError` with a `reason`; the message says what to do where the caller can do something. The library speaks to developers: it names arguments and methods, never the options of a command-line tool.
6. **One name per thing**, the same in arguments, attributes, errors and docs. Where iRobot has several names for it, the library picks one and translates in the parser.
7. **Everyday words at the surface.** Attributes have readable names (`minutes_charging`, not `chrgM`); the wire key stands in the parser. Tools explain their output without protocol names.
8. **Say it before something is final.** A call that deletes, resets or replaces a whole list says so in its first sentence. A tool that moves a robot or writes something needs an explicit flag.

### Easy to use

9. **One main way.** `open_home()` is the entry point, and the README, the examples and the guides start there. `home.account`, a `CloudAccount`, is the layer below it, and the place to start only for a program that keeps the login itself ([connection.md](docs/protocol/connection.md)). What it replaces is deprecated and names it.
10. **Zero, unknown and missing stay apart.** What the robot does not report is `None`, never 0, False or an empty text. An unknown value of a list of known ones stays readable as what was sent.
11. **Python's own building blocks.** Dataclasses, enums, `async with`, `async for` and exceptions, no framework of our own. Fully typed, so that an editor and the type checker find a wrong name.
12. **Show it before it is merged.** A pull request that changes the public API shows a caller's code before and after. One that changes a message shows both texts, with invented data only.

### Documents

A developer opens a document with a task, or because something does not work. The twelve rules apply here too, and these come from that:

- **The task first.** A document starts with what the reader can do with it. A longer one has a table of tasks that links to the sections.
- **Which robots it applies to** stands at the top: Prime, Classic or both. The cloud side of this library serves both. Where the two differ inside a document, the section or the table row says so, and an example uses the client of its robot (`PrimeRestClient` or `ClassicRestClient`). What was seen on one kind is not claimed for the other.
- **An example for every task**, short and ready to copy, with the main way of rule 9. New examples are run by the tests, as in `test_protocol_docs.py`.
- **When it goes wrong** has its own section: what you see, why, what to do.
- **Tables to look things up** come after that, by the names of the library, with the wire key beside them.
- **Where it comes from** stands last. In the text itself one word says how sure something is: *seen* on a robot, or read in the *app* only.
- **How things are now.** No history and no corrected mistakes. A document says what is not known instead of guessing.
- **One place for each fact**; everything else links there. A docstring links with the full address, because the installed package has no `docs/`.

[`docs/protocol/commands.md`](docs/protocol/commands.md) is the example to follow. Older documents are brought along step by step.
