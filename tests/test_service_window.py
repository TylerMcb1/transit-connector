"""Choosing the service days the model reads from the feeds."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import cast

import pytest

from transit.ingest.gtfs import ingest_feed
from transit.service_window import first_monday_on_or_after, resolve_service_window
from transit.settings import ServiceWindowSettings, load_model_config
from transit.storage.duckdb_repo import DuckDBRepo
from transit.storage.repo import FeedMeta, ServiceCoverage, ServiceWindow, TransitRepo

from .test_gtfs_ingest import FEED_DATE, FIXTURE, FIXTURE_WEEK, make_zip
from .test_gtfs_metra_format import FIXTURE as METRA_FIXTURE

WEEK = ServiceWindowSettings(days=7)


def fixture_repo(tmp_path: Path, feed_date: date) -> DuckDBRepo:
    """The fixture feed downloaded on `feed_date`. Its calendar_dates.txt removes weekday service
    on Thanksgiving (Thu Nov 26, 2026) and adds Saturday service on Sat Jan 2, 2027; its service
    ends Jan 2, 2027."""
    r = DuckDBRepo(":memory:")
    ingest_feed(r, "cta", make_zip(tmp_path / "f.zip", FIXTURE), feed_date)
    return r


@pytest.fixture
def repo(tmp_path: Path) -> Iterator[DuckDBRepo]:
    with fixture_repo(tmp_path, FEED_DATE) as r:
        yield r


@pytest.mark.parametrize(
    ("day", "monday"),
    [
        (date(2026, 12, 14), date(2026, 12, 14)),  # a Monday stays
        (date(2026, 12, 17), date(2026, 12, 21)),  # Thursday -> next Monday
        (date(2026, 12, 20), date(2026, 12, 21)),  # Sunday -> the next day
    ],
)
def test_first_monday_on_or_after(day: date, monday: date) -> None:
    assert first_monday_on_or_after(day) == monday


def test_window_length_and_order() -> None:
    assert FIXTURE_WEEK.days == 7
    with pytest.raises(ValueError, match="before it starts"):
        ServiceWindow(date(2026, 12, 20), date(2026, 12, 14))


def test_default_window_is_the_week_from_the_first_monday_after_the_feed(repo: DuckDBRepo) -> None:
    assert resolve_service_window(repo, WEEK) == FIXTURE_WEEK  # feed date is a Monday


def test_configured_start_wins(repo: DuckDBRepo) -> None:
    settings = ServiceWindowSettings(start=date(2026, 12, 1), days=3)
    assert resolve_service_window(repo, settings) == ServiceWindow(
        date(2026, 12, 1), date(2026, 12, 3)
    )


def test_a_feed_that_does_not_cover_the_window_is_an_error(repo: DuckDBRepo) -> None:
    """The fixture's service ends Jan 2 2027, so a later week would silently have no trips."""
    late = ServiceWindowSettings(start=date(2027, 1, 1), days=7)
    with pytest.raises(ValueError, match=r"cta feed .* does not cover the service window"):
        resolve_service_window(repo, late)


def test_no_feeds_is_an_error() -> None:
    with DuckDBRepo(":memory:") as empty, pytest.raises(ValueError, match="no GTFS feeds"):
        resolve_service_window(empty, WEEK)


def test_config_default_is_a_week_skipping_holidays() -> None:
    assert load_model_config().service_window == ServiceWindowSettings(
        start=None, days=7, skip_holiday_weeks=True
    )


def test_exception_dates_from_the_repo(repo: DuckDBRepo) -> None:
    assert repo.service_exception_dates("cta") == [date(2026, 11, 26), date(2027, 1, 2)]
    assert repo.service_exception_dates("pace") == []


def test_a_holiday_week_is_skipped(tmp_path: Path) -> None:
    """Downloaded Mon Nov 23: that week has Thanksgiving, so the window moves to Nov 30."""
    with fixture_repo(tmp_path, date(2026, 11, 23)) as r:
        assert resolve_service_window(r, WEEK) == ServiceWindow(
            date(2026, 11, 30), date(2026, 12, 6)
        )
        keep = ServiceWindowSettings(days=7, skip_holiday_weeks=False)
        assert resolve_service_window(r, keep) == ServiceWindow(
            date(2026, 11, 23), date(2026, 11, 29)
        )


def test_a_configured_start_is_used_even_in_a_holiday_week(repo: DuckDBRepo) -> None:
    thanksgiving = ServiceWindowSettings(start=date(2026, 11, 23), days=7)
    assert resolve_service_window(repo, thanksgiving).start == date(2026, 11, 23)


def test_a_gap_at_the_end_of_regular_service_is_an_error(tmp_path: Path) -> None:
    """Downloaded Mon Dec 28: weekday service ends Thu Dec 31 and only Sat Jan 2 is added, so
    Fri Jan 1 has no trips even though the feed's last service date is Jan 2."""
    with (
        fixture_repo(tmp_path, date(2026, 12, 28)) as r,
        pytest.raises(ValueError, match=r"cta feed .* no trips on 2027-01-01"),
    ):
        resolve_service_window(r, ServiceWindowSettings(days=6))


class DailyFeed:
    """A stand-in repo: one agency running every day from Dec 1, 2026 to Dec 31, 2026, with a
    holiday change on Dec 24."""

    def list_feeds(self) -> list[FeedMeta]:
        return [FeedMeta("x", date(2026, 12, 21), "sha", 1)]

    def service_coverage(self, agency_key: str) -> ServiceCoverage:
        return ServiceCoverage(date(2026, 12, 1), date(2026, 12, 31))

    def service_exception_dates(self, agency_key: str) -> list[date]:
        return [date(2026, 12, 24)]

    def days_with_service(self, window: ServiceWindow) -> dict[str, list[date]]:
        days = [window.start + timedelta(days=i) for i in range(window.days)]
        return {"x": [d for d in days if date(2026, 12, 1) <= d <= date(2026, 12, 31)]}


def test_skipping_past_the_end_of_service_is_an_error() -> None:
    """Dec 21-27 has the holiday and is skipped; Dec 28 - Jan 3 runs past the end of service."""
    with pytest.raises(
        ValueError,
        match=r"no trips on 2027-01-01.*after skipping holiday weeks \(2026-12-21 to 2026-12-27: "
        r"2026-12-24\)",
    ):
        resolve_service_window(cast(TransitRepo, DailyFeed()), WEEK)


def test_days_with_service_from_the_repo(repo: DuckDBRepo) -> None:
    """Weekday trips Mon-Fri, the Saturday trip on Sat; nothing runs on Sunday."""
    days = repo.days_with_service(FIXTURE_WEEK)
    assert days == {"cta": [date(2026, 12, d) for d in range(14, 20)]}


def test_a_gap_between_regular_service_and_a_later_added_date_is_an_error(tmp_path: Path) -> None:
    """The Metra fixture's weekday service ends Dec 20, 2026 and one date is added on Jan 2, 2027,
    so its first and last service dates span Dec 21-27 even though no trip runs that week."""
    with DuckDBRepo(":memory:") as r:
        ingest_feed(r, "metra", make_zip(tmp_path / "m.zip", METRA_FIXTURE), date(2026, 12, 16))
        with pytest.raises(ValueError, match=r"metra feed .* no trips on 2026-12-21, 2026-12-22"):
            resolve_service_window(r, WEEK)


def test_a_day_the_agency_never_serves_is_not_required(repo: DuckDBRepo) -> None:
    """The fixture runs nothing on Sundays, so a Monday-Sunday window is still covered."""
    assert date(2026, 12, 20) not in repo.days_with_service(FIXTURE_WEEK)["cta"]
    assert resolve_service_window(repo, WEEK) == FIXTURE_WEEK
