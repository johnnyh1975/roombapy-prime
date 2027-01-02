# Mutation testing

**Applies to:** the code for Prime and Classic robots

[mutmut](https://mutmut.readthedocs.io/) changes the library one small
step at a time (a key, an operator, a constant) and runs the tests that
reach the changed function. A change no test notices is a gap: the code
could be wrong there and the suite would pass.

**At night the CI does it** for the library modules that changed since the last release, if
something was merged since the night before. The list of what no test noticed is in the summary
of the last run of
[Mutation tests](https://github.com/johnnyh1975/roombapy-prime/actions/workflows/mutation.yml);
changes of a text only are counted there and not listed. Read it before a release. A gap turns
nothing red and holds no pull request up; only a run that could not take place is red. To
have a list now, start it there by hand.

On your own computer, for one module at a time, or for the tools, which the night leaves out:

```bash
pip install -e ".[test,map,images,local]" "mutmut==3.10.*"
mutmut run --max-children 2
mutmut results          # what survived
mutmut show <name>      # the change itself
```

The configuration is `[tool.mutmut]` in `pyproject.toml`. To run a single
module, set `only_mutate = ["roombapy_prime/home.py"]` there for the run; the tests live
inside the package and are never mutated.

What a survivor means in a parser: most are a JSON key that no test
reads. A parser that reads a field from a misspelt key passes every test
that does not assert that field. `test_models.py` writes the key of each
mission-history field out (`_WIRE_KEYS`), and
`test_vendor_reference.py` checks that each key is one the app's
serializer declares.

Two things to know:

- Hypothesis properties run under mutmut with the `ci` profile (no
  deadline, no "too slow" check), as generating examples under its
  instrumentation takes many times as long.
- Parametrize with a list, not a generator: mutmut collects the tests
  twice in one process and finds a generator empty the second time.
- Tests that read the library's source -- the generated reference, the
  check that every raise names its reason -- see
  mutmut's renamed functions and fail without a mutant. `pyproject.toml`
  deselects them for a mutation run; they check the code's shape, not
  its behaviour.
- So are two tests that check which caller a log record or a
  deprecation warning names: mutmut's trampoline is one call deeper.
- A mutant in an async generator (`watch_mission_timeline()`,
  `watch_live_map()`) can be listed as a survivor although a test catches it.
  Make the change by hand and run the tests before you write one.

## Which survivors get a test

A survivor is a hint, not an order. Since the review of the December
rounds:

- **Name the bug first.** A new test states, in its name or a line of
  its docstring, the realistic fault it catches: a wrong id, key,
  timeout, boundary, type or reason, or a leaked id. If there is none,
  the survivor is noted in the round's results with a one-line argument
  (equivalent, text only, debug only) and gets no test.
- **Facts, not prose.** Assert the exception's type and `reason`, and
  the one fact a message carries: the masked id present and the full id
  absent, the number, the key named. No `==` or anchored `match` on a
  whole message or log line. A warning users paste into issues is
  pinned by one stable fragment, in one test.
- **No defaults, no constants of our own.** A parameter's default, a
  cache's last second or a buffer's size is not a test case. Boundaries
  are tested where the limit is external or user-visible: a rate limit,
  the compression-bomb limit, token freshness.
- **Public path and fakes first.** Go through the public API and the
  fakes and recordings the repository has. A private helper only where
  no public input reaches the case, and never for a branch nothing
  reaches.
- **Extend, don't duplicate.** Look for a test of the behaviour and add
  a row to its table. A second test is no duplicate when the first
  reaches the code where mutmut cannot see it (through `runpy` or a
  subprocess).
- **Build in the test, not at collection.** A parametrize value that
  calls the code under test is computed while the tests are collected,
  before mutmut switches a mutant on; no test then sees that mutant
  (mutmut shows it as having no tests). Pass what builds it instead.
- **Nothing that cannot fail.** No real waits and no ordering by
  `sleep`: wait on a condition. A case about a time zone, locale or
  platform sets it. A kill rate quoted in the results is measured after
  the tests, not estimated.

Rounds so far:

- `models/mission_history.py`: 1 363 mutants, 72 % killed, then 98 %;
  the rest are equivalent.
- `models/shadow_state.py`: 723 mutants, 75 % killed, then all of them.
  The survivors were keys no test pinned to their field; a written-out
  table of every key and the field it fills now does.
- `rest/prime.py`: 933 mutants, 69 % killed, then 95 %. The 50 left
  are equivalent: the request method's letter case (signing upper-cases
  it), key spellings `_either()` matches without regard to case,
  `bool(get(key, None))` for `bool(get(key, False))`, and a default
  passed as itself.
- The whole library, December 2026: 15 248 mutants, 92.1 % killed or
  timed out (84.4 % before the last tests of that round). Of the 1 210
  left, 624 change only the wording of a message and 48 only the
  letter case of an HTTP method; 538 change logic. Most of those are in
  the connection machinery -- `mqtt_client.py` (196) and
  `prime_robot.py` (114): reconnects, watchers, log arguments -- then
  `obstacle_images.py` (46) and `auth.py` (44). Every model module is at
  or above 92 %, twelve at 100 %.
- A second round on those 538 (15 December): tests for the reconnect,
  the subscriptions, the login and the account's wiring, the models and
  the obstacle images, 95.8 % killed. An independent review then found
  a fifth of the round's tests guarding no realistic fault (whole
  messages, defaults, duplicates; see "Which survivors get a test"),
  and they were loosened or removed. Measured after that: 15 231
  mutants, 93.6 % killed or timed out, 968 left. The 333 more than
  before the review are, as intended, mostly message wording, log
  arguments and defaults; masked ids and the wiring stay pinned.
- Before 1.2.0, only the modules with changed logic: in `auth.py`,
  `rest/classic.py`, `models/classic_maps.py`, `models/households.py` and
  `models/_shape.py` 1 535 mutants killed, 166 left. Of the 41 in changed
  functions, eight were a realistic fault (a wrong robot id, zones that are not
  read, credentials that are no object) and have a test now. In the changed
  functions of `prime_robot.py`, `rest/prime.py` and `shadow_state.py` 249
  killed, 15 timed out, 38 left.
- Before 1.3.0b1, the new modules `home.py`, `_commands.py`, `_classic_local.py` and
  `_shadow_view.py`: 1 005 mutants, 792 killed or timed out, 213 left. Most of those are
  the wording of a message. Nine were a realistic fault (arguments that do not reach the
  cloud, a room sent to another map, a zone sent as a room, a lost connection that wakes
  nobody, an older update taken) and have a test now.
  After the robot kinds and the home without an account, `home.py` and `_classic_local.py`
  again: 819 mutants, 639 killed or timed out. Four more realistic faults have a test now: a
  kind and the passes of a room taken before the robot has said them, abilities that are
  not read, and a cloud call for a robot that is not on the account.
  After the move to one object per robot, `robots.py`, `classic_robot.py`, `home.py`,
  `_commands.py` and `_classic_local.py` with the tests of the home, the commands and the
  two kinds: 1 420 mutants, 1 129 killed or timed out, 291 left. Nine were a realistic
  fault and have a test now, among them a start that is confirmed by a robot that cleaned
  already, a wait that goes on to its end at a robot that is docked, and a robot that joins
  the account and becomes a second object.
- Before 1.3.0b2, the two modules with new logic, `_mqtt_requests.py` and `_mqtt_turns.py`, with
  the tests of the client: 215 mutants, 192 killed or timed out, 23 left. Three were a realistic
  fault (an answer topic noted without its robot, a topic released while its robot subscribes it
  again, a change that waits for another robot) and have a test now. The other modules of the
  split only moved.
  After its reviews, `_mqtt_connection.py` and the modules around it again: 701 mutants, 588
  killed or timed out. Two realistic faults have a test now: a connection that drops after
  the library's own reconnect, and the reason an error names after `close()`.
  The core of `roombapy-prime-check` for the first time, with its own tests: 1 953 mutants,
  1 307 killed or timed out. Most of the others are texts on the screen. Nine were a realistic fault and
  have a test now, among them a second drive with an empty battery, a robot that never left
  and is sent home twice, a setting that is tried with the value it has, and a name that
  stays readable in the report.
- The first night, 24 modules changed between 1.3.0b1 and 1.3.0b2: 8 310 mutants, 7 317 killed,
  92 timed out, 879 left. Most of those are the wording of a message, and some are in async
  generators. These were a realistic fault and have a test now: settings written to another part
  of the robot's state, a login renewed with other credentials than the first or for another
  robot of the account, settings reported although nothing changed, an error that names another
  call than the one that failed, a refused topic treated like an accepted one, and a robot that
  never had an address and hides why the first one does not work.
- The night before 1.3.0b3, the modules changed since 1.3.0b2: 18 920 mutants, 17 246 noticed, 615
  only a text, 1 059 left, of which the run lists 400. Read were those, and the modules with the new
  logic again after the last changes. These were a realistic fault and have a test now: in the
  schedules, Sunday sent as a day that the week does not have, a room cleaned in the way of one with
  the same id on another map, and an old command or an old way of cleaning that stays beside the new;
  and a `start(wait=…)` that returns while the robot is still at its dock, which only the tests of the
  simulated robots noticed.

A run over everything takes about one hour on two cores;
most of it is spent on mutants that make a watcher wait for mutmut's
timeout. One module at a time takes minutes.
