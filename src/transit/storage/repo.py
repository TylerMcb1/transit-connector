"""Storage interface. Pipeline code depends on `TransitRepo`, never on a backend directly, so the
DuckDB → Postgres/PostGIS swap in M6 stays inside `transit.storage` (HANDOFF §2)."""

from __future__ import annotations

from collections.abc import Collection, Mapping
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
class ServiceWindow:
    """The service days the model reads from the feeds: `start` through `end`, both included.

    A feed can hold more than one schedule (CTA publishes the next one before it starts), so every
    read that counts trips counts only trips that run on at least one of these days.
    """

    start: date
    end: date

    def __post_init__(self) -> None:
        if self.end < self.start:
            raise ValueError(f"service window ends ({self.end}) before it starts ({self.start})")

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1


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
    departures: int  # scheduled stop events for this stop, route and direction, summed over the
    # days of the service window (a weekday-only trip counts 5 times in a 7-day window)
    alight_events: int  # of those, events where riders can get off: not a trip's first stop,
    # and drop-off not marked unavailable (drop_off_type 1)
    board_events: int  # events where riders can get on: not a trip's last stop, and pickup not
    # marked unavailable (pickup_type 1)


@dataclass(frozen=True)
class RailStepRow:
    """Where trains go next from a stop: one row per distinct (route-direction, stop, neighbors).

    `stop_key` is the parent station when the stop has one. prev_* / next_* are the positions of
    the trip's previous and next stops (None at the ends of a trip); `trips` counts stop events of
    trips that run in the service window.
    """

    agency_key: str
    route_id: str
    direction_id: int | None
    stop_key: str
    lat: float
    lon: float
    prev_lat: float | None
    prev_lon: float | None
    next_lat: float | None
    next_lon: float | None
    trips: int


@dataclass(frozen=True)
class HubRow:
    """One built hub. `kind` is "transfer" or "in_station"; the position is its seed stop's."""

    hub_id: str
    kind: str
    name: str
    seed_stop: str
    lat: float
    lon: float
    agencies: tuple[str, ...]
    has_rail: bool
    members: int
    route_pairs: int


@dataclass(frozen=True)
class HubMemberRow:
    """One stop in one hub, with the distance from the hub's seed."""

    hub_id: str
    stop_key: str
    agency_key: str
    stop_name: str
    lat: float
    lon: float
    is_rail: bool
    distance_m: float


@dataclass(frozen=True)
class HubMemberServiceRow:
    """One route-direction a member stop brings into a hub."""

    hub_id: str
    stop_key: str
    agency_key: str
    route_id: str
    direction_id: int | None


@dataclass(frozen=True)
class RoutePairRow:
    """One transfer a hub offers, from route-direction r1 to route-direction r2."""

    hub_id: str
    from_stop: str
    from_agency: str
    from_route: str
    from_direction: int | None
    to_stop: str
    to_agency: str
    to_route: str
    to_direction: int | None
    distance_m: float
    walk_s: float
    network: str  # "in_network" or "cross_network"
    mode_pair: str  # "train→train", "bus→train", "train→bus" or "bus→bus"
    from_loop: tuple[str, ...]  # "inbound" / "outbound"; empty unless r1 is rail
    to_loop: tuple[str, ...]


@dataclass(frozen=True)
class HubTables:
    """Everything one hub build writes: the window it read, and its hubs, members and pairs."""

    window: ServiceWindow
    hubs: list[HubRow]
    members: list[HubMemberRow]
    services: list[HubMemberServiceRow]
    pairs: list[RoutePairRow]


class TransitRepo(Protocol):
    def load_gtfs_feed(self, meta: FeedMeta, files: Mapping[str, Path]) -> None:
        """Atomically replace an agency's GTFS tables with the given files.

        `files` maps GTFS file names (e.g. "stops.txt") to extracted CSV paths.
        """
        ...

    def stop_service(self, window: ServiceWindow) -> list[StopServiceRow]:
        """Every (stop, route, direction) with service in the window, for all loaded agencies."""
        ...

    def rail_steps(self, route_types: Collection[int], window: ServiceWindow) -> list[RailStepRow]:
        """Previous/next stop positions along every trip, running in the window, of routes with
        these GTFS route_types."""
        ...

    def list_feeds(self) -> list[FeedMeta]:
        """Provenance of every loaded feed, ordered by agency."""
        ...

    def gtfs_row_counts(self, agency_key: str) -> dict[str, int]: ...

    def service_coverage(self, agency_key: str) -> ServiceCoverage: ...

    def days_with_service(self, window: ServiceWindow) -> dict[str, list[date]]:
        """For each agency, the days of the window on which at least one of its trips runs."""
        ...

    def service_exception_dates(self, agency_key: str) -> list[date]:
        """Dates on which calendar_dates.txt adds or removes any service, in order."""
        ...

    def route_type_summary(self, agency_key: str) -> list[RouteTypeSummary]: ...

    def replace_hubs(self, tables: HubTables) -> None:
        """Atomically replace the stored hubs, members and route pairs with a new build."""
        ...

    def hub_table_counts(self) -> dict[str, int]:
        """Row counts of the stored hub tables, by table name."""
        ...

    def close(self) -> None: ...
