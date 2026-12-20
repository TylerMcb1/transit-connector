"""config/model.yaml loads, validates, and keeps the owner's priority order (HANDOFF §6.4, §12)."""

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from transit.settings import DEFAULT_MODEL_CONFIG, EnvSettings, load_model_config


def test_model_config_loads() -> None:
    config = load_model_config()
    assert config.reference.loop_point.name == "Clark/Lake"
    assert config.hubs.rail_hub_radius_m == 400
    assert config.hubs.bus_hub_radius_m == 200
    assert config.impact.car_replacement_share == 1.0


def test_priority_range_ratios_strictly_decreasing() -> None:
    """A config edit must not silently reorder the priorities (3.00 > 2.33 > ... > 1.15)."""
    ratios = load_model_config().weights.range_ratios()
    values = [r for _, r in ratios]
    assert values == sorted(values, reverse=True)
    assert len(set(values)) == len(values), f"ratios must be strictly decreasing: {ratios}"


def test_flow_boost_preserves_mode_order() -> None:
    """A commute-aligned train→bus pair must still rank below an unboosted bus→train pair."""
    w = load_model_config().weights
    assert w.mode.train_bus * w.flow.aligned < w.mode.bus_train


def test_unknown_key_rejected(tmp_path: Path) -> None:
    raw = yaml.safe_load(DEFAULT_MODEL_CONFIG.read_text(encoding="utf-8"))
    raw["hubs"]["rail_hub_radius_meters"] = 500  # typo of an existing key
    bad = tmp_path / "model.yaml"
    bad.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ValidationError):
        load_model_config(bad)


def test_env_settings_defaults_without_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    env = EnvSettings(_env_file=None)
    assert env.database_url is None
    assert env.app_env == "local"
