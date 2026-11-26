"""Load and check config.toml."""

import math
import tomllib
from dataclasses import dataclass
from pathlib import Path


class ConfigError(ValueError):
    """Bad or missing config value."""


@dataclass(frozen=True)
class Assumptions:
    down_payment: float
    annual_rate: float
    term_years: int
    manager_salary: float
    dscr_threshold: float


@dataclass(frozen=True)
class Weights:
    multiple: float
    dscr: float
    industry: float
    risk: float
    completeness: float


@dataclass(frozen=True)
class ScoringSettings:
    multiple_best: float
    multiple_worst: float
    dscr_best: float
    dscr_worst: float
    risk_flag_penalty: float
    sde_revenue_max: float
    min_years: float
    industry_default: float
    suspect_sde_cap: float


@dataclass(frozen=True)
class Config:
    assumptions: Assumptions
    weights: Weights
    scoring: ScoringSettings
    industry_scores: dict[str, float]


def _section(data: dict, name: str, cls):
    # Build one dataclass from one TOML table; every field is required.
    table = data.get(name)
    if not isinstance(table, dict):
        raise ConfigError(f"missing [{name}] section")
    values = {}
    for field in cls.__dataclass_fields__:
        if field not in table:
            raise ConfigError(f"missing {name}.{field}")
        value = table[field]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError(f"{name}.{field} must be a number, got {value!r}")
        values[field] = value
    return cls(**values)


def parse_config(data: dict) -> Config:
    assumptions = _section(data, "assumptions", Assumptions)
    weights = _section(data, "weights", Weights)
    scoring = _section(data, "scoring", ScoringSettings)

    if not 0 <= assumptions.down_payment <= 1:
        raise ConfigError("assumptions.down_payment must be between 0 and 1")
    if assumptions.annual_rate < 0:
        raise ConfigError("assumptions.annual_rate cannot be negative")
    if assumptions.term_years <= 0:
        raise ConfigError("assumptions.term_years must be above 0")

    total = sum(vars(weights).values())
    if not math.isclose(total, 1.0, abs_tol=1e-9):
        raise ConfigError(f"weights must add up to 1.0, got {total}")

    if scoring.multiple_best >= scoring.multiple_worst:
        raise ConfigError("scoring.multiple_best must be below multiple_worst")
    if not 0 <= scoring.suspect_sde_cap <= 100:
        raise ConfigError("scoring.suspect_sde_cap must be between 0 and 100")
    if scoring.dscr_best <= scoring.dscr_worst:
        raise ConfigError("scoring.dscr_best must be above dscr_worst")

    industries = data.get("industry_scores", {})
    if not isinstance(industries, dict):
        raise ConfigError("[industry_scores] must be a table")
    lookup = {}
    for key, value in industries.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError(f"industry_scores.{key} must be a number")
        lookup[key.strip().lower()] = float(value)

    return Config(assumptions, weights, scoring, lookup)


def load_config(path: str | Path) -> Config:
    path = Path(path)
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except FileNotFoundError:
        raise ConfigError(f"config file not found: {path}") from None
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"config file is not valid TOML: {e}") from None
    return parse_config(data)
