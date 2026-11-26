import copy
import tomllib
from pathlib import Path

import pytest

from screenr.config import ConfigError, load_config, parse_config

ROOT = Path(__file__).resolve().parents[1]


def base_data():
    with (ROOT / "config.toml").open("rb") as f:
        return tomllib.load(f)


def test_default_config_loads():
    cfg = load_config(ROOT / "config.toml")
    a = cfg.assumptions
    assert (a.down_payment, a.annual_rate, a.term_years) == (0.20, 0.10, 10)
    assert (a.manager_salary, a.dscr_threshold) == (80000, 1.25)
    assert cfg.weights.multiple == 0.30
    assert cfg.scoring.industry_default == 50


def test_industry_keys_are_lowercased():
    data = base_data()
    data["industry_scores"] = {"HVAC ": 70}
    assert parse_config(data).industry_scores == {"hvac": 70.0}


def test_weights_must_sum_to_one():
    data = base_data()
    data["weights"]["multiple"] = 0.5
    with pytest.raises(ConfigError, match="add up to 1.0"):
        parse_config(data)


def test_missing_value_is_error():
    data = copy.deepcopy(base_data())
    del data["assumptions"]["annual_rate"]
    with pytest.raises(ConfigError, match="assumptions.annual_rate"):
        parse_config(data)


def test_non_numeric_value_is_error():
    data = base_data()
    data["assumptions"]["term_years"] = "ten"
    with pytest.raises(ConfigError, match="must be a number"):
        parse_config(data)


def test_missing_file_is_error(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.toml")
