"""Broker outreach kit: a short first message and a call script, built only from the listing's own data."""

import re
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import pytest

from conftest import DEFAULT, ROOT, SPEC
from equanta import outreach
from equanta.config import ConfigError, load_config
from equanta.memo import render_memo
from equanta.models import Issue, Listing, OutsideFigure
from equanta.outreach import ALWAYS, Ask, asks, call_script, first_message, mailto_href, offered
from equanta.report import DISCLAIMER, money
from equanta.scoring import score_listing
from equanta.seller_email import ASKS

CONFIG = ROOT / "config.toml"
URL = "https://example.test/biz/42"


def listing(**kw):
    # a clean listing: every field present, nothing odd, seller financing stated
    base = dict(row=2, name="Test Co", asking_price=600_000, revenue=1_500_000, sde=200_000,
                industry="HVAC", years_in_business=10, reason_for_sale="retiring", seller_financing_pct=0.1)
    base.update(kw)
    return Listing(**base)


def result(cfg=SPEC, **kw):
    return score_listing(listing(**kw), cfg)


def keys(r, cfg=SPEC):
    return [a.key for a in asks(r, cfg)]


def outside(field, value="20"):
    return OutsideFigure(field=field, value=value, kind="estimate", eff_kind="estimate", stale=False,
                         quote="about so many", source_url="https://example.test/x", source_title="Somewhere",
                         as_of="2026", added="2026-12-01", used=True)


# 1. the message: greeting, no names, three placeholders

def test_message_starts_hi_has_no_names_and_exactly_three_placeholders():
    r = result(source_url=URL)
    msg = first_message(r, SPEC)
    assert msg.startswith("Hi,\n")
    assert re.findall(r"\[[^\]]*\]", msg) == [
        "[One line about you: how you plan to pay and when you could move.]", "[your times]", "[your name]"]
    assert "Test Co" in msg and URL in msg
    for a in ASKS:  # same documents as the seller email
        assert f"- {a}" in msg
    assert msg.rstrip().endswith("Thanks,\n[your name]")
    low = msg.lower()
    for word in ("score", "verdict", "equanta", "red flag", "screening"):
        assert word not in low


# 2. every number comes from the listing's own fields

def test_every_number_in_the_message_is_from_the_listing():
    r = result(name="Test Co", source_url="https://example.test/biz")
    msg = first_message(r, SPEC)
    assert f"(listed at {money(600_000)})" in msg
    assert set(re.findall(r"\d[\d,]*", msg)) == {"600,000"}  # nothing else: no score, no margin, no count


def test_a_blank_or_outside_filled_price_is_not_quoted():
    blank = first_message(result(asking_price=None), SPEC)
    assert "listed at" not in blank and "$" not in blank
    filled = score_listing(listing(asking_price=450_000, outside=[outside("asking_price", "450000")]), SPEC)
    msg = first_message(filled, SPEC)
    assert "listed at" not in msg and "450" not in msg
    assert "price" in keys(filled)  # we ask for it instead


def test_a_link_only_if_safe_and_a_missing_name_falls_back():
    assert "http" not in first_message(result(), SPEC)  # no link on a CSV listing
    bad = first_message(result(source_url="javascript:alert(1)"), SPEC)
    assert "javascript" not in bad
    unnamed = first_message(score_listing(listing(name=None, row=7), SPEC), SPEC)
    assert 'looking at "your listing"' in unnamed and "row" not in unnamed  # never our own row label


# 3. each trigger fires on a built listing, not on a clean one

TRIGGERS = {
    "reason": dict(reason_for_sale=None),
    "addbacks": dict(sde=900_000),
    "check": dict(asking_price=20_000_000),
    "years": dict(years_in_business=None),
    "revenue": dict(revenue=None),
    "sde": dict(sde=None),
    "price": dict(asking_price=None),
    "financing": dict(seller_financing_pct=None),
    "industry": dict(industry=None),
}


@pytest.mark.parametrize("key", TRIGGERS)
def test_each_trigger_fires_on_its_listing_and_not_on_a_clean_one(key):
    assert key in keys(result(**TRIGGERS[key]))
    assert key not in keys(result())


def test_a_few_years_and_an_outside_years_figure_ask_about_years():
    assert "years" in keys(result(years_in_business=2))
    r = score_listing(listing(years_in_business=20, outside=[outside("years_in_business")]), SPEC)
    assert "years" in keys(r)
    assert "years" not in keys(result(years_in_business=20))


def test_thin_loan_cover_asks_about_seller_financing():
    r = result(sde=90_000)  # the worked example: dscr far below the threshold
    assert r.metrics.dscr is not None and r.metrics.dscr < SPEC.assumptions.dscr_threshold
    assert "financing" in keys(r)


def test_an_unreadable_field_is_asked_in_the_listings_own_words_cut_at_60():
    raw = "about " + "x" * 80
    r = score_listing(listing(issues=[Issue("established_year", raw, "not a 4-digit year")]), SPEC)
    ask = next(a for a in asks(r, SPEC) if a.key == "data_established_year")
    assert ask.text.startswith('The listing shows "about xxx') and "established year" in ask.text
    assert "x" * 55 not in ask.text and "x" * 54 in ask.text  # 60 characters: "about " and 54 x
    assert ask.why == "Equanta could not read this field."
    assert not [a for a in asks(result(), SPEC) if a.key.startswith("data_")]


def test_a_data_issue_on_a_field_already_asked_about_adds_no_second_question():
    r = score_listing(listing(revenue=None, issues=[Issue("revenue", "lots", "not a number")]), SPEC)
    assert keys(r).count("revenue") == 1 and not [k for k in keys(r) if k.startswith("data_")]


def test_a_clean_listing_gets_only_the_two_always_questions_and_no_gap_block():
    r = result(source_url=URL)
    assert keys(r) == [a.key for a in ALWAYS] == ["documents", "next_steps"]
    assert "A few points" not in first_message(r, SPEC)
    assert [a.key for a in call_script(r, SPEC)] == ["documents", "next_steps"]


# 4 and 5. caps and order

def everything_wrong():
    return score_listing(listing(
        reason_for_sale=None, sde=2_000_000, revenue=1_500_000, asking_price=40_000_000, years_in_business=None,
        industry=None, seller_financing_pct=None,
        issues=[Issue("established_year", "abc", "not a 4-digit year")]), SPEC)


def test_script_is_capped_and_the_gap_block_holds_three_in_table_order():
    r = everything_wrong()
    assert keys(r)[:3] == ["reason", "addbacks", "check"]
    msg = first_message(r, SPEC)
    block = msg.split("A few points I'd like to understand:\n")[1].split("\n\n")[0].split("\n")
    assert len(block) == SPEC.outreach.message_asks == 3
    assert block == [f"- {a.text}" for a in asks(r, SPEC)[:3]]
    one = replace(SPEC, outreach=replace(SPEC.outreach, message_asks=1))
    assert first_message(r, one).count("\n- ") == 1 + len(ASKS)
    tight = replace(SPEC, outreach=replace(SPEC.outreach, script_max=4))
    assert [a.key for a in call_script(r, tight)][-2:] == ["documents", "next_steps"]
    assert len(call_script(r, tight)) == 4


def test_everything_wrong_at_once_stays_within_twelve_with_the_always_two_last():
    r = everything_wrong()
    script = call_script(r, SPEC)
    assert len(script) <= SPEC.outreach.script_max == 12
    assert [a.key for a in script][-2:] == ["documents", "next_steps"]
    assert all(isinstance(a, Ask) and a.text and a.why for a in script)
    assert len({a.key for a in script}) == len(script)


# 6. hostile text

HOSTILE = "<script>alert(1)</script>\r\nBcc: x@evil.test `tick`"


def test_a_hostile_name_is_one_clean_line_and_the_mailto_cannot_add_headers():
    r = result(name=HOSTILE, source_url=URL)
    msg = first_message(r, SPEC)
    assert "\r" not in msg and "Bcc: x@evil.test" in msg.split("\n")[2]  # kept on the one line, as plain text
    href = mailto_href(r, SPEC)
    assert href.startswith("mailto:?") and "\r" not in href and "\n" not in href
    assert "%0D" not in href.upper()
    parts = parse_qs(urlsplit(href).query, keep_blank_values=True)
    assert set(parts) == {"subject", "body"}  # no bcc, cc or to
    assert "\n" not in parts["subject"][0] and "bcc=" not in href.lower()
    assert parts["body"][0] == msg


def test_the_memo_escapes_a_hostile_name_and_raw_value():
    r = score_listing(listing(name=HOSTILE, issues=[Issue("established_year", "<b>`x`</b>", "not a 4-digit year")]), SPEC)
    memo = render_memo(1, 1, r, SPEC, "2026-12-08")
    part = memo.split("## Contact the broker")[1].split("\n## ")[0]
    assert "<script>" not in part and "<b>" not in part and "`tick`" not in part and "`x`" not in part
    assert "\\<script\\>" in part and "\\`tick\\`" in part and "\\<b\\>" in part


# 7. the mailto link has a cap

def test_a_mailto_above_the_cap_is_empty_and_at_it_is_not():
    r = result(source_url=URL)
    full = mailto_href(r, SPEC)
    assert full and len(full) <= SPEC.outreach.mailto_max_chars
    small = replace(SPEC, outreach=replace(SPEC.outreach, mailto_max_chars=len(full) - 1))
    assert mailto_href(r, small) == ""
    just = replace(SPEC, outreach=replace(SPEC.outreach, mailto_max_chars=len(full)))
    assert mailto_href(r, just) == full


# gone / Bought / Passed

@pytest.mark.parametrize("kw,shown", [({}, True), (dict(status="new"), True), (dict(status="contacted"), True),
                                      (dict(status="closed"), False), (dict(status="passed"), False),
                                      (dict(gone="2026-11-25"), False)])
def test_the_kit_is_offered_only_for_a_live_open_deal(kw, shown):
    assert offered(listing(**kw)) is shown


# 10. memo section; scores untouched

def test_memo_has_the_section_and_still_ends_with_the_exact_disclaimer():
    r = everything_wrong()
    memo = render_memo(1, 1, r, SPEC, "2026-12-08")
    assert "## Contact the broker" in memo
    part = memo.split("## Contact the broker")[1].split("\n## ")[0]
    assert outreach.EXPLAIN in part
    assert "> Hi,  " in part and "1. " in part and "Why: " in part
    assert memo.index("## Contact the broker") > memo.index("## Questions to send the seller")
    assert memo.rstrip().endswith(DISCLAIMER)
    assert DISCLAIMER == ("Screening only. Verify tax returns, bank statements, and quality of earnings "
                          "with a lawyer and accountant before any purchase.")


def test_the_memo_leaves_the_kit_out_when_the_deal_is_over():
    memo = render_memo(1, 1, result(status="passed"), SPEC, "2026-12-08")
    assert "## Contact the broker" not in memo and memo.rstrip().endswith(DISCLAIMER)


def test_building_the_kit_never_changes_a_score():
    r = everything_wrong()

    def snap():
        return (r.total, r.raw_total, [p.points for p in r.parts], list(r.red_flags), r.metrics.dscr)

    before = snap()
    asks(r, SPEC), first_message(r, SPEC), call_script(r, SPEC), mailto_href(r, SPEC)
    render_memo(1, 1, r, SPEC, "2026-12-08")
    assert snap() == before


# 11. config

def test_the_limits_are_in_config_with_a_reason_each():
    o = DEFAULT.outreach
    assert (o.message_asks, o.script_max, o.follow_up_days, o.mailto_max_chars) == (3, 12, 3, 1800)
    for path in (CONFIG, ROOT / "tests" / "spec_config.toml"):
        block = path.read_text().split("[outreach]")[1].split("\n[")[0]
        assert block.count("ASSUMPTION") == 4
    assert SPEC.outreach == o


@pytest.mark.parametrize("key", ["message_asks", "script_max", "follow_up_days", "mailto_max_chars"])
@pytest.mark.parametrize("value", ["0", "-1", "1.5", '"3"', "true"])
def test_bad_outreach_settings_are_refused(tmp_path, key, value):
    out = [f"{key} = {value}" if line.startswith(f"{key} = ") else line for line in CONFIG.read_text().splitlines()]
    bad = tmp_path / "c.toml"
    bad.write_text("\n".join(out))
    with pytest.raises(ConfigError, match=f"outreach.{key}"):
        load_config(bad)


def test_a_missing_outreach_table_is_refused(tmp_path):
    bad = tmp_path / "c.toml"
    bad.write_text(CONFIG.read_text().replace("[outreach]", "[outreach_gone]"))
    with pytest.raises(ConfigError, match="outreach"):
        load_config(bad)
