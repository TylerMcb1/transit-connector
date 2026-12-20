"""Hub clustering rules, on small synthetic networks (positions given directly in metres)."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from transit.hubs.clustering import Hub, build_hubs
from transit.hubs.stops import HubStop, RouteDirection
from transit.settings import Hubs, load_model_config

HUBS: Hubs = load_model_config().hubs  # 200 m radius


def stop(
    key: str,
    x: float,
    y: float = 0.0,
    *,
    rail: bool = False,
    departures: int = 10,
    routes: tuple[tuple[str, int], ...] = (),
    agency: str = "cta",
) -> HubStop:
    return HubStop(
        key=f"{agency}:{key}",
        agency_key=agency,
        name=key,
        lat=0.0,
        lon=0.0,
        x=x,
        y=y,
        services=frozenset(RouteDirection(agency, r, d) for r, d in routes or ((key, 0),)),
        is_rail=rail,
        departures=departures,
    )


def hub_of(hubs: list[Hub], key: str) -> Hub:
    return next(h for h in hubs if any(m.stop.key == key for m in h.members))


def keys(hub: Hub) -> list[str]:
    return [m.stop.key for m in hub.members]


def test_rail_station_seeds_even_when_a_bus_stop_is_busier() -> None:
    hubs = build_hubs([stop("bus", 50, departures=999), stop("rail", 0, rail=True)], HUBS)
    assert [h.hub_id for h in hubs] == ["cta:rail"]
    assert keys(hubs[0]) == ["cta:rail", "cta:bus"]


def test_stop_joins_the_nearest_seed() -> None:
    """180 m from A and 120 m from B: both in range, B is nearer."""
    hubs = build_hubs([stop("A", 0, rail=True), stop("B", 300, rail=True), stop("s", 180)], HUBS)
    assert hub_of(hubs, "cta:s").hub_id == "cta:B"


def test_radius_is_measured_from_the_seed_so_hubs_do_not_chain() -> None:
    hubs = build_hubs(
        [stop("seed", 0, rail=True), stop("b1", 150), stop("b2", 300), stop("b3", 450)], HUBS
    )
    assert keys(hub_of(hubs, "cta:seed")) == ["cta:seed", "cta:b1"]
    assert hub_of(hubs, "cta:b2").hub_id != "cta:seed"


def test_radius_is_inclusive_at_exactly_200_m() -> None:
    hubs = build_hubs([stop("seed", 0, rail=True), stop("edge", 200)], HUBS)
    assert len(hubs) == 1


def test_one_stop_per_route_direction_closer_stop_wins() -> None:
    near = stop("near", 50, routes=(("22", 0),))
    far = stop("far", 150, routes=(("22", 0), ("36", 0)))
    hubs = build_hubs([stop("rail", 0, rail=True), far, near], HUBS)
    assert keys(hub_of(hubs, "cta:rail")) == ["cta:rail", "cta:near"]
    assert hub_of(hubs, "cta:far").hub_id == "cta:far"  # rejected, so it seeds its own hub


def test_opposite_directions_of_a_route_share_a_hub() -> None:
    north = stop("n", 40, routes=(("22", 0),))
    south = stop("s", 60, routes=(("22", 1),))
    hubs = build_hubs([stop("rail", 0, rail=True), north, south], HUBS)
    assert keys(hubs[0]) == ["cta:rail", "cta:n", "cta:s"]


def test_rejected_stop_tries_its_next_nearest_seed() -> None:
    a, b = stop("A", 0, rail=True), stop("B", 350, rail=True)
    taker = stop("t", 100, routes=(("22", 0),))
    loser = stop("l", 180, routes=(("22", 0),))  # nearer A, but A already has 22/0
    hubs = build_hubs([a, b, taker, loser], HUBS)
    assert hub_of(hubs, "cta:l").hub_id == "cta:B"


def test_rail_station_with_most_rail_stations_in_range_seeds() -> None:
    """Monroe (Red) has Monroe (Blue) and Adams/Wabash in range; each of those has only Red."""
    adams = stop("adams", 0, rail=True, departures=3769, routes=(("Brn", 1),))
    red = stop("red", 195, rail=True, departures=2176, routes=(("Red", 0),))
    blue = stop("blue", 335, rail=True, departures=2006, routes=(("Blue", 0),))
    hubs = build_hubs([adams, red, blue], HUBS)
    assert len(hubs) == 1
    assert keys(hubs[0]) == ["cta:red", "cta:blue", "cta:adams"]


def test_rail_tie_goes_to_more_bus_stops_in_range() -> None:
    """One rail neighbor each; only "q" has bus stops in range, so it seeds though quieter."""
    q = stop("q", 0, rail=True, departures=10, routes=(("Org", 1),))
    busy = stop("busy", 150, rail=True, departures=500, routes=(("Red", 0),))
    buses = [stop("b1", -100, routes=(("35", 0),)), stop("b2", -150, routes=(("50", 0),))]
    hubs = build_hubs([busy, q, *buses], HUBS)
    assert hub_of(hubs, "cta:busy").hub_id == "cta:q"


def test_rail_tie_on_both_counts_goes_to_the_busier_station() -> None:
    cta = stop("davis", 0, rail=True, departures=500, routes=(("P", 1),))
    metra = stop("EVANSTON", 105, rail=True, departures=60, routes=(("UP-N", 0),), agency="metra")
    hubs = build_hubs([metra, cta], HUBS)
    assert len(hubs) == 1
    assert hubs[0].hub_id == "cta:davis" and hubs[0].is_cross_agency


def test_bus_only_hubs_seed_busiest_first() -> None:
    hubs = build_hubs([stop("quiet", 0, departures=5), stop("busy", 150, departures=50)], HUBS)
    assert [h.hub_id for h in hubs] == ["cta:busy"]
    assert keys(hubs[0]) == ["cta:busy", "cta:quiet"]


def test_hub_properties() -> None:
    hubs = build_hubs(
        [stop("rail", 0, rail=True), stop("p", 50, agency="pace", routes=(("390", 0),))], HUBS
    )
    h = hubs[0]
    assert (h.name, h.has_rail, h.is_cross_agency) == ("rail", True, True)
    assert h.agencies == {"cta", "pace"}
    assert RouteDirection("pace", "390", 0) in h.services


points = st.lists(
    st.tuples(
        st.floats(0, 2000),
        st.floats(0, 2000),
        st.booleans(),
        st.integers(1, 100),
        st.sampled_from(["1", "2", "3"]),
        st.integers(0, 1),
    ),
    max_size=60,
)


@settings(max_examples=60, deadline=None)
@given(points)
def test_rules_hold_on_random_networks(
    pts: list[tuple[float, float, bool, int, str, int]],
) -> None:
    stops = [
        stop(str(i), x, y, rail=rail, departures=dep, routes=((r, d),))
        for i, (x, y, rail, dep, r, d) in enumerate(pts)
    ]
    hubs = build_hubs(stops, HUBS)
    members = [m.stop.key for h in hubs for m in h.members]
    assert sorted(members) == sorted(s.key for s in stops)  # every stop in exactly one hub
    for h in hubs:
        assert h.members[0].distance_m == 0
        assert all(m.distance_m <= HUBS.hub_radius_m for m in h.members)
        services = [rd for m in h.members for rd in m.stop.services]
        assert len(services) == len(set(services))  # one stop per route-direction
