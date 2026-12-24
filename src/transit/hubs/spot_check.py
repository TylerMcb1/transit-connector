"""Spot checks: known places whose hubs the model must get right.

Each place names the rail station that stands for it and what its transfer hub must hold
(other stations, lines, agencies, mode pairs). The list lives in `config/hub_spot_checks.yaml`.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict

from transit.hubs.clustering import STATION_HUB_PREFIX, Hub
from transit.hubs.export import line_names
from transit.hubs.network import HubNetwork
from transit.hubs.pairs import ModePair, RoutePair
from transit.settings import REPO_ROOT

DEFAULT_SPOT_CHECKS = REPO_ROOT / "config" / "hub_spot_checks.yaml"


class Place(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    station: str
    with_stations: tuple[str, ...] = ()
    apart_from: tuple[str, ...] = ()
    lines: tuple[str, ...] = ()
    agencies: tuple[str, ...] = ()
    mode_pairs: tuple[ModePair, ...] = ()
    note: str = ""

    @property
    def stations(self) -> tuple[str, ...]:
        """Every station the check refers to."""
        return (self.station, *self.with_stations, *self.apart_from)


class SpotChecks(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    places: tuple[Place, ...]


def load_spot_checks(path: Path = DEFAULT_SPOT_CHECKS) -> SpotChecks:
    with path.open(encoding="utf-8") as f:
        return SpotChecks.model_validate(yaml.safe_load(f))


@dataclass(frozen=True)
class SpotCheckResult:
    place: Place
    hub: Hub | None  # the station's transfer hub; None if the station has none
    pairs: tuple[RoutePair, ...] = ()  # at that hub and the in-station hubs of its stations
    failures: tuple[str, ...] = field(default=())

    @property
    def passed(self) -> bool:
        return not self.failures


def _single_hub(network: HubNetwork, station: str) -> tuple[Hub | None, str | None]:
    hubs = network.transfer_hub_of.get(station, [])
    if not hubs:
        return None, f"{station} has no service in the window, so it is in no hub"
    if len(hubs) > 1:
        ids = ", ".join(h.hub_id for h in hubs)
        return None, f"{station}'s lines are split across transfer hubs {ids}"
    return hubs[0], None


def check_place(network: HubNetwork, place: Place) -> SpotCheckResult:
    """Check one place against the network; every unmet expectation is one failure."""
    hub, problem = _single_hub(network, place.station)
    if hub is None:
        return SpotCheckResult(place, None, failures=(problem or "no hub",))

    failures: list[str] = []
    member_keys = {m.stop.key for m in hub.members}
    for other in place.with_stations:
        if other not in member_keys:
            found, why = _single_hub(network, other)
            where = f"it is in {found.hub_id} ({found.name})" if found else why
            failures.append(f"{other} should be in this hub, but {where}")
    for other in place.apart_from:
        if other in member_keys:
            failures.append(f"{other} should be in a different hub, but it is in this one")
        elif other not in network.transfer_hub_of:
            failures.append(f"{other} has no service in the window, so it is in no hub")

    lines = set(line_names(hub.services))
    if missing := sorted(set(place.lines) - lines):
        failures.append(f"missing lines: {', '.join(missing)}")
    if missing := sorted(set(place.agencies) - hub.agencies):
        failures.append(f"missing agencies: {', '.join(missing)}")

    hub_ids = {hub.hub_id} | {
        f"{STATION_HUB_PREFIX}{m.stop.key}" for m in hub.members if m.stop.is_rail
    }
    pairs = tuple(p for p in network.pairs if p.hub_id in hub_ids)
    modes = {p.mode_pair for p in pairs}
    if missing_modes := [m.value for m in place.mode_pairs if m not in modes]:
        failures.append(f"no route pairs for: {', '.join(missing_modes)}")
    return SpotCheckResult(place, hub, pairs, tuple(failures))


def run_spot_checks(network: HubNetwork, checks: SpotChecks) -> list[SpotCheckResult]:
    return [check_place(network, place) for place in checks.places]


def format_result(result: SpotCheckResult) -> str:
    """A few lines describing one place's hub and whether it passed."""
    place, hub = result.place, result.hub
    head = f"{'PASS' if result.passed else 'FAIL'}  {place.name}"
    if hub is None:
        return "\n".join([head, *(f"      ✗ {f}" for f in result.failures)])
    rail = [f"{m.stop.name} ({m.distance_m:.0f} m)" for m in hub.members if m.stop.is_rail]
    modes = Counter(p.mode_pair.value for p in result.pairs)
    cross = sum(p.network.value == "cross_network" for p in result.pairs)
    lines = line_names(hub.services)
    rail_lines = line_names([rd for m in hub.members if m.stop.is_rail for rd in m.services])
    out = [
        head,
        f"      hub {hub.hub_id}, seeded by {hub.name}: {len(hub.members)} stops, "
        f"agencies {', '.join(sorted(hub.agencies))}",
        f"      rail stations: {'; '.join(rail)}",
        f"      lines: {len(lines)} ({len(rail_lines)} rail: {', '.join(rail_lines)})",
        f"      route pairs: {len(result.pairs)} ({cross} between agencies); "
        + ", ".join(f"{m} {n}" for m, n in sorted(modes.items())),
    ]
    out.extend(f"      ✗ {f}" for f in result.failures)
    return "\n".join(out)
