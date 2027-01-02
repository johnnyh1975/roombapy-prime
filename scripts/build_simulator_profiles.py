#!/usr/bin/env python3
"""Make the robots of the simulator from recorded missions.

    python scripts/build_simulator_profiles.py PATH/ha_roomba_plus/tests/fixtures/recordings

Each profile holds what one real robot reported: its state on the dock, and the course of
one mission as the changes of a few blocks. Ids, times and mission numbers are left out;
the simulated robot fills in its own. So is what tells one battery from all others."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

TARGET = Path(__file__).parent.parent / "tools/roombapy_prime_tools/simulator/profiles"

#: model: recording, name, SKU. The recordings keep only the first letter of it.
ROBOTS = {
    "600": ("classic_600_app_no_position", "Roomba 675", "R675020"),
    "essential": ("classic_combo_essential_ha_start_ends_low_battery", "Combo Essential", "y014020"),
    "i7": ("classic_i7_plain_dock_recharge_bin_full", "Roomba i7", "i755640"),
    "i8": ("classic_i8_clean_base_two_recharges_bin_full", "Roomba i8+", "i855640"),
    "j7": ("classic_j7_clean_base_rooms_evac", "Roomba j7+", "j755640"),
    "j9": ("classic_j9_clean_base_evacs_recharge", "Roomba j9+", "j955640"),
    "m6": ("classic_braava_m6_rooms_one_by_one", "Braava jet m6", "m611240"),
    "mini": ("prime_mini_ha_whole_home_evac", "Roomba Mini", "F114020"),
    "combo-plus": ("prime_combo_416_app_padwash_mid_mission", "Roomba Plus 416 Combo", "G282240"),
    "combo": ("prime_combo_ha_padwash_evac", "Roomba Plus 505 Combo", "N185240"),
    "max": ("prime_x1_app_rooms_evac", "Roomba Max 705", "X185040"),
    # "X2" is the 775 in iRobot's list of models; the rest of the SKU is made up.
    "775": ("prime_combo_775_app_rooms_stuck_resumed", "Roomba Max 775 Combo", "X285040"),
}
#: What befell one robot and belongs to no course, in seconds from the start of the mission:
#: the 775 was stuck until somebody freed it. `get_stuck()` does that when a test wants it.
MISHAPS = {"775": (4191.0, 4321.0)}
#: What a course shows. Everything else stays as on the dock.
BLOCKS = ("cleanMissionStatus", "batPct", "bin", "dock", "detectedPad", "tankLvl", "tankPresent")
#: Seconds before the robot says that it cleans. Recorded: a dock that dries the pad says
#: 0.1 seconds before that it has stopped.
JUST_BEFORE = 1.0
#: What belongs to one mission or one home.
FILLED_IN = ("missionId", "mssnStrtTm", "nMssn", "initiator", "expireTm", "rechrgTm", "sqft")

OF_ONE_BATTERY = ("mDate", "mDaySerial")
#: How many missions a robot has behind it when a simulated home starts.
MISSIONS = 100


def _status(status: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in status.items() if key not in FILLED_IN}


def _clean(value: Any) -> Any:
    """Without what the recording had to blank out."""
    if isinstance(value, dict):
        return {key: _clean(one) for key, one in value.items()
                if one != "**REDACTED**" and key not in OF_ONE_BATTERY}
    return value


def _counted(counters: dict[str, Any]) -> dict[str, Any]:
    """The counters of a robot with `MISSIONS` missions, in the same proportions."""
    share = MISSIONS / counters["nMssn"]
    return {key: round(value * share) if key.startswith("nMssn") else value
            for key, value in counters.items()}


def _states(recording: dict[str, Any]) -> list[tuple[float, dict[str, Any]]]:
    """Every message about the state, for a Prime robot those of `ro-currentstate`."""
    return [
        (message["t"], message["reported"]) for message in recording["messages"]
        if "reported" in message and message.get("shadow") in (None, "ro-currentstate")
    ]


def _course(
    recording: dict[str, Any], mishap: tuple[float, float] | None = None,
) -> list[tuple[float, dict[str, Any]]]:
    """The changes from the start of the first mission to its end, without the mishap."""
    left_out, goes_on = mishap or (float("inf"), float("inf"))
    states = _states(recording)
    begin = next(t for t, said in states
                 if said.get("cleanMissionStatus", {}).get("cycle") == "clean")
    course: list[tuple[float, dict[str, Any]]] = []
    seen: dict[str, Any] = {}
    over = False
    for t, said in states:
        if t < begin - JUST_BEFORE or left_out <= t - begin < goes_on:
            continue
        status = said.get("cleanMissionStatus")
        if over and status and status["cycle"] == "clean":
            break
        change = {key: said[key] for key in BLOCKS if key in said and (t >= begin or key == "dock")}
        if status:
            change["cleanMissionStatus"] = _status(status)
            over = over or status["cycle"] == "none"
        change = {key: value for key, value in change.items() if seen.get(key) != value}
        if change:
            seen.update(change)
            lost = goes_on - left_out if t - begin >= goes_on else 0.0
            course.append((round(max(t - begin, 0.0) - lost, 1), change))
    return course


def profile(model: str, folder: Path) -> dict[str, Any]:
    name, title, sku = ROBOTS[model]
    recording = json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
    initial = _clean(recording["initial"])
    course = _course(recording, MISHAPS.get(model))
    state = initial["shadows"]["ro-currentstate"] if "shadows" in initial else initial
    if state["cleanMissionStatus"]["cycle"] != "none":
        # The recording begins in the middle; the robot stood on the dock at its end.
        for _t, change in course:
            state.update(change)
    # Only some models do: 600, 980 and the Prime robots.
    tells_area = any("sqft" in one.get("cleanMissionStatus", {})
                     for one in (state, *(said for _t, said in _states(recording))))
    state["cleanMissionStatus"] = {
        "initiator": "localApp", "missionId": "", "mssnStrtTm": 0, "nMssn": MISSIONS,
        **({"sqft": 0} if tells_area else {}),
        **_status(state["cleanMissionStatus"]),
    }
    # Recorded: on a Classic robot it is the same counter as in the block above.
    if "bbmssn" in state:
        state["bbmssn"] = _counted(state["bbmssn"])
    # A dock that empties the bin says so only after a while.
    talking = [said["dock"] for _t, said in course if (said.get("dock", {}).get("cap") or {}).get("evac")]
    if talking and not (state.get("dock", {}).get("cap") or {"evac": 1}).get("evac"):
        state["dock"] = talking[0]
    for key in ("lastCommand", "pmaps", "mssnNavStats"):
        state.pop(key, None)
    return {
        "model": model, "title": title, "sku": sku, "firmware": recording["robot"]["firmware"],
        "kind": recording["robot"]["generation"], "recording": name,
        "rooms": [{"id": room["id"], "type": room["region_type"]} for room in recording["rooms"]],
        "initial": initial, "course": course,
    }


def _of_the_980() -> dict[str, Any]:
    """Its state was recorded over the cloud, a mission was not: the course is that of the
    600, the other robot without a dock that talks. That a 980 says "quick" where the 600
    says "clean" is from a run of the check program."""
    answer = json.loads((
        TARGET.parents[3] / "roombapy_prime/tests/fixtures/shadow_get_classic_ephemeral.json"
    ).read_text(encoding="utf-8"))
    state = answer["state"]["reported"]
    for key in ("lastCommand", "passwordHash", "sku", "name", "softwareVer", "connected", "langs"):
        state.pop(key, None)
    like = json.loads((TARGET / "600.json").read_text(encoding="utf-8"))
    state["cleanMissionStatus"] |= {"nMssn": MISSIONS, "initiator": "localApp"}
    for _, said in like["course"]:
        if said.get("cleanMissionStatus", {}).get("cycle") == "clean":
            said["cleanMissionStatus"]["cycle"] = "quick"
    return {**like, "model": "980", "title": "Roomba 980", "sku": "R980040",
            "firmware": "v2.4.17-138", "initial": state,
            "recording": "shadow_get_classic_ephemeral, course of classic_600_app_no_position"}


def _write(made: dict[str, Any]) -> None:
    (TARGET / f"{made['model']}.json").write_text(
        json.dumps(made, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{made['model']}: {len(made['course'])} changes in {made['course'][-1][0] / 60:.0f} minutes")


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    TARGET.mkdir(parents=True, exist_ok=True)
    for model in ROBOTS:
        _write(profile(model, Path(sys.argv[1])))
    _write(_of_the_980())
    return 0


if __name__ == "__main__":
    sys.exit(main())
