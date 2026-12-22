"""Direction of rail service relative to the Loop."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from transit.hubs.direction import LoopDirection, classify_loop_direction, load_loop_directions
from transit.hubs.geo import Projector
from transit.hubs.stops import RouteDirection
from transit.ingest.gtfs import ingest_feed
from transit.settings import load_model_config
from transit.storage.duckdb_repo import DuckDBRepo
from transit.storage.repo import RailStepRow, ServiceWindow

from .test_gtfs_ingest import FEED_DATE, FIXTURE, FIXTURE_WEEK, make_zip

CFG = load_model_config()
LOOP = CFG.reference.loop_point
PROJ = Projector(CFG.reference.projected_crs)
IN, OUT = LoopDirection.INBOUND, LoopDirection.OUTBOUND

# A toy north-side line: stations 2, 1 and 0 km north of the Loop (about 0.009 deg per km).
LATS = [LOOP.lat + 0.018, LOOP.lat + 0.009, LOOP.lat]


def trip_rows(
    lats: list[float], direction: int, trips: int = 3, stop_ids: list[str] | None = None
) -> list[RailStepRow]:
    ids = stop_ids or [f"s{i}" for i in range(len(lats))]
    rows = []
    for i, lat in enumerate(lats):
        prev = lats[i - 1] if i > 0 else None
        nxt = lats[i + 1] if i + 1 < len(lats) else None
        rows.append(
            RailStepRow(
                "cta",
                "X",
                direction,
                ids[i],
                lat,
                LOOP.lon,
                prev,
                LOOP.lon if prev is not None else None,
                nxt,
                LOOP.lon if nxt is not None else None,
                trips,
            )
        )
    return rows


def classify(rows: list[RailStepRow]) -> dict[tuple[str, RouteDirection], frozenset[LoopDirection]]:
    return classify_loop_direction(rows, PROJ, LOOP.lon, LOOP.lat)


def test_train_toward_the_loop_is_inbound_and_away_is_outbound() -> None:
    ids = ["far", "mid", "loop"]
    result = classify(
        trip_rows(LATS, 0, stop_ids=ids) + trip_rows(LATS[::-1], 1, stop_ids=ids[::-1])
    )
    x0, x1 = RouteDirection("cta", "X", 0), RouteDirection("cta", "X", 1)
    assert result[("cta:far", x0)] == {IN}
    assert result[("cta:mid", x0)] == {IN}
    assert result[("cta:loop", x0)] == {IN}  # last stop: judged by the step that arrived there
    assert result[("cta:mid", x1)] == {OUT}
    assert result[("cta:far", x1)] == {OUT}


def test_direction_id_is_not_trusted() -> None:
    """The same direction_id may mean inbound on one route and outbound on another."""
    result = classify(trip_rows(LATS[::-1], 0, stop_ids=["loop", "mid", "far"]))
    assert result[("cta:mid", RouteDirection("cta", "X", 0))] == {OUT}


def test_loop_line_trip_runs_both_ways_under_one_direction_id() -> None:
    """CTA Loop lines: one trip goes out to the Loop and back, passing 'mid' twice."""
    there_and_back = [LATS[0], LATS[1], LATS[2], LATS[1], LATS[0]]
    rows = trip_rows(there_and_back, 1, stop_ids=["far", "mid", "loop", "mid", "far"])
    assert classify(rows)[("cta:mid", RouteDirection("cta", "X", 1))] == {IN, OUT}


def test_single_stop_trip_gets_no_label() -> None:
    row = RailStepRow("cta", "X", 0, "s", LATS[0], LOOP.lon, None, None, None, None, 1)
    assert classify([row]) == {}


@pytest.fixture
def repo(tmp_path: Path) -> Iterator[DuckDBRepo]:
    with DuckDBRepo(":memory:") as r:
        ingest_feed(r, "cta", make_zip(tmp_path / "f.zip", FIXTURE), FEED_DATE)
        yield r


def test_rail_steps_from_the_repo(repo: DuckDBRepo) -> None:
    rows = repo.rail_steps({1, 2}, FIXTURE_WEEK)
    assert {r.stop_key for r in rows} == {"40380", "30375"}  # platform 30374 -> its station
    assert {r.route_id for r in rows} == {"Red"}  # bus route 22 is not rail
    assert sum(r.trips for r in rows) == 4
    assert repo.rail_steps(set(), FIXTURE_WEEK) == []
    saturday = ServiceWindow(date(2026, 12, 19), date(2026, 12, 19))  # no Red trips run
    assert repo.rail_steps({1, 2}, saturday) == []


def test_load_loop_directions_on_the_fixture(repo: DuckDBRepo) -> None:
    """Fixture Red Line trips run from Clark/Lake (the reference point) away from it."""
    result = load_loop_directions(repo, CFG, FIXTURE_WEEK)
    red = RouteDirection("cta", "Red", 1)
    assert result == {("cta:40380", red): {OUT}, ("cta:30375", red): {OUT}}
