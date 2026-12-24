"""Write a hub network out: rows for the database, and GeoJSON for maps.

GeoJSON coordinates are [longitude, latitude], rounded to 6 decimals (about 0.1 m).
"""

from __future__ import annotations

import json
from collections.abc import Collection
from pathlib import Path
from typing import Any

from transit.hubs.clustering import Hub, HubKind
from transit.hubs.network import HubNetwork
from transit.hubs.pairs import RoutePair
from transit.hubs.stops import HubStop, RouteDirection
from transit.storage.repo import (
    HubMemberRow,
    HubMemberServiceRow,
    HubRow,
    HubTables,
    RoutePairRow,
)

type Feature = dict[str, Any]

# Map styling for stop points: the hub's seed, other rail stations, bus stops.
_MARKER_COLOR = {"seed": "#c0392b", "rail": "#2c3e50", "bus": "#7f8c8d"}
_MARKER_SIZE = {"seed": "large", "rail": "medium", "bus": "small"}


def _direction_order(rd: RouteDirection) -> tuple[str, str, int]:
    return (rd.agency_key, rd.route_id, -1 if rd.direction_id is None else rd.direction_id)


def line_names(services: Collection[RouteDirection]) -> list[str]:
    """Each line once, as "agency:route", sorted."""
    return sorted({f"{rd.agency_key}:{rd.route_id}" for rd in services})


def _pair_row(p: RoutePair) -> RoutePairRow:
    r1, r2 = p.from_service, p.to_service
    return RoutePairRow(
        hub_id=p.hub_id,
        from_stop=p.from_stop,
        from_agency=r1.agency_key,
        from_route=r1.route_id,
        from_direction=r1.direction_id,
        to_stop=p.to_stop,
        to_agency=r2.agency_key,
        to_route=r2.route_id,
        to_direction=r2.direction_id,
        distance_m=p.distance_m,
        walk_s=p.walk_s,
        network=p.network.value,
        mode_pair=p.mode_pair.value,
        from_loop=tuple(sorted(d.value for d in p.from_loop)),
        to_loop=tuple(sorted(d.value for d in p.to_loop)),
    )


def hub_tables(network: HubNetwork) -> HubTables:
    """The rows `TransitRepo.replace_hubs` stores for this network."""
    hubs: list[HubRow] = []
    members: list[HubMemberRow] = []
    services: list[HubMemberServiceRow] = []
    for hub in network.hubs:
        seed = hub.seed
        hubs.append(
            HubRow(
                hub_id=hub.hub_id,
                kind=hub.kind.value,
                name=hub.name,
                seed_stop=seed.key,
                lat=seed.lat,
                lon=seed.lon,
                agencies=tuple(sorted(hub.agencies)),
                has_rail=hub.has_rail,
                members=len(hub.members),
                route_pairs=network.pair_counts[hub.hub_id],
            )
        )
        for m in hub.members:
            s = m.stop
            members.append(
                HubMemberRow(
                    hub.hub_id, s.key, s.agency_key, s.name, s.lat, s.lon, s.is_rail, m.distance_m
                )
            )
            services.extend(
                HubMemberServiceRow(hub.hub_id, s.key, rd.agency_key, rd.route_id, rd.direction_id)
                for rd in sorted(m.services, key=_direction_order)
            )
    pairs = [_pair_row(p) for p in network.pairs]
    return HubTables(network.window, hubs, members, services, pairs)


def _point(stop: HubStop) -> dict[str, Any]:
    return {"type": "Point", "coordinates": [round(stop.lon, 6), round(stop.lat, 6)]}


def hub_feature(hub: Hub, route_pairs: int) -> Feature:
    """One hub as a point at its seed stop, with its member stops listed in the properties."""
    return {
        "type": "Feature",
        "id": hub.hub_id,
        "geometry": _point(hub.seed),
        "properties": {
            "feature": "hub",
            "hub_id": hub.hub_id,
            "kind": hub.kind.value,
            "name": hub.name,
            "agencies": sorted(hub.agencies),
            "cross_agency": hub.is_cross_agency,
            "has_rail": hub.has_rail,
            "lines": line_names(hub.services),
            "member_count": len(hub.members),
            "route_pairs": route_pairs,
            "members": [
                {
                    "stop_key": m.stop.key,
                    "name": m.stop.name,
                    "agency": m.stop.agency_key,
                    "rail": m.stop.is_rail,
                    "distance_m": round(m.distance_m, 1),
                    "lines": line_names(m.services),
                }
                for m in hub.members
            ],
        },
    }


def stop_feature(hub: Hub, index: int) -> Feature:
    """Member `index` of a hub as its own point, so a map can show every stop in the hub."""
    m = hub.members[index]
    role = "seed" if index == 0 else ("rail" if m.stop.is_rail else "bus")
    return {
        "type": "Feature",
        "id": f"{hub.hub_id}|{m.stop.key}",
        "geometry": _point(m.stop),
        "properties": {
            "feature": "stop",
            "hub_id": hub.hub_id,
            "hub_name": hub.name,
            "stop_key": m.stop.key,
            "name": m.stop.name,
            "agency": m.stop.agency_key,
            "rail": m.stop.is_rail,
            "seed": index == 0,
            "distance_m": round(m.distance_m, 1),
            "lines": line_names(m.services),
            # Read by geojson.io and other viewers that follow the simplestyle spec.
            "marker-color": _MARKER_COLOR[role],
            "marker-size": _MARKER_SIZE[role],
        },
    }


def hub_geojson(
    network: HubNetwork,
    hub_ids: Collection[str] | None = None,
    *,
    include_stops: bool = False,
) -> dict[str, Any]:
    """A FeatureCollection of hubs (all of them, or only `hub_ids`), optionally with their stops.

    Hubs come in network order: transfer hubs, then in-station hubs. With `include_stops`, each
    hub is followed by one point per member stop.
    """
    wanted = None if hub_ids is None else set(hub_ids)
    features: list[Feature] = []
    for hub in network.hubs:
        if wanted is not None and hub.hub_id not in wanted:
            continue
        features.append(hub_feature(hub, network.pair_counts[hub.hub_id]))
        if include_stops and hub.kind is HubKind.TRANSFER:
            features.extend(stop_feature(hub, i) for i in range(len(hub.members)))
    return {
        "type": "FeatureCollection",
        "properties": {
            "service_window": [network.window.start.isoformat(), network.window.end.isoformat()]
        },
        "features": features,
    }


def write_geojson(collection: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(collection, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
