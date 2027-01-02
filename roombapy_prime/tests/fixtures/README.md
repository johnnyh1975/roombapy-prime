# Recorded answers

Answers of real robots and of iRobot's cloud, cleaned of private data: ids, tokens, names and
addresses are replaced, in the form of the real ones. Field names and values are as sent.

| File | What it is | Robot |
|---|---|---|
| `login_response_ephemeral.json` | answer of `/v2/login` | Classic, 980 |
| `login_response_smart_tier.json` | answer of `/v2/login` | Classic, i7 |
| `shadow_get_classic_ephemeral.json` | the whole state | Classic, 980 |
| `shadow_get_classic_smart_tier.json` | the state, cut off at `digiCap` | Classic, i7 |
| `shadow_get_rw_settings_smart_tier.json` | the named state `rw-settings`, cut off at `langs2` | Classic, i7 |
| `shadow_update_accepted.json` | answer to a change that changes nothing | Classic, 980 |
| `classic_pmaps_i3plus.json` | `GET /v1/{blid}/pmaps` with `visible=true`, `activeDetails=2` | Classic, i3+ |
| `classic_missionhistory_i3plus.json` | `GET /v1/{blid}/missionhistory`: a list of three missions | Classic, i3+ |
| `classic_umf_i3plus.json` | the shapes of a map, from `…/umf`: one unnamed room, without the cells that were cleaned | Classic, i3+ |
| `classic_parts_i3plus.json` | `GET /v1/robots/{blid}/parts` | Classic, i3+ |
| `prime_mission_775.json` | every report of `ro-currentstate` in one mission, stuck and resumed | Prime, Max 775 Combo |

More recorded values of both kinds, one state for each of 13 models, are in the
[profiles of the simulated robots](../../../tools/roombapy_prime_tools/simulator/profiles/);
what there is recorded and what is assumed says
[SIMULATORS.md](../../../tools/SIMULATORS.md#what-it-rests-on).

**To add one:** ask the owner for permission, replace everything private, name the robot and the
source, and add a row here. A value in a test that no recording shows is marked `SYNTHETIC`.
