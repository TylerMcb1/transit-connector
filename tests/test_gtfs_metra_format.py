"""Metra's feed layout: spaces after commas, CRLF line endings, no final newline."""

from __future__ import annotations

import zipfile
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from transit.ingest.feeds import FEEDS
from transit.ingest.gtfs import ingest_feed
from transit.storage.duckdb_repo import DuckDBRepo

FIXTURE = Path(__file__).parent / "fixtures" / "gtfs" / "metra_mini"


@pytest.fixture
def repo(tmp_path: Path) -> Iterator[DuckDBRepo]:
    zpath = tmp_path / "metra.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        for f in sorted(FIXTURE.glob("*.txt")):
            zf.write(f, f.name)
    with DuckDBRepo(":memory:") as r:
        ingest_feed(r, "metra", zpath, date(2026, 12, 16))
        yield r


def test_metra_is_registered() -> None:
    source = FEEDS["metra"]
    assert source.url.startswith("https://") and source.url.endswith(".zip")
    assert not source.requires_key


def test_row_counts_and_coverage(repo: DuckDBRepo) -> None:
    counts = repo.gtfs_row_counts("metra")
    assert counts["gtfs_stop_times"] == 4
    assert counts["gtfs_calendar_dates"] == 2  # last line has no trailing newline
    coverage = repo.service_coverage("metra")
    assert (coverage.start, coverage.end) == (date(2026, 1, 1), date(2027, 1, 2))
    assert [(r.route_type, r.routes, r.trips) for r in repo.route_type_summary("metra")] == [
        (2, 1, 2)
    ]


def test_spaces_after_commas_are_trimmed(repo: DuckDBRepo) -> None:
    assert repo.con.execute(
        "SELECT trip_id, stop_id, stop_sequence, arrival_s FROM gtfs_stop_times "
        "ORDER BY trip_id, stop_sequence"
    ).fetchall() == [
        ("BNSF_BN1200_V4_A", "AURORA", 1, 4 * 3600 + 1),
        ("BNSF_BN1200_V4_A", "CUS", 2, 5 * 3600 + 12 * 60),
        ("BNSF_BN1299_V4_A", "CUS", 1, 25 * 3600 + 30 * 60),
        ("BNSF_BN1299_V4_A", "AURORA", 2, 26 * 3600 + 35 * 60),
    ]
    assert repo.con.execute(
        "SELECT trip_id, direction_id, block_id FROM gtfs_trips ORDER BY trip_id"
    ).fetchall() == [("BNSF_BN1200_V4_A", 1, None), ("BNSF_BN1299_V4_A", 0, None)]
    assert repo.con.execute("SELECT agency_id, agency_name FROM gtfs_agency").fetchall() == [
        ("METRA", "Metra")
    ]
