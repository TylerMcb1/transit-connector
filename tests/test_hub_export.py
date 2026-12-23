"""Storing a hub network, exporting it as GeoJSON, recording rows for CI, and the command line."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import duckdb
import pytest

from transit.hubs.cli import main
from transit.hubs.clustering import HubKind
from transit.hubs.export import hub_geojson, hub_tables, write_geojson
from transit.hubs.network import HubNetwork, build_hub_network, load_hub_network
from transit.hubs.recording import read_spot_check_rows, record_spot_check_rows
from transit.hubs.spot_check import Place, SpotChecks
from transit.hubs.stops import RAIL_ROUTE_TYPES
from transit.ingest.gtfs import ingest_feed
from transit.settings import load_model_config
from transit.storage.duckdb_repo import DuckDBRepo

from .test_gtfs_ingest import FEED_DATE, FIXTURE, FIXTURE_WEEK, make_zip

CFG = load_model_config()
RECORDED = Path(__file__).parent / "fixtures" / "hub_spot_check"


@pytest.fixture(scope="module")
def network() -> HubNetwork:
    stop_rows, rail_rows, window = read_spot_check_rows(RECORDED)
    return build_hub_network(stop_rows, rail_rows, CFG, window)


@pytest.fixture
def mini_db(tmp_path: Path) -> Path:
    """A DuckDB file holding the hand-written CTA fixture feed."""
    path = tmp_path / "transit.duckdb"
    with DuckDBRepo(path) as repo:
        ingest_feed(repo, "cta", make_zip(tmp_path / "f.zip", FIXTURE), FEED_DATE)
    return path


@pytest.fixture
def repo() -> Iterator[DuckDBRepo]:
    with DuckDBRepo(":memory:") as r:
        yield r


def test_hub_tables_hold_every_hub_member_and_pair(network: HubNetwork) -> None:
    tables = hub_tables(network)
    assert [h.hub_id for h in tables.hubs] == [h.hub_id for h in network.hubs]
    assert len(tables.members) == sum(len(h.members) for h in network.hubs)
    assert len(tables.services) == sum(len(m.services) for h in network.hubs for m in h.members)
    assert len(tables.pairs) == len(network.pairs)
    assert sum(h.route_pairs for h in tables.hubs) == len(network.pairs)


def test_replace_hubs_stores_a_build_and_replaces_the_last_one(
    repo: DuckDBRepo, network: HubNetwork
) -> None:
    tables = hub_tables(network)
    repo.replace_hubs(replace(tables, pairs=tables.pairs[:10]))
    repo.replace_hubs(tables)
    assert repo.hub_table_counts() == {
        "hub_builds": 1,
        "hubs": len(tables.hubs),
        "hub_members": len(tables.members),
        "hub_member_services": len(tables.services),
        "route_pairs": len(tables.pairs),
    }
    assert repo.con.execute("SELECT window_start, window_end FROM hub_builds").fetchall() == [
        (network.window.start, network.window.end)
    ]
    row = repo.con.execute(
        "SELECT kind, agencies, has_rail FROM hubs WHERE hub_id = 'metra:JEFFERSONP'"
    ).fetchall()
    assert row == [("transfer", ["cta", "metra", "pace"], True)]

    # Loop directions round-trip as lists. Each Blue Line direction runs one way at Jefferson
    # Park; the Orange Line runs every trip under one direction, so at Midway it runs both ways
    # (trains arrive outbound and leave inbound). A bus end has none.
    def loops(hub_id: str, route: str) -> list[tuple[int, list[str]]]:
        return repo.con.execute(
            """SELECT DISTINCT from_direction, from_loop FROM route_pairs
               WHERE hub_id = $hub AND from_route = $route ORDER BY ALL""",
            {"hub": hub_id, "route": route},
        ).fetchall()

    assert loops("metra:JEFFERSONP", "Blue") == [(0, ["inbound"]), (1, ["outbound"])]
    assert loops("cta:40930", "Org") == [(1, ["inbound", "outbound"])]
    assert repo.con.execute(
        "SELECT count(*) FROM route_pairs WHERE from_agency = 'pace' AND len(from_loop) > 0"
    ).fetchall() == [(0,)]


def test_a_failed_replace_keeps_the_stored_build(repo: DuckDBRepo, network: HubNetwork) -> None:
    tables = hub_tables(network)
    repo.replace_hubs(tables)
    duplicate = replace(tables, hubs=[*tables.hubs, tables.hubs[0]])
    with pytest.raises(duckdb.ConstraintException):
        repo.replace_hubs(duplicate)
    assert repo.hub_table_counts()["hubs"] == len(tables.hubs)


def test_geojson_has_one_point_per_hub_in_lon_lat_order(
    network: HubNetwork, tmp_path: Path
) -> None:
    path = tmp_path / "hubs.geojson"
    write_geojson(hub_geojson(network), path)
    collection = json.loads(path.read_text(encoding="utf-8"))
    assert collection["type"] == "FeatureCollection"
    assert collection["properties"]["service_window"] == ["2027-01-04", "2027-01-10"]
    features = collection["features"]
    assert [f["id"] for f in features] == [h.hub_id for h in network.hubs]
    for f in features:
        lon, lat = f["geometry"]["coordinates"]
        assert -88.5 < lon < -87.3 and 41.6 < lat < 42.2  # Chicagoland, longitude first
    davis = next(f for f in features if f["id"] == "metra:EVANSTON")["properties"]
    assert davis["kind"] == "transfer" and davis["cross_agency"]
    assert {"cta:P", "metra:UP-N"} <= set(davis["lines"])
    assert davis["members"][0]["stop_key"] == "metra:EVANSTON"
    assert davis["members"][0]["distance_m"] == 0


def test_geojson_for_chosen_hubs_can_include_their_stops(network: HubNetwork) -> None:
    hub = network.hubs_by_id["cta:40930"]
    station = network.hubs_by_id["station:cta:40380"]
    features = hub_geojson(network, [hub.hub_id, station.hub_id], include_stops=True)["features"]
    kinds = [(f["properties"]["feature"], f["properties"]["hub_id"]) for f in features]
    # The in-station hub gets no stop points: its one stop is the hub's own point.
    assert kinds == [
        ("hub", "cta:40930"),
        *[("stop", "cta:40930")] * len(hub.members),
        ("hub", "station:cta:40380"),
    ]
    seed = features[1]["properties"]
    assert seed["seed"] and seed["marker-color"] == "#c0392b"
    assert station.kind is HubKind.IN_STATION


def test_recorded_rows_read_back_unchanged(tmp_path: Path, mini_db: Path) -> None:
    checks = SpotChecks(places=(Place(name="Clark/Lake", station="cta:40380"),))
    with DuckDBRepo(mini_db) as repo:
        counts = record_spot_check_rows(
            repo,
            checks,
            FIXTURE_WEEK,
            CFG.reference.projected_crs,
            tmp_path / "rec",
            radius_m=500,
            recorded_on=FEED_DATE,
        )
        stop_rows = repo.stop_service(FIXTURE_WEEK)
        rail_rows = repo.rail_steps(RAIL_ROUTE_TYPES, FIXTURE_WEEK)
    assert counts == {"stop_service.csv": len(stop_rows), "rail_steps.csv": len(rail_rows)}
    assert read_spot_check_rows(tmp_path / "rec") == (stop_rows, rail_rows, FIXTURE_WEEK)


def test_recording_keeps_only_stops_near_the_places(tmp_path: Path, mini_db: Path) -> None:
    """Lake (Red Line) is about 280 m from Clark/Lake; a 100 m radius leaves it out."""
    checks = SpotChecks(places=(Place(name="Clark/Lake", station="cta:40380"),))
    with DuckDBRepo(mini_db) as repo:
        record_spot_check_rows(
            repo,
            checks,
            FIXTURE_WEEK,
            CFG.reference.projected_crs,
            tmp_path / "rec",
            radius_m=100,
            recorded_on=FEED_DATE,
        )
    stop_rows, _, _ = read_spot_check_rows(tmp_path / "rec")
    assert {r.stop_id for r in stop_rows} == {"30374", "1801"}


def test_build_command_stores_hubs_and_writes_geojson(
    mini_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "hubs.geojson"
    assert main(["build", "--db", str(mini_db), "--geojson", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "service window: 2026-12-14 to 2026-12-20 (7 days)" in printed
    assert "route pairs: 0" in printed
    with DuckDBRepo(mini_db) as repo:
        expected = len(load_hub_network(repo, CFG).hubs)
        assert repo.hub_table_counts()["hubs"] == expected
    assert len(json.loads(out.read_text(encoding="utf-8"))["features"]) == expected


def test_spot_check_command_fails_when_a_place_fails(
    mini_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    checks = tmp_path / "checks.yaml"
    checks.write_text(
        "places:\n"
        "  - {name: Clark/Lake, station: cta:40380, lines: ['cta:Red']}\n"
        "  - {name: Union Station, station: metra:CUS}\n",
        encoding="utf-8",
    )
    out = tmp_path / "spot.geojson"
    code = main(
        ["spot-check", "--db", str(mini_db), "--checks", str(checks), "--geojson", str(out)]
    )
    printed = capsys.readouterr().out
    assert code == 1
    assert "PASS  Clark/Lake" in printed and "FAIL  Union Station" in printed
    assert "1 of 2 spot checks passed" in printed
    assert [f["id"] for f in json.loads(out.read_text(encoding="utf-8"))["features"]] == [
        "cta:40380",
        "cta:40380|cta:40380",
    ]


def test_commands_need_a_database(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="no database"):
        main(["build", "--db", str(tmp_path / "missing.duckdb")])
