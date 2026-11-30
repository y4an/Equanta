"""Questions to send the seller: built only from the memo's red flags."""

from conftest import DEFAULT, ROOT, SPEC
from equanta.ingest import read_listings
from equanta.memo import render_memo
from equanta.models import Listing
from equanta.scoring import score_all, score_listing
from equanta.seller_email import ASKS, GREETING, HEADING, SIGN_OFF, email_body, questions


def listing(**kw):
    base = dict(row=2, name="Test Co", asking_price=600_000, revenue=1_500_000, sde=200_000,
                industry="HVAC", years_in_business=10, reason_for_sale="retiring")
    base.update(kw)
    return Listing(**base)


def flagged():
    # 2 years, no reason for sale, and an SDE margin over the limit
    return score_listing(listing(years_in_business=2, reason_for_sale=None, sde=900_000), SPEC)


def test_body_has_greeting_name_flags_and_documents():
    r = flagged()
    body = email_body(r)
    assert body.startswith(GREETING)
    assert "[seller's name]" in GREETING and "[your name]" in SIGN_OFF
    assert "Test Co" in body
    assert questions(r)
    for f in questions(r):
        assert f"- {f}" in body
    for a in ASKS:
        assert f"- {a}" in body
    assert body.rstrip().endswith(SIGN_OFF)


def test_only_existing_red_flags_are_used():
    r = flagged()
    assert set(questions(r)) <= set(r.red_flags)
    assert "No reason for sale given" in questions(r)
    assert any("Only 2 years in business" in q for q in questions(r))


def test_no_internal_wording_in_the_body():
    # the capped-score reason is Equanta's wording, not a question for a seller
    body = email_body(flagged()).lower()
    for word in ("scores capped", "equanta", "on paper", "full picture", "screening only"):
        assert word not in body


def test_machine_notes_and_own_loan_math_are_left_out():
    rows = read_listings(ROOT / "fixtures" / "sample_listings.csv")
    seen = 0
    for r in score_all(rows, DEFAULT):
        qs = questions(r)
        seen += len(qs)
        assert not [q for q in qs if q.startswith("DSCR ") or q.partition(": ")[0] in r.metrics.notes]
        assert set(qs) <= set(r.red_flags)
    assert seen  # the fixtures do have questions


def test_no_flags_still_has_the_document_asks():
    r = score_listing(listing(), SPEC)
    assert questions(r) == []
    body = email_body(r)
    assert "Test Co" in body and all(f"- {a}" in body for a in ASKS)


def test_memo_has_the_section():
    r = flagged()
    text = render_memo(1, 1, r, SPEC)
    assert f"## {HEADING}" in text
    sec = text.split(f"## {HEADING}")[1].split("\n## ")[0]
    assert "Only 2 years in business" in sec and "No reason for sale given" in sec
    assert "seller's name" in sec
    assert text.index("## Red flags to verify") < text.index(f"## {HEADING}")
    assert text.rstrip().endswith("with a lawyer and accountant before any purchase.")


def test_memo_does_not_let_a_hostile_name_become_markup():
    text = render_memo(1, 1, score_listing(listing(name="<b>X</b>", years_in_business=1), SPEC), SPEC)
    assert "<b>X</b>" not in text
