"""The deal pipeline on the pages: listing form, portfolio tags and filter, dashboard Next up, Mac page."""

import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import quote

import pytest

from conftest import DEFAULT, ROOT
from equanta import portfolio
from equanta.page import render_page
from equanta.scoring import score_all
from test_web_site import Env, fake_views
from test_web_views import CSRF, KW, TODAY, section
from equanta.web.views import home, listing as listing_view, portfolio as portfolio_view

P = DEFAULT.pipeline
STAGES = list(portfolio.STATUSES)
ACTION = "Call the broker about the lease"
FIELDS = dict(name="Test HVAC", asking_price="$1.2M", revenue="2,500,000", sde="400k",
              industry="HVAC", years_in_business="12", reason_for_sale="Retiring")


def built(*specs, today="2026-11-20"):
    """Scored results for listings given as dicts: name, gone, and set_status arguments."""
    data = portfolio.empty()
    for i, spec in enumerate(specs, 1):
        spec = dict(spec)
        name = spec.pop("name", f"Biz {i}")
        gone = spec.pop("gone", False)
        portfolio.add(data, {**FIELDS, "name": name}, source_url=f"https://example.test/{i}", today="2026-11-01")
        if spec:
            portfolio.set_status(data, i, today=spec.pop("changed", today), max_note=1000, pipeline=P, **spec)
        if gone:
            portfolio.mark_gone(data, i, True, "2026-11-25")
    return score_all(portfolio.to_listings(data), DEFAULT)


# --- the listing form, through the real site ---

@pytest.fixture
def me():
    env = Env(views=fake_views(listing=listing_view.render, home=home.render, portfolio=portfolio_view.render))
    me = env.signed_in()
    me.env = env
    return me


def stored(me):
    return me.env.store_for("alice").read()["listings"][0]


def form(**kw):
    return {k: quote(v) for k, v in kw.items()}


def test_the_form_has_the_stage_select_next_step_date_and_labels(me):
    page = me.get("/listing/1").body
    f = page[page.index('<form class="controls'):]
    f = f[:f.index("</form>")]
    assert 'id="pipeline"' in f and 'action="/listing/1/status#pipeline"' in f
    for k, label in portfolio.STATUSES.items():
        assert f'<option value="{k}"' in f and f">{label}</option>" in f
    assert list(re.findall(r'<option value="(\w+)"', f)) == STAGES
    assert f'maxlength="{P.next_action_max_chars}"' in f
    assert 'type="date"' in f and f'min="{P.due_min_year}-01-01"' in f and f'max="{P.due_max_year}-12-31"' in f
    for field in ("st", "na", "nd", "nt"):  # every control has its label
        assert f'<label for="{field}">' in f and f'id="{field}"' in f
    assert "Clear next step" not in f  # nothing to clear yet


def test_save_every_stage_a_next_step_and_a_date_then_reload(me):
    for key in STAGES:
        r = me.post("/listing/1/status", form(status=key, note="", next_action=ACTION, next_action_due="2026-12-20"))
        assert r.status == 303, key
        assert stored(me)["status"] == key
    saved = stored(me)
    assert (saved["next_action"], saved["next_action_due"]) == (ACTION, "2026-12-20")
    assert [h["status"] for h in saved["status_history"]] == STAGES[1:]
    page = me.get("/listing/1").body
    assert f'value="{ACTION}"' in page and 'value="2026-12-20"' in page
    assert '<option value="passed" selected>' in page
    # the last stage is Passed: the step stays as plain text, with no tag for app.js
    assert f"Next step: {ACTION} (due 20 Dec)" in page and 'data-due="2026-12-20"' not in page
    assert "Clear next step" in page and 'name="clear_next"' in page


def test_the_page_says_how_long_the_deal_has_been_in_its_stage(me):
    me.post("/listing/1/status", form(status="loi", next_action="", next_action_due=""))
    # the site's clock for the day is 2026-11-27, the day it was moved
    assert "Moved to this stage today" in me.get("/listing/1").body
    with me.env.store_for("alice").change() as data:
        data["listings"][0]["status_history"][-1]["date"] = "2026-11-15"
    page = me.get("/listing/1").body
    assert "In this stage for about 12 days" in page and "<b>LOI sent</b>" in page


def test_a_listing_that_was_never_moved_shows_no_days(me):
    page = me.get("/listing/1").body
    assert "In this stage" not in page and "Moved to this stage" not in page and "No next step set yet." in page


def test_old_post_without_the_new_fields_keeps_the_next_step(me):
    me.post("/listing/1/status", form(status="nda", note="n", next_action=ACTION, next_action_due="2026-12-20"))
    assert me.post("/listing/1/status", form(status="cim", note="n2")).status == 303
    saved = stored(me)
    assert saved["status"] == "cim" and saved["next_action"] == ACTION and saved["next_action_due"] == "2026-12-20"


def test_emptied_fields_clear_and_the_clear_button_clears_both(me):
    me.post("/listing/1/status", form(status="nda", note="", next_action=ACTION, next_action_due="2026-12-20"))
    me.post("/listing/1/status", form(status="nda", note="", next_action="", next_action_due="2026-12-20"))
    assert stored(me)["next_action"] == "" and stored(me)["next_action_due"] == "2026-12-20"
    me.post("/listing/1/status", form(status="nda", note="", next_action="x", next_action_due="2026-12-21"))
    r = me.post("/listing/1/status", form(status="nda", note="keep", next_action="typed", next_action_due="2027-01-01",
                                          clear_next="1"))
    assert r.status == 303
    saved = stored(me)
    assert saved["next_action"] == "" and saved["next_action_due"] == "" and saved["note"] == "keep"
    assert saved["status"] == "nda"


@pytest.mark.parametrize("due", ["2026-02-30", "tomorrow", "1999-01-01", "2101-01-01", "2026-12-20 ", " 2026-12-20"])
def test_a_refused_date_lands_at_the_form_with_an_alert_and_keeps_what_was_typed(me, due):
    before = stored(me).copy()
    r = me.post("/listing/1/status", form(status="cim", note="my note", next_action=ACTION, next_action_due=due))
    assert r.status == 400
    f = r.body[r.body.index('<form class="controls'):]
    f = f[:f.index("</form>")]
    alert = f.index('role="alert"')
    assert "due date" in f[alert:alert + 400] and alert < f.index('id="st"')  # the error is above the fields
    assert '<option value="cim" selected>' in f and f'value="{ACTION}"' in f and "my note</textarea>" in f
    assert 'class="notice"' not in r.body  # one announcement: the alert in the form, not the top banner too
    assert stored(me) == before  # nothing saved, not even the stage


def test_a_long_next_step_is_refused_at_the_form(me):
    r = me.post("/listing/1/status", form(status="nda", next_action="x" * (P.next_action_max_chars + 1)))
    assert r.status == 400 and "next action" in r.body and 'role="alert"' in r.body
    assert stored(me).get("status", "new") == "new"


def test_a_hostile_next_step_is_escaped_on_every_page(me):
    me.post("/listing/1/status", form(status="nda", next_action="<script>alert(1)</script>", next_action_due="2026-12-20"))
    for path in ("/listing/1", "/portfolio", "/"):
        body = me.get(path).body
        assert "<script>alert(1)</script>" not in body, path
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in me.get("/listing/1").body


# --- the portfolio ---

def test_the_filter_lists_all_eight_stages_in_deal_order():
    out = portfolio_view.render(built({}), [], DEFAULT, TODAY, **KW)
    select = re.search(r'<select class="sel" id="f-status">.*?</select>', out, re.S).group(0)
    assert re.findall(r'<option value="(\w+)"', select) == ["all", *STAGES]
    assert "CIM received" in select and "Bought" in select and "In diligence" in select


def test_a_row_carries_its_due_date_in_a_data_attribute_with_a_plain_fallback():
    out = portfolio_view.render(built({"status": "cim", "next_action": ACTION, "due": "2026-12-20"}, {}),
                                [], DEFAULT, TODAY, **KW)
    rows = re.findall(r'<a class="row[^"]*".*?</a>', out, re.S)
    with_due, without = rows
    assert 'data-status="cim"' in with_due
    assert 'data-due="2026-12-20"' in with_due and ">Due 20 Dec</span>" in with_due
    assert "data-due" not in without and "Due " not in without
    assert "Overdue" not in out  # the server never decides; app.js does, on the visitor's own date


def test_the_due_tag_shows_the_year_when_it_is_not_this_year():
    out = portfolio_view.render(built({"due": "2027-01-05"}), [], DEFAULT, TODAY, **KW)
    assert ">Due 5 Jan 2027</span>" in out


# --- the dashboard ---

def next_up(results, today=TODAY):
    return section(home.render(results, DEFAULT, today, **KW), 'id="next-h"')


def test_next_up_lists_what_is_due_oldest_first_and_leaves_out_the_rest():
    results = built(
        {"name": "Late", "next_action": "Chase the lease", "due": "2026-11-26"},       # yesterday
        {"name": "Today", "next_action": "Sign the NDA", "due": "2026-11-27"},
        {"name": "Soon", "next_action": "Read the CIM", "due": "2026-11-30"},          # +3
        {"name": "Later", "next_action": "Far away", "due": "2026-12-07"},             # +10: not listed
        {"name": "Gone", "next_action": "Moot", "due": "2026-11-28", "gone": True},
        {"name": "Plain"},
    )
    panel = next_up(results)
    names = re.findall(r'<div class="item__name">([^<]*)', panel)
    assert names == ["Late", "Today", "Soon"]
    assert "Far away" not in panel and "Moot" not in panel
    for day in ("2026-11-26", "2026-11-27", "2026-11-30"):
        assert f'data-day="{day}"' in panel and f'data-due="{day}"' in panel
    assert 'data-soon-days="7"' in panel and "Chase the lease" in panel
    # when something is listed, the empty state is there but hidden (app.js shows it if all fall away)
    assert re.search(r'data-nextup-empty hidden>', panel)


def test_next_up_window_is_the_config_days_plus_a_day_of_slack_for_the_visitors_own_date():
    # server day 2026-11-27 + 7 days = 2026-12-04; the server lists one more day, app.js trims by local date
    results = built({"name": "Edge", "next_action": "x", "due": "2026-12-05"},
                    {"name": "Past", "next_action": "y", "due": "2026-12-06"})
    assert re.findall(r'<div class="item__name">([^<]*)', next_up(results)) == ["Edge"]


def test_next_up_counts_the_active_deals_per_stage_new_through_diligence():
    results = built({}, {}, {"status": "contacted"}, {"status": "nda"}, {"status": "cim"}, {"status": "loi"},
                    {"status": "diligence"}, {"status": "diligence"}, {"status": "closed"}, {"status": "passed"},
                    {"status": "nda", "gone": True})
    row = re.search(r'<ul class="stagecounts"[^>]*>(.*?)</ul>', next_up(results), re.S).group(1)
    assert re.findall(r"<li><b>(\d+)</b><span>([^<]*)</span></li>", row) == [
        ("2", "New"), ("1", "Contacted"), ("1", "Under NDA"), ("1", "CIM received"), ("1", "LOI sent"),
        ("2", "In diligence")]
    assert "Bought" not in row and "Passed" not in row


def test_next_up_empty_state_is_one_line_and_a_button_to_the_portfolio():
    panel = next_up(built({}, {"status": "nda"}))
    assert "data-nextup-list" not in panel
    empty = re.search(r'<div class="nextup__empty" data-nextup-empty>(.*?)</div>', panel, re.S).group(1)
    assert "Nothing is due in the next 7 days." in empty
    assert re.search(r'<a class="btn btn--secondary" href="/portfolio">Open your portfolio</a>', empty)


def test_an_empty_portfolio_has_no_next_up_panel():
    assert "next-h" not in home.render([], DEFAULT, TODAY, **KW)


def test_next_up_escapes_the_action_and_the_name():
    results = built({"name": "<b>x</b>", "next_action": "<img src=x onerror=1>", "due": "2026-11-28"})
    panel = next_up(results)
    assert "<img" not in panel and "&lt;img src=x onerror=1&gt;" in panel and "<b>x</b>" not in panel


@pytest.mark.parametrize("stage,nudged", [("new", False), ("contacted", False), ("nda", True), ("cim", True),
                                          ("loi", True), ("diligence", True), ("closed", False), ("passed", False)])
def test_the_no_deep_dive_nudge_covers_nda_through_diligence(stage, nudged):
    todo = section(home.render(built({"name": "Deal", "status": stage}), DEFAULT, TODAY, **KW), 'id="todo-h"')
    assert ("no deep dive yet" in todo) == nudged
    if nudged:
        assert f"{portfolio.STATUSES[stage]}, no deep dive yet." in todo


def test_a_deep_dive_removes_the_nudge_for_every_nudged_stage():
    results = built({"status": "diligence"})
    results[0].listing.research = {"deep": {"date": "2026-11-26", "researchers": 1, "findings": []}}
    assert "no deep dive" not in section(home.render(results, DEFAULT, TODAY, **KW), 'id="todo-h"')


# --- the Mac page ---

def mac(results, today="2026-11-27"):
    return render_page(results, DEFAULT, today=today)


@pytest.mark.parametrize("stage", ["cim", "loi", "diligence", "closed"])
def test_the_mac_page_has_a_chip_and_style_for_each_new_stage(stage):
    html = mac(built({"status": stage}))
    assert f'<span class="status {stage}"' in html and f">{portfolio.STATUSES[stage]}</span>" in html
    assert f".status.{stage}" in html  # its own style


def test_the_mac_page_judges_overdue_on_the_macs_own_date():
    results = built({"name": "Late", "due": "2026-11-26"}, {"name": "Even", "due": "2026-11-27"},
                    {"name": "Next year", "due": "2027-01-05"}, {"name": "None"})
    html = mac(results)
    assert 'class="chg due overdue" title="Your next step">Overdue, was due 26 Nov</span>' in html
    assert 'class="chg due" title="Your next step">Due 27 Nov</span>' in html
    assert ">Due 5 Jan 2027</span>" in html
    assert html.count('class="chg due') == 3
    earlier = mac(results, today="2026-11-25")  # the same listings on an earlier Mac day: none is overdue
    assert "Due 26 Nov" in earlier and "Overdue" not in earlier


def test_the_mac_page_shows_the_next_step_text_escaped():
    html = mac(built({"next_action": "<script>x</script> call", "due": "2026-12-01"}))
    assert "<h4>Your next step</h4>" in html and "&lt;script&gt;x&lt;/script&gt; call" in html
    assert "<script>x</script>" not in html


# --- connector words ---

def test_connector_title_and_description_name_the_stage_and_next_step(tmp_path):
    import asyncio
    pytest.importorskip("mcp")
    from conftest import ROOT
    from equanta.connector import build_server

    server = build_server(ROOT / "config.toml", tmp_path / "e")
    tool = {t.name: t for t in asyncio.run(server.list_tools())}["set_listing_status"]
    assert "stage" in tool.title and "next step" in tool.title
    assert "next_action_due" in tool.description and "YYYY-MM-DD" in tool.description
    for key in STAGES:
        assert key in tool.description


# --- app.js: Overdue and the Next up window are judged on the visitor's own date ---

JS = ROOT / "src" / "equanta" / "web" / "static" / "app.js"


def test_the_script_judges_due_dates_on_the_local_date_and_never_the_server_day():
    js = JS.read_text(encoding="utf-8")
    assert "[data-due]" in js and "getFullYear()" in js and "is-overdue" in js and "data-nextup" in js
    assert "toISOString" not in js.split("next steps: every [data-due]")[1].split("show password")[0]  # that is UTC


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed here; the JS tests run in CI")
def test_due_tags_and_next_up_script():
    done = subprocess.run(["node", "--test", str(Path(__file__).parent / "app_due.test.mjs")],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr


# --- review round: finished deals, one announcement, hostile text, the clear button ---

@pytest.mark.parametrize("stage", ["closed", "passed"])
def test_next_up_leaves_out_bought_and_passed_deals_past_and_future(stage):
    results = built({"name": "Over", "status": stage, "next_action": "Zzold", "due": "2026-11-20"},
                    {"name": "Soon", "status": stage, "next_action": "Zznew", "due": "2026-11-30"},
                    {"name": "Open", "status": "nda", "next_action": "Real", "due": "2026-11-30"})
    panel = next_up(results)
    assert re.findall(r'<div class="item__name">([^<]*)', panel) == ["Open"]
    assert "Zzold" not in panel and "Zznew" not in panel
    counts = re.findall(r"<li><b>(\d+)</b><span>([^<]*)</span></li>", panel)
    assert ("1", "Under NDA") in counts and all(label not in ("Bought", "Passed") for _, label in counts)


@pytest.mark.parametrize("stage", ["closed", "passed"])
def test_a_finished_deal_has_no_due_tag_on_the_portfolio_row_or_the_mac_page(stage):
    results = built({"status": stage, "next_action": "Follow up", "due": "2026-11-20"})
    out = portfolio_view.render(results, [], DEFAULT, TODAY, **KW)
    assert "data-due" not in out and "Due 20 Nov" not in out
    html = mac(results)
    assert 'class="chg due' not in html and "Overdue" not in html
    assert "<h4>Your next step</h4>" in html  # the saved step itself is still shown
    open_out = portfolio_view.render(built({"status": "diligence", "next_action": "x", "due": "2026-11-20"}),
                                     [], DEFAULT, TODAY, **KW)
    assert 'data-due="2026-11-20"' in open_out and 'class="chg due overdue"' in mac(
        built({"status": "diligence", "next_action": "x", "due": "2026-11-20"}))


@pytest.mark.parametrize("stage", ["closed", "passed"])
def test_the_listing_page_keeps_a_finished_deals_step_as_plain_text(stage):
    out = listing_page(built({"status": stage, "next_action": "Follow up", "due": "2026-12-12"}))
    now = re.search(r'<p class="pipe__now">.*?</p>', out, re.S).group(0)
    assert "Next step: Follow up (due 12 Dec)" in now
    assert "data-due" not in out and "chip--due" not in out and "is-overdue" not in out


def test_the_listing_page_tags_an_open_deals_step_for_app_js():
    now = re.search(r'<p class="pipe__now">.*?</p>', listing_page(
        built({"status": "loi", "next_action": "Send it", "due": "2026-12-12"})), re.S).group(0)
    assert 'data-due="2026-12-12"' in now and "Due 12 Dec" in now


def listing_page(results):
    return listing_view.render(1, 1, results[0], DEFAULT, TODAY, **KW)


def test_a_refused_save_is_announced_once_with_hostile_text_escaped(me):
    hostile = '"><script>alert(1)</script>'
    r = me.post("/listing/1/status", form(status="cim", note=hostile, next_action=hostile,
                                          next_action_due="2026-02-30"))
    assert r.status == 400
    f = r.body[r.body.index('<form class="controls'):]
    f = f[:f.index("</form>")]
    assert "<script>alert(1)</script>" not in r.body
    escaped = "&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;"
    assert f'value="{escaped}"' in f  # the next step input
    assert f"{escaped}</textarea>" in f  # the note
    assert r.body.count('role="alert"') == 1 and 'class="notice"' not in r.body
    assert "due date" in f[f.index('role="alert"'):][:400]


def test_the_clear_button_shows_only_when_a_next_step_is_saved(me):
    assert "Clear next step" not in me.get("/listing/1").body
    me.post("/listing/1/status", form(status="nda", next_action="", next_action_due="2026-12-20"))
    assert "Clear next step" in me.get("/listing/1").body  # a date alone counts
    me.post("/listing/1/status", form(status="nda", next_action=ACTION, next_action_due=""))
    assert 'name="clear_next"' in me.get("/listing/1").body
    me.post("/listing/1/status", form(status="nda", next_action="", next_action_due=""))
    assert "Clear next step" not in me.get("/listing/1").body


def test_the_clear_button_in_the_render():
    none = listing_page(built({"status": "nda"}))
    some = listing_page(built({"status": "nda", "next_action": "x"}))
    only_date = listing_page(built({"status": "nda", "due": "2026-12-12"}))
    assert "Clear next step" not in none
    assert "Clear next step" in some and "Clear next step" in only_date


# --- the real views with the real imported fixtures, signed in (a page that 500s here is a real bug) ---

def fixture_site(**kw):
    from equanta.ingest import read_listings
    from equanta.models import FIELDS
    from equanta.web.site import _RealViews

    env = Env(views=_RealViews(), **kw)
    store = env.store_for("alice")
    listings = read_listings(ROOT / "fixtures" / "sample_listings.csv")
    with store.change() as data:
        data["listings"].clear()
        data["next_id"] = 1
        for i, l in enumerate(listings):
            portfolio.add(data, {f: l.raw.get(f, "") for f in FIELDS}, source_url=f"https://e.test/{i}", today="2026-11-01")
        # every stage, with and without a next step and a due date; one marked gone
        for n in range(1, len(listings) + 1):
            stage = STAGES[n % len(STAGES)]
            extra = {"next_action": f"Step {n}", "due": f"2026-11-{20 + n:02d}"} if n % 3 else {}
            portfolio.set_status(data, n, stage, today="2026-11-10", max_note=1000, pipeline=P, **extra)
        portfolio.mark_gone(data, 3, True, "2026-11-25")
    return env, env.signed_in(), len(listings)


def test_every_signed_in_page_draws_with_the_real_fixtures_and_all_stages():
    env, me, n = fixture_site()
    for path in ("/dashboard", "/portfolio", "/portfolio.csv", "/settings", *[f"/listing/{i}" for i in range(1, n + 1)]):
        r = me.get(path)
        assert r.status == 200, (path, r.status)
    page = me.get("/portfolio").body
    assert page.count('data-due="') >= 1 and 'class="row' in page
    assert "Next up" in me.get("/dashboard").body


def test_a_page_that_fails_leaves_one_log_line_with_the_error_type_and_nothing_else(caplog):
    import logging

    def broken(*args, **kwargs):
        raise RuntimeError("secret-address@example.test")

    env = Env(views=fake_views(portfolio=broken))
    me = env.signed_in()
    with caplog.at_level(logging.ERROR):
        r = me.get("/portfolio")
    assert r.status == 500
    lines = [rec.getMessage() for rec in caplog.records if rec.levelno >= logging.ERROR]
    assert lines == ["request failed: RuntimeError"]
    assert "secret-address" not in r.body


def test_the_stage_form_can_shrink_to_a_320px_screen():
    # the long Save button was the widest thing in the form (327px of content at 320px); it must be able to wrap
    css = (ROOT / "src" / "equanta" / "web" / "static" / "style.css").read_text(encoding="utf-8")
    assert ".controls > * { min-width: 0; }" in css
    rule = next(line for line in css.splitlines() if line.startswith(".controls .btn {"))
    assert "white-space: normal" in rule and "max-width: 100%" in rule
    assert ".controls input.txt { width: 100%; min-width: 0; }" in css


# --- visual review polish ---

def memo_text():
    from equanta.memo import render_memo

    return render_memo(1, 1, built({"status": "nda"})[0], DEFAULT)


def test_pipeline_is_called_stage_everywhere_a_user_reads_it():
    out = portfolio_view.render(built({"status": "nda"}), [], DEFAULT, TODAY, **KW)
    assert '<label for="f-status">Stage</label>' in out and "All stages" in out
    assert '<span class="c-status">Stage</span>' in out and "Status" not in re.sub(r"<[^>]*>", "", out)
    assert 'title="Your stage' in mac(built({"status": "nda"}))
    assert "Your stage: **" in memo_text()


def test_the_polish_rules_are_in_the_stylesheets():
    css = (ROOT / "src" / "equanta" / "web" / "static" / "style.css").read_text(encoding="utf-8")
    sx = (ROOT / "src" / "equanta" / "web" / "static" / "mk-site.css").read_text(encoding="utf-8")
    assert "word-break: normal" in css and "overflow-wrap: normal" in css  # a stage count never breaks a word
    assert "@media (max-width: 360px)" in css and "repeat(2, 1fr)" in css
    assert "white-space: nowrap; display: inline-flex" in css  # "Next up" stays on one line
    assert ".chip--due {" not in css  # no extra left margin
    assert ".afford__flag.pipe__flag { border-color: var(--red)" in css
    assert ".sx--addbacks td, .sx--addbacks td.sx-n { flex: 0 0 100%" in sx
