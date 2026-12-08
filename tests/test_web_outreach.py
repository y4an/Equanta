"""The broker outreach kit on the listing page: the card, its copy buttons and Mark as Contacted."""

import datetime
import html
import re
from dataclasses import replace

import pytest

from conftest import DEFAULT
from equanta import outreach, portfolio
from equanta.web.views import home, listing as listing_view, portfolio as portfolio_view
from test_web_site import Env, fake_views

P = DEFAULT.pipeline
TODAY = "2026-11-27"  # the site's clock in these tests


@pytest.fixture
def me():
    env = Env(views=fake_views(listing=listing_view.render, home=home.render, portfolio=portfolio_view.render))
    me = env.signed_in()
    me.env = env
    return me


def stored(me):
    return me.env.store_for("alice").read()["listings"][0]


def change(me, **kw):
    with me.env.store_for("alice").change() as data:
        if "gone" in kw:
            portfolio.mark_gone(data, 1, True, "2026-11-25")
        else:
            portfolio.set_status(data, 1, today=TODAY, max_note=1000, pipeline=P, **kw)


def card(body):
    start = body.index('aria-labelledby="bk"')
    start = body.rfind("<section", 0, start)
    return body[start: body.index("</section>", start)]


def contact_form(body):
    m = re.search(r'<form class="contacted[^>]*>.*?</form>', body, re.S)
    return m.group(0) if m else ""


def fields_of(form):
    # what a browser would send for this form
    return {n: html.unescape(v) for n, v in re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', form)}


# 8. the card

def test_the_card_has_its_ids_copy_buttons_and_the_note(me):
    body = me.get("/listing/1").body
    c = card(body)
    assert f"<h2 id=\"bk\">{outreach.HEADING}</h2>" in c
    assert '<pre id="broker-message" class="emailbox">' in c and 'data-copy="broker-message"' in c
    assert "Copy message" in c and "Copy script" in c and 'data-copy="broker-script"' in c
    assert re.search(r'<pre id="broker-script"[^>]* hidden', c)
    assert re.search(r'<a class="btn btn--secondary" href="mailto:\?subject=[^"]*&amp;body=[^"]*"', c)
    assert "Open in your email app" in c
    assert re.search(r"<ol[^>]*>.*<li>.*Why: ", c, re.S)
    assert html.escape(outreach.EXPLAIN) in c
    first = html.unescape(re.search(r'<pre id="broker-message"[^>]*>(.*?)</pre>', c, re.S).group(1))
    assert first.startswith("Hi,") and "https://example.test/l/0" in first
    # the copy button reads the plain script
    plain = html.unescape(re.search(r'<pre id="broker-script"[^>]*>(.*?)</pre>', c, re.S).group(1))
    assert plain.startswith("1. ") and "Why: " in plain


def test_the_card_sits_just_above_the_seller_questions_which_are_unchanged(me):
    body = me.get("/listing/1").body
    assert body.index('aria-labelledby="bk"') < body.index('aria-labelledby="sq"')
    sq = body[body.index('aria-labelledby="sq"'):]
    sq = sq[: sq.index("</section>")]
    assert '<h2 id="sq">Questions to send the seller</h2>' in sq
    assert '<pre id="seller-email" class="emailbox">' in sq and 'data-copy="seller-email"' in sq
    assert "Copy as email" in sq


@pytest.mark.parametrize("how", ["gone", "closed", "passed"])
def test_the_card_is_hidden_when_the_listing_is_gone_or_the_deal_is_over(me, how):
    assert 'aria-labelledby="bk"' in me.get("/listing/1").body
    change(me, **({"gone": True} if how == "gone" else {"status": how}))
    body = me.get("/listing/1").body
    assert 'aria-labelledby="bk"' not in body and "broker-message" not in body and "Mark as Contacted" not in body
    assert 'id="sq"' in body  # the seller email is still there


def test_the_card_stays_while_the_deal_moves_through_the_middle_stages(me):
    for stage in ("contacted", "nda", "cim", "loi", "diligence"):
        change(me, status=stage)
        assert 'aria-labelledby="bk"' in me.get("/listing/1").body, stage


def test_a_hostile_name_is_escaped_in_the_card_and_the_link():
    env = Env(views=fake_views(listing=listing_view.render, home=home.render, portfolio=portfolio_view.render))
    me = env.signed_in()
    with env.store_for("alice").change() as data:
        data["listings"][0]["fields"]["name"] = "<script>alert(1)</script>\r\nBcc: x@evil.test `tick`"
    c = card(me.get("/listing/1").body)
    assert "<script>" not in c and "&lt;script&gt;" in c
    href = re.search(r'href="(mailto:[^"]*)"', c).group(1)
    assert "<" not in href and "\r" not in href and "bcc=" not in href.lower() and "%0D" not in href.upper()


def test_a_mailto_over_the_cap_is_left_out_but_copy_stays():
    cfg = replace(DEFAULT, outreach=replace(DEFAULT.outreach, mailto_max_chars=20))
    env = Env(views=fake_views(listing=listing_view.render, home=home.render, portfolio=portfolio_view.render), cfg=cfg)
    c = card(env.signed_in().get("/listing/1").body)
    assert "mailto:" not in c and "Open in your email app" not in c
    assert 'data-copy="broker-message"' in c and 'data-copy="broker-script"' in c


# 9. Mark as Contacted

def test_the_button_shows_only_while_the_stage_is_new(me):
    body = me.get("/listing/1").body
    f = contact_form(body)
    assert "Mark as Contacted" in f and "Saves your stage as Contacted. It does not send anything." in body
    assert 'action="/listing/1/status#pipeline"' in f and 'name="status" value="contacted"' in f
    assert 'name="csrf"' in f
    for stage in ("contacted", "nda", "cim", "loi", "diligence"):
        change(me, status=stage)
        assert "Mark as Contacted" not in me.get("/listing/1").body, stage


def test_the_form_is_its_own_form_outside_the_pipeline_form(me):
    body = me.get("/listing/1").body
    start = body.index('<form class="controls')
    pipeline = body[start: body.index("</form>", start) + len("</form>")]
    assert 'id="pipeline"' in pipeline and "Mark as Contacted" not in pipeline
    assert contact_form(body) and body.index(contact_form(body)) > body.index(pipeline) + len(pipeline)
    f = contact_form(body)
    assert f.count("<form") == 1 and 'id="pipeline"' not in f


def test_posting_it_sets_contacted_adds_a_follow_up_and_keeps_the_note(me):
    change(me, note="my private note")
    f = fields_of(contact_form(me.get("/listing/1").body))
    due = (datetime.date.fromisoformat(TODAY) + datetime.timedelta(days=DEFAULT.outreach.follow_up_days)).isoformat()
    assert f["next_action"] == outreach.FOLLOW_UP and f["next_action_due"] == due
    r = me.post("/listing/1/status", {k: v for k, v in f.items() if k != "csrf"})
    assert r.status == 303
    s = stored(me)
    assert s["status"] == "contacted" and s["note"] == "my private note"
    assert s["next_action"] == outreach.FOLLOW_UP and s["next_action_due"] == due
    assert [h["status"] for h in s["status_history"]] == ["contacted"]
    assert "Mark as Contacted" not in me.get("/listing/1").body


def test_an_existing_next_step_is_kept_and_nothing_is_sent_for_it(me):
    change(me, next_action="Call about the lease", due="2026-12-20")
    f = fields_of(contact_form(me.get("/listing/1").body))
    assert "next_action" not in f and "next_action_due" not in f and "note" not in f
    me.post("/listing/1/status", {k: v for k, v in f.items() if k != "csrf"})
    s = stored(me)
    assert s["status"] == "contacted" and s["next_action"] == "Call about the lease"
    assert s["next_action_due"] == "2026-12-20"


def test_a_bad_csrf_token_is_refused_and_nothing_changes(me):
    f = fields_of(contact_form(me.get("/listing/1").body))
    before = stored(me).copy()
    r = me.post("/listing/1/status", {k: v for k, v in f.items() if k != "csrf"}, csrf="not-the-token")
    assert r.status != 303 and r.status >= 400
    assert stored(me) == before and stored(me).get("status", "new") == "new"
