"""Signed-in pages (listing, portfolio, settings) say things in plain words first.

A jargon term (SDE, DSCR, P/R, multiple, threshold, haircut) may appear only as the
bracketed second half of a plain phrase, e.g. "Cash flow (SDE)", never bare."""

import re
from dataclasses import replace
from pathlib import Path

import pytest

from conftest import DEFAULT
from equanta.models import FIELD_NAMES, gloss
from equanta.web.views import listing, portfolio as portfolio_view, settings
from equanta.web.views.assumptions import notes_from_toml
from test_web_views import KW, TODAY, build, fixture_entries, text

ROOT = Path(__file__).resolve().parents[1]
NOTES = notes_from_toml((ROOT / "config.toml").read_text(encoding="utf-8"))

# a term that stands alone: not "(SDE)" and not followed by its own explanation "(...)"
BARE = re.compile(r"(?<![\w/])(threshold|haircut)(?![\w/])|Debt safety\s*\d+\.\d\d", re.IGNORECASE)
TERM = re.compile(r"(?<![\w/])(SDE|DSCR|P/R|multiple)(?![\w/])", re.IGNORECASE)
# QoE may be used once its plain name has come first: "Quality of earnings (QoE) review ..." then "A QoE review ..."
QOE = re.compile(r"(?<![\w/])QoE(?![\w/])", re.IGNORECASE)
QOE_DEFINED = "quality of earnings (qoe)"
# "(add-back haircut)" is the table's plain heading with the term in brackets
OK_HAIRCUT = re.compile(r"\(add-back haircut\)")


def bare_terms(visible: str) -> list[str]:
    """Every jargon term in the text that has no plain words in front of it."""
    found = [m.group(0) for m in TERM.finditer(visible) if _is_bare(visible, m)]
    cleaned = OK_HAIRCUT.sub("", visible)
    qoe = [m.group(0) for m in QOE.finditer(visible) if QOE_DEFINED not in visible[: m.end() + 1].lower()]
    return found + [m.group(0) for m in BARE.finditer(cleaned)] + qoe


def _is_bare(visible: str, m: re.Match) -> bool:
    after = visible[m.end():]
    in_brackets = visible[m.start() - 1: m.start()] == "(" and after.startswith(")")
    return not in_brackets and not after.startswith(" (")


@pytest.fixture(scope="module")
def results():
    # every fixture row: clean, messy, capped, no debt, and the rest
    return build(fixture_entries(A={"status": "contacted"}, D={"gone": "2026-11-26"}))


def all_listing_pages(results, cfg=DEFAULT):
    return {r.listing.label: listing.render(i, len(results), r, cfg, TODAY, **KW) for i, r in enumerate(results, 1)}


# --- the checker itself ---------------------------------------------------------------

def test_checker_flags_bare_terms_and_accepts_glossed_ones():
    assert bare_terms("Cash flow (SDE) and loan cover (DSCR)") == []
    assert bare_terms("SDE is 62% of revenue") == ["SDE"]
    assert bare_terms("DSCR 0.98 is below 1.25") == ["DSCR"]
    assert bare_terms("Debt safety 1.54") != []
    assert bare_terms("the DSCR threshold") != []
    assert bare_terms("If earnings are lower (add-back haircut)") == []
    assert bare_terms("a haircut of 10%") == ["haircut"]
    assert bare_terms("Quality of earnings (QoE) review needed. A QoE review is when") == []
    assert bare_terms("A QoE review is when") == ["QoE"]
    assert bare_terms("A QoE review. Quality of earnings (QoE) review needed.") == ["QoE"]


def test_gloss_puts_plain_words_first():
    assert gloss("SDE is 62% of revenue") == "Cash flow (SDE) is 62% of revenue"
    assert gloss("price is 0.78x SDE") == "price is 0.78x cash flow (SDE)"
    assert gloss("Equanta flags DSCR under 1.25× by default.") == "Equanta flags loan cover (DSCR) under 1.25× by default."
    assert gloss("A multiple outside this range") == "A price ÷ earnings (multiple) outside this range"
    assert gloss("P/R is high") == "Price ÷ sales (P/R) is high"


def test_gloss_leaves_glossed_text_alone():
    for t in ("Cash flow (SDE) is 62%", "Loan cover (DSCR) 1.54", "the SDE (the owner earnings figure)",
              "sdes and dscrs", "nothing to change"):
        assert gloss(t) == t
    assert gloss(gloss("SDE and DSCR")) == gloss("SDE and DSCR")


def test_sde_field_label_is_plain_first_on_the_page():
    assert gloss(FIELD_NAMES["sde"]) == "Cash flow (SDE)"


# --- the pages --------------------------------------------------------------------------

def test_every_listing_page_has_no_bare_jargon(results):
    for label, out in all_listing_pages(results).items():
        assert bare_terms(text(out)) == [], label


def test_listing_page_shows_the_debt_part_with_its_meaning(results):
    out = text(listing.render(1, len(results), results[0], DEFAULT, TODAY, **KW))
    ratio = f"{results[0].metrics.dscr:.2f}"
    assert f"Covers the loan {ratio}× (DSCR)" in out
    assert not re.search(r"Debt safety\s*" + re.escape(ratio), out)


def test_listing_page_numbers_field_is_plain_first(results):
    out = text(listing.render(1, len(results), results[0], DEFAULT, TODAY, **KW))
    assert "Cash flow (SDE)" in out and "Name" in out


def test_capped_listing_names_cash_flow_not_bare_sde(results):
    capped = next(r for r in results if r.capped)
    out = text(listing.render(1, len(results), capped, DEFAULT, TODAY, **KW))
    assert "guard against an inflated cash flow (SDE)" in out
    assert bare_terms(out) == []


def test_flags_read_in_plain_words(results):
    flagged = next(r for r in results if any("SDE" in f or "DSCR" in f for f in r.shown_flags))
    out = text(listing.render(1, len(results), flagged, DEFAULT, TODAY, **KW))
    assert bare_terms(out) == []
    # the stored flag text is untouched
    assert any("SDE" in f or "DSCR" in f for f in flagged.shown_flags)


def test_numbers_stay_the_same(results):
    # plain words change the wording only: every score and metric on the page is unchanged
    r = results[0]
    out = text(listing.render(1, len(results), r, DEFAULT, TODAY, **KW))
    assert f"{r.total:.1f}" in out and f"{r.metrics.dscr:.2f}" in out and f"{r.metrics.multiple:.2f}" in out


def test_portfolio_page_has_no_bare_jargon(results):
    assert bare_terms(text(portfolio_view.render(results, [], DEFAULT, TODAY, **KW))) == []


def test_settings_page_has_no_bare_jargon_with_the_real_notes():
    out = settings.render(DEFAULT, [], None, notes=NOTES, **KW)
    assert bare_terms(text(out)) == []


def test_settings_page_has_no_bare_jargon_without_notes():
    assert bare_terms(text(settings.render(DEFAULT, [], None, **KW))) == []


def test_settings_rows_in_plain_words():
    out = text(settings.render(DEFAULT, [], None, notes=NOTES, **KW))
    assert "Counted in loan cover (DSCR)" in out
    assert "Typical price ÷ earnings (multiple)" in out
    assert "A price ÷ earnings (multiple) outside this range" in out


def test_settings_still_shows_the_same_numbers():
    out = text(settings.render(DEFAULT, [], None, notes=NOTES, **KW))
    a = DEFAULT.assumptions
    assert f"{a.dscr_threshold:g}×" in out and f"{DEFAULT.scoring.multiple_best:g}×" in out


def test_memo_disclaimer_line_is_unchanged():
    from equanta.report import DISCLAIMER
    assert DISCLAIMER == ("Screening only. Verify tax returns, bank statements, and quality of earnings "
                          "with a lawyer and accountant before any purchase.")


def test_no_debt_listing_page_is_plain(results):
    # the same listing with no loan: nothing about loan cover reads as a bare term
    nodebt = replace(DEFAULT, assumptions=replace(DEFAULT.assumptions, down_payment=1.0))
    res = build(fixture_entries(), cfg=nodebt)
    for label, out in all_listing_pages(res, nodebt).items():
        assert bare_terms(text(out)) == [], label


def test_gloss_never_nests_brackets():
    assert gloss("DSCR here is 1.54 (SDE minus a manager's salary)") == \
        "Loan cover (DSCR) here is 1.54 (cash flow minus a manager's salary)"


def test_no_page_has_nested_brackets(results):
    pages = [text(o) for o in all_listing_pages(results).values()]
    pages.append(text(settings.render(DEFAULT, [], None, notes=NOTES, **KW)))
    nested = re.compile(r"\([^()]*\([^()]*\)[^()]*\)")
    for t in pages:
        assert not nested.search(t), nested.search(t).group(0)


def test_settings_has_no_stray_punctuation_before_a_comma():
    out = text(settings.render(DEFAULT, [], None, notes=NOTES, **KW))
    assert not re.search(r"[.!?],", out)
    assert "Used only when a fixed salary is chosen, or when revenue is missing." in out


def test_the_score_table_writes_the_price_multiple_like_the_rest_of_the_page(results):
    # the glance says "Price is 2.81×"; the table said "2.81x" and "100 at 2.00x": same digits, the page's × sign
    for label, out in all_listing_pages(results).items():
        t = text(out)
        assert not re.search(r"\d[x](?![a-z])", t), label
    t = text(listing.render(1, len(results), results[0], DEFAULT, TODAY, **KW))
    assert re.search(r"Price vs market\s*\d\.\d\d× \(", t) and re.search(r"100 at \d\.\d\d×, 0 at \d\.\d\d×", t)
    # the glance line shows on a listing whose price part is strong or weak (the commercial cleaning row; plumbing's is middling now)
    c = next(i for i, r in enumerate(results) if r.listing.name.endswith("Commercial Cleaning"))
    t = text(listing.render(c + 1, len(results), results[c], DEFAULT, TODAY, **KW))
    assert re.search(r"Price is \d\.\d\d×", t)  # two decimals, like the table


def test_the_seller_email_says_owner_earnings_first(results):
    t = text(listing.render(1, len(results), results[0], DEFAULT, TODAY, **KW))
    assert "add-backs behind the owner earnings (SDE)" in t and "the owner earnings figure" not in t


def test_settings_industries_mark_each_multiple_median_or_average():
    out = text(settings.render(DEFAULT, [], None, notes=NOTES, **KW))
    assert "Typical price ÷ earnings (multiple)" in out
    assert "2.24× (median)" in out and "2.80× (average)" in out  # plumbing (BizBuySell) and HVAC (an average)
    assert "Median multiple" not in out
