# What robots and the cloud send

This folder holds what is known about iRobot's cloud and the robots: what
they send, what they expect and what they ignore. The source code says what
a method does and what its caller has to watch for, and links here for the
rest.

| File | Holds |
|---|---|
| `connection.md` | login, MQTT, topics, shadows |
| [`commands.md`](commands.md) | commands, rooms and zones, cleaning parameters |
| `missions.md` | mission history, timeline, result and status values |
| `maps.md` | maps, the live map, map editing |
| `settings.md` | settings, schedules, do not disturb |

A file is added when its first entries move here. Until then the knowledge
is in the docstrings and in
[EVIDENCE_TRAIL.md](../internal/EVIDENCE_TRAIL.md). That file gets no new
entries; it goes to `docs/archive/` once everything in it that still holds
has been checked and moved.

## How a file is built

A developer opens a file with a task or with something that does not work.
The order follows that, as in [`commands.md`](commands.md):

1. **What do you want to do?** A table of tasks that links to the sections.
2. **The tasks**, each with an example. The test suite runs the examples
   (`test_protocol_docs.py`), so they stay right.
3. **When it goes wrong**: what you see, why, what to do.
4. **Reference**: tables by attribute name, with the key on the wire. A
   column says where a value is known from: *seen* on a robot or in its
   recorded answers, *app* when it was only read in iRobot's app.
5. **Where this comes from**, for contributors: robot model and firmware,
   and what was tried without result.

A file says how things are now. Corrected mistakes and earlier versions are
left out; git has them. A dead end that somebody would otherwise try again
gets one sentence in the last section.
