"""The "Can you afford it?" panel on the website: add-back form, Settings cash, and who can see what."""

import re
from pathlib import Path
from urllib.parse import quote

import pytest

from conftest import DEFAULT
from test_web_site import Browser, Env, EMAIL, PASSWORD, SECRET, fake_views, seed

from equanta import portfolio
from equanta.afford_text import NEEDS_CASH
from equanta.memo import render_memo
from equanta.scoring import score_all
from equanta.web.site import _RealViews, make_site
from equanta.web.views import listing as listing_view, settings as settings_view

CASH = "123456"


def views():
    return fake_views(listing=listing_view.render, settings=settings_view.render)


@pytest.fixture
def env():
    return Env(views=views())


@pytest.fixture
def me(env):
    return env.signed_in()


def stored(env, listing_id=1):
    return next(e for e in env.store_for("alice").read()["listings"] if e["id"] == listing_id)


def rows_form(*rows, as_of=""):
    """Form fields for add-back rows given as (label, amount, category)."""
    form = {"as_of": quote(as_of)}
    for i, (label, amount, cat) in enumerate(rows, 1):
        form.update({f"label_{i}": quote(label), f"amount_{i}": quote(amount), f"category_{i}": cat})
    return form


GOOD = rows_form(("Owner pay", "50000", "owner_salary"), ("Projected savings", "30000", "pro_forma"))


# --- the panel ---

def test_the_listing_page_has_the_panel_with_the_pinned_words(me):
    page = me.get("/listing/1").body
    for text in ("Can you afford it?", "Highest price the earnings support: $",
                 "This assumes the SBA minimum: 10% down, a 10-year loan, no seller payments during the loan.",
                 NEEDS_CASH, "Earnouts (part of the price paid later only if the business hits targets) aren&#x27;t allowed with an SBA loan.",
                 "The seller can stay on as a paid consultant for up to 24 months.",
                 "Screening only, not financial advice."):
        assert text in page, text
    # the panel comes after the SBA notes
    assert page.index("SBA 7(a) notes") < page.index("Can you afford it?")


def test_the_form_shows_empty_rows_without_javascript(me):
    page = me.get("/listing/1").body
    blanks = DEFAULT.addbacks.form_blank_rows
    assert len(re.findall(r'name="label_\d+"', page)) == blanks
    assert f'action="/listing/1/addbacks#afford"' in page
    assert "<option" in page and "Owner&#x27;s salary and payroll tax" in page


# --- saving ---

def test_save_round_trip(env, me):
    r = me.post("/listing/1/addbacks", GOOD)
    assert (r.status, r.location) == (303, "/listing/1?saved=1#afford")
    saved = stored(env)["addbacks"]
    assert [x["label"] for x in saved["rows"]] == ["Owner pay", "Projected savings"]
    assert [x["category"] for x in saved["rows"]] == ["owner_salary", "pro_forma"]
    page = me.follow(r).body
    assert "Earnings a lender would count: $170,000 (of $200,000). Without proof: $170,000." in page
    assert ">reject<" in page and ">accept<" in page and "Lenders usually" in page
    assert "Lender view drops $30,000 of add-backs" in page  # the red flag
    # the form now holds the saved rows
    assert 'value="Owner pay"' in page and 'value="50000"' in page


def test_save_keeps_the_as_of_note_and_amounts_with_commas(env, me):
    me.post("/listing/1/addbacks", rows_form(("Truck", "12,500.50", "owner_benefits"), as_of="CIM 2025"))
    saved = stored(env)["addbacks"]
    assert saved["as_of"] == "CIM 2025" and saved["rows"][0]["amount"] == 12500.5
    assert "as of CIM 2025" in me.get("/listing/1").body


def test_blank_rows_between_rows_are_skipped_and_errors_name_the_form_row(env, me):
    form = rows_form(("Owner pay", "50000", "owner_salary"), ("", "", ""), ("Savings", "$9", "pro_forma"))
    r = me.post("/listing/1/addbacks", form)
    assert r.status == 400 and "row 3" in r.body and "row 2" not in re.search(r'role="alert".*?</p>', r.body, re.S).group(0)
    assert "addbacks" not in stored(env)


@pytest.mark.parametrize("amount", ["$12,500", "12.5k", "-500", "1e9", "", "0", "abc"])
def test_amount_strings_are_refused_with_the_row_named(env, me, amount):
    form = rows_form(("Owner pay", "50000", "owner_salary"), ("Truck", amount, "owner_benefits"))
    r = me.post("/listing/1/addbacks", form)
    assert r.status == 400
    alert = re.search(r'role="alert">.*?</p>', r.body, re.S).group(0)
    assert "row 2" in alert
    assert "addbacks" not in stored(env)  # nothing saved
    assert 'value="Truck"' in r.body  # what was typed stays on the form


def test_more_than_the_sde_is_refused_and_the_page_still_draws(env, me):
    r = me.post("/listing/1/addbacks", rows_form(("Big", "250000", "owner_salary")))
    assert r.status == 400 and "more than the listing" in r.body and "addbacks" not in stored(env)


def test_a_row_without_a_kind_is_refused(env, me):
    r = me.post("/listing/1/addbacks", rows_form(("Truck", "100", "")))
    assert r.status == 400 and "row 1" in r.body


def test_the_form_takes_the_most_rows_allowed(env, me):
    n = DEFAULT.addbacks.max_rows
    r = me.post("/listing/1/addbacks", rows_form(*[(f"Item {i}", "10", "other") for i in range(1, n + 1)]))
    assert r.status == 303 and len(stored(env)["addbacks"]["rows"]) == n
    page = me.get("/listing/1").body  # no empty rows past the limit
    assert len(re.findall(r'name="label_\d+"', page)) == n


def test_clear_removes_the_rows(env, me):
    me.post("/listing/1/addbacks", GOOD)
    assert 'action="/listing/1/addbacks/clear#afford"' in me.get("/listing/1").body
    r = me.post("/listing/1/addbacks/clear")
    assert r.status == 303 and "addbacks" not in stored(env)
    assert 'action="/listing/1/addbacks/clear#afford"' not in me.get("/listing/1").body


def test_rows_over_the_sde_after_a_change_show_the_flag(env, me):
    me.post("/listing/1/addbacks", rows_form(("Owner pay", "150000", "owner_salary")))
    with env.store_for("alice").change() as data:
        stored_entry = next(e for e in data["listings"] if e["id"] == 1)
        stored_entry["fields"]["sde"] = "100000"
    page = me.get("/listing/1").body
    assert "Your add-backs ($150,000) are more than the listing&#x27;s cash flow (SDE) now ($100,000); check them." in page
    assert "Owner pay" in page  # kept, not applied


# --- CSRF and other people's listings ---

def test_bad_csrf_is_refused_and_nothing_changes(env, me):
    assert me.post("/listing/1/addbacks", GOOD, csrf=None).status == 403
    assert me.post("/listing/1/addbacks", GOOD, csrf="0" * 64).status == 403
    assert me.post("/listing/1/addbacks/clear", csrf=None).status == 403
    assert me.post("/settings/cash", {"cash": "5000"}, csrf=None).status == 403
    assert me.post("/settings/cash", {"cash": "5000"}, csrf="0" * 64).status == 403
    assert "addbacks" not in stored(env) and "profile" not in env.store_for("alice").read()


def bob_for(env):
    from equanta.web.auth import MemoryAuth
    other = MemoryAuth("bob@mail.test", "bob-pass-9999", user_id="bob", clock=env.clock, ttl_seconds=100)
    app = make_site(DEFAULT, env.store_for, other, env.keys, secret=SECRET, secure_cookies=False, views=env.views,
                    today=lambda: "2026-11-27")
    seed(env.store_for("bob"), ["Bob Only Co"])
    bob = Browser(app)
    assert bob.login("bob@mail.test", "bob-pass-9999").status == 303
    return bob


def test_another_users_listing_id_gets_the_same_answer_as_the_other_routes(env, me):
    me.post("/listing/3/addbacks", GOOD)
    bob = bob_for(env)  # bob has only listing 1; alice's 3 is not his
    other = bob.post("/listing/3/status", {"status": "contacted"})
    for path, form in (("/listing/3/addbacks", GOOD), ("/listing/3/addbacks/clear", None)):
        r = bob.post(path, form)
        assert (r.status, r.location) == (other.status, other.location) == (404, None), path
    assert len(stored(env, 3)["addbacks"]["rows"]) == 2  # alice's rows are untouched
    assert "addbacks" not in env.store_for("bob").read()["listings"][0]


def test_another_users_cash_is_never_shown(env, me):
    me.post("/settings/cash", {"cash": CASH})
    bob = bob_for(env)
    for path in ("/listing/1", "/settings", "/portfolio.csv"):
        body = bob.get(path).body
        assert "123,456" not in body and CASH not in body, path
    assert "profile" not in env.store_for("bob").read()


# --- Settings: cash ---

def test_settings_cash_save_show_and_clear(env, me):
    assert "Nothing saved yet." in me.get("/settings").body
    r = me.post("/settings/cash", {"cash": "150,000"})
    assert (r.status, r.location) == (303, "/settings?done=cash")
    assert portfolio.get_cash(env.store_for("alice").read(), DEFAULT.afford.max_cash) == 150_000
    page = me.follow(r).body
    assert "Your cash stays in your own account." in page and "$150,000" in page
    listing = me.get("/listing/1").body
    assert "Highest price you can reach: $" in listing
    assert "Your cash covers the 10% down payment on a price up to $1,500,000, but the earnings keep the price" in listing
    assert ("If the seller agrees to carry 5% on full standby (no payments for the life of the loan), "
            "your cash covers the down payment on a price up to $3,000,000.") in listing
    assert NEEDS_CASH not in listing
    r = me.post("/settings/cash", {"clear": "1"})
    assert r.status == 303 and portfolio.get_cash(env.store_for("alice").read(), DEFAULT.afford.max_cash) is None
    assert NEEDS_CASH in me.get("/listing/1").body


@pytest.mark.parametrize("text", ["$150,000", "150k", "-5", "0", "abc", "", "1e9", "9" * 30])
def test_settings_cash_refuses_money_strings(env, me, text):
    r = me.post("/settings/cash", {"cash": quote(text)})
    assert r.status == 400 and 'role="alert"' in r.body
    assert portfolio.get_cash(env.store_for("alice").read(), DEFAULT.afford.max_cash) is None


# --- cash stays out of everything that leaves the account ---

def test_cash_never_reaches_the_memo_csv_sample_or_listing_json(env, me):
    me.post("/settings/cash", {"cash": CASH})
    data = env.store_for("alice").read()
    results = score_all(portfolio.to_listings(data, DEFAULT.sanity, "2026-11-27", DEFAULT.outside), DEFAULT)
    memo = render_memo(1, len(results), results[0], DEFAULT)
    assert "Can you afford it?" in memo
    assert 'Add your cash on the website or with "equanta profile --cash" to see what your cash covers.' in memo
    assert "Your cash covers" not in memo and "123,456" not in memo and CASH not in memo
    csv_body = me.get("/portfolio.csv").body
    assert CASH not in csv_body and "max_price_earnings,lender_view_sde" in csv_body
    sample = Env(views=_RealViews()).browser().get("/sample")
    assert sample.status == 200 and CASH not in sample.body and "123,456" not in sample.body
    assert "Your cash covers" not in sample.body and "Add the cash you can put in" not in sample.body


def test_listing_page_and_settings_render_with_the_real_views():
    e = Env(views=_RealViews())
    b = e.signed_in()
    for path in ("/listing/1", "/settings", "/portfolio"):
        assert b.get(path).status == 200, path
    assert Env(views=_RealViews()).browser().get("/sample").status == 200


# --- second review round ---

import html as _html


def posted_back(page: str) -> dict:
    """The fields a browser would send if the add-back form were submitted as rendered."""
    form = re.search(r'<form class="abform".*?</form>', page, re.S).group(0)
    fields = {n: _html.unescape(v) for n, v in re.findall(r'name="([a-z_0-9]+)"[^>]*? value="([^"]*)"', form)}
    for name, body in re.findall(r'<select[^>]*name="([a-z_0-9]+)">(.*?)</select>', form, re.S):
        fields[name] = re.search(r'<option value="([^"]*)" selected', body).group(1)
    fields.pop("csrf", None)
    return {k: quote(v) for k, v in fields.items()}


def rich_listing(env, sde="20000000000"):
    with env.store_for("alice").change() as data:
        next(e for e in data["listings"] if e["id"] == 1)["fields"]["sde"] = sde


def test_amounts_round_trip_exactly_through_the_form(env, me):
    rich_listing(env)
    me.post("/listing/1/addbacks", rows_form(("A", "123456.78", "owner_salary"), ("B", "1234567.5", "owner_salary"),
                                              ("C", "100", "owner_salary"), ("D", "12345678901", "other")))
    before = stored(env)["addbacks"]["rows"]
    assert [r["amount"] for r in before] == [123456.78, 1234567.5, 100, 12345678901]
    page = me.get("/listing/1").body
    assert 'value="123456.78"' in page and 'value="1234567.5"' in page and "e+" not in posted_back(page)["amount_2"]
    assert me.post("/listing/1/addbacks", posted_back(page)).status == 303
    assert stored(env)["addbacks"]["rows"] == before


def test_a_huge_float_amount_has_no_exponent_in_the_form():
    from equanta.afford import AddBack
    from equanta.scoring import score_listing
    from equanta.models import Listing
    l = Listing(row=1, name="x", asking_price=1, revenue=1, sde=1e17, industry="x", years_in_business=1,
                reason_for_sale="x", origin="portfolio #1", addbacks=[AddBack("big", 1.5e16, "other")])
    rows = listing_view.addback_rows(score_listing(l, DEFAULT), DEFAULT)
    assert rows[0][1] == "15000000000000000"


HOSTILE = '"><script>x</script>|=1+1'


def test_a_hostile_label_is_escaped_in_the_table_the_input_and_the_memo(env, me):
    r = me.post("/listing/1/addbacks", rows_form((HOSTILE, "100", "other")))
    assert r.status == 303
    page = me.get("/listing/1").body
    assert "<script>x</script>" not in page and "&lt;script&gt;x&lt;/script&gt;" in page
    assert f'value="{_html.escape(HOSTILE)}"' in page
    # a refused save keeps the typed text, escaped
    bad = me.post("/listing/1/addbacks", rows_form((HOSTILE, "$5", "other")))
    assert bad.status == 400 and "<script>x</script>" not in bad.body
    data = env.store_for("alice").read()
    results = score_all(portfolio.to_listings(data, DEFAULT.sanity, "2026-11-27", DEFAULT.outside), DEFAULT)
    memo = render_memo(1, len(results), next(x for x in results if x.listing.row == 1), DEFAULT)
    assert "<script>x</script>" not in memo and "\\|=1+1" in memo and "| " + HOSTILE not in memo
    from equanta.page import render_page
    saved = render_page(results, DEFAULT, today="2026-11-27")
    assert "<script>x</script>" not in saved and "&lt;script&gt;" in saved


def test_extra_rows_past_the_limit_are_refused(env, me):
    n = DEFAULT.addbacks.max_rows
    form = rows_form(("Owner pay", "100", "owner_salary"))
    for field in (f"label_{n + 1}", f"amount_{n + 1}", f"category_{n + 1}", "label_9999", "amount_0"):
        r = me.post("/listing/1/addbacks", {**form, field: "x"})
        assert r.status == 400 and f"most is {n}" in r.body, field
        assert "addbacks" not in stored(env)
    # a field of another name is not a row
    assert me.post("/listing/1/addbacks", {**form, "label_x": "y"}).status == 303


def test_the_edit_form_is_closed_when_rows_are_saved_and_open_when_not(env, me):
    assert re.search(r'<details class="abedit" open>', me.get("/listing/1").body)
    me.post("/listing/1/addbacks", GOOD)
    page = me.get("/listing/1").body
    assert '<details class="abedit">' in page and "Edit add-backs" in page
    assert 'action="/listing/1/addbacks/clear#afford"' in page.split('<details class="abedit">')[1]
    # a refused save opens it again so the error and the typed rows are in view
    bad = me.post("/listing/1/addbacks", rows_form(("x", "$5", "other")))
    assert '<details class="abedit" open>' in bad.body


def test_the_web_panel_says_cash_flow_not_a_bare_sde(env, me):
    me.post("/listing/1/addbacks", rows_form(("Owner pay", "150000", "owner_salary")))
    with env.store_for("alice").change() as data:
        next(e for e in data["listings"] if e["id"] == 1)["fields"]["sde"] = "100000"
    page = me.get("/listing/1").body
    panel = page[page.index('id="afford"'):]
    assert "listing&#x27;s cash flow (SDE) now ($100,000)" in panel.split("Edit add-backs")[0]


# --- Settings: the key form is still the only `.keyform` (the scale test, and anyone's script, finds it so) ---

def test_the_key_form_is_the_only_keyform_and_creates_a_key_as_rendered(env, me):
    page = me.get("/settings").body
    forms = re.findall(r'<form class="keyform"[^>]*action="([^"]*)"', page)
    assert forms == ["/settings/keys"]  # the cash form must not share the class
    r = me.post("/settings/keys", {"label": quote("Work laptop")})
    assert r.status == 200 and re.search(r"eq_[A-Za-z0-9_-]{30,}", r.body)
    assert "Your new key is shown once" in r.body and "Work laptop" in r.body
    # the cash form still posts to its own address
    assert 'class="cashform" method="post" action="/settings/cash#cash"' in page


# --- visual review round ---

STYLE = (Path(__file__).resolve().parents[1] / "src" / "equanta" / "web" / "static" / "style.css").read_text()


def test_the_table_cells_name_themselves_and_the_source_link_is_a_tap_target(env, me):
    me.post("/listing/1/addbacks", rows_form(("Owner pay", "50000", "owner_salary"), ("Savings", "100", "pro_forma")))
    page = me.get("/listing/1").body
    table = re.search(r'<table class="tbl tbl--stack">.*?</table>', page, re.S).group(0)
    for label in ("Amount", "Lenders usually", "Proof"):
        assert table.count(f'data-label="{label}"') == 2
    assert 'aria-label="Source for Owner pay"' in table and 'aria-label="Source for Savings"' in table
    assert 'class="link link--tap"' in table
    assert ".tbl--stack" in STYLE and "attr(data-label)" in STYLE


def test_the_form_rows_are_always_stacked_and_three_blank_rows_show(env, me):
    page = me.get("/listing/1").body
    assert DEFAULT.addbacks.form_blank_rows == 3 and len(re.findall(r'name="label_\d+"', page)) == 3
    assert re.search(r"\.abrow \{[^}]*grid-template-columns: minmax\(0, 1fr\)", STYLE)


def test_the_panel_intro_and_lede(env, me):
    page = me.get("/listing/1").body
    assert "Enter the add-backs the seller or broker counts in the" in page and "Add the add-backs" not in page
    assert "SBA 7(a) loan (the US government-backed bank loan most small-business buyers use)" in page
    assert page.index("SBA 7(a) loan (the US") < page.index("Highest price")


def test_settings_says_what_can_be_changed(me):
    page = me.get("/settings").body
    assert ("The settings behind every score are read-only for now; your cash, Mac keys and account controls are below."
            in page) and "only thing you can change" not in page


# --- last polish round ---

def test_a_refused_save_shows_its_error_inside_the_panel_just_above_the_form(env, me):
    page = me.get("/listing/1").body
    assert re.findall(r'<form class="(?:abform|abclear)"[^>]*action="([^"]*)"', page)[0].endswith("#afford")
    bad = me.post("/listing/1/addbacks", rows_form(("Truck", "$5", "other")))
    assert bad.status == 400
    panel = bad.body[bad.body.index('<section class="card mt-24 afford"'):]
    panel = panel[:panel.index("</section>")]
    alert = panel.index('role="alert"')
    assert "row 1" in panel[alert:alert + 600] and alert < panel.index('<form class="abform"')
    assert 'class="notice"' in bad.body  # the banner at the top stays
    # the clear form (shown once rows are saved) also lands on the panel
    me.post("/listing/1/addbacks", GOOD)
    assert 'action="/listing/1/addbacks/clear#afford"' in me.get("/listing/1").body


def test_a_refused_cash_has_its_error_next_to_the_field(me):
    bad = me.post("/settings/cash", {"cash": quote("$5")})
    section = bad.body[bad.body.index('id="cash"'):]
    assert section.index('role="alert"') < section.index('class="cashform"')


def test_the_add_backs_intro_lines_have_spacing_and_the_source_link_is_one_inline_run(env, me):
    assert ".afford .afford__h + p" in STYLE
    me.post("/listing/1/addbacks", rows_form(("Owner pay", "50000", "owner_salary")))
    table = re.search(r'<table class="tbl tbl--stack">.*?</table>', me.get("/listing/1").body, re.S).group(0)
    assert re.search(r'<span>[^<]*<a class="link link--tap"[^>]*>Source</a></span></td>', table)
