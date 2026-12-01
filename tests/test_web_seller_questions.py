"""The listing page: "If earnings are lower" table and "Questions to send the seller" with Copy as email."""

import html as htmllib
import re

import pytest

from conftest import DEFAULT
from equanta.haircut import EXPLAIN, HEADING, haircut_table
from equanta.models import gloss
from equanta.seller_email import HEADING as ASK_HEADING, email_body
from test_web_realsite import real_env
from test_web_views import STATIC, section, text
from test_web_views_listing import by_letter, page, results_with


def test_haircut_section_renders_every_step():
    out, _, r = page(results_with())
    sec = section(out, 'id="hc"')
    assert HEADING in text(sec) and EXPLAIN in text(sec)
    steps = haircut_table(r, DEFAULT).rows
    assert len(steps) == 1 + len(DEFAULT.stress.haircuts)
    rows = re.findall(r"<tr>.*?</tr>", sec, re.S)
    assert len(rows) == 1 + len(steps)  # head row plus one per step
    assert "As listed" in rows[1]
    for cut, row in zip(DEFAULT.stress.haircuts, rows[2:]):
        assert f"{cut:.0%}" in row
    assert f"{DEFAULT.assumptions.dscr_threshold:g}" in text(sec)


def test_haircut_na_says_why():
    out, _, _ = page(results_with(), "J")  # J has no SDE
    sec = section(out, 'id="hc"')
    assert "n/a" in text(sec) and "<td" not in sec


@pytest.mark.parametrize("letter", ["H", "I"])
def test_haircut_says_why_when_debt_is_unknown(letter):
    out, _, _ = page(results_with(), letter)
    assert "Loan cover (DSCR) and cash return are n/a: needs debt service, see above." in text(section(out, 'id="hc"'))


def test_haircut_has_no_reason_line_when_debt_is_known():
    out, _, _ = page(results_with(), "B")
    assert "are n/a:" not in section(out, 'id="hc"')


def test_questions_section_has_the_email_and_a_copy_button():
    out, _, r = page(results_with(), "G")  # G has red flags
    sec = section(out, 'id="sq"')
    assert ASK_HEADING in text(sec)
    m = re.search(r'<pre id="seller-email"[^>]*>(.*?)</pre>', sec, re.S)
    assert m and htmllib.unescape(m.group(1)).strip() == gloss(email_body(r)).strip()
    # the existing copy button reads the element it names
    assert 'data-copy="seller-email"' in sec and "Copy as email" in text(sec)
    assert 'type="button"' in sec


def test_questions_section_for_a_listing_without_flags_still_copyable():
    out, _, r = page(results_with(), "B")
    assert not r.red_flags
    assert 'data-copy="seller-email"' in section(out, 'id="sq"')


def test_hostile_text_is_escaped_in_the_email():
    evil = '<script>alert(1)</script>'
    out, _, _ = page(results_with(G={"quotes": {}}), "G")
    assert evil not in out
    # the listing name is part of the email
    results = results_with()
    _, r = by_letter(results, "G")
    r.listing.name = evil
    from equanta.web.views import listing as view
    html = view.render(1, 1, r, DEFAULT, "2026-11-30", nonce="n", csrf="c", account="a@b.test")
    assert evil not in html and "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_no_inline_script_style_or_handler_added():
    out, _, _ = page(results_with(), "G")
    tags = re.findall(r"<script\b[^>]*>", out)
    assert sum(1 for t in tags if "src=" in t) == 2  # app.js and the account menu, as before
    assert not re.search(r"\sstyle=|\son[a-z]+=", out) and "javascript:" not in out
    # the copy button is in app.js already; nothing new to load
    assert "[data-copy]" in (STATIC / "app.js").read_text(encoding="utf-8")


def test_route_renders_signed_in():
    e = real_env()
    b = e.signed_in()
    r = b.get("/listing/1")
    assert r.status == 200
    assert 'id="hc"' in r.body and 'id="sq"' in r.body and 'data-copy="seller-email"' in r.body
    # the page's own CSP forbids inline script, and the page needs none
    assert "script-src 'self' 'nonce-" in r.csp and "'unsafe-inline'" not in r.csp.split("script-src")[1].split(";")[0]
    nonce = r.nonce
    for tag in re.findall(r"<script\b[^>]*>", r.body):
        assert f'nonce="{nonce}"' in tag


def test_route_is_still_private():
    e = real_env()
    r = e.browser().get("/listing/1")
    assert (r.status, r.location) == (303, "/signin")
