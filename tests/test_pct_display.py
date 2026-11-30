"""Percentages keep their precision (12.5%, not 12%) and whole numbers have no trailing zero."""
from dataclasses import replace

import pytest

from conftest import DEFAULT
from equanta.memo import render_memo
from equanta.models import Listing, pct_text
from equanta.report import assumptions_line
from equanta.scoring import score_listing
from equanta.web.views import home, listing as listing_view


def _listing(pct):
    return Listing(row=2, name="Note Co", asking_price=600_000, revenue=1_500_000, sde=200_000,
                   industry="HVAC", years_in_business=10, reason_for_sale="retiring",
                   seller_financing_pct=pct)


@pytest.mark.parametrize("share, text", [
    (0.125, "12.5%"), (0.12, "12%"), (0.1, "10%"), (0, "0%"), (1, "100%"), (0.0625, "6.25%"),
    (0.07, "7%"), (0.0725, "7.25%"), (0.075, "7.5%"), (0.3333333, "33.33%"),
])
def test_pct_text(share, text):
    assert pct_text(share) == text


def test_memo_shows_a_12_5_percent_seller_note():
    text = render_memo(1, 1, score_listing(_listing(0.125), DEFAULT), DEFAULT)
    assert "| seller_financing_pct |" in text and "12.5%" in text


def test_listing_page_shows_a_12_5_percent_seller_note():
    r = score_listing(_listing(0.125), DEFAULT)
    assert listing_view._field_value(r, "seller_financing_pct") == "12.5%"


def test_home_panel_shows_12_5_percent_and_a_correct_loan_label():
    r = score_listing(_listing(0.125), DEFAULT)
    html = home._panel_sums(r, DEFAULT)
    assert "Seller note, 12.5% of price" in html
    # the loan is after the down payment AND the seller note
    assert "Loan after 20% down and the seller note" in html


def test_home_panel_without_a_note_keeps_the_plain_loan_label():
    html = home._panel_sums(score_listing(_listing(None), DEFAULT), DEFAULT)
    assert "Loan after 20% down<" in html and "and the seller note" not in html


def test_settings_numbers_keep_their_decimals():
    cfg = replace(DEFAULT, assumptions=replace(DEFAULT.assumptions, down_payment=0.125))
    assert "12.5% down" in assumptions_line(cfg)
