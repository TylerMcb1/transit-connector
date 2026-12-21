"""Hub clustering rules, on small synthetic networks (positions given directly in metres)."""

from __future__ import annotations

from collections import Counter

from hypothesis import given, settings
from hypothesis import strategies as st

from transit.hubs.clustering import (
    Hub,
    HubKind,
    HubMember,
    build_station_hubs,
    build_transfer_hubs,
    counted_pairs,
)
from transit.hubs.stops import HubStop, RouteDirection
from transit.settings import Hubs, load_model_config

HUBS: Hubs = load_model_config().hubs  # 400 m around rail seeds, 200 m around bus seeds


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


def hub_by_id(hubs: list[Hub], hub_id: str) -> Hub:
    return next(h for h in hubs if h.hub_id == hub_id)


def member(hub: Hub, key: str) -> HubMember:
    return next(m for m in hub.members if m.stop.key == key)


def rd(route: str, direction: int) -> RouteDirection:
    return RouteDirection("cta", route, direction)


def test_rail_station_seeds_even_when_a_bus_stop_is_busier() -> None:
    hubs = build_transfer_hubs([stop("bus", 50, departures=999), stop("rail", 0, rail=True)], HUBS)
    assert [h.hub_id for h in hubs] == ["cta:rail"]
    assert keys(hubs[0]) == ["cta:rail", "cta:bus"]


def test_stop_joins_the_nearest_seed() -> None:
    """350 m from A and 250 m from B: both in range, B is nearer."""
    hubs = build_transfer_hubs(
        [stop("A", 0, rail=True), stop("B", 600, rail=True), stop("s", 350)], HUBS
    )
    assert hub_of(hubs, "cta:s").hub_id == "cta:B"


def test_radius_is_measured_from_the_seed_so_hubs_do_not_chain() -> None:
    hubs = build_transfer_hubs([stop("seed", 0, rail=True), stop("b1", 350), stop("b2", 700)], HUBS)
    assert keys(hub_of(hubs, "cta:seed")) == ["cta:seed", "cta:b1"]
    assert hub_of(hubs, "cta:b2").hub_id != "cta:seed"


def test_rail_hub_reaches_400_m_inclusive() -> None:
    assert len(build_transfer_hubs([stop("seed", 0, rail=True), stop("edge", 400)], HUBS)) == 1
    assert len(build_transfer_hubs([stop("seed", 0, rail=True), stop("out", 400.01)], HUBS)) == 2


def test_bus_hub_reaches_200_m_inclusive() -> None:
    assert len(build_transfer_hubs([stop("seed", 0, departures=50), stop("edge", 200)], HUBS)) == 1
    assert len(build_transfer_hubs([stop("seed", 0, departures=50), stop("out", 250)], HUBS)) == 2


def test_rail_stations_400_m_apart_share_a_hub() -> None:
    a = stop("A", 0, rail=True, departures=50, routes=(("Red", 0),))
    b = stop("B", 390, rail=True, routes=(("Blue", 0),))
    assert len(build_transfer_hubs([a, b], HUBS)) == 1


def test_one_stop_per_route_direction_closer_stop_wins() -> None:
    near = stop("near", 50, routes=(("22", 0),))
    far = stop("far", 150, routes=(("22", 0),))
    hubs = build_transfer_hubs([stop("rail", 0, rail=True), far, near], HUBS)
    assert keys(hub_of(hubs, "cta:rail")) == ["cta:rail", "cta:near"]
    assert hub_of(hubs, "cta:far").hub_id == "cta:far"  # rejected, so it seeds its own hub


def test_a_stop_splits_by_line_when_only_some_of_its_lines_clash() -> None:
    near = stop("near", 50, routes=(("22", 0),))
    far = stop("far", 150, routes=(("22", 0), ("36", 0)))
    hubs = build_transfer_hubs([stop("rail", 0, rail=True), far, near], HUBS)
    rail_hub = hub_by_id(hubs, "cta:rail")
    assert keys(rail_hub) == ["cta:rail", "cta:near", "cta:far"]
    assert member(rail_hub, "cta:far").services == {rd("36", 0)}  # 36 joins; 22 is taken
    assert hub_by_id(hubs, "cta:far").services == {rd("22", 0)}  # leftover line seeds a hub


def test_both_directions_of_a_line_at_a_stop_stay_together() -> None:
    """A terminal bay serves 50 both ways; the hub already has 50/0, so the whole line moves."""
    arrivals = stop("arr", 10, routes=(("50", 0),))
    bay = stop("bay", 70, routes=(("50", 0), ("50", 1), ("35", 1)))
    hubs = build_transfer_hubs([stop("rail", 0, rail=True), arrivals, bay], HUBS)
    assert member(hub_by_id(hubs, "cta:rail"), "cta:bay").services == {rd("35", 1)}
    assert hub_by_id(hubs, "cta:bay").services == {rd("50", 0), rd("50", 1)}


def test_green_line_at_adams_wabash_joins_jackson_without_the_rest_of_the_station() -> None:
    """Library already brings the shared Loop lines, so only Green joins from Adams/Wabash."""
    loop = (("Brn", 0), ("Org", 1), ("P", 1), ("Pink", 1))
    jackson_blue = stop("jb", 0, rail=True, routes=(("Blue", 0), ("Blue", 1)))
    jackson_red = stop("jr", 141, rail=True, routes=(("Red", 0), ("Red", 1)))
    library = stop("lib", 173, rail=True, routes=loop)
    adams = stop("aw", 308, rail=True, routes=(*loop, ("G", 0), ("G", 1)))
    van_buren = stop("vb", 685, rail=True, routes=(("ME", 0), ("ME", 1)), agency="metra")
    hubs = build_transfer_hubs([jackson_blue, jackson_red, library, adams, van_buren], HUBS)
    jackson = hub_by_id(hubs, "cta:jb")
    assert keys(jackson) == ["cta:jb", "cta:jr", "cta:lib", "cta:aw"]
    assert member(jackson, "cta:aw").services == {rd("G", 0), rd("G", 1)}
    assert member(hub_by_id(hubs, "metra:vb"), "cta:aw").services == {
        RouteDirection("cta", r, d) for r, d in loop
    }


def test_opposite_directions_of_a_route_share_a_hub() -> None:
    north = stop("n", 40, routes=(("22", 0),))
    south = stop("s", 60, routes=(("22", 1),))
    hubs = build_transfer_hubs([stop("rail", 0, rail=True), north, south], HUBS)
    assert keys(hubs[0]) == ["cta:rail", "cta:n", "cta:s"]


def test_rejected_stop_tries_its_next_nearest_seed() -> None:
    a, b = stop("A", 0, rail=True), stop("B", 700, rail=True)
    taker = stop("t", 100, routes=(("22", 0),))
    loser = stop("l", 340, routes=(("22", 0),))  # nearer A, but A already has 22/0
    hubs = build_transfer_hubs([a, b, taker, loser], HUBS)
    assert hub_of(hubs, "cta:l").hub_id == "cta:B"


def test_rail_station_with_most_rail_line_stops_in_range_seeds() -> None:
    """Monroe-like: the middle station has both others in range; each end has only the middle."""
    adams = stop(
        "adams",
        0,
        rail=True,
        departures=3769,
        routes=tuple((r, 1) for r in ["Brn", "G", "Org", "P", "Pink"]),
    )
    red = stop("red", 390, rail=True, departures=2176, routes=(("Red", 0),))
    blue = stop("blue", 780, rail=True, departures=2006, routes=(("Blue", 0),))
    hubs = build_transfer_hubs([adams, red, blue], HUBS)
    assert len(hubs) == 1
    assert keys(hubs[0]) == ["cta:red", "cta:adams", "cta:blue"]


def test_rail_rank_counts_lines_not_stations() -> None:
    """c1 sees 4 rail line stops at 2 stations; c2 sees 3 at 3 stations. Lines decide: c1 seeds."""
    s3 = stop("s3", -350, rail=True, routes=(("A", 0), ("B", 0), ("C", 0)))
    c1 = stop("c1", 0, rail=True, departures=10, routes=(("D", 0),))
    c2 = stop("c2", 350, rail=True, departures=500, routes=(("E", 0),))
    t1 = stop("t1", 700, rail=True, routes=(("F", 0),))
    t2 = stop("t2", 700, 100, rail=True, routes=(("G", 0),))
    hubs = build_transfer_hubs([s3, c1, c2, t1, t2], HUBS)
    assert hub_of(hubs, "cta:c2").hub_id == "cta:c1"


def test_rail_tie_goes_to_more_bus_line_stops_in_range() -> None:
    """Equal rail line stops. q sees one bus stop with 3 routes, busy sees 2 stops with 1 each."""
    q = stop("q", 0, rail=True, departures=10, routes=(("Org", 1),))
    busy = stop("busy", 350, rail=True, departures=500, routes=(("Red", 0),))
    b3 = stop("b3", -300, routes=(("35", 0), ("50", 0), ("62", 0)))
    b1, b2 = stop("b1", 700, routes=(("8", 0),)), stop("b2", 700, 100, routes=(("9", 0),))
    hubs = build_transfer_hubs([busy, q, b3, b1, b2], HUBS)
    assert hub_of(hubs, "cta:busy").hub_id == "cta:q"


def test_rail_tie_on_both_counts_goes_to_the_busier_station() -> None:
    cta = stop("davis", 0, rail=True, departures=500, routes=(("P", 1),))
    metra = stop("EVANSTON", 105, rail=True, departures=60, routes=(("UP-N", 0),), agency="metra")
    hubs = build_transfer_hubs([metra, cta], HUBS)
    assert len(hubs) == 1
    assert hubs[0].hub_id == "cta:davis" and hubs[0].is_cross_agency


def test_bus_only_hubs_seed_busiest_first() -> None:
    hubs = build_transfer_hubs(
        [stop("quiet", 0, departures=5), stop("busy", 150, departures=50)], HUBS
    )
    assert [h.hub_id for h in hubs] == ["cta:busy"]
    assert keys(hubs[0]) == ["cta:busy", "cta:quiet"]


def test_hub_properties() -> None:
    hubs = build_transfer_hubs(
        [stop("rail", 0, rail=True), stop("p", 50, agency="pace", routes=(("390", 0),))], HUBS
    )
    h = hubs[0]
    assert (h.name, h.has_rail, h.is_cross_agency) == ("rail", True, True)
    assert h.agencies == {"cta", "pace"}
    assert RouteDirection("pace", "390", 0) in h.services


def test_in_station_hub_holds_every_line_of_a_station_even_when_transfer_hubs_split_it() -> None:
    loop = (("Brn", 0), ("Org", 1), ("P", 1), ("Pink", 1))
    library = stop("lib", 173, rail=True, routes=loop)
    adams = stop("aw", 308, rail=True, routes=(*loop, ("G", 0), ("G", 1)))
    jackson_blue = stop("jb", 0, rail=True, routes=(("Blue", 0), ("Blue", 1)))
    van_buren = stop("vb", 685, rail=True, routes=(("ME", 0),), agency="metra")
    everything = [jackson_blue, library, adams, van_buren]
    assert (
        len(
            {
                h.hub_id
                for h in build_transfer_hubs(everything, HUBS)
                if any(m.stop.key == "cta:aw" for m in h.members)
            }
        )
        == 2
    )  # Adams/Wabash is split across two transfer hubs ...
    station = hub_by_id(build_station_hubs(everything), "station:cta:aw")
    assert station.kind is HubKind.IN_STATION  # ... but whole in its in-station hub
    assert keys(station) == ["cta:aw"] and station.services == adams.services
    assert station.members[0].distance_m == 0


def test_in_station_hubs_only_for_rail_stations_with_two_or_more_lines() -> None:
    hubs = build_station_hubs(
        [
            stop("one_line", 0, rail=True, routes=(("Blue", 0), ("Blue", 1))),
            stop("two_lines", 500, rail=True, routes=(("Red", 0), ("P", 1))),
            stop("bus", 1000, routes=(("22", 0), ("36", 0))),
        ]
    )
    assert [h.hub_id for h in hubs] == ["station:cta:two_lines"]


def test_transfer_and_in_station_hub_ids_never_collide() -> None:
    stops = [stop("x", 0, rail=True, routes=(("Red", 0), ("P", 1)))]
    transfer, station = build_transfer_hubs(stops, HUBS), build_station_hubs(stops)
    assert [h.kind for h in transfer] == [HubKind.TRANSFER]
    assert {h.hub_id for h in transfer}.isdisjoint(h.hub_id for h in station)


def pair_keys(hub: Hub) -> set[tuple[str, str, str, str]]:
    return {(a.stop.key, x.route_id, b.stop.key, y.route_id) for a, x, b, y in counted_pairs(hub)}


def test_same_station_pairs_are_counted_by_the_in_station_hub_only() -> None:
    clark_lake = stop("cl", 0, rail=True, routes=(("Blue", 0), ("Brn", 0)))
    bus = stop("bus", 50, routes=(("22", 0),))
    transfer = build_transfer_hubs([clark_lake, bus], HUBS)
    (station,) = build_station_hubs([clark_lake, bus])
    assert len(transfer) == 1 and keys(transfer[0]) == ["cta:cl", "cta:bus"]  # whole station
    assert pair_keys(transfer[0]) == {
        ("cta:cl", "Blue", "cta:bus", "22"),
        ("cta:cl", "Brn", "cta:bus", "22"),
        ("cta:bus", "22", "cta:cl", "Blue"),
        ("cta:bus", "22", "cta:cl", "Brn"),
    }
    assert pair_keys(station) == {
        ("cta:cl", "Blue", "cta:cl", "Brn"),
        ("cta:cl", "Brn", "cta:cl", "Blue"),
    }


def test_pairs_at_one_bus_stop_stay_in_the_transfer_hub() -> None:
    corner = stop("corner", 0, routes=(("22", 0), ("36", 0)))
    (hub,) = build_transfer_hubs([corner], HUBS)
    assert pair_keys(hub) == {
        ("cta:corner", "22", "cta:corner", "36"),
        ("cta:corner", "36", "cta:corner", "22"),
    }
    assert build_station_hubs([corner]) == []


def test_counted_pairs_never_pair_a_route_with_itself() -> None:
    north = stop("n", 40, routes=(("22", 0),))
    south = stop("s", 60, routes=(("22", 1),))
    (hub,) = build_transfer_hubs([stop("rail", 0, rail=True), north, south], HUBS)
    assert all(x.route_id != y.route_id for _, x, _, y in counted_pairs(hub))


points = st.lists(
    st.tuples(
        st.floats(0, 2000),
        st.floats(0, 2000),
        st.booleans(),
        st.integers(1, 100),
        st.lists(
            st.tuples(st.sampled_from(["1", "2", "3"]), st.integers(0, 1)),
            min_size=1,
            max_size=3,
            unique=True,
        ),
    ),
    max_size=60,
)


@settings(max_examples=60, deadline=None)
@given(points)
def test_rules_hold_on_random_networks(
    pts: list[tuple[float, float, bool, int, list[tuple[str, int]]]],
) -> None:
    stops = [
        stop(str(i), x, y, rail=rail, departures=dep, routes=tuple(routes))
        for i, (x, y, rail, dep, routes) in enumerate(pts)
    ]
    hubs = build_transfer_hubs(stops, HUBS)
    placed = [(m.stop.key, s) for h in hubs for m in h.members for s in m.services]
    expected = [(st_.key, s) for st_ in stops for s in st_.services]
    assert sorted(placed) == sorted(expected)  # every route-direction of every stop, exactly once
    line_hub: dict[tuple[str, str], str] = {}
    for h in hubs:
        assert h.members[0].distance_m == 0
        assert len(keys(h)) == len(set(keys(h)))  # a stop appears at most once per hub
        radius = HUBS.rail_hub_radius_m if h.seed.is_rail else HUBS.bus_hub_radius_m
        assert all(m.distance_m <= radius for m in h.members)
        services = [s for m in h.members for s in m.services]
        assert len(services) == len(set(services))  # one stop per route-direction
        for m in h.members:
            assert m.services and m.services <= m.stop.services
            for s in m.services:  # a line (both directions at one stop) is never split
                assert line_hub.setdefault((m.stop.key, s.route_id), h.hub_id) == h.hub_id
    # Every transfer between two lines of one station is counted exactly once, across all hubs.
    counted = Counter(
        (a.stop.key, x, y)
        for h in hubs + build_station_hubs(stops)
        for a, x, b, y in counted_pairs(h)
        if a.stop.key == b.stop.key and a.stop.is_rail
    )
    for st_ in stops:
        if st_.is_rail:
            for x in st_.services:
                for y in st_.services:
                    if x.route_id != y.route_id:
                        assert counted[(st_.key, x, y)] == 1
