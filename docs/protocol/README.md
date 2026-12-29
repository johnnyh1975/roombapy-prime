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

## An entry

An entry says how things are now, in this order:

1. **The statement**, for example "Without `initiator` a room command has no
   effect".
2. **How sure it is**, with the markers of
   [API_REFERENCE.md](../API_REFERENCE.md).
3. **Where it comes from**: a recording, iRobot's app or a report, with
   robot model and firmware where they are known.

Corrected mistakes and earlier versions are left out; git has them. A dead
end that somebody would otherwise try again gets one sentence.
