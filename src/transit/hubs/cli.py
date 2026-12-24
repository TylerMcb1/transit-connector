"""Command line for the hub model: `uv run python -m transit.hubs <command>`.

build          build hubs and route pairs from the local database, store them, write GeoJSON
spot-check     build hubs and check the known places in config/hub_spot_checks.yaml
record-fixture record the rows around the spot-check places for CI (maintainers)
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path

from transit.hubs.clustering import HubKind
from transit.hubs.export import hub_geojson, hub_tables, write_geojson
from transit.hubs.network import HubNetwork, load_hub_network
from transit.hubs.recording import record_spot_check_rows
from transit.hubs.spot_check import (
    DEFAULT_SPOT_CHECKS,
    format_result,
    load_spot_checks,
    run_spot_checks,
)
from transit.service_window import resolve_service_window
from transit.settings import DEFAULT_MODEL_CONFIG, REPO_ROOT, get_env_settings, load_model_config
from transit.storage.duckdb_repo import DuckDBRepo

DEFAULT_GEOJSON = Path("data/hubs.geojson")
DEFAULT_SPOT_GEOJSON = Path("data/spot_check.geojson")
DEFAULT_FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hub_spot_check"
DEFAULT_FIXTURE_RADIUS_M = 1600.0


def summary(network: HubNetwork) -> list[str]:
    """Counts describing a built network, one per line."""
    transfer = [h for h in network.hubs if h.kind is HubKind.TRANSFER]
    station = [h for h in network.hubs if h.kind is HubKind.IN_STATION]
    with_pairs = [h for h in transfer if network.pair_counts[h.hub_id]]
    networks = Counter(p.network.value for p in network.pairs)
    modes = Counter(p.mode_pair.value for p in network.pairs)
    agencies = Counter(s.agency_key for s in network.stops)
    w = network.window
    return [
        f"service window: {w.start} to {w.end} ({w.days} days)",
        f"stops: {len(network.stops):,} ("
        + ", ".join(f"{a} {n:,}" for a, n in sorted(agencies.items()))
        + f"; {sum(s.is_rail for s in network.stops):,} rail stations)",
        f"transfer hubs: {len(transfer):,} ({len(with_pairs):,} with at least one route pair, "
        f"{sum(h.is_cross_agency for h in transfer):,} cross-agency, "
        f"{sum(h.has_rail for h in transfer):,} with rail)",
        f"in-station hubs: {len(station):,}",
        f"route pairs: {len(network.pairs):,} ("
        + ", ".join(f"{k} {v:,}" for k, v in sorted(networks.items()))
        + ")",
        "  by mode pair: " + ", ".join(f"{k} {v:,}" for k, v in sorted(modes.items())),
    ]


def _open(args: argparse.Namespace) -> DuckDBRepo:
    path: Path = args.db or get_env_settings().duckdb_path
    if not path.exists():
        raise SystemExit(
            f"no database at {path}; load feeds first with "
            "`uv run python -m transit.ingest.gtfs --agency <cta|metra|pace>`"
        )
    return DuckDBRepo(path)


def cmd_build(args: argparse.Namespace) -> int:
    config = load_model_config(args.config)
    with _open(args) as repo:
        start = time.perf_counter()
        network = load_hub_network(repo, config)
        built = time.perf_counter() - start
        print("\n".join(summary(network)))
        print(f"built in {built:.1f}s")
        if not args.no_store:
            repo.replace_hubs(hub_tables(network))
            counts = repo.hub_table_counts()
            print("stored: " + ", ".join(f"{t} {n:,}" for t, n in counts.items()))
    if args.geojson:
        write_geojson(hub_geojson(network), args.geojson)
        print(f"wrote {args.geojson}")
    return 0


def cmd_spot_check(args: argparse.Namespace) -> int:
    config = load_model_config(args.config)
    checks = load_spot_checks(args.checks)
    with _open(args) as repo:
        network = load_hub_network(repo, config)
    results = run_spot_checks(network, checks)
    for r in results:
        print(format_result(r))
        if args.notes and r.place.note:
            print(f"      note: {r.place.note}")
        print()
    passed = sum(r.passed for r in results)
    print(f"{passed} of {len(results)} spot checks passed")
    if args.geojson:
        ids = [r.hub.hub_id for r in results if r.hub is not None]
        write_geojson(hub_geojson(network, ids, include_stops=True), args.geojson)
        print(f"wrote {args.geojson} (the spot-check hubs and their stops)")
    return 0 if passed == len(results) else 1


def cmd_record_fixture(args: argparse.Namespace) -> int:
    config = load_model_config(args.config)
    checks = load_spot_checks(args.checks)
    with _open(args) as repo:
        window = resolve_service_window(repo, config.service_window)
        counts = record_spot_check_rows(
            repo,
            checks,
            window,
            config.reference.projected_crs,
            args.out,
            radius_m=args.radius_m,
            recorded_on=date.today(),
        )
    print(f"wrote {args.out}: " + ", ".join(f"{f} {n:,} rows" for f, n in counts.items()))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m transit.hubs", description=__doc__)
    parser.formatter_class = argparse.RawDescriptionHelpFormatter
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", type=Path, help="DuckDB file (default: DUCKDB_PATH)")
    common.add_argument("--config", type=Path, default=DEFAULT_MODEL_CONFIG)
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build", parents=[common], help="build, store and export hubs")
    build.add_argument("--geojson", type=Path, default=DEFAULT_GEOJSON, help="GeoJSON output")
    build.add_argument("--no-store", action="store_true", help="do not write the hub tables")
    build.set_defaults(run=cmd_build)

    spot = sub.add_parser("spot-check", parents=[common], help="check the known hubs")
    spot.add_argument("--checks", type=Path, default=DEFAULT_SPOT_CHECKS)
    spot.add_argument("--notes", action="store_true", help="print each place's note")
    spot.add_argument(
        "--geojson",
        type=Path,
        nargs="?",
        const=DEFAULT_SPOT_GEOJSON,
        help=f"also write the spot-check hubs and their stops (default {DEFAULT_SPOT_GEOJSON})",
    )
    spot.set_defaults(run=cmd_spot_check)

    record = sub.add_parser("record-fixture", parents=[common], help="record rows for CI")
    record.add_argument("--checks", type=Path, default=DEFAULT_SPOT_CHECKS)
    record.add_argument("--out", type=Path, default=DEFAULT_FIXTURE_DIR)
    record.add_argument("--radius-m", type=float, default=DEFAULT_FIXTURE_RADIUS_M)
    record.set_defaults(run=cmd_record_fixture)

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    return int(args.run(args))


if __name__ == "__main__":
    sys.exit(main())
