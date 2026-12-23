"""The hub network: stops, both kinds of hub and their route pairs, built in one step.

`build_hub_network` works from the two kinds of row the repo provides (stop service and rail
steps), so the same build runs on a full database or on rows recorded from one.
`load_hub_network` reads those rows from a repo for the configured service window.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from functools import cached_property

from transit.hubs.clustering import Hub, HubKind, build_station_hubs, build_transfer_hubs
from transit.hubs.direction import classify_loop_direction
from transit.hubs.geo import Projector
from transit.hubs.pairs import RoutePair, build_route_pairs
from transit.hubs.stops import RAIL_ROUTE_TYPES, HubStop, build_hub_stops
from transit.service_window import resolve_service_window
from transit.settings import ModelConfig
from transit.storage.repo import RailStepRow, ServiceWindow, StopServiceRow, TransitRepo


@dataclass(frozen=True)
class HubNetwork:
    window: ServiceWindow
    stops: tuple[HubStop, ...]  # sorted by key
    hubs: tuple[Hub, ...]  # transfer hubs, then in-station hubs, each sorted by hub id
    pairs: tuple[RoutePair, ...]  # sorted by hub, then r1, then r2

    @cached_property
    def hubs_by_id(self) -> dict[str, Hub]:
        return {h.hub_id: h for h in self.hubs}

    @cached_property
    def transfer_hub_of(self) -> dict[str, list[Hub]]:
        """Stop key -> the transfer hubs holding it (more than one only if its lines are split)."""
        found: dict[str, list[Hub]] = {}
        for hub in self.hubs:
            if hub.kind is HubKind.TRANSFER:
                for m in hub.members:
                    found.setdefault(m.stop.key, []).append(hub)
        return found

    @cached_property
    def pair_counts(self) -> Counter[str]:
        """Hub id -> number of route pairs it counts."""
        return Counter(p.hub_id for p in self.pairs)


def build_hub_network(
    stop_rows: list[StopServiceRow],
    rail_rows: list[RailStepRow],
    config: ModelConfig,
    window: ServiceWindow,
) -> HubNetwork:
    """Stops, transfer hubs, in-station hubs, Loop directions and route pairs from repo rows."""
    ref = config.reference
    projector = Projector(ref.projected_crs)
    stops = build_hub_stops(stop_rows, projector)
    hubs = build_transfer_hubs(stops, config.hubs) + build_station_hubs(stops)
    loop = classify_loop_direction(rail_rows, projector, ref.loop_point.lon, ref.loop_point.lat)
    pairs = build_route_pairs(hubs, config.hubs, loop)
    return HubNetwork(window, tuple(stops), tuple(hubs), tuple(pairs))


def load_hub_network(repo: TransitRepo, config: ModelConfig) -> HubNetwork:
    """Build the hub network from the repo's trips in the configured service window."""
    window = resolve_service_window(repo, config.service_window)
    return build_hub_network(
        repo.stop_service(window), repo.rail_steps(RAIL_ROUTE_TYPES, window), config, window
    )
