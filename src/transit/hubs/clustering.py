"""Group stops into transfer hubs.

Rules:

1. Seeds. Rail stations seed hubs first, busiest first. A rail station within the hub radius of
   a busier rail seed joins that hub instead of seeding its own (so, e.g., a CTA station and the
   Metra station next to it form one hub). Stops that no seed takes then seed further hubs,
   again busiest first, until every stop is in a hub.
2. Assignment. A stop joins the nearest seed within the hub radius. The radius is measured from
   the seed only, never from stops that joined later, so a hub cannot grow by chaining.
3. One hub per stop.
4. One stop per route-direction per hub. If two stops would bring the same route-direction into
   a hub, the one closer to the seed wins; the other tries its next-nearest seed. Opposite
   directions of a route may share a hub.

"Busiest" is the number of scheduled stop events (`HubStop.departures`); ties go to the stop key.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from transit.hubs.geo import distance_m
from transit.hubs.stops import HubStop, RouteDirection
from transit.settings import Hubs


@dataclass(frozen=True)
class HubMember:
    stop: HubStop
    distance_m: float  # from the hub's seed (0 for the seed itself)


@dataclass(frozen=True)
class Hub:
    hub_id: str  # the seed's stop key
    members: tuple[HubMember, ...]  # seed first, then by distance

    @property
    def seed(self) -> HubStop:
        return self.members[0].stop

    @property
    def name(self) -> str:
        return self.seed.name

    @property
    def agencies(self) -> frozenset[str]:
        return frozenset(m.stop.agency_key for m in self.members)

    @property
    def is_cross_agency(self) -> bool:
        return len(self.agencies) > 1

    @property
    def has_rail(self) -> bool:
        return any(m.stop.is_rail for m in self.members)

    @property
    def services(self) -> frozenset[RouteDirection]:
        return frozenset(rd for m in self.members for rd in m.stop.services)


class _Grid:
    """Square cells as wide as the search radius: neighbors are in the 3x3 block around a point."""

    def __init__(self, cell_m: float) -> None:
        self.cell = cell_m
        self.cells: dict[tuple[int, int], list[HubStop]] = defaultdict(list)

    def _cell(self, xy: tuple[float, float]) -> tuple[int, int]:
        return (math.floor(xy[0] / self.cell), math.floor(xy[1] / self.cell))

    def add(self, stop: HubStop) -> None:
        self.cells[self._cell(stop.xy)].append(stop)

    def near(self, xy: tuple[float, float]) -> Iterator[HubStop]:
        cx, cy = self._cell(xy)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                yield from self.cells.get((cx + dx, cy + dy), ())


def _busiest_first(stops: Iterable[HubStop]) -> list[HubStop]:
    return sorted(stops, key=lambda s: (-s.departures, s.key))


def build_hubs(stops: Iterable[HubStop], hubs: Hubs) -> list[Hub]:
    """Partition stops into hubs following the module rules. Output is sorted by hub id."""
    radius = hubs.hub_radius_m
    unassigned: dict[str, HubStop] = {s.key: s for s in stops}
    result: list[Hub] = []

    while unassigned:
        rail_left = [s for s in unassigned.values() if s.is_rail]
        candidates = _busiest_first(rail_left or unassigned.values())

        # Seeds for this round: busiest first, never within the radius of another seed this round.
        seeds = _Grid(radius)
        seed_list: list[HubStop] = []
        for stop in candidates:
            if all(distance_m(stop.xy, s.xy) > radius for s in seeds.near(stop.xy)):
                seeds.add(stop)
                seed_list.append(stop)

        members: dict[str, list[HubMember]] = {s.key: [HubMember(s, 0.0)] for s in seed_list}
        taken: dict[str, set[RouteDirection]] = {s.key: set(s.services) for s in seed_list}
        for s in seed_list:
            del unassigned[s.key]

        # Every remaining stop, nearest seed first; a closer stop claims a route-direction first.
        pairs = sorted(
            (d, stop.key, seed.key)
            for stop in unassigned.values()
            for seed in seeds.near(stop.xy)
            if (d := distance_m(stop.xy, seed.xy)) <= radius
        )
        for d, stop_key, seed_key in pairs:
            joining = unassigned.get(stop_key)
            if joining is None or not taken[seed_key].isdisjoint(joining.services):
                continue
            members[seed_key].append(HubMember(joining, d))
            taken[seed_key] |= joining.services
            del unassigned[stop_key]

        result.extend(Hub(key, tuple(m)) for key, m in members.items())

    return sorted(result, key=lambda h: h.hub_id)
