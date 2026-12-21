"""Distances and walk times between stops.

Distances are measured in metres on the projected map (the CRS in `reference.projected_crs`,
UTM zone 16N), using the ordinary straight-line distance formula.
"""

from __future__ import annotations

import math

from pyproj import Transformer

from transit.settings import Hubs

WGS84 = "EPSG:4326"  # GTFS stop_lat / stop_lon


class Projector:
    """Converts GTFS longitude/latitude into metres on the model's projected CRS."""

    def __init__(self, projected_crs: str) -> None:
        # always_xy: pass (lon, lat), not (lat, lon), whatever the CRS axis order says.
        self._transformer = Transformer.from_crs(WGS84, projected_crs, always_xy=True)

    def project(self, lon: float, lat: float) -> tuple[float, float]:
        x, y = self._transformer.transform(lon, lat)
        return float(x), float(y)


def distance_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Straight-line distance in metres between two projected (x, y) points."""
    return math.hypot(a[0] - b[0], a[1] - b[1])


def walk_seconds(distance: float, *, involves_rail: bool, hubs: Hubs) -> float:
    """Walking time between two stops: distance / speed x detour factor, plus a platform penalty.

    The penalty applies when either stop is a rail platform (getting to or from the platform).
    """
    if distance < 0:
        raise ValueError(f"distance must be >= 0, got {distance}")
    seconds = distance / hubs.walk_speed_mps * hubs.detour_factor
    return seconds + (hubs.platform_penalty_s if involves_rail else 0.0)


def hub_radius_m(hubs: Hubs, *, rail_seed: bool) -> float:
    """Radius of a hub: the rail radius if its seed is a rail station, otherwise the bus radius."""
    return hubs.rail_hub_radius_m if rail_seed else hubs.bus_hub_radius_m


def within_hub_radius(distance: float, hubs: Hubs, *, rail_seed: bool) -> bool:
    """True if a stop this far from a hub's seed stop may join that hub."""
    return distance <= hub_radius_m(hubs, rail_seed=rail_seed)
