"""Spot checks: the known places on rows recorded from the real feeds, and the checker itself."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from transit.hubs.clustering import build_station_hubs, build_transfer_hubs
from transit.hubs.network import HubNetwork, build_hub_network
from transit.hubs.pairs import ModePair, build_route_pairs
from transit.hubs.recording import read_spot_check_rows
from transit.hubs.spot_check import (
    Place,
    SpotChecks,
    check_place,
    format_result,
    load_spot_checks,
    run_spot_checks,
)
from transit.hubs.stops import HubStop
from transit.settings import load_model_config
from transit.storage.repo import ServiceWindow

from .test_hub_clustering import stop

CFG = load_model_config()
RECORDED = Path(__file__).parent / "fixtures" / "hub_spot_check"
WEEK = ServiceWindow(date(2027, 1, 4), date(2027, 1, 10))


@pytest.fixture(scope="module")
def recorded() -> HubNetwork:
    stop_rows, rail_rows, window = read_spot_check_rows(RECORDED)
    return build_hub_network(stop_rows, rail_rows, CFG, window)


def test_every_known_place_passes_on_the_recorded_feeds(recorded: HubNetwork) -> None:
    results = run_spot_checks(recorded, load_spot_checks())
    assert [r.place.name for r in results] == [
        "Union Station",
        "Clark/Lake",
        "Davis/Evanston",
        "Rosemont",
        "Jefferson Park",
        "Museum Campus/11th Street",
        "O'Hare",
        "Midway",
    ]
    failed = [format_result(r) for r in results if not r.passed]
    assert not failed, "\n\n".join(failed)


def test_recorded_hubs_are_seeded_where_expected(recorded: HubNetwork) -> None:
    """Which station seeds each place's hub, so a change to the seeding rules shows up here."""
    results = run_spot_checks(recorded, load_spot_checks())
    seeds = {r.place.name: r.hub.hub_id for r in results if r.hub}
    assert seeds == {
        "Union Station": "metra:OTC",
        "Clark/Lake": "cta:40380",
        "Davis/Evanston": "metra:EVANSTON",
        "Rosemont": "cta:40820",
        "Jefferson Park": "metra:JEFFERSONP",
        "Museum Campus/11th Street": "metra:MUSEUM",
        "O'Hare": "metra:OHARE",
        "Midway": "cta:40930",
    }


def test_the_o_hare_blue_line_terminal_has_no_transfers(recorded: HubNetwork) -> None:
    """The airport people mover links it to the Multi-Modal Facility, but no feed has it."""
    (hub,) = recorded.transfer_hub_of["cta:40890"]
    assert [m.stop.key for m in hub.members] == ["cta:40890"]
    assert recorded.pair_counts[hub.hub_id] == 0


def test_the_spot_check_list_loads() -> None:
    places = load_spot_checks().places
    assert len({p.name for p in places}) == len(places) == 8
    assert all(":" in key for p in places for key in p.stations)


def test_unknown_keys_in_the_spot_check_list_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "checks.yaml"
    path.write_text("places:\n  - name: X\n    station: cta:1\n    platform: 2\n")
    with pytest.raises(ValidationError):
        load_spot_checks(path)


# A small network: a CTA rail station with a bus stop beside it, a Metra station 150 m away
# (same hub), and a Pace stop 2 km away (its own hub).
def network_of(stops: list[HubStop]) -> HubNetwork:
    hubs = build_transfer_hubs(stops, CFG.hubs) + build_station_hubs(stops)
    pairs = build_route_pairs(hubs, CFG.hubs, {})
    return HubNetwork(WEEK, tuple(stops), tuple(hubs), tuple(pairs))


NETWORK = network_of(
    [
        stop("st", 0, rail=True, departures=50, routes=(("Blue", 0), ("Blue", 1))),
        stop("bus", 60, routes=(("22", 0),)),
        stop("m", 150, agency="metra", rail=True, routes=(("UP-N", 0),)),
        stop("far", 2000, agency="pace", routes=(("270", 0),)),
    ]
)


def test_a_place_that_meets_every_expectation_passes() -> None:
    place = Place(
        name="Station",
        station="cta:st",
        with_stations=("metra:m",),
        apart_from=("pace:far",),
        lines=("cta:Blue", "cta:22", "metra:UP-N"),
        agencies=("cta", "metra"),
        mode_pairs=(ModePair.TRAIN_TRAIN, ModePair.BUS_TRAIN, ModePair.TRAIN_BUS),
    )
    result = check_place(NETWORK, place)
    assert result.passed, result.failures
    assert result.hub is not None and result.hub.hub_id == "cta:st"
    assert format_result(result).startswith("PASS  Station")


def test_each_unmet_expectation_is_a_failure() -> None:
    place = Place(
        name="Station",
        station="cta:st",
        with_stations=("pace:far",),
        apart_from=("metra:m",),
        lines=("cta:Red",),
        agencies=("pace",),
        mode_pairs=(ModePair.BUS_BUS,),
    )
    result = check_place(NETWORK, place)
    assert result.failures == (
        "pace:far should be in this hub, but it is in pace:far (far)",
        "metra:m should be in a different hub, but it is in this one",
        "missing lines: cta:Red",
        "missing agencies: pace",
        "no route pairs for: bus→bus",
    )
    assert format_result(result).startswith("FAIL  Station")


def test_a_station_with_no_service_fails() -> None:
    result = check_place(NETWORK, Place(name="Gone", station="cta:nowhere"))
    assert result.hub is None
    assert result.failures == ("cta:nowhere has no service in the window, so it is in no hub",)
    assert "✗ cta:nowhere" in format_result(result)


def test_an_apart_from_station_with_no_service_fails() -> None:
    result = check_place(NETWORK, Place(name="Station", station="cta:st", apart_from=("cta:x",)))
    assert result.failures == ("cta:x has no service in the window, so it is in no hub",)


def test_run_spot_checks_keeps_the_list_order() -> None:
    checks = SpotChecks(
        places=(Place(name="B", station="pace:far"), Place(name="A", station="cta:st"))
    )
    assert [r.place.name for r in run_spot_checks(NETWORK, checks)] == ["B", "A"]
