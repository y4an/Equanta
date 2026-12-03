"""The [plans] settings: the two plans and the free week, as the front page and Pricing page word them."""

import copy

import pytest

from conftest import DEFAULT, ROOT, SPEC
from equanta.config import ConfigError, parse_config
from test_config import base_data


def test_plans_load_from_the_shipped_settings():
    p = DEFAULT.plans
    assert (p.trial_days, p.reminder_days, p.charge_report_days) == (7, 3, 7)
    assert (p.gold.name, p.gold.monthly, p.gold.yearly, p.gold.checks, p.gold.deep_dives, p.gold.ratings) == (
        "Gold", 49, 390, 150, 2, 30)
    assert (p.diamond.name, p.diamond.monthly, p.diamond.yearly, p.diamond.checks, p.diamond.deep_dives,
            p.diamond.ratings) == ("Diamond", 99, 790, 500, 8, 100)
    assert SPEC.plans == DEFAULT.plans  # the spec file carries the same plans, so SPEC tests can use them


def test_every_plan_number_has_a_source_or_an_assumption_marker():
    # config.toml rule: researched or chosen values name their source; the rest say ASSUMPTION
    for path in (ROOT / "config.toml", ROOT / "tests" / "spec_config.toml"):
        text = path.read_text()
        block = text[text.index("\n[plans]"):text.index("\n[site]")]
        settings = [ln for ln in block.splitlines() if "=" in ln and not ln.startswith(("name", " ", "#"))]
        assert len(settings) == 15
        for line in settings:
            assert "#" in line, f"no source comment on: {line}"
        assert block.count("Chairman, 2026-12-03") >= 11
        assert block.count("ASSUMPTION") == 2  # the worked example's two made-up numbers


def _change(**path_value):
    data = copy.deepcopy(base_data())
    for dotted, value in path_value.items():
        node = data["plans"]
        *head, last = dotted.split("__")
        for part in head:
            node = node[part]
        node[last] = value
    return data


@pytest.mark.parametrize("key", ["trial_days", "reminder_days", "charge_report_days", "example_listings", "example_months"])
@pytest.mark.parametrize("bad", [0, -1, 1.5, True, "7"])
def test_whole_numbers_above_zero(key, bad):
    with pytest.raises(ConfigError, match=f"plans.{key}"):
        parse_config(_change(**{key: bad}))


def test_the_reminder_cannot_come_after_the_first_charge():
    with pytest.raises(ConfigError, match="reminder_days"):
        parse_config(_change(reminder_days=8))


@pytest.mark.parametrize("field", ["checks", "deep_dives", "ratings"])
@pytest.mark.parametrize("bad", [0, 2.5, True, "150"])
def test_allowances_are_whole_numbers_above_zero(field, bad):
    with pytest.raises(ConfigError, match=f"plans.gold.{field}"):
        parse_config(_change(**{f"gold__{field}": bad}))


@pytest.mark.parametrize("field", ["monthly", "yearly"])
@pytest.mark.parametrize("bad", [0, -5, True, "49"])
def test_prices_are_above_zero(field, bad):
    with pytest.raises(ConfigError, match=f"plans.gold.{field}"):
        parse_config(_change(**{f"gold__{field}": bad}))


def test_a_yearly_plan_must_cost_less_than_twelve_months():
    # otherwise the page's "Save x%" would be false
    with pytest.raises(ConfigError, match="plans.gold.yearly must be below twelve months"):
        parse_config(_change(gold__yearly=588))


def test_diamond_is_the_bigger_plan():
    with pytest.raises(ConfigError, match="diamond must cost more"):
        parse_config(_change(diamond__monthly=49, diamond__yearly=390))
    with pytest.raises(ConfigError, match="plans.diamond.checks must be above"):
        parse_config(_change(diamond__checks=150))


def test_missing_plan_or_name_is_refused():
    data = copy.deepcopy(base_data())
    del data["plans"]["diamond"]
    with pytest.raises(ConfigError, match=r"\[plans.diamond\]"):
        parse_config(data)
    with pytest.raises(ConfigError, match="plans.gold.name"):
        parse_config(_change(gold__name="  "))
    data = copy.deepcopy(base_data())
    del data["plans"]
    with pytest.raises(ConfigError, match=r"\[plans\]"):
        parse_config(data)
