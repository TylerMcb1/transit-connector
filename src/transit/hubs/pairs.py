"""Route pairs: the transfers each hub offers, with walk time, network and mode.

A route pair is a transfer at one hub from route-direction r1 (the rider arrives on it) to
route-direction r2 on a different line (the rider leaves on it). Pairs come from
`counted_pairs`, so a transfer between two lines of one rail station is counted once, by the
station's in-station hub, and changing direction on the same route is never a pair.

A pair is kept only if the transfer can happen: riders must be able to get off r1 at its stop
and get on r2 at its stop on at least one trip. At a terminal, a route that only ends its trips
there cannot be boarded, and one that only starts them there cannot be left; feeds rarely mark
this, so it comes from each stop's position in its trip (see `HubStop.no_alighting`).

Each pair records:

- the walk between the two stops (distance and walk time; walk time includes the platform penalty
  when either stop is a rail station, so a same-station transfer costs the penalty alone),
- `in_network` (one agency) or `cross_network` (two agencies), for reporting only,
- the mode pair, where "train" is CTA 'L' or Metra and "bus" is CTA bus or Pace,
- for each rail end, which way its trains run relative to the Loop (empty for buses).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum

from transit.hubs.clustering import (
    Hub,
    HubKind,
    build_station_hubs,
    build_transfer_hubs,
    counted_pairs,
)
from transit.hubs.direction import LoopDirection, load_loop_directions
from transit.hubs.geo import distance_m, walk_seconds
from transit.hubs.stops import RouteDirection, load_hub_stops
from transit.service_window import resolve_service_window
from transit.settings import Hubs, ModelConfig
from transit.storage.repo import TransitRepo

type LoopDirections = Mapping[tuple[str, RouteDirection], frozenset[LoopDirection]]


class Network(StrEnum):
    IN_NETWORK = "in_network"
    CROSS_NETWORK = "cross_network"


class ModePair(StrEnum):
    TRAIN_TRAIN = "train→train"
    BUS_TRAIN = "bus→train"
    TRAIN_BUS = "train→bus"
    BUS_BUS = "bus→bus"


_MODE_PAIRS = {
    (True, True): ModePair.TRAIN_TRAIN,
    (False, True): ModePair.BUS_TRAIN,
    (True, False): ModePair.TRAIN_BUS,
    (False, False): ModePair.BUS_BUS,
}


@dataclass(frozen=True)
class RoutePair:
    hub_id: str
    hub_kind: HubKind
    from_stop: str  # stop key where the rider gets off r1
    from_service: RouteDirection  # r1
    to_stop: str  # stop key where the rider gets on r2
    to_service: RouteDirection  # r2
    distance_m: float
    walk_s: float
    network: Network
    mode_pair: ModePair
    from_loop: frozenset[LoopDirection]  # empty unless r1 is rail
    to_loop: frozenset[LoopDirection]  # empty unless r2 is rail


def _order(rd: RouteDirection) -> tuple[str, str, int]:
    return (rd.agency_key, rd.route_id, -1 if rd.direction_id is None else rd.direction_id)


def build_route_pairs(
    hubs: Iterable[Hub], hub_settings: Hubs, loop: LoopDirections
) -> list[RoutePair]:
    """Every feasible route pair at every hub, sorted by hub, then r1, then r2."""
    pairs: list[RoutePair] = []
    for hub in hubs:
        for a, r1, b, r2 in counted_pairs(hub):
            if not (a.stop.can_alight(r1) and b.stop.can_board(r2)):
                continue
            d = distance_m(a.stop.xy, b.stop.xy)
            pairs.append(
                RoutePair(
                    hub_id=hub.hub_id,
                    hub_kind=hub.kind,
                    from_stop=a.stop.key,
                    from_service=r1,
                    to_stop=b.stop.key,
                    to_service=r2,
                    distance_m=d,
                    walk_s=walk_seconds(
                        d, involves_rail=a.stop.is_rail or b.stop.is_rail, hubs=hub_settings
                    ),
                    network=(
                        Network.IN_NETWORK
                        if r1.agency_key == r2.agency_key
                        else Network.CROSS_NETWORK
                    ),
                    mode_pair=_MODE_PAIRS[(a.stop.is_rail, b.stop.is_rail)],
                    from_loop=loop.get((a.stop.key, r1), frozenset()),
                    to_loop=loop.get((b.stop.key, r2), frozenset()),
                )
            )
    return sorted(pairs, key=lambda p: (p.hub_id, _order(p.from_service), _order(p.to_service)))


def load_route_pairs(repo: TransitRepo, config: ModelConfig) -> list[RoutePair]:
    """Build stops, both kinds of hub and Loop directions from the repo's trips in the service
    window, then the route pairs."""
    window = resolve_service_window(repo, config.service_window)
    stops = load_hub_stops(repo, config.reference.projected_crs, window)
    hubs = build_transfer_hubs(stops, config.hubs) + build_station_hubs(stops)
    return build_route_pairs(hubs, config.hubs, load_loop_directions(repo, config, window))
