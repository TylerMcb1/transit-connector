"""Direction of rail service relative to the Loop.

A route-direction at a station is inbound if its trains' next stop is closer to the Loop
reference point (Clark/Lake) than the station is, and outbound if it is farther. GTFS
`direction_id` only separates the two directions; it says nothing about which one heads
downtown, so it is not used for this. At the last stop of a trip, the previous stop is used
instead.

The result is a set, because one GTFS direction can run both ways past a station. CTA's Loop
lines (Brown, Orange, Pink, Purple, Yellow) publish every trip under one `direction_id`: a trip
runs out to the Loop and back, so it passes most stations once inbound and once outbound.
"""

from __future__ import annotations

from collections import defaultdict
from enum import StrEnum

from transit.hubs.geo import Projector, distance_m
from transit.hubs.stops import RAIL_ROUTE_TYPES, RouteDirection
from transit.settings import ModelConfig
from transit.storage.repo import RailStepRow, ServiceWindow, TransitRepo

MIN_STEP_M = 1.0  # smaller moves toward or away from the Loop count as neither


class LoopDirection(StrEnum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"


def classify_loop_direction(
    rows: list[RailStepRow], projector: Projector, loop_lon: float, loop_lat: float
) -> dict[tuple[str, RouteDirection], frozenset[LoopDirection]]:
    """Map (hub stop key, route-direction) to the directions its trains run relative to the Loop."""
    loop = projector.project(loop_lon, loop_lat)
    cache: dict[tuple[float, float], float] = {}

    def to_loop(lon: float, lat: float) -> float:
        if (lon, lat) not in cache:
            cache[(lon, lat)] = distance_m(projector.project(lon, lat), loop)
        return cache[(lon, lat)]

    found: dict[tuple[str, RouteDirection], set[LoopDirection]] = defaultdict(set)
    for r in rows:
        here = to_loop(r.lon, r.lat)
        if r.next_lat is not None and r.next_lon is not None:
            step = to_loop(r.next_lon, r.next_lat) - here
        elif r.prev_lat is not None and r.prev_lon is not None:
            step = here - to_loop(r.prev_lon, r.prev_lat)
        else:
            continue
        if abs(step) < MIN_STEP_M:
            continue
        key = (
            f"{r.agency_key}:{r.stop_key}",
            RouteDirection(r.agency_key, r.route_id, r.direction_id),
        )
        found[key].add(LoopDirection.OUTBOUND if step > 0 else LoopDirection.INBOUND)

    return {key: frozenset(found[key]) for key in sorted(found)}


def load_loop_directions(
    repo: TransitRepo, config: ModelConfig, window: ServiceWindow
) -> dict[tuple[str, RouteDirection], frozenset[LoopDirection]]:
    """Inbound/outbound for each rail route-direction at each station, from trips in the window."""
    ref = config.reference
    return classify_loop_direction(
        repo.rail_steps(RAIL_ROUTE_TYPES, window),
        Projector(ref.projected_crs),
        ref.loop_point.lon,
        ref.loop_point.lat,
    )
