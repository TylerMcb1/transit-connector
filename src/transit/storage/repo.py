"""Storage interface. Pipeline code depends on `TransitRepo`, never on a backend directly, so the
DuckDB → Postgres/PostGIS swap in M6 stays inside `transit.storage` (HANDOFF §2)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class FeedMeta:
    """Provenance of one static GTFS download."""

    agency_key: str
    feed_date: date
    sha256: str
    size_bytes: int
    source_url: str | None = None
    archive_path: str | None = None


@dataclass(frozen=True)
class ServiceCoverage:
    """First and last service dates in a feed (calendar.txt plus added calendar_dates.txt)."""

    start: date | None
    end: date | None


@dataclass(frozen=True)
class RouteTypeSummary:
    route_type: int
    routes: int
    trips: int


@dataclass(frozen=True)
class StopServiceRow:
    """One (stop, route, direction) combination that has scheduled service.

    The parent_* fields describe the stop's parent station when it has one (rail platforms).
    """

    agency_key: str
    stop_id: str
    stop_name: str
    lat: float
    lon: float
    parent_id: str | None
    parent_name: str | None
    parent_lat: float | None
    parent_lon: float | None
    route_id: str
    direction_id: int | None
    route_type: int


class TransitRepo(Protocol):
    def load_gtfs_feed(self, meta: FeedMeta, files: Mapping[str, Path]) -> None:
        """Atomically replace an agency's GTFS tables with the given files.

        `files` maps GTFS file names (e.g. "stops.txt") to extracted CSV paths.
        """
        ...

    def stop_service(self) -> list[StopServiceRow]:
        """Every (stop, route, direction) with scheduled service, for all loaded agencies."""
        ...

    def list_feeds(self) -> list[FeedMeta]:
        """Provenance of every loaded feed, ordered by agency."""
        ...

    def gtfs_row_counts(self, agency_key: str) -> dict[str, int]: ...

    def service_coverage(self, agency_key: str) -> ServiceCoverage: ...

    def route_type_summary(self, agency_key: str) -> list[RouteTypeSummary]: ...

    def close(self) -> None: ...
