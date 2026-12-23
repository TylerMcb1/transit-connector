"""Stops as the hub builder sees them: merging platforms into stations, rail vs bus."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from transit.hubs.geo import Projector
from transit.hubs.stops import (
    RAIL_ROUTE_TYPES,
    HubStop,
    RouteDirection,
    build_hub_stops,
    load_hub_stops,
)
from transit.ingest.gtfs import ingest_feed
from transit.settings import load_model_config
from transit.storage.duckdb_repo import DuckDBRepo
from transit.storage.repo import ServiceWindow, StopServiceRow

from .test_gtfs_ingest import FEED_DATE, FIXTURE, FIXTURE_WEEK, make_zip

CRS = load_model_config().reference.projected_crs


def row(stop_id: str, route: str, direction: int | None = 0, **kw: Any) -> StopServiceRow:
    base: dict[str, Any] = {
        "agency_key": "cta",
        "stop_id": stop_id,
        "stop_name": f"Stop {stop_id}",
        "lat": 41.8857,
        "lon": -87.6309,
        "parent_id": None,
        "parent_name": None,
        "parent_lat": None,
        "parent_lon": None,
        "route_id": route,
        "direction_id": direction,
        "route_type": 3,
        "departures": 10,
        "alight_events": 10,
        "board_events": 10,
    }
    return StopServiceRow(**{**base, **kw})


def build(rows: list[StopServiceRow]) -> list[HubStop]:
    return build_hub_stops(rows, Projector(CRS))


def test_platforms_merge_into_one_station_with_the_union_of_service() -> None:
    station: dict[str, Any] = {
        "parent_id": "40380",
        "parent_name": "Clark/Lake",
        "parent_lat": 41.885737,
        "parent_lon": -87.630886,
        "route_type": 1,
    }
    stops = build(
        [
            row("30074", "Green", 0, lat=41.8858, lon=-87.6309, **station),
            row("30075", "Green", 1, lat=41.8857, lon=-87.6308, **station),
            row("30374", "Blue", 0, **station),
        ]
    )
    assert len(stops) == 1
    s = stops[0]
    assert (s.key, s.name, s.is_rail) == ("cta:40380", "Clark/Lake", True)
    assert (s.lat, s.lon) == (41.885737, -87.630886)  # the station's own position
    assert s.services == {
        RouteDirection("cta", "Green", 0),
        RouteDirection("cta", "Green", 1),
        RouteDirection("cta", "Blue", 0),
    }
    assert s.routes == {("cta", "Green"), ("cta", "Blue")}


def test_bus_bay_filed_under_a_station_stays_a_separate_stop() -> None:
    """CTA files some bus bays (e.g., Jefferson Park Transit Center) under the rail station."""
    station: dict[str, Any] = {
        "parent_id": "41280",
        "parent_name": "Jefferson Park Transit Center",
        "parent_lat": 41.9703,
        "parent_lon": -87.7613,
    }
    stops = build(
        [
            row("30247", "Blue", 0, route_type=1, **station),
            row("bay1", "81", 0, lat=41.9705, lon=-87.7610, stop_name="JPTC Bay 1", **station),
        ]
    )
    by_key = {s.key: s for s in stops}
    assert set(by_key) == {"cta:41280", "cta:bay1"}
    assert by_key["cta:41280"].routes == {("cta", "Blue")}
    assert by_key["cta:41280"].is_rail
    bay = by_key["cta:bay1"]
    assert (bay.name, bay.lat, bay.lon, bay.is_rail) == ("JPTC Bay 1", 41.9705, -87.7610, False)


def test_a_route_direction_that_only_starts_or_ends_here_cannot_be_boarded_or_left() -> None:
    stops = build(
        [
            row("term", "50", 0, alight_events=8, board_events=0),  # every 50/0 trip ends here
            row("term", "50", 1, alight_events=0, board_events=8),  # every 50/1 trip starts here
            row("term", "35", 1),
        ]
    )
    (s,) = stops
    n, s0, e = (
        RouteDirection("cta", "50", 1),
        RouteDirection("cta", "50", 0),
        RouteDirection("cta", "35", 1),
    )
    assert s.no_boarding == {s0} and s.no_alighting == {n}
    assert s.can_alight(s0) and not s.can_board(s0)
    assert s.can_board(n) and not s.can_alight(n)
    assert s.can_alight(e) and s.can_board(e)
    assert not s.can_board(RouteDirection("cta", "22", 0))  # not served here at all


def test_a_station_can_be_left_if_any_of_its_platforms_allows_it() -> None:
    station: dict[str, Any] = {"parent_id": "P", "parent_name": "Station", "route_type": 1}
    (s,) = build(
        [
            row("p1", "Red", 0, alight_events=0, board_events=5, **station),
            row("p2", "Red", 0, alight_events=5, board_events=0, **station),
        ]
    )
    assert s.no_alighting == set() and s.no_boarding == set()


def test_station_without_coordinates_uses_the_platform_average() -> None:
    parent: dict[str, Any] = {"parent_id": "P", "parent_name": "Station", "route_type": 2}
    stops = build(
        [
            row("a", "UP-N", lat=41.0, lon=-87.0, **parent),
            row("b", "UP-N", lat=42.0, lon=-88.0, **parent),
        ]
    )
    assert (stops[0].lat, stops[0].lon) == (41.5, -87.5)


def test_bus_stops_stay_separate_and_are_not_rail() -> None:
    stops = build([row("1801", "22", 0), row("1802", "22", 1), row("1801", "36", 0)])
    assert [s.key for s in stops] == ["cta:1801", "cta:1802"]
    assert not any(s.is_rail for s in stops)
    assert stops[0].routes == {("cta", "22"), ("cta", "36")}


def test_same_stop_id_in_two_agencies_stays_two_stops() -> None:
    stops = build([row("100", "22"), row("100", "R1", agency_key="pace")])
    assert [s.key for s in stops] == ["cta:100", "pace:100"]


def test_blank_direction_is_kept_as_none() -> None:
    (s,) = build([row("1", "X", None)])
    assert s.services == {RouteDirection("cta", "X", None)}


def test_projected_position_is_in_metres() -> None:
    (s,) = build([row("1", "X")])
    assert 400_000 < s.x < 500_000 and 4_600_000 < s.y < 4_700_000  # Chicago in UTM 16N


def test_rail_means_metro_or_commuter_rail() -> None:
    assert {1, 2} == RAIL_ROUTE_TYPES


@pytest.fixture
def repo(tmp_path: Path) -> Iterator[DuckDBRepo]:
    with DuckDBRepo(":memory:") as r:
        ingest_feed(r, "cta", make_zip(tmp_path / "f.zip", FIXTURE), FEED_DATE)
        yield r


def test_loads_stops_from_the_repo(repo: DuckDBRepo) -> None:
    stops = {s.key: s for s in load_hub_stops(repo, CRS, FIXTURE_WEEK)}
    # Clark/Lake platform 30374 is merged into its station; the station itself has no trips.
    assert set(stops) == {"cta:40380", "cta:30375", "cta:1801"}
    assert stops["cta:40380"].name == "Clark/Lake"
    assert stops["cta:40380"].is_rail and stops["cta:30375"].is_rail
    assert not stops["cta:1801"].is_rail
    assert stops["cta:40380"].services == {RouteDirection("cta", "Red", 1)}
    assert stops["cta:1801"].services == {RouteDirection("cta", "22", 0)}


def test_alight_and_board_events_come_from_position_in_the_trip(repo: DuckDBRepo) -> None:
    """Fixture Red trips start at Clark/Lake and end at Lake; the one bus trip has a single stop.
    Both Red trips run on the week's 5 weekdays, so each counts 5 times."""
    rows = {(r.stop_id, r.route_id): r for r in repo.stop_service(FIXTURE_WEEK)}
    assert (rows["30374", "Red"].alight_events, rows["30374", "Red"].board_events) == (0, 10)
    assert (rows["30375", "Red"].alight_events, rows["30375", "Red"].board_events) == (10, 0)
    assert (rows["1801", "22"].alight_events, rows["1801", "22"].board_events) == (0, 0)


def test_stops_nobody_serves_are_left_out(repo: DuckDBRepo) -> None:
    keys = {r.stop_id for r in repo.stop_service(FIXTURE_WEEK)}
    assert keys == {"30374", "30375", "1801"}  # not the type-1 station row on its own


def test_stop_service_counts_only_trips_running_in_the_window(repo: DuckDBRepo) -> None:
    """Fixture calendar: WK (Red) runs Mon-Fri to Dec 31 except Thanksgiving (removed); SA (bus 22)
    runs Saturdays to Dec 26, plus an added Saturday, Jan 2 2027."""

    def served(start: date, end: date) -> dict[tuple[str, str], int]:
        rows = repo.stop_service(ServiceWindow(start, end))
        return {(r.stop_id, r.route_id): r.departures for r in rows}

    assert served(date(2026, 12, 19), date(2026, 12, 19)) == {("1801", "22"): 1}  # Saturday
    assert served(date(2026, 12, 14), date(2026, 12, 18)) == {
        ("30374", "Red"): 10,  # 2 trips x 5 weekdays
        ("30375", "Red"): 10,
    }
    assert served(date(2026, 11, 26), date(2026, 11, 26)) == {}  # Thanksgiving, removed
    assert served(date(2027, 1, 2), date(2027, 1, 2)) == {("1801", "22"): 1}  # added date
    assert served(date(2027, 1, 4), date(2027, 1, 8)) == {}  # after the calendar ends
