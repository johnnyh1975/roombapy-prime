# Parts and device data

How to see how worn the filter and the brushes are, what a part is called and
where to buy it, how to reset a counter, and how to read the serial number.

**Applies to:** both. Reading is the same for Prime and Classic robots. Resetting has one call for each kind, and the
serial number is on the Prime client only.

| I want to … | |
|---|---|
| see how worn the parts are | [Read the counters](#read-the-counters) |
| know what a part is called | [Name the parts](#name-the-parts) |
| reset a counter after a change | [Reset a counter](#reset-a-counter) |
| read the serial number | [Read the serial number](#read-the-serial-number) |
| find out why a counter does not move | [When it goes wrong](#when-it-goes-wrong) |
| look up a field | [Reference](#reference) |

The examples need the robot, and some the REST client and the id of the robot (`blid`), but no
connection to it: the numbers come from the account.

```text
async with open_home(username, password, "DE") as home:
    rest = home.account.prime_rest()  # home.account.classic_rest() for a Classic robot
    robot = home.robot("Downstairs")
    blid = robot.blid
```

A complete program: [`maintenance.py`](../../examples/maintenance.py).

## Read the counters

```python
for part in await robot.list_parts():
    print(part.part_id, part.percent_used, "% used,", part.count_remaining, part.count_type, "left")
```

`percent_used` is 0 for a new part, 100 for a worn one and more for one that is overdue. It is None when
the cloud does not count the part, and so is `minutes_left` for one that is not counted by time. What
`count_remaining` and `count_used` count differs for each part, so always look at `count_type`:
minutes for one, missions or emptyings for another.

## Name the parts

```python
catalog = await rest.get_parts_catalog(robot.sku, "de-DE", "DE")
for part in await robot.list_parts():
    entry = catalog.part(part.part_id)
    print(entry.part_name if entry else part.part_id, part.percent_used)
```

**Use the robot's own model number**, `robot.sku`. Each model numbers its parts itself,
so the catalogue of another one gives the wrong names. The catalogue rarely
changes; ask once and keep it. It is public and asks for no login.

## Reset a counter

Do this after the part was changed or cleaned. There is no way back: the old
value is gone, in the app too.

```python
await rest.reset_robot_parts(blid, ["35"])
```

That is for a Prime robot. For a Classic one:

```text
await rest.set_robot_part_counter(blid, "35", 0)
```

Both send the same: percent used, 0 for new.

## Read the serial number

```python
info = await rest.get_serial_number_data(blid)
print(info.name, info.sku, info.family, info.series)
```

Do not log `serial_number`, `robot_id` or `serial_history`.

## When it goes wrong

| What you see | Why | What to do |
|---|---|---|
| `percent_used` is None, `minutes_left` too | the cloud does not count this part, as on a 980; or the part is not counted by time | show nothing for it |
| a counter never moves | the cloud gets no numbers: a robot with 379 missions showed 0 emptyings | do not show it as "new" |
| `percent_used` above 100 | it is passed on as sent; the app stops at 100 | the part is overdue |
| hours look wrong | `count_type` is not `minutes` | look at `count_type` first |
| the names do not fit the robot | the catalogue of another model | use the robot's own `sku` |
| a reset answers with `num_parts: 0` | the cloud changed nothing | read the counters again; check the part id |
| `InvalidArgumentError` from `reset_robot_parts()` | no part was named | name one; there is no "all" |

## Reference

*Seen* means: seen in an answer of the cloud. *App* means: read from iRobot's
app and not seen in an answer.

### Fields of a counter

| Attribute | Is | Known from |
|---|---|---|
| `part_id` | id of the part, valid within a model | seen |
| `percent_used` (`counter`) | percent used; `counter` is -1 when it is not counted | seen |
| `count_type` | `minutes`, `combo_missions`, `evacs`, `pad_washes_used` | seen |
| | `missions`, `sqft`, `battery` | app |
| `count_used`, `count_remaining` | used and left, in `count_type` | seen |
| `minutes_left` (`minutes_remaining`) | minutes left; `minutes_remaining` is -1 when it is not counted by time | seen |
| `last_updated_at` | last change, a `datetime` in UTC; `last_updated_ts` has it in seconds since 1970; not for every part | seen |
| `counter_category` | `replacement` (change it) or `maintenance` (clean it) | seen: `replacement` |
| `reset_by` | who reset it last: `user` or `auto` | seen: `user` |

### Fields of the catalogue

`buy_parts_url` is the shop page of the model. An entry of `parts`:

| Attribute | Is | Known from |
|---|---|---|
| `part_id`, `part_name` | id and name | seen |
| `sku` | order numbers of the part | seen |
| `guide_url`, `buy_url` | instructions, shop | seen |
| `part_name_id`, `clean_interval_text_id`, `replace_interval_text_id`, `robot_health_description_id` | names of texts inside the app, not texts | seen |
| `clean_interval`, `replace_interval` | always empty so far | seen |
| `image`, `robot_health_image`, `scripted_id`, `part_category` | as sent; `image` is an id, not an address | seen |
| `counter_enabled` | False: the cloud does not count this part | app 3.2.0 |

### Fields of the serial number

`RobotSerialInfo`: `name`, `sku`, `built_as_sku`, `family` (`Roomba Combo`),
`series` (`G1`), `family_variant`, `is_refurbished`, `min_utc_reg_date`,
`serial_history`, and `is_raas` and `is_smartcare`, whose meaning is not
known. All were seen.

### Other calls

| Method | Is |
|---|---|
| `reset_robot()` | resets the robot; nobody has tried it. `send_wipe` decides whether it is erased; without arguments the cloud decides. **Do not try it on a robot you need** |
| `poll_echo_value()` | does nothing that can be heard. To find the robot use `send_simple_command("find")` |
| `get_notifications()` | the messages of the app, mostly surveys and advertising. With an app version of 1.0 it answered HTTP 400; the present default is not tried |

## Where this comes from

- **Counters:** a Combo 405, a Classic i3+
  ([recording](../../roombapy_prime/tests/fixtures/classic_parts_i3plus.json)),
  an i7 (i755840) and a 980 (R980040), which counts nothing. The values marked
  "app" are the enums of the Prime app 3.2.0.
- **Reset:** confirmed on a Classic robot with 0, the only value ever written.
  Tried there without success: `{"part_id": "35"}` without the list around it
  answers 200 and changes nothing; PUT and PATCH answer 403. For Prime the
  request is the app's (3.0.0 and 3.2.0) and nobody has sent it yet.
- **Catalogue:** `content-prod.iot.irobotapi.com/v2/{language}/{country}/{sku}/parts`,
  answered for R980020, i715020, j715020, s955020, e515020 and R690020.
- **Serial number:** a Combo 405.
