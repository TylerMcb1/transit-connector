"""Stops as the hub builder sees them: one record per physical stop, with what serves it.

Rail stations have several platform stops in GTFS (one per direction or track). They are merged
into their parent station, so a station is a single stop that is served by every line using any
of its platforms. Bus stops stay separate, since each side of the street is its own stop.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import NamedTuple

from transit.hubs.geo import Projector
from transit.storage.repo import ServiceWindow, StopServiceRow, TransitRepo

# GTFS route_type: 1 = subway/metro (CTA 'L'), 2 = rail (Metra). Everything else counts as bus.
RAIL_ROUTE_TYPES = frozenset({1, 2})


class RouteDirection(NamedTuple):
    """One direction of one route. `direction_id` is None when the feed leaves it blank."""

    agency_key: str
    route_id: str
    direction_id: int | None


@dataclass(frozen=True)
class HubStop:
    key: str  # "<agency_key>:<stop id, or parent station id>"; unique across agencies
    agency_key: str
    name: str
    lat: float
    lon: float
    x: float  # metres on the projected CRS
    y: float
    services: frozenset[RouteDirection]
    is_rail: bool
    departures: int  # scheduled stop events at this stop; "busiest" means most of these
    # Route-directions riders can never get off (only start trips here, or drop-off unavailable)
    # or never get on (only end trips here, or pickup unavailable) at this stop.
    no_alighting: frozenset[RouteDirection] = frozenset()
    no_boarding: frozenset[RouteDirection] = frozenset()

    @property
    def xy(self) -> tuple[float, float]:
        return (self.x, self.y)

    @property
    def routes(self) -> frozenset[tuple[str, str]]:
        """(agency_key, route_id) of every route serving this stop, ignoring direction."""
        return frozenset((s.agency_key, s.route_id) for s in self.services)

    def can_alight(self, service: RouteDirection) -> bool:
        """True if riders can get off this route-direction here on at least one trip."""
        return service in self.services and service not in self.no_alighting

    def can_board(self, service: RouteDirection) -> bool:
        """True if riders can get on this route-direction here on at least one trip."""
        return service in self.services and service not in self.no_boarding


def build_hub_stops(rows: list[StopServiceRow], projector: Projector) -> list[HubStop]:
    """Group per-platform service rows into physical stops, projected to metres.

    A rail platform (a stop served by a rail route) whose `parent_id` is set is merged into that
    station. Bus bays filed under a station stay separate stops, so a station carries only rail
    service. The station's position and name come from the parent record when it has
    coordinates, otherwise from the platforms' average. Output is sorted by key so results are
    stable.
    """
    rail_platforms = {
        (row.agency_key, row.stop_id)
        for row in rows
        if row.parent_id and row.route_type in RAIL_ROUTE_TYPES
    }
    groups: dict[tuple[str, str], list[StopServiceRow]] = defaultdict(list)
    for row in rows:
        station_id = row.parent_id if (row.agency_key, row.stop_id) in rail_platforms else None
        groups[(row.agency_key, station_id or row.stop_id)].append(row)

    stops: list[HubStop] = []
    for (agency_key, stop_id), members in sorted(groups.items()):
        first = members[0]
        station = (agency_key, first.stop_id) in rail_platforms
        if station and first.parent_lat is not None and first.parent_lon is not None:
            lat, lon = first.parent_lat, first.parent_lon
        else:
            platforms = {m.stop_id: (m.lat, m.lon) for m in members}
            lat = sum(p[0] for p in platforms.values()) / len(platforms)
            lon = sum(p[1] for p in platforms.values()) / len(platforms)
        x, y = projector.project(lon, lat)
        # Platforms of one station add up: a route-direction can alight if any platform allows it.
        alight: dict[RouteDirection, int] = defaultdict(int)
        board: dict[RouteDirection, int] = defaultdict(int)
        for m in members:
            rd = RouteDirection(agency_key, m.route_id, m.direction_id)
            alight[rd] += m.alight_events
            board[rd] += m.board_events
        stops.append(
            HubStop(
                key=f"{agency_key}:{stop_id}",
                agency_key=agency_key,
                name=first.parent_name if station and first.parent_name else first.stop_name,
                lat=lat,
                lon=lon,
                x=x,
                y=y,
                services=frozenset(alight),
                is_rail=any(m.route_type in RAIL_ROUTE_TYPES for m in members),
                departures=sum(m.departures for m in members),
                no_alighting=frozenset(rd for rd, n in alight.items() if n == 0),
                no_boarding=frozenset(rd for rd, n in board.items() if n == 0),
            )
        )
    return stops


def load_hub_stops(repo: TransitRepo, projected_crs: str, window: ServiceWindow) -> list[HubStop]:
    """All stops with service in the window, across every agency loaded in the repo."""
    return build_hub_stops(repo.stop_service(window), Projector(projected_crs))
