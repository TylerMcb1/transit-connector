"""Choosing the service days the model reads from the feeds."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from transit.ingest.gtfs import ingest_feed
from transit.service_window import first_monday_on_or_after, resolve_service_window
from transit.settings import ServiceWindowSettings, load_model_config
from transit.storage.duckdb_repo import DuckDBRepo
from transit.storage.repo import ServiceWindow

from .test_gtfs_ingest import FEED_DATE, FIXTURE, FIXTURE_WEEK, make_zip

WEEK = ServiceWindowSettings(days=7)


@pytest.fixture
def repo(tmp_path: Path) -> Iterator[DuckDBRepo]:
    with DuckDBRepo(":memory:") as r:
        ingest_feed(r, "cta", make_zip(tmp_path / "f.zip", FIXTURE), FEED_DATE)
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


def test_config_default_is_a_week() -> None:
    assert load_model_config().service_window == ServiceWindowSettings(start=None, days=7)
