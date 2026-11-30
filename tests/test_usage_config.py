"""The [usage] settings."""

import pytest

from conftest import ROOT
from equanta.config import ConfigError, load_config, parse_config
from test_config import base_data


def test_usage_settings_load():
    cfg = load_config(ROOT / "config.toml")
    assert (cfg.usage.keep_months, cfg.usage.recent_days, cfg.usage.timeout_seconds) == (13, 30, 2)


@pytest.mark.parametrize("key", ["keep_months", "recent_days", "timeout_seconds"])
@pytest.mark.parametrize("bad", [0, -1, 1.5, True, "13"])
def test_usage_settings_must_be_whole_numbers_above_zero(key, bad):
    data = base_data()
    data["usage"][key] = bad
    with pytest.raises(ConfigError, match=f"usage.{key}"):
        parse_config(data)
