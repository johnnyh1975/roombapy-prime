"""What a schedule or a favorite cleans, and how, in the words of `clean_rooms()`."""
from __future__ import annotations

import itertools
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from roombapy_prime._cleaning_options import classic_params, prime_params
from roombapy_prime.models import (
    CleaningOptions,
    OperatingMode,
    MopWetness,
    Passes,
    Room,
    SuctionPower,
)
from roombapy_prime.models.cleaning_options import read_options
from roombapy_prime.models.rooms import StoredCleaning, read_cleaning

_REGION = {"region_id": "5", "type": "rid"}


def _start(*regions: Any, **more: Any) -> dict[str, Any]:
    return {"command": "start", "pmap_id": "M1", "p2map_id": "M1", "regions": list(regions), **more}


@pytest.mark.parametrize(("mode", "wet", "scrub"), list(itertools.product(
    (None, *OperatingMode), (None, *MopWetness), (None, False, True))))
def test_what_is_sent_for_a_room_is_read_as_it_was_given(
    mode: OperatingMode | None, wet: MopWetness | None, scrub: bool | None
) -> None:
    both = {"mode": mode, "mop_wetness": wet, "scrub": scrub}
    for passes, suction in itertools.product((None, Passes.ONE, Passes.TWO), (None, *SuctionPower)):
        how = CleaningOptions(**both, passes=passes, suction_power=suction)
        sent = prime_params(how)
        assert read_options(sent.to_json() if sent else None, prime=True) == how
    for passes, gentle in itertools.product(Passes, (None, False, True)):
        how = CleaningOptions(**both, passes=passes, gentle_mode=gentle)
        assert read_options(classic_params(how, {}, None), prime=False) == how


@pytest.mark.parametrize("prime", [False, True])
def test_a_value_that_nobody_knows_is_none(prime: bool) -> None:
    strange = {
        "operatingMode": 99, "twoPass": 7, "noAutoPasses": [], "suctionLevel": "high",
        "padWetness": {"padPlate": 0, "disposable": 9, "reusable": {}}, "swScrub": 2, "gentleMode": None}

    assert read_options(strange, prime=prime) == CleaningOptions()


def test_a_prime_pad_plate_counts_from_one_and_the_pads_from_zero() -> None:
    """The scales are those of PadWetnessParam, from the app."""
    for sent in ({"padPlate": 3, "disposable": 0}, {"disposable": 2}, {"reusable": 2}):
        assert read_options({"padWetness": sent}, prime=True).mop_wetness is MopWetness.WET


def test_a_room_that_says_nothing_is_cleaned_as_the_whole_cleaning() -> None:
    """A favorite of an i7 had `twoPass` for all of it, and alone."""
    found = read_cleaning([_start(
        _REGION, {**_REGION, "params": {"noAutoPasses": True, "twoPass": False}},
        params={"twoPass": True})], prime=False)

    assert [one.passes for one in found.options] == ["two", "one"]


@pytest.mark.parametrize("prime", [False, True])
def test_rooms_and_zones_of_a_command(prime: bool) -> None:
    found = read_cleaning([_start(
        {**_REGION, "params": {"operatingMode": 4}}, {"region_id": 5, "type": "zid"},
        {"region_id": "6"})], prime=prime)

    assert found.rooms == [
        Room("5", None, False, "M1", None), Room("5", None, True, "M1", None),
        Room("6", None, False, "M1", None)]
    assert found.options == [CleaningOptions(mode="mop"), CleaningOptions(), CleaningOptions()]
    assert found.cleans_all is False


def test_the_whole_house() -> None:
    whole = StoredCleaning(None, [], True)
    assert read_cleaning([{"command": "start"}], prime=False) == whole
    assert read_cleaning([{"command": "start", "regions": None, "params": {}}], prime=False) == whole
    assert read_cleaning([{"command": "start", "select_all": True}], prime=True) == whole


@pytest.mark.parametrize(("commands", "prime"), [
    ([], False),
    ([None], True),
    ([_start(_REGION), None], True),
    ([_start(_REGION), {"command": "start"}], False),
    ([{"command": "dock"}], False),
    ([{"command": "start", "favorite_id": "F"}], False),
    ([{"command": "start", "geom": {"x": 1}}], False),
    # Nobody knows how a Prime robot keeps the whole house in a schedule.
    ([{"command": "start"}], True),
    ([_start()], False),
    ([_start(_REGION, 7)], False),
    ([_start(_REGION, {"region_id": ""})], True),
    ([_start(_REGION, {"region_id": "7", "type": "wid"})], False),
    ([{"command": "start", "regions": [_REGION]}], False),
    ([{"command": "start", "regions": "5"}], True),
])
def test_what_is_in_doubt_is_unknown_and_not_the_whole_house(commands: list[Any], prime: bool) -> None:
    assert read_cleaning(commands, prime=prime) == StoredCleaning(None, [], None)


_ANY = st.recursive(
    st.none() | st.booleans() | st.integers(-9, 600) | st.floats(allow_nan=False) | st.text(max_size=4),
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=4), inner, max_size=3),
    max_leaves=4)
_REGIONS = st.fixed_dictionaries({}, optional={
    "region_id": _ANY, "type": st.sampled_from(["rid", "zid", "tid"]) | _ANY,
    "params": st.fixed_dictionaries({}, optional=dict.fromkeys(("operatingMode", "twoPass", "noAutoPasses", "suctionLevel", "padWetness", "swScrub"), _ANY)) | _ANY})
_COMMANDS = st.fixed_dictionaries({}, optional={
    "command": st.just("start") | _ANY, "regions": st.lists(_REGIONS, max_size=3) | _ANY,
    "pmap_id": st.just("M1") | _ANY, "p2map_id": st.just("M1") | _ANY, "select_all": _ANY, "params": _ANY})


@given(st.lists(st.none() | _COMMANDS, max_size=3), st.booleans())
def test_any_stored_command_gives_all_of_its_rooms_or_none(commands: list[Any], prime: bool) -> None:
    found = read_cleaning(commands, prime=prime)

    assert (found.cleans_all is False) == (found.rooms is not None)
    assert len(found.options) == len(found.rooms or [])
    if found.rooms is not None:
        assert len(found.rooms) == sum(len(one["regions"]) for one in commands)
