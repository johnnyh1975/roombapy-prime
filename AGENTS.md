# Working on roombapy-prime

For people and coding agents alike. roombapy-prime is an async Python
library for iRobot robots: Prime over iRobot's cloud, Classic over the
local network, with the cloud for what only it has. Its largest user is the Home Assistant
integration [Roomba+](https://github.com/johnnyh1975/ha_roomba_plus),
which follows the same rules where they fit.

**Read the [interface standard in CONTRIBUTING.md](CONTRIBUTING.md#interface-standard)
before you change anything callers see**: names, arguments, return
values, errors, log lines, command-line output, docs. It is as binding
as the rules here. The full text is there; change it only there.

## Layout

| What | Where |
|---|---|
| The library | `roombapy_prime/` |
| Typed answers, one module per topic | `roombapy_prime/models/` |
| REST clients | `roombapy_prime/rest/` |
| Library tests, `test_<module>.py` | `roombapy_prime/tests/` |
| Recorded answers of real robots, [which ones](roombapy_prime/tests/fixtures/README.md) | `roombapy_prime/tests/fixtures/` |
| Command-line tools (own package; some move a robot) and their tests | `tools/` |
| Simulated robots, iRobot's cloud and AWS IoT | `tools/roombapy_prime_tools/simulator/`, [guide](tools/SIMULATORS.md) |
| Runnable examples | `examples/` |
| Repository checks | `scripts/check_*.py` |
| How the parts fit together, with diagrams | `docs/ARCHITECTURE.md` |
| Guide to the API | `docs/API_REFERENCE.md` |
| Signatures, generated | `docs/reference/api.md` |
| What robots and the cloud send, by topic | `docs/protocol/` |

## Before you open a pull request

```bash
pip install -e ".[test,map,images,local]" "ruff==0.17.3" "mypy==2.4.1"
pip install -e ./tools --no-deps
bash scripts/check_all.sh
```

It runs the checks of the CI on your Python version. CI repeats the
tests on Python 3.11 to 3.14; code has to work on all of them.
`test_mqtt_broker.py` needs Mosquitto (`apt install mosquitto`) and is
skipped without it; in the CI it always runs.

## Rules

1. **Every fix comes with a test that fails without it.** Run the test
   with the fix reverted and say in the pull request that it failed.
   What a test expects comes from a robot, a recording or the app's
   serializers, never from a run of the code.
2. **A test checks behaviour, not text.** No new test reads source
   code, comments or docstrings (`inspect.getsource`, `__doc__`). A rule
   about the code itself goes into a `scripts/check_*.py`.
3. **Build objects through their constructors in tests**, never with
   `__new__` (`scripts/check_code_rules.py`, which also checks rules 2 and 11).
4. **An answer is read once, in `models/`.** Callers get attributes, not
   wire keys. A field a caller needs becomes a typed field; `raw` is for
   what nobody has needed yet. A new REST call that returns data returns
   a model; the untyped answer, if anyone needs it, is `<name>_raw()`.
5. **Zero, missing and unknown stay apart.** Never `data.get("a") or
   data.get("b")` for a number or a yes/no: it turns 0 and False into
   "missing". Ask `is None`.
6. **A parser does not raise on a strange answer.** The two parser rules
   and their exceptions are in
   [API_REFERENCE.md](docs/API_REFERENCE.md#two-rules-the-parsers-follow).
7. **A new wire key names its evidence**: a recording, the app's
   serializer (`vendor_reference.json`, compared by
   `scripts/check_wire_names.py`) or a tester's report. A name
   guessed from a similar one is marked as unverified.
8. **Real recordings first.** A parser is tested with a recorded answer
   where one exists; a made-up one is marked `SYNTHETIC`. Recordings are
   cleaned of private data and used only with the owner's consent.
9. **No private data** in code, tests, fixtures or docs. Use
   `0123456789ABCDEF` for robot ids, `192.0.2.x` for addresses and
   `user@example.com` for accounts (`scripts/check_private_data.py`).
   Never log passwords, tokens, signed addresses or a full robot id.
10. **Comments say why the code is as it is today.** What robots and the
    cloud send goes into the file for its topic in
    [`docs/protocol/`](docs/protocol/README.md) with its source, history
    into git and the changelog
    (`scripts/check_history_markers.py`).
11. **Keep it small.** Split a function before it passes 100 lines and a
    class before 500 lines of code (without comments and docstrings).
    Catch the errors you expect; `except Exception` only at the edge of
    a background task or a caller's callback, with a comment why.
12. **A restructuring and a fix are never the same pull request.**
13. **The public API is a promise** ([Stability](README.md#stability)).
    Within 1.x nothing public is removed or renamed. What is to go warns
    with a `DeprecationWarning` that names the replacement. After a
    change to the public API, run `python scripts/build_reference.py`.
14. **Properties for parsers.** `test_parser_contract.py` feeds every
    `from_json` any value at any key. At night the
    changed modules go through mutmut; before a release, somebody reads the list of gaps
    ([MUTATION_TESTING.md](docs/MUTATION_TESTING.md)).
15. **Leave versions to the maintainer.** No version bump and no new
    file in `release-notes/`; add a line under `[Unreleased]` in
    `CHANGELOG.md` when a caller notices the change.
16. **Docs start with the reader's task**: the task, a tested example,
    what to do when it goes wrong, then the reference, sources last. The
    top says whether it applies to Prime, Classic or both. The rules are in
    [CONTRIBUTING.md](CONTRIBUTING.md#documents); the example to follow
    is [`commands.md`](docs/protocol/commands.md).
17. **Simulated robots show what the library does, never what a robot does.**
    - A change to login, connection, commands or several robots at once is
      tried against them, with the cloud slow and gone too
      (`tools/tests/test_simulator.py`).
    - What they do is *recorded*, *documented* or *assumed*, and
      [SIMULATORS.md](tools/SIMULATORS.md#what-it-rests-on) says which. A new
      recording is compared with them; where they differ, the recording is
      right, and the simulator changes in the same pull request.
    - They replace no run on a robot: "tested on" names real ones only.

New code follows all of them. Older code does not everywhere yet and is
brought along step by step; do not copy a pattern the rules forbid
because it is still there.

## Pull requests

Say which robot you tested on (model, firmware), or that you ran the
tests or simulated robots only, and whether a coding assistant helped. All of it is fine;
the maintainer reviews and tests either way.

## Branches and releases

- **`main` changes only through pull requests**, merged when the
  required checks are green.
- **Every release is tagged from `main`**, pre-releases included.
- **A release tag cannot be moved or deleted**, and PyPI never takes the
  same version twice; a mistake means the next version number.
- The library and the tools are released together with the same version.
