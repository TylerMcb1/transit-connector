"""Typed settings: environment variables (secrets, paths) and config/model.yaml (assumptions).

Environment settings come from the process environment or a local `.env` file (never committed).
Model assumptions come from `config/model.yaml` and are validated here so a bad edit fails loudly.
"""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODEL_CONFIG = REPO_ROOT / "config" / "model.yaml"


# --------------------------------------------------------------------------------------
# Environment (HANDOFF §3.2)
# --------------------------------------------------------------------------------------


class EnvSettings(BaseSettings):
    """Secrets and deployment settings. Unset secrets are None so local dev and CI work."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    cta_train_tracker_key: SecretStr | None = None
    cta_gtfs_rt_key: SecretStr | None = None
    metra_api_token: SecretStr | None = None

    r2_account_id: str | None = None
    r2_access_key_id: SecretStr | None = None
    r2_secret_access_key: SecretStr | None = None
    r2_bucket: str | None = None

    database_url: SecretStr | None = None  # Neon (from M6); unset = use DuckDB
    data_dir: Path = Path("./data")  # local data root; raw downloads go under data_dir/raw
    duckdb_path: Path = Path("./data/transit.duckdb")
    app_env: Literal["local", "prod"] = "local"


# --------------------------------------------------------------------------------------
# Model assumptions (config/model.yaml, HANDOFF §6–7)
# --------------------------------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class LoopPoint(_Strict):
    name: str
    lat: float
    lon: float


class Reference(_Strict):
    loop_point: LoopPoint
    projected_crs: str


class ServiceWindowSettings(_Strict):
    start: date | None = None  # None: the first Monday on or after the newest feed date
    days: int = Field(ge=1)
    skip_holiday_weeks: bool = True  # with start None: move past weeks with calendar exceptions


class Hubs(_Strict):
    rail_hub_radius_m: float = Field(gt=0)
    bus_hub_radius_m: float = Field(gt=0)
    walk_speed_mps: float = Field(gt=0)
    detour_factor: float = Field(ge=1)
    platform_penalty_s: float = Field(ge=0)


class Events(_Strict):
    min_buffer_s: float = Field(ge=0)
    max_wait_min: float = Field(gt=0)


class TransferScore(_Strict):
    breakpoints: list[tuple[float, float]]
    frequent_headway_min: float = Field(gt=0)

    @model_validator(mode="after")
    def _check_breakpoints(self) -> TransferScore:
        waits = [w for w, _ in self.breakpoints]
        if waits != sorted(waits) or len(set(waits)) != len(waits):
            raise ValueError("transfer_score.breakpoints waits must be strictly increasing")
        if any(not 0 <= s <= 10 for _, s in self.breakpoints):
            raise ValueError("transfer_score.breakpoints scores must be within [0, 10]")
        return self


class LinearFactor(_Strict):
    """W = base + span * x, for x in [0, 1]."""

    base: float = Field(gt=0)
    span: float = Field(ge=0)

    @property
    def range_ratio(self) -> float:
        return (self.base + self.span) / self.base


class DowntownFactor(LinearFactor):
    max_distance_km: float = Field(gt=0)


class ModeFactor(_Strict):
    train_train: float = Field(gt=0)
    bus_train: float = Field(gt=0)
    train_bus: float = Field(gt=0)
    bus_bus: float = Field(gt=0)

    @property
    def range_ratio(self) -> float:
        values = (self.train_train, self.bus_train, self.train_bus, self.bus_bus)
        return max(values) / min(values)


class TimeFactor(_Strict):
    peak: float = Field(gt=0)
    daytime: float = Field(gt=0)
    other: float = Field(gt=0)
    peak_windows: list[tuple[str, str]]
    daytime_window: tuple[str, str]
    weekend_has_peak: bool

    @property
    def range_ratio(self) -> float:
        values = (self.peak, self.daytime, self.other)
        return max(values) / min(values)


class FlowFactor(_Strict):
    aligned: float = Field(gt=0)
    not_aligned: float = Field(gt=0)
    include_metra: bool

    @property
    def range_ratio(self) -> float:
        return max(self.aligned, self.not_aligned) / min(self.aligned, self.not_aligned)


class Weights(_Strict):
    priority_mode: Literal["multiplicative", "lexicographic"]
    lexicographic_epsilon: float = Field(ge=0)
    potential: LinearFactor
    downtown: DowntownFactor
    mode: ModeFactor
    time: TimeFactor
    ridership: LinearFactor
    flow: FlowFactor

    def range_ratios(self) -> list[tuple[str, float]]:
        """Factor range ratios in the owner's priority order (§6.4)."""
        return [
            ("potential", self.potential.range_ratio),
            ("downtown", self.downtown.range_ratio),
            ("mode", self.mode.range_ratio),
            ("time", self.time.range_ratio),
            ("ridership", self.ridership.range_ratio),
            ("flow", self.flow.range_ratio),
        ]


class Catchment(_Strict):
    rail_m: float = Field(gt=0)
    bus_m: float = Field(gt=0)


class Elasticity(_Strict):
    low: float = Field(lt=0)
    central: float = Field(lt=0)
    high: float = Field(lt=0)


class Impact(_Strict):
    transfer_share: float = Field(ge=0, le=1)
    wait_floor_min: float = Field(gt=0)
    max_pair_change: float = Field(ge=0)
    elasticity: Elasticity
    car_replacement_share: float = Field(ge=0, le=1)
    car_g_co2_per_mile: float = Field(ge=0)
    weekday_to_annual: float = Field(gt=0)


class BoundsMin(_Strict):
    cta_rail: int = Field(ge=0)
    cta_bus: int = Field(ge=0)
    pace: int = Field(ge=0)
    metra: int = Field(ge=0)


class Optimizer(_Strict):
    bounds_min: BoundsMin
    metra_fixed_lines: list[str]
    min_layover_min: float = Field(ge=0)
    period_boundary_min_gap_ratio: float = Field(ge=0, le=1)
    service_periods: dict[str, tuple[str, str]]
    seed: int


class ModelConfig(_Strict):
    reference: Reference
    service_window: ServiceWindowSettings
    hubs: Hubs
    events: Events
    transfer_score: TransferScore
    weights: Weights
    catchment: Catchment
    impact: Impact
    optimizer: Optimizer


def load_model_config(path: Path = DEFAULT_MODEL_CONFIG) -> ModelConfig:
    """Load and validate config/model.yaml."""
    with path.open(encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    return ModelConfig.model_validate(raw)


@lru_cache(maxsize=1)
def get_model_config() -> ModelConfig:
    return load_model_config()


@lru_cache(maxsize=1)
def get_env_settings() -> EnvSettings:
    return EnvSettings()
