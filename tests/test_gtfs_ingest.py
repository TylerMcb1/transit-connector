"""Static GTFS ingest against the hand-written fixture feed (no network)."""

from __future__ import annotations

import zipfile
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import httpx
import pytest

from transit.ingest.feeds import StaticFeedSource
from transit.ingest.gtfs import (
    GtfsFeedError,
    archive_path,
    download_feed,
    extract_gtfs,
    ingest_feed,
    main,
)
from transit.settings import get_env_settings
from transit.storage.duckdb_repo import DuckDBRepo
from transit.storage.repo import ServiceWindow

FIXTURE = Path(__file__).parent / "fixtures" / "gtfs" / "cta_mini"
FEED_DATE = date(2026, 12, 14)  # a Monday
# The fixture week: weekday service WK runs Mon-Fri, Saturday service SA on Dec 19.
FIXTURE_WEEK = ServiceWindow(date(2026, 12, 14), date(2026, 12, 20))


def make_zip(
    path: Path, src: Path = FIXTURE, prefix: str = "", skip: set[str] | None = None
) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for f in sorted(src.glob("*.txt")):
            if f.name not in (skip or set()):
                zf.write(f, prefix + f.name)
    return path


@pytest.fixture
def repo() -> Iterator[DuckDBRepo]:
    with DuckDBRepo(":memory:") as r:
        yield r


@pytest.fixture
def feed_zip(tmp_path: Path) -> Path:
    return make_zip(tmp_path / "feed.zip")


def test_row_counts_and_coverage(repo: DuckDBRepo, feed_zip: Path) -> None:
    result = ingest_feed(repo, "cta", feed_zip, FEED_DATE)
    assert result.row_counts == {
        "gtfs_agency": 1,
        "gtfs_routes": 2,
        "gtfs_stops": 4,
        "gtfs_trips": 3,
        "gtfs_stop_times": 5,
        "gtfs_calendar": 2,
        "gtfs_calendar_dates": 2,
        "gtfs_shapes": 2,
        "gtfs_frequencies": 0,
        "gtfs_transfers": 0,
    }
    # calendar runs 2026-11-01..2026-12-31; calendar_dates adds 2027-01-02.
    assert result.coverage.start == date(2026, 11, 1)
    assert result.coverage.end == date(2027, 1, 2)
    assert [(r.route_type, r.routes, r.trips) for r in result.route_types] == [(1, 1, 2), (3, 1, 1)]


def test_times_become_service_day_seconds(repo: DuckDBRepo, feed_zip: Path) -> None:
    ingest_feed(repo, "cta", feed_zip, FEED_DATE)
    rows = repo.con.execute(
        "SELECT trip_id, stop_sequence, arrival_s, departure_s FROM gtfs_stop_times "
        "ORDER BY trip_id, stop_sequence"
    ).fetchall()
    assert rows == [
        ("B1", 1, 43200, 43200),
        ("R1", 1, 7 * 3600 + 5 * 60, 7 * 3600 + 5 * 60 + 30),  # one-digit hour
        ("R1", 2, 7 * 3600 + 7 * 60, 7 * 3600 + 7 * 60),
        ("R2", 1, 25 * 3600 + 10 * 60, 25 * 3600 + 10 * 60 + 30),  # after midnight
        ("R2", 2, None, None),  # blank non-timepoint
    ]


def test_types_bom_quotes_and_extra_columns(repo: DuckDBRepo, feed_zip: Path) -> None:
    ingest_feed(repo, "cta", feed_zip, FEED_DATE)
    assert repo.con.execute("SELECT agency_id FROM gtfs_agency").fetchall() == [("1",)]  # BOM
    name, lat, parent = repo.con.execute(
        "SELECT stop_name, stop_lat, parent_station FROM gtfs_stops WHERE stop_id = '30374'"
    ).fetchall()[0]
    assert name == "Clark/Lake (Subway, Southbound)"
    assert lat == pytest.approx(41.885737)
    assert parent == "40380"
    cal = repo.con.execute(
        "SELECT monday, saturday, start_date FROM gtfs_calendar WHERE service_id = 'WK'"
    ).fetchall()
    assert cal == [(True, False, date(2026, 11, 1))]
    trip_cols = {r[0] for r in repo.con.execute("DESCRIBE gtfs_trips").fetchall()}
    assert "direction" not in trip_cols and "schd_trip_id" not in trip_cols
    blank_dist = repo.con.execute(
        "SELECT shape_dist_traveled FROM gtfs_stop_times WHERE trip_id = 'B1'"
    ).fetchall()
    assert blank_dist == [(None,)]


def test_reload_replaces_previous_feed(repo: DuckDBRepo, feed_zip: Path) -> None:
    ingest_feed(repo, "cta", feed_zip, FEED_DATE)
    second = ingest_feed(repo, "cta", feed_zip, date(2026, 12, 15))
    assert second.row_counts["gtfs_stop_times"] == 5
    feeds = repo.con.execute("SELECT agency_key, feed_date FROM gtfs_feeds").fetchall()
    assert feeds == [("cta", date(2026, 12, 15))]


def test_agencies_are_isolated(repo: DuckDBRepo, feed_zip: Path) -> None:
    ingest_feed(repo, "cta", feed_zip, FEED_DATE)
    ingest_feed(repo, "pace", feed_zip, FEED_DATE)  # same IDs, different agency: no PK clash
    ingest_feed(repo, "cta", feed_zip, FEED_DATE)
    assert repo.gtfs_row_counts("pace")["gtfs_trips"] == 3
    assert repo.gtfs_row_counts("cta")["gtfs_trips"] == 3


def test_failed_load_rolls_back(repo: DuckDBRepo, feed_zip: Path, tmp_path: Path) -> None:
    ingest_feed(repo, "cta", feed_zip, FEED_DATE)
    bad_dir = tmp_path / "bad"
    bad_dir.mkdir()
    for f in FIXTURE.glob("*.txt"):
        (bad_dir / f.name).write_bytes(f.read_bytes())
    trips = bad_dir / "trips.txt"
    trips.write_text(trips.read_text() + "Red,WK,R1,1,B1,S1,South,903\n")  # duplicate trip_id
    with pytest.raises(ValueError, match=r"trips\.txt"):
        ingest_feed(repo, "cta", make_zip(tmp_path / "bad.zip", src=bad_dir), FEED_DATE)
    assert repo.gtfs_row_counts("cta")["gtfs_trips"] == 3  # previous feed intact


def test_extract_handles_nested_folder_and_ignores_unknown(tmp_path: Path) -> None:
    zpath = make_zip(tmp_path / "nested.zip", prefix="google_transit/")
    with zipfile.ZipFile(zpath, "a") as zf:
        zf.writestr("../../evil.txt", "x")
        zf.writestr("developers_license_agreement.htm", "<html/>")
    out = tmp_path / "out"
    out.mkdir()
    files = extract_gtfs(zpath, out)
    assert set(files) == {f.name for f in FIXTURE.glob("*.txt")}
    assert all(p.parent == out for p in files.values())
    assert not (tmp_path / "evil.txt").exists()


def test_missing_required_file_is_rejected(tmp_path: Path) -> None:
    zpath = make_zip(tmp_path / "f.zip", skip={"stop_times.txt"})
    with pytest.raises(GtfsFeedError, match=r"stop_times\.txt"):
        extract_gtfs(zpath, tmp_path)


def test_missing_calendar_files_is_rejected(tmp_path: Path) -> None:
    zpath = make_zip(tmp_path / "f.zip", skip={"calendar.txt", "calendar_dates.txt"})
    with pytest.raises(GtfsFeedError, match="calendar"):
        extract_gtfs(zpath, tmp_path)


# -- download ----------------------------------------------------------------------------

SOURCE = StaticFeedSource("cta", "https://example.test/google_transit.zip")


def _client(body: bytes, calls: list[str], status: int = 200) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(status, content=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_download_archives_by_agency_and_date(tmp_path: Path, feed_zip: Path) -> None:
    calls: list[str] = []
    with _client(feed_zip.read_bytes(), calls) as client:
        path = download_feed(SOURCE, tmp_path, FEED_DATE, client=client)
        again = download_feed(SOURCE, tmp_path, FEED_DATE, client=client)
        download_feed(SOURCE, tmp_path, FEED_DATE, client=client, force=True)
    assert path == again == tmp_path / "cta" / "2026-12-14.zip"
    assert path == archive_path(tmp_path, "cta", FEED_DATE)
    assert path.read_bytes() == feed_zip.read_bytes()
    assert calls == [SOURCE.url, SOURCE.url]  # cached once, then forced


def test_download_rejects_non_zip(tmp_path: Path) -> None:
    with (
        _client(b"<html>maintenance</html>", []) as client,
        pytest.raises(GtfsFeedError, match="not a zip"),
    ):
        download_feed(SOURCE, tmp_path, FEED_DATE, client=client)
    assert not any((tmp_path / "cta").iterdir())


def test_download_raises_on_http_error(tmp_path: Path) -> None:
    with _client(b"", [], status=503) as client, pytest.raises(httpx.HTTPStatusError):
        download_feed(SOURCE, tmp_path, FEED_DATE, client=client)


def test_cli_loads_local_zip(
    feed_zip: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    get_env_settings.cache_clear()
    db = tmp_path / "t.duckdb"
    assert main(["--agency", "cta", "--zip", str(feed_zip), "--db", str(db)]) == 0
    out = capsys.readouterr().out
    assert "service dates: 2026-11-01 → 2027-01-02" in out
    assert "gtfs_stop_times" in out


# -- feeds published under a changing link (Pace) -----------------------------------------

PAGE_SOURCE = StaticFeedSource(
    "pace", "https://example.test/data-services", link_pattern=r"/GTFS\.zip$"
)


def _page_client(page_html: str, zip_body: bytes, calls: list[str]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path == "/data-services":
            return httpx.Response(200, text=page_html)
        if request.url.path == "/files/2026-12/GTFS.zip":
            return httpx.Response(200, content=zip_body)
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_download_follows_link_on_page(tmp_path: Path, feed_zip: Path) -> None:
    page = (
        '<a href="https://gtfs.org/documentation/schedule/reference/">spec</a>'
        '<a href="/files/2026-12/GTFS.zip">Pace Bus GTFS</a>'
    )
    calls: list[str] = []
    with _page_client(page, feed_zip.read_bytes(), calls) as client:
        path = download_feed(PAGE_SOURCE, tmp_path, FEED_DATE, client=client)
        download_feed(PAGE_SOURCE, tmp_path, FEED_DATE, client=client)  # cached: no requests
    assert path == tmp_path / "pace" / "2026-12-14.zip"
    assert path.read_bytes() == feed_zip.read_bytes()
    assert calls == [
        "https://example.test/data-services",
        "https://example.test/files/2026-12/GTFS.zip",
    ]


def test_download_fails_clearly_when_link_missing(tmp_path: Path) -> None:
    with (
        _page_client("<p>Feed temporarily unavailable</p>", b"", []) as client,
        pytest.raises(GtfsFeedError, match="no link matching"),
    ):
        download_feed(PAGE_SOURCE, tmp_path, FEED_DATE, client=client)


def test_download_refuses_link_to_another_host(tmp_path: Path) -> None:
    page = '<a href="https://elsewhere.test/files/GTFS.zip">GTFS</a>'
    with (
        _page_client(page, b"", []) as client,
        pytest.raises(GtfsFeedError, match="off"),
    ):
        download_feed(PAGE_SOURCE, tmp_path, FEED_DATE, client=client)
