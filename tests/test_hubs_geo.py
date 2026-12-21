"""Distance and walk-time maths for hubs (pure functions; no database)."""

from __future__ import annotations

import math

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pyproj import Geod

from transit.hubs.geo import Projector, distance_m, hub_radius_m, walk_seconds, within_hub_radius
from transit.settings import Hubs, load_model_config

CLARK_LAKE = (-87.630886, 41.885737)  # (lon, lat)


@pytest.fixture(scope="module")
def hubs() -> Hubs:
    return load_model_config().hubs


@pytest.fixture(scope="module")
def projector() -> Projector:
    return Projector(load_model_config().reference.projected_crs)


@pytest.mark.parametrize("azimuth", [0, 45, 90, 135, 180, 270])
def test_projected_distance_matches_true_distance(projector: Projector, azimuth: int) -> None:
    """A point exactly 200 m away (on the ellipsoid) measures 200 m, in any direction."""
    lon, lat, _ = Geod(ellps="WGS84").fwd(*CLARK_LAKE, azimuth, 200.0)
    d = distance_m(projector.project(*CLARK_LAKE), projector.project(lon, lat))
    assert d == pytest.approx(200.0, abs=0.2)  # UTM scale error is about 0.04% here


def test_raw_degrees_would_distort_east_west_distances(projector: Projector) -> None:
    """Why we project: treating degrees as equal-sized stretches east-west by about 34%."""
    lon, lat, _ = Geod(ellps="WGS84").fwd(*CLARK_LAKE, 90, 200.0)  # due east
    naive = math.hypot(lon - CLARK_LAKE[0], lat - CLARK_LAKE[1]) * 111_320
    assert naive > 260


@given(
    x1=st.floats(-1e5, 1e5),
    y1=st.floats(-1e5, 1e5),
    x2=st.floats(-1e5, 1e5),
    y2=st.floats(-1e5, 1e5),
)
def test_distance_is_symmetric_and_non_negative(x1: float, y1: float, x2: float, y2: float) -> None:
    d = distance_m((x1, y1), (x2, y2))
    assert d >= 0
    assert d == distance_m((x2, y2), (x1, y1))


def test_distance_to_self_is_zero() -> None:
    assert distance_m((5.0, 7.0), (5.0, 7.0)) == 0.0


@pytest.mark.parametrize(
    ("distance", "involves_rail", "expected"),
    [
        (0.0, False, 0.0),
        (120.0, False, 130.0),  # 120 m / 1.2 m/s x 1.3 detour
        (120.0, True, 190.0),  # + 60 s platform penalty
        (0.0, True, 60.0),  # same spot, but a platform is still involved
        (200.0, False, 200.0 / 1.2 * 1.3),
    ],
)
def test_walk_seconds_defaults(
    hubs: Hubs, distance: float, involves_rail: bool, expected: float
) -> None:
    assert walk_seconds(distance, involves_rail=involves_rail, hubs=hubs) == pytest.approx(expected)


def test_walk_seconds_rejects_negative_distance(hubs: Hubs) -> None:
    with pytest.raises(ValueError, match="distance"):
        walk_seconds(-1.0, involves_rail=False, hubs=hubs)


@given(a=st.floats(0, 5000), b=st.floats(0, 5000))
def test_walk_time_grows_with_distance_and_rail_adds_the_penalty(a: float, b: float) -> None:
    h = load_model_config().hubs
    lo, hi = sorted((a, b))
    assert walk_seconds(lo, involves_rail=False, hubs=h) <= walk_seconds(
        hi, involves_rail=False, hubs=h
    )
    assert walk_seconds(a, involves_rail=True, hubs=h) - walk_seconds(
        a, involves_rail=False, hubs=h
    ) == pytest.approx(h.platform_penalty_s)


@pytest.mark.parametrize(
    ("rail_seed", "distance", "inside"),
    [
        (True, 0.0, True),
        (True, 400.0, True),
        (True, 400.01, False),
        (False, 199.99, True),
        (False, 200.0, True),
        (False, 200.01, False),
    ],
)
def test_hub_radius_is_400_m_for_rail_seeds_and_200_m_for_bus_seeds(
    hubs: Hubs, rail_seed: bool, distance: float, inside: bool
) -> None:
    assert within_hub_radius(distance, hubs, rail_seed=rail_seed) is inside


def test_hub_radius_m_picks_by_seed_type(hubs: Hubs) -> None:
    assert hub_radius_m(hubs, rail_seed=True) == hubs.rail_hub_radius_m
    assert hub_radius_m(hubs, rail_seed=False) == hubs.bus_hub_radius_m
