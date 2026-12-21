"""Group stops into hubs: transfer hubs and in-station hubs.

There are two kinds of hub. A transfer hub groups nearby stops by the rules below. An in-station
hub holds every line at one rail station, so a transfer between two lines of the same station is
always available, even when the station's lines are split across transfer hubs. A line stop is
therefore in exactly one transfer hub and, if its station serves two or more lines, in that
station's in-station hub too.

Counting. A transfer between two lines at the same rail station is counted once, by the
station's in-station hub; a transfer hub skips it even when it holds both lines there.
`counted_pairs` applies this.

Transfer hubs. The unit that joins a transfer hub is a line stop: one line (a route, both
directions) at one stop. A stop's lines usually end up in the same transfer hub, but they can be
split. At Adams/Wabash, the Green Line can join the Jackson (Blue) hub even though the station's
other lines are already there through Harold Washington Library; those other lines go to another
transfer hub, and all five stay together in the Adams/Wabash in-station hub.

Radius. A hub seeded by a rail station reaches `rail_hub_radius_m` from its seed; a hub seeded by
a bus stop reaches `bus_hub_radius_m`.

1. Seeds. Rail stations seed hubs first. They are ranked by how many rail line stops are within
   the rail radius, then by how many bus line stops are, then by how busy they are. A station
   served by five lines counts five and a bus stop served by two routes counts two; the
   candidate's own lines are not counted. A seed brings every line of its stop that is not yet
   in a hub. A rail station within the rail radius of a higher-ranked rail seed does not seed in
   that round; its lines join hubs like any other line stop, so CTA and Metra stations side by
   side, like Davis and Evanston, form one hub. Stops with lines that no seed takes then seed
   further hubs (rail stations first, then bus stops, busiest first) until every line stop is in
   a hub.
2. Assignment. A line stop joins the nearest seed within that seed's radius. The radius is
   measured from the seed only, never from stops that joined later, so a hub cannot grow by
   chaining.
3. One transfer hub per line stop.
4. One stop per route-direction per hub. If two line stops would bring the same route-direction
   into a hub, the one closer to the seed wins; the other tries its next-nearest seed. Opposite
   directions of a route may share a hub.

"Busiest" is the number of scheduled stop events at the whole stop (`HubStop.departures`).
Line-stop counts are taken over all stops, before any hub is formed. Remaining ties go to the
stop key, then the line.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from enum import StrEnum

from transit.hubs.geo import distance_m, hub_radius_m
from transit.hubs.stops import HubStop, RouteDirection
from transit.settings import Hubs

type Line = tuple[str, str]  # (agency_key, route_id)

STATION_HUB_PREFIX = "station:"


class HubKind(StrEnum):
    TRANSFER = "transfer"  # nearby stops, built by the radius rules
    IN_STATION = "in_station"  # every line at one rail station


@dataclass(frozen=True)
class HubMember:
    stop: HubStop
    distance_m: float  # from the hub's seed (0 for the seed itself)
    services: frozenset[RouteDirection]  # this stop's lines in this hub: all, unless split


@dataclass(frozen=True)
class Hub:
    hub_id: str  # transfer hub: the seed's stop key; in-station hub: "station:" + station key
    members: tuple[HubMember, ...]  # seed first, then by distance; each stop at most once
    kind: HubKind = HubKind.TRANSFER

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
        return frozenset(rd for m in self.members for rd in m.services)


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


def _lines(stop: HubStop) -> dict[Line, frozenset[RouteDirection]]:
    """The stop's route-directions, grouped by line."""
    lines: dict[Line, set[RouteDirection]] = defaultdict(set)
    for rd in stop.services:
        lines[(rd.agency_key, rd.route_id)].add(rd)
    return {line: frozenset(rds) for line, rds in lines.items()}


def _busiest_first(stops: Iterable[HubStop]) -> list[HubStop]:
    return sorted(stops, key=lambda s: (-s.departures, s.key))


def _rail_seed_rank(stops: list[HubStop], radius: float) -> dict[str, tuple[int, int]]:
    """For each rail station: (rail line stops, bus line stops) in range, its own lines excluded."""
    grid = _Grid(radius)
    for s in stops:
        grid.add(s)
    rank: dict[str, tuple[int, int]] = {}
    for s in stops:
        if s.is_rail:
            near = [t for t in grid.near(s.xy) if t is not s and distance_m(s.xy, t.xy) <= radius]
            rail = sum(len(t.routes) for t in near if t.is_rail)
            bus = sum(len(t.routes) for t in near if not t.is_rail)
            rank[s.key] = (rail, bus)
    return rank


def _rail_seed_order(stops: Iterable[HubStop], rank: dict[str, tuple[int, int]]) -> list[HubStop]:
    """Most rail line stops in range first, then most bus line stops in range, then busiest."""
    return sorted(stops, key=lambda s: (-rank[s.key][0], -rank[s.key][1], -s.departures, s.key))


def build_station_hubs(stops: Iterable[HubStop]) -> list[Hub]:
    """One in-station hub per rail station served by two or more lines. Sorted by hub id.

    A station with a single line gets none: the only change there is a reversal, which is not a
    transfer.
    """
    return sorted(
        (
            Hub(
                f"{STATION_HUB_PREFIX}{s.key}",
                (HubMember(s, 0.0, s.services),),
                HubKind.IN_STATION,
            )
            for s in stops
            if s.is_rail and len(s.routes) >= 2
        ),
        key=lambda h: h.hub_id,
    )


def build_transfer_hubs(stops: Iterable[HubStop], hubs: Hubs) -> list[Hub]:
    """Partition line stops into transfer hubs by the module rules. Output is sorted by hub id."""
    all_stops = list(stops)
    by_key = {s.key: s for s in all_stops}
    rank = _rail_seed_rank(all_stops, hub_radius_m(hubs, rail_seed=True))
    # Line stops not yet in a hub, by stop key.
    left: dict[str, dict[Line, frozenset[RouteDirection]]] = {s.key: _lines(s) for s in all_stops}
    result: list[Hub] = []

    while left:
        # A round seeds only rail stations while any are left, so one radius serves the round.
        remaining = [by_key[k] for k in left]
        rail_left = [s for s in remaining if s.is_rail]
        radius = hub_radius_m(hubs, rail_seed=bool(rail_left))
        candidates = _rail_seed_order(rail_left, rank) if rail_left else _busiest_first(remaining)

        # Seeds for this round, in rank order, never within the radius of another seed this round.
        seeds = _Grid(radius)
        seed_list: list[HubStop] = []
        for stop in candidates:
            if all(distance_m(stop.xy, s.xy) > radius for s in seeds.near(stop.xy)):
                seeds.add(stop)
                seed_list.append(stop)

        # A seed brings every line of its stop that is not yet in a hub.
        members: dict[str, dict[str, tuple[float, set[RouteDirection]]]] = {}
        taken: dict[str, set[RouteDirection]] = {}
        for s in seed_list:
            services = {rd for rds in left.pop(s.key).values() for rd in rds}
            members[s.key] = {s.key: (0.0, services)}
            taken[s.key] = set(services)

        # Every remaining line stop, nearest seed first; a closer one claims a route-direction.
        pairs = sorted(
            (d, stop_key, line, seed.key)
            for stop_key, lines in left.items()
            for seed in seeds.near(by_key[stop_key].xy)
            if (d := distance_m(by_key[stop_key].xy, seed.xy)) <= radius
            for line in lines
        )
        for d, stop_key, line, seed_key in pairs:
            lines = left.get(stop_key, {})
            joining = lines.get(line)
            if joining is None or not taken[seed_key].isdisjoint(joining):
                continue
            members[seed_key].setdefault(stop_key, (d, set()))[1].update(joining)
            taken[seed_key] |= joining
            del lines[line]
            if not lines:
                del left[stop_key]

        result.extend(
            Hub(
                seed_key,
                tuple(HubMember(by_key[k], d, frozenset(svc)) for k, (d, svc) in joined.items()),
            )
            for seed_key, joined in members.items()
        )

    return sorted(result, key=lambda h: h.hub_id)


type LinePair = tuple[HubMember, RouteDirection, HubMember, RouteDirection]


def counted_pairs(hub: Hub) -> Iterator[LinePair]:
    """Every (from member, route-direction, to member, route-direction) transfer this hub counts.

    The two route-directions are always on different lines: changing direction on the same route
    is a reversal, not a transfer. A transfer between two lines at the same rail station belongs to
    the station's in-station hub, so a transfer hub yields it only when the two lines are at
    different stops, or at the same bus stop (bus stops have no in-station hub).
    """
    for a in hub.members:
        for b in hub.members:
            if hub.kind is HubKind.TRANSFER and a.stop.key == b.stop.key and a.stop.is_rail:
                continue
            for x in a.services:
                for y in b.services:
                    if (x.agency_key, x.route_id) != (y.agency_key, y.route_id):
                        yield a, x, b, y
