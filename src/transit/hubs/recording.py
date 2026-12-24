"""Record the repo rows around the spot-check places, so CI can run the spot checks.

CI never downloads agency feeds, and a raw GTFS extract around eight places would still be
hundreds of thousands of stop times. The hub build only reads two kinds of row from the repo,
stop service and rail steps, already summed over the service window, so those are what is
recorded: every row for a stop within `radius_m` of a spot-check station. The radius has to
reach well past one hub, because which stops seed hubs nearby depends on their own neighbors.
"""

from __future__ import annotations

import csv
import types
import typing
from dataclasses import fields
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from transit.hubs.geo import Projector, distance_m
from transit.hubs.spot_check import SpotChecks
from transit.hubs.stops import RAIL_ROUTE_TYPES, build_hub_stops
from transit.storage.repo import RailStepRow, ServiceWindow, StopServiceRow, TransitRepo

STOP_SERVICE_FILE = "stop_service.csv"
RAIL_STEPS_FILE = "rail_steps.csv"
RECORDING_FILE = "recording.yaml"


def _stop_key(row: StopServiceRow, rail_platforms: set[tuple[str, str]]) -> str:
    """The hub stop a row belongs to: its parent station for a rail platform, else itself."""
    merged = (row.agency_key, row.stop_id) in rail_platforms and row.parent_id
    return f"{row.agency_key}:{row.parent_id if merged else row.stop_id}"


def _write_rows(path: Path, row_type: type, rows: list[Any]) -> None:
    names = [f.name for f in fields(row_type)]
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(names)
        for r in rows:
            writer.writerow(["" if (v := getattr(r, n)) is None else v for n in names])


def _parser(annotation: Any) -> tuple[type, bool]:
    """(base type, optional) for a field annotated `T` or `T | None`."""
    if isinstance(annotation, types.UnionType):
        (base,) = (a for a in typing.get_args(annotation) if a is not type(None))
        return base, True
    return annotation, False


def _read_rows[T](path: Path, row_type: type[T]) -> list[T]:
    hints = typing.get_type_hints(row_type)
    parsers = {name: _parser(hint) for name, hint in hints.items()}
    rows: list[T] = []
    with path.open(encoding="utf-8", newline="") as f:
        for raw in csv.DictReader(f):
            values: dict[str, Any] = {}
            for name, text in raw.items():
                base, optional = parsers[name]
                values[name] = None if optional and text == "" else base(text)
            rows.append(row_type(**values))
    return rows


def record_spot_check_rows(
    repo: TransitRepo,
    checks: SpotChecks,
    window: ServiceWindow,
    projected_crs: str,
    out_dir: Path,
    *,
    radius_m: float,
    recorded_on: date,
) -> dict[str, int]:
    """Write stop service and rail step rows near the spot-check stations to `out_dir`.

    Returns the number of rows written per file.
    """
    stop_rows = repo.stop_service(window)
    stops = {s.key: s for s in build_hub_stops(stop_rows, Projector(projected_crs))}
    centers = [stops[k].xy for place in checks.places for k in place.stations if k in stops]
    keep = {k for k, s in stops.items() if any(distance_m(s.xy, c) <= radius_m for c in centers)}

    rail_platforms = {
        (r.agency_key, r.stop_id)
        for r in stop_rows
        if r.parent_id and r.route_type in RAIL_ROUTE_TYPES
    }
    kept_stops = [r for r in stop_rows if _stop_key(r, rail_platforms) in keep]
    kept_steps = [
        r
        for r in repo.rail_steps(RAIL_ROUTE_TYPES, window)
        if f"{r.agency_key}:{r.stop_key}" in keep
    ]

    out_dir.mkdir(parents=True, exist_ok=True)
    _write_rows(out_dir / STOP_SERVICE_FILE, StopServiceRow, kept_stops)
    _write_rows(out_dir / RAIL_STEPS_FILE, RailStepRow, kept_steps)
    meta = {
        "recorded_on": recorded_on.isoformat(),
        "service_window": {"start": window.start.isoformat(), "end": window.end.isoformat()},
        "radius_m": radius_m,
        "feeds": [
            {"agency": f.agency_key, "feed_date": f.feed_date.isoformat(), "sha256": f.sha256}
            for f in repo.list_feeds()
        ],
    }
    with (out_dir / RECORDING_FILE).open("w", encoding="utf-8") as f:
        yaml.safe_dump(meta, f, sort_keys=False)
    return {STOP_SERVICE_FILE: len(kept_stops), RAIL_STEPS_FILE: len(kept_steps)}


def read_spot_check_rows(
    fixture_dir: Path,
) -> tuple[list[StopServiceRow], list[RailStepRow], ServiceWindow]:
    """The rows and service window written by `record_spot_check_rows`."""
    with (fixture_dir / RECORDING_FILE).open(encoding="utf-8") as f:
        meta = yaml.safe_load(f)
    window = ServiceWindow(
        date.fromisoformat(meta["service_window"]["start"]),
        date.fromisoformat(meta["service_window"]["end"]),
    )
    return (
        _read_rows(fixture_dir / STOP_SERVICE_FILE, StopServiceRow),
        _read_rows(fixture_dir / RAIL_STEPS_FILE, RailStepRow),
        window,
    )
