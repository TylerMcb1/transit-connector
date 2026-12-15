"""Nightly batch entry point, run by GitHub Actions (HANDOFF §4).

Steps (added milestone by milestone):
  1. download static GTFS (CTA, Metra, Pace) + ridership          (M1, M3)
  2. build hubs, baseline TQI, optimizer run, simulations         (M2–M4, M8)
  3. aggregate yesterday's realtime Parquet from R2               (M5)
  4. write DuckDB file -> R2 (M1–M5) | Neon (M6+)
  5. write precomputed JSON/Parquet artifacts -> R2

Usage: uv run python jobs/nightly.py [--config PATH]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from transit.settings import DEFAULT_MODEL_CONFIG, get_env_settings, load_model_config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=DEFAULT_MODEL_CONFIG)
    args = parser.parse_args(argv)

    config = load_model_config(args.config)
    env = get_env_settings()
    print(f"config OK ({args.config})")
    print(f"app_env={env.app_env}; priority_mode={config.weights.priority_mode}")
    print("No pipeline steps implemented yet (M0).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
