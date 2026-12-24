"""Route pairs: which transfers each hub offers, and what is recorded for each."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from hypothesis import given, settings

from transit.hubs.clustering import HubKind, build_station_hubs, build_transfer_hubs
from transit.hubs.direction import LoopDirection
from transit.hubs.network import load_hub_network
from transit.hubs.pairs import (
    LoopDirections,
    ModePair,
    Network,
    RoutePair,
    build_route_pairs,
)
from transit.hubs.stops import HubStop, RouteDirection
from transit.ingest.gtfs import ingest_feed
from transit.settings import load_model_config
from transit.storage.duckdb_repo import DuckDBRepo

from .test_gtfs_ingest import FEED_DATE, FIXTURE, make_zip
from .test_hub_clustering import points, stop

CFG = load_model_config()
HUBS = CFG.hubs
IN, OUT = LoopDirection.INBOUND, LoopDirection.OUTBOUND


def rd(route: str, direction: int, agency: str = "cta") -> RouteDirection:
    return RouteDirection(agency, route, direction)


def pairs_of(stops: list[HubStop], loop: LoopDirections | None = None) -> list[RoutePair]:
    hubs = build_transfer_hubs(stops, HUBS) + build_station_hubs(stops)
    return build_route_pairs(hubs, HUBS, loop or {})


def by_services(pairs: list[RoutePair]) -> dict[tuple[RouteDirection, RouteDirection], RoutePair]:
    return {(p.from_service, p.to_service): p for p in pairs}


def test_train_and_bus_pairs_record_mode_network_and_walk() -> None:
    station = stop("st", 0, rail=True, routes=(("Blue", 0),))
    pace = stop("p", 120, agency="pace", routes=(("270", 0),))
    pairs = by_services(pairs_of([station, pace]))
    assert set(pairs) == {
        (rd("Blue", 0), rd("270", 0, "pace")),
        (rd("270", 0, "pace"), rd("Blue", 0)),
    }
    off_train = pairs[rd("Blue", 0), rd("270", 0, "pace")]
    assert (off_train.mode_pair, off_train.network) == (ModePair.TRAIN_BUS, Network.CROSS_NETWORK)
    assert pairs[rd("270", 0, "pace"), rd("Blue", 0)].mode_pair is ModePair.BUS_TRAIN
    expected_walk = 120 / HUBS.walk_speed_mps * HUBS.detour_factor + HUBS.platform_penalty_s
    assert off_train.distance_m == pytest.approx(120)
    assert off_train.walk_s == pytest.approx(expected_walk)
    assert (off_train.from_stop, off_train.to_stop) == ("cta:st", "pace:p")


def test_same_station_pair_comes_from_the_in_station_hub_once_with_only_the_platform_penalty() -> (
    None
):
    station = stop("belmont", 0, rail=True, routes=(("Red", 0), ("Brn", 0)))
    pairs = pairs_of([station])
    assert len(pairs) == 2  # Red -> Brown and Brown -> Red, each once
    for p in pairs:
        assert p.hub_kind is HubKind.IN_STATION and p.hub_id == "station:cta:belmont"
        assert (p.mode_pair, p.network) == (ModePair.TRAIN_TRAIN, Network.IN_NETWORK)
        assert p.distance_m == 0 and p.walk_s == HUBS.platform_penalty_s


def test_two_routes_at_one_bus_stop_pair_with_no_walk() -> None:
    corner = stop("corner", 0, routes=(("22", 0), ("36", 0)))
    pairs = pairs_of([corner])
    assert {(p.mode_pair, p.walk_s, p.hub_kind) for p in pairs} == {
        (ModePair.BUS_BUS, 0.0, HubKind.TRANSFER)
    }
    assert len(pairs) == 2


def test_at_a_terminal_riders_cannot_board_a_trip_that_ends_or_leave_one_that_starts() -> None:
    """Howard-like: Red northbound ends here, Red southbound starts here, Yellow does both."""
    howard = replace(
        stop("howard", 0, rail=True, routes=(("Red", 0), ("Red", 1), ("Y", 1))),
        no_boarding=frozenset({rd("Red", 1)}),
        no_alighting=frozenset({rd("Red", 0)}),
    )
    assert set(by_services(pairs_of([howard]))) == {
        (rd("Red", 1), rd("Y", 1)),  # arrive on Red, leave on Yellow
        (rd("Y", 1), rd("Red", 0)),  # arrive on Yellow, leave on Red
    }


def test_rail_ends_carry_their_loop_direction_and_bus_ends_none() -> None:
    station = stop("st", 0, rail=True, routes=(("Brn", 0),))
    bus = stop("b", 50, routes=(("77", 0),))
    loop = {("cta:st", rd("Brn", 0)): frozenset({IN, OUT})}
    pairs = by_services(pairs_of([station, bus], loop))
    assert pairs[rd("Brn", 0), rd("77", 0)].from_loop == {IN, OUT}
    assert pairs[rd("Brn", 0), rd("77", 0)].to_loop == frozenset()
    assert pairs[rd("77", 0), rd("Brn", 0)].to_loop == {IN, OUT}


def test_pairs_are_sorted_by_hub_then_services() -> None:
    a = stop("a", 0, rail=True, routes=(("Red", 0), ("P", 1)))
    b = stop("b", 2000, rail=True, routes=(("Blue", 0), ("G", 1)))
    pairs = pairs_of([b, a])
    assert pairs == sorted(pairs, key=lambda p: (p.hub_id, p.from_service, p.to_service))


@settings(max_examples=60, deadline=None)
@given(points)
def test_pairs_hold_their_rules_on_random_networks(
    pts: list[tuple[float, float, bool, int, list[tuple[str, int]]]],
) -> None:
    stops = [
        stop(str(i), x, y, rail=rail, departures=dep, routes=tuple(routes))
        for i, (x, y, rail, dep, routes) in enumerate(pts)
    ]
    pairs = pairs_of(stops)
    keys = Counter((p.hub_id, p.from_service, p.to_service) for p in pairs)
    assert all(n == 1 for n in keys.values())  # one record per hub and (r1, r2)
    radius = max(HUBS.rail_hub_radius_m, HUBS.bus_hub_radius_m)
    for p in pairs:
        assert p.from_service.route_id != p.to_service.route_id
        assert 0 <= p.distance_m <= 2 * radius
        same_station = p.from_stop == p.to_stop and p.mode_pair is ModePair.TRAIN_TRAIN
        assert same_station == (p.hub_kind is HubKind.IN_STATION)


@pytest.fixture
def repo(tmp_path: Path) -> Iterator[DuckDBRepo]:
    with DuckDBRepo(":memory:") as r:
        ingest_feed(r, "cta", make_zip(tmp_path / "f.zip", FIXTURE), FEED_DATE)
        yield r


def test_loaded_network_drops_transfers_that_cannot_happen(repo: DuckDBRepo) -> None:
    """In the fixture, Red trips start at Clark/Lake (nobody gets off there) and the only bus
    trip is a single stop (nobody gets on or off), so no transfer is possible."""
    assert load_hub_network(repo, CFG).pairs == ()
