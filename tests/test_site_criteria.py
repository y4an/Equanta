"""What you're looking for on the website: the Settings form, the listing card, portfolio badges and filter.

Display only: the pages must show the same scores, verdicts and flags with or without criteria saved."""

import re
from urllib.parse import quote

import pytest

from conftest import DEFAULT
from test_web_site import Env, fake_views

from equanta import portfolio
from equanta.afford_text import NEEDS_CASH
from equanta.criteria import Criteria
from equanta.web.views import listing as listing_view, portfolio as portfolio_view, settings as settings_view

C_FORM = {"max_price": "700,000", "min_cash_flow": "150000", "max_owner_hours": "20"}
FULL = {**C_FORM, "industries": "HVAC"}
HOSTILE = '<img src=x onerror=alert(1)>'


def views():
    return fake_views(listing=listing_view.render, settings=settings_view.render, portfolio=portfolio_view.render)


def add(env, name, *, price="600000", sde="200000", industry="HVAC", hours=None):
    fields = {"name": name, "asking_price": price, "revenue": "1500000", "sde": sde, "industry": industry,
              "years_in_business": "10", "reason_for_sale": "Retiring"}
    if hours is not None:
        fields["owner_hours_per_week"] = hours
    with env.store_for("alice").change() as data:
        portfolio.add(data, fields, source_url=f"https://example.test/{name.replace(' ', '-')[:20]}-{len(data['listings'])}")


@pytest.fixture
def env():
    e = Env(views=views())
    with e.store_for("alice").change() as data:  # start from an empty portfolio, not the harness's three
        data["listings"].clear()
        data["next_id"] = 1
    add(e, "Fits Co", hours="10")  # meets all four
    add(e, "Pricey Co", price="900000", hours="10")  # misses the price
    add(e, "Quiet Co")  # owner hours not stated
    return e


@pytest.fixture
def me(env):
    return env.signed_in()


def saved(env):
    return portfolio.get_criteria(env.store_for("alice").read(), DEFAULT)


def post_full(me, form=FULL):
    return me.post("/settings/criteria", {k: quote(v) for k, v in form.items()})


def listing_id(env, name):
    return next(e["id"] for e in env.store_for("alice").read()["listings"] if e["fields"]["name"] == name)


def section(page, id_):
    start = page.index(f'id="{id_}"')
    return page[start:start + 4000]


# --- the Settings form ---

def test_settings_has_the_section_with_its_own_form_class(me):
    page = me.get("/settings").body
    assert 'id="criteria"' in page and 'href="#criteria"' in page
    assert 'class="criteriaform" method="post" action="/settings/criteria#criteria"' in page
    assert re.findall(r'<form class="keyform"[^>]*action="([^"]*)"', page) == ["/settings/keys"]
    assert "Nothing saved yet." in section(page, "criteria")
    assert "Remove all</button>" not in section(page, "criteria")  # nothing to clear yet


def test_settings_words_buttons_and_checkbox_class(env, me):
    post_full(me)
    box = me.get("/settings").body.split('id="criteria"')[1].split("</section>")[0]
    assert "Save what I&#x27;m looking for</button>" in box and "Remove all</button>" in box
    assert "Least yearly earnings (as the listing states them)" in box
    assert "cash flow" not in box.lower().replace("cash flow for debt", "")
    assert "✓ Meets" not in box and "✓&nbsp;Meets" in box  # a mark never splits from its word
    assert 'class="pick"' in box and 'class="check"' not in box  # .check is the sign-in box, ink coloured


def test_save_round_trip_and_the_form_shows_what_is_saved(env, me):
    r = post_full(me)
    assert (r.status, r.location) == (303, "/settings?done=criteria")
    assert saved(env) == Criteria(max_price=700000, min_cash_flow=150000, industries=("HVAC",), max_owner_hours=20)
    page = me.follow(r).body
    assert "Saved. Each listing now shows how it fits." in page
    box = section(page, "criteria")
    assert 'value="700,000"' in box and 'value="150,000"' in box and 'value="20"' in box
    assert 'value="HVAC" checked' in box and "Remove all</button>" in box
    assert "Saved: <strong>highest asking price $700,000" in box


def test_the_industry_boxes_list_config_and_portfolio_industries(env, me):
    add(env, "Odd Co", industry="Dog grooming")
    box = section(me.get("/settings").body, "criteria")
    for name in ("HVAC", "Plumbing", "Pest control", "Dog grooming"):
        assert f'value="{name}"' in box, name
    assert box.count('value="HVAC"') == 1  # the listing's and the settings file's HVAC are one box


def test_an_industry_name_too_long_to_save_is_not_offered(env, me):
    long_name = "Z" * (DEFAULT.criteria.industry_max_chars + 1)
    add(env, "Long Co", industry=long_name)
    add(env, "Edge Co", industry="Y" * DEFAULT.criteria.industry_max_chars)
    box = section(me.get("/settings").body, "criteria")
    assert long_name not in box and "Y" * DEFAULT.criteria.industry_max_chars in box


def test_no_more_industry_boxes_than_may_be_saved_and_all_of_them_can_be_ticked(env, me):
    n = DEFAULT.criteria.max_industries
    for i in range(n + 10):
        add(env, f"Many {i}", industry=f"Kind {i:02d}")
    whole = me.get("/settings").body.split('id="criteria"')[1].split('id="cash"')[0]
    values = re.findall(r'name="industries" value="([^"]*)"', whole)
    assert len(values) == n  # config industries plus 40 more would be over; only the most that can be saved
    body = f"csrf={me.token()}&" + "&".join(f"industries={quote(v)}" for v in values)
    r = me.request("POST", "/settings/criteria", raw=body.encode())
    assert r.status == 303 and len(saved(env).industries) == n


def fail_reads_after(env, calls):
    """The next reads of alice's portfolio work `calls` times, then fail as an unreadable portfolio does."""
    store = env.store_for("alice")
    real, seen = store.read, []

    def read():
        seen.append(1)
        if len(seen) > calls:
            raise portfolio.PortfolioError("can't read the portfolio")
        return real()

    store.read = read


def test_an_unreadable_portfolio_says_so_instead_of_the_invite_on_the_listing_card(env, me):
    lid = listing_id(env, "Fits Co")
    fail_reads_after(env, 1)  # the page's own read works; the read for what you're looking for fails
    r = me.get(f"/listing/{lid}")
    box = section(r.body, "fit")
    assert r.status == 200 and "Couldn&#x27;t load what you&#x27;re looking for; try again." in box or \
        "Couldn't load what you're looking for; try again." in box
    assert "Tell Equanta what you're looking for" not in box


def test_an_unreadable_portfolio_says_so_on_settings_instead_of_nothing_saved(env, me):
    fail_reads_after(env, 0)
    r = me.get("/settings")
    box = r.body.split('id="criteria"')[1].split("</section>")[0]  # that section only
    assert r.status == 200 and "try again" in box and "Nothing saved yet" not in box
    assert "criteriaform" not in box  # no form that could overwrite what could not be read


CASH_LINE = "Couldn&#x27;t load your saved cash. Reload the page to try again."


def cash_box(body):
    return body.split('id="cash"')[1].split("</section>")[0]


def test_an_unreadable_portfolio_says_so_where_settings_shows_the_cash(env, me):
    fail_reads_after(env, 0)
    r = me.get("/settings")
    box = cash_box(r.body)
    assert r.status == 200 and CASH_LINE in box
    assert "Nothing saved yet" not in box and "cashform" not in box  # no empty form that could overwrite it


def test_an_unreadable_portfolio_says_so_in_the_listing_afford_card_not_add_your_cash(env, me):
    lid = listing_id(env, "Fits Co")
    fail_reads_after(env, 1)  # the page's own read works; the read for the cash fails
    r = me.get(f"/listing/{lid}")
    card = r.body.split('aria-labelledby="afford"')[1].split("</section>")[0]
    assert r.status == 200 and CASH_LINE in card
    assert NEEDS_CASH not in card


def test_no_cash_saved_is_unchanged_when_the_portfolio_reads(env, me):
    settings = me.get("/settings").body
    assert "Nothing saved yet." in cash_box(settings) and "cashform" in cash_box(settings)
    assert "Couldn&#x27;t load your saved cash" not in settings
    listing = me.get(f"/listing/{listing_id(env, 'Fits Co')}").body
    assert NEEDS_CASH in listing and "Couldn&#x27;t load your saved cash" not in listing


def stored_cash(env):
    return portfolio.get_cash(env.store_for("alice").doc, DEFAULT.afford.max_cash)  # the document, not the patched read


@pytest.mark.parametrize("form", [{"cash": "200000"}, {"clear": "1"}])
def test_saving_or_removing_cash_while_reads_fail_keeps_the_stored_cash(env, me, form):
    with env.store_for("alice").change() as data:
        portfolio.set_cash(data, 150_000, DEFAULT.afford.max_cash)
    me.get("/settings")
    fail_reads_after(env, 0)
    r = me.post("/settings/cash", form)
    assert r.status == 400  # refused, shown on the page, not a redirect that claims it worked
    assert stored_cash(env) == 150_000


def test_a_failed_save_message_still_shows_beside_the_unreadable_cash_line(env, me):
    me.get("/settings")
    fail_reads_after(env, 0)
    r = me.post("/settings/cash", {"cash": "200000"})
    box = cash_box(r.body)
    assert r.status == 400 and CASH_LINE in box and "Not saved: can&#x27;t read the portfolio" in box
    assert box.index("Not saved") < box.index("Couldn&#x27;t load your saved cash")  # the warning comes first
    assert "cashform" not in box


def test_a_user_with_no_portfolio_sees_nothing_saved_yet_not_a_failure(env, me):
    env.stores["alice"] = type(env.store_for("alice"))()  # a brand-new, empty portfolio
    box = cash_box(me.get("/settings").body)
    assert "Nothing saved yet." in box and CASH_LINE not in box
    add(env, "First Co")  # a listing, still no profile (no cash, no wishes)
    page = me.get(f"/listing/{listing_id(env, 'First Co')}").body
    assert NEEDS_CASH in page and "Couldn&#x27;t load your saved cash" not in page


def test_a_brand_new_user_with_no_portfolio_file_is_not_a_failure(tmp_path):
    from equanta.store import FileStore
    assert FileStore(tmp_path / "nobody").read() == portfolio.empty()


def test_several_industries_post_as_repeated_fields(env, me):
    me.page = me.get("/settings")
    body = f"csrf={me.token()}&industries=HVAC&industries=Plumbing&industries=Pest%20control".encode()
    r = me.request("POST", "/settings/criteria", raw=body)
    assert r.status == 303
    assert saved(env).industries == ("HVAC", "Pest control", "Plumbing")


def test_the_form_takes_the_most_industries_allowed(env, me):
    n = DEFAULT.criteria.max_industries
    body = f"csrf={me.token()}&" + "&".join(f"industries=Kind%20{i}" for i in range(n))
    assert me.request("POST", "/settings/criteria", raw=body.encode()).status == 303
    assert len(saved(env).industries) == n
    body = f"csrf={me.token()}&" + "&".join(f"industries=Kind%20{i}" for i in range(n + 1))
    r = me.request("POST", "/settings/criteria", raw=body.encode())
    assert r.status == 400 and "Too many industries" in r.body


def test_clear_removes_it_and_the_file_goes_back_to_its_old_shape(env, me):
    post_full(me)
    r = me.post("/settings/criteria", {"clear": "1"})
    assert (r.status, r.location) == (303, "/settings?done=criteria_cleared")
    assert saved(env) is None and "profile" not in env.store_for("alice").read()
    assert "Removed what you&#x27;re looking for." in me.follow(r).body


def test_clear_keeps_the_saved_cash(env, me):
    me.post("/settings/cash", {"cash": "150000"})
    post_full(me)
    me.post("/settings/criteria", {"clear": "1"})
    assert portfolio.get_cash(env.store_for("alice").read(), DEFAULT.afford.max_cash) == 150_000


@pytest.mark.parametrize("field,text,words", [
    ("max_price", "$5", "highest asking price must be a plain number"),
    ("min_cash_flow", "12k", "least yearly earnings must be a plain number"),
    ("max_owner_hours", "-3", "most hours a week the owner works must be a plain number"),
    ("max_price", "abc", "plain number above 0"),
    ("max_price", "1e9", "plain number above 0"),
])
def test_a_bad_amount_is_refused_with_a_plain_message_and_what_was_typed_stays(env, me, field, text, words):
    r = post_full(me, {"max_price": "500000", field: text})
    assert r.status == 400 and saved(env) is None
    alert = re.search(r'role="alert">.*?</p>', r.body, re.S).group(0)
    assert words in alert
    assert f'value="{text}"' in r.body
    box = section(r.body, "criteria")
    assert box.index('role="alert"') < box.index('class="criteriaform"')  # the error sits above the form


def test_too_big_and_too_many_hours_are_refused(env, me):
    big = str(int(DEFAULT.criteria.max_amount) * 10)
    r = post_full(me, {"max_price": big})
    assert r.status == 400 and "too big" in r.body and saved(env) is None
    r = post_full(me, {"max_owner_hours": str(DEFAULT.criteria.max_hours + 1)})
    assert r.status == 400 and "too big" in r.body


def test_an_empty_save_says_so_and_changes_nothing(env, me):
    post_full(me)
    r = me.post("/settings/criteria", {"max_price": "", "min_cash_flow": "", "max_owner_hours": ""})
    assert r.status == 400 and "Fill in at least one box" in r.body
    assert saved(env).max_price == 700000  # still what it was


def test_csrf_is_needed(env, me):
    assert me.post("/settings/criteria", FULL, csrf=None).status == 403
    assert me.post("/settings/criteria", FULL, csrf="0" * 64).status == 403
    assert saved(env) is None


def test_the_form_has_a_size_limit(me):
    big = "csrf=x&max_price=" + "1" * (DEFAULT.site.form_max_bytes + 10)
    assert me.request("POST", "/settings/criteria", raw=big.encode()).status in (403, 413)


def test_signed_out_post_is_turned_away(env):
    b = env.browser()
    assert b.post("/settings/criteria", FULL, csrf=None).status in (303, 401, 403)
    assert saved(env) is None


def test_settings_shows_the_saved_cash_read_only(env, me):
    me.post("/settings/cash", {"cash": "123456"})
    box = section(me.get("/settings").body, "criteria")
    assert "Your cash: <strong>$123,456</strong>" in box and 'href="#cash"' in box
    assert 'name="cash"' not in box  # edited in its own section, not here


def test_hostile_industry_text_is_escaped_in_the_settings_boxes(env, me):
    add(env, "Hostile Co", industry=HOSTILE)
    page = me.get("/settings").body
    assert HOSTILE not in page and "&lt;img src=x onerror=alert(1)&gt;" in page


# --- the listing card ---

def card(me, lid):
    page = me.get(f"/listing/{lid}").body
    chunk = page[page.index('id="fit"'):]
    return page, chunk[:chunk.index("</section>" if chunk.startswith('id="fit" aria-labelledby') else "</p>")]


def test_no_criteria_shows_the_invite_line(env, me):
    page, box = card(me, listing_id(env, "Fits Co"))
    assert "Tell Equanta what you're looking for" in box and 'href="/settings#criteria"' in box
    assert "to see how this listing fits." in page
    assert "fit__item" not in page and "Fits what you" not in page  # no card, only the one line
    assert page.index('id="rf"') < page.index('id="fit"')  # below the red flags


def test_saved_cash_alone_is_not_criteria_so_no_card_checks_badges_or_filter(env, me):
    me.post("/settings/cash", {"cash": "150000"})
    _, box = card(me, listing_id(env, "Fits Co"))
    assert "Tell Equanta what you're looking for" in box and "fit__item" not in box
    page = me.get("/portfolio").body
    assert "chip--fit" not in page and "Hide the" not in page


def test_card_fits_all(env, me):
    post_full(me)
    page, box = card(me, listing_id(env, "Fits Co"))
    assert "<b>Fits all 4</b>" in box
    assert box.count("fit__item--meets") == 4 and "fit__item--misses" not in box
    for word in ("Meets", "Asking price", "Yearly earnings", "Industry", "Owner&#x27;s weekly hours"):
        assert word in box, word
    assert "✓" in box
    # below the red flags
    assert page.index('class="glance"') < page.index('id="rf"') < page.index('id="fit"')


def test_card_misses(env, me):
    post_full(me)
    _, box = card(me, listing_id(env, "Pricey Co"))
    assert "<b>Misses 1 of 4</b>" in box
    assert box.count("fit__item--misses") == 1 and ">✗</span> Misses<" in box
    assert "Asking $900,000, above your maximum of $700,000." in box


def test_card_unclear(env, me):
    post_full(me)
    _, box = card(me, listing_id(env, "Quiet Co"))
    assert "<b>Fits so far; 1 not stated</b>" in box
    assert ">?</span> Not stated<" in box and "Not stated; ask the broker." in box


def test_every_state_has_a_text_label_beside_its_mark(env, me):
    post_full(me)
    for name in ("Fits Co", "Pricey Co", "Quiet Co"):
        _, box = card(me, listing_id(env, name))
        for mark, word in (("✓", "Meets"), ("✗", "Misses"), ("?", "Not stated")):
            for m in re.finditer(rf'<span aria-hidden="true">{re.escape(mark)}</span>(.*?)</span>', box):
                assert m.group(1).strip() == word


def test_the_card_never_says_sde(env, me):
    post_full(me)
    _, box = card(me, listing_id(env, "Fits Co"))
    assert "SDE" not in box


def test_a_saved_cash_adds_a_check(env, me):
    me.post("/settings/cash", {"cash": "150000"})
    post_full(me)
    _, box = card(me, listing_id(env, "Fits Co"))
    assert "Your cash" in box


def test_hostile_listing_text_is_escaped_in_the_card_and_badge(env, me):
    add(env, "Hostile Co", industry=HOSTILE)
    me.post("/settings/criteria", {"industries": "HVAC"})
    lid = listing_id(env, "Hostile Co")
    page, box = card(me, lid)
    assert HOSTILE not in page and "&lt;img src=x onerror=alert(1)&gt;" in box
    assert HOSTILE not in me.get("/portfolio").body


# --- the portfolio badges and filter ---

def rows(page):
    return re.findall(r'<a class="row[^"]*" href="/listing/(\d+)"', page)


def test_no_criteria_no_badges_and_no_filter(me):
    page = me.get("/portfolio").body
    for part in ("chip--fit", "fitbar", "data-fit", "Hide the", "Show all</a>"):
        assert part not in page, part
    assert me.get("/portfolio", query="fit=1").body.count('class="row') == page.count('class="row')


def test_badges_and_the_filter_count(env, me):
    post_full(me)
    page = me.get("/portfolio").body
    assert page.count("chip--fit-") == 3
    for text in ("Fits</span>", "Misses 1 of 4</span>", "1 of 4 not stated</span>"):
        assert text in page, text
    assert 'data-fit="fits"' in page and 'data-fit="misses"' in page and 'data-fit="unclear"' in page
    assert "Hide the 1 that misses" in page and 'href="/portfolio?fit=1"' in page  # the fit and the unclear stay
    assert len(rows(page)) == 3


def test_the_filter_hides_the_known_misses_and_keeps_fits_and_unclear_with_their_real_ranks(env, me):
    post_full(me)
    page = me.get("/portfolio", query="fit=1").body
    kept = {str(listing_id(env, "Fits Co")), str(listing_id(env, "Quiet Co"))}
    assert set(rows(page)) == kept and len(rows(page)) == 2
    assert "Hiding the 1 that misses: showing 2 of 3." in page
    assert 'href="/portfolio"' in page and ">Show all<" in page
    assert "Showing 2 of 2" in page
    # the rank shown is its place in the whole list, not in the filtered list
    full = me.get("/portfolio").body
    for name in ("Fits Co", "Quiet Co"):
        rank = re.search(rf'href="/listing/{listing_id(env, name)}" [^>]*data-rank="(\d+)"', full).group(1)
        assert re.search(rf'href="/listing/{listing_id(env, name)}" [^>]*data-rank="{rank}"', page)


def test_the_filter_keeps_other_query_params_but_not_the_undo_toast(env, me):
    post_full(me)
    page = me.get("/portfolio", query="x=1&undo=7").body
    assert 'href="/portfolio?x=1&amp;fit=1"' in page and "undo=7" not in re.findall(r'href="(/portfolio[^"]*)"', page).__str__()
    both = me.get("/portfolio", query="x=1&undo=7&fit=1").body
    assert 'href="/portfolio?x=1"' in both
    assert 'href="/portfolio"' in me.get("/portfolio", query="undo=7&fit=1").body  # nothing left to keep


def test_hostile_query_params_are_escaped_in_the_filter_links(env, me):
    post_full(me)
    for query in ('x="><script>alert(1)</script>', "x=%22%3E%3Cimg%20src%3Dx%20onerror%3Dalert(1)%3E&fit=1"):
        page = me.get("/portfolio", query=query).body
        assert "<script>alert(1)</script>" not in page and "<img src=x onerror" not in page
        hrefs = re.findall(r'href="(/portfolio\?[^"]*)"', page)
        assert hrefs and all('"' not in h and "<" not in h and ">" not in h for h in hrefs)
    assert "x=%22%3E%3Cscript%3E" in me.get("/portfolio", query='x="><script>alert(1)</script>').body  # encoded, not raw


def test_every_listing_missing_says_so_with_a_way_back(env, me):
    me.post("/settings/criteria", {"max_price": "1000"})
    page = me.get("/portfolio", query="fit=1").body
    assert rows(page) == [] and "Every listing misses something you want." in page and ">Show all<" in page
    assert "Hide the 3 that miss" in me.get("/portfolio").body


def test_the_filter_does_nothing_with_no_criteria(env, me):
    assert len(rows(me.get("/portfolio", query="fit=1").body)) == 3


# --- display only: nothing else on the pages moves ---

def _plain(page: str) -> str:
    page = re.sub(r'nonce="[^"]*"', 'nonce=""', page)
    return re.sub(r'name="csrf" value="[^"]*"', 'name="csrf" value=""', page)


def test_the_listing_page_is_the_same_apart_from_the_fit_card(env, me):
    lid = listing_id(env, "Pricey Co")
    before = _plain(me.get(f"/listing/{lid}").body)
    post_full(me)
    after = _plain(me.get(f"/listing/{lid}").body)
    line = re.compile(r'<p class="fit__line mt-24" id="fit">.*?</p>', re.S)  # the invite line, before
    card_ = re.compile(r'<section class="card mt-24 fit[^>]*id="fit".*?</section>', re.S)
    assert line.search(before) and card_.search(after)
    assert line.sub("", before) == card_.sub("", after)


def test_the_portfolio_page_is_the_same_apart_from_badges_and_the_filter(env, me):
    before = _plain(me.get("/portfolio").body)
    post_full(me)
    after = _plain(me.get("/portfolio").body)
    after = re.sub(r'<span class="chip chip--fit[^>]*><span aria-hidden="true">.</span><span class="vh">[^<]*</span>[^<]*</span>',
                   "", after)
    after = re.sub(r' data-fit="[a-z]+"', "", after)
    after = re.sub(r'<p class="fitbar">.*?</p>', "", after)
    after = after.replace(" ✓ Fits, ✗ Misses and ? not stated show how a listing fits what you&#x27;re looking for.", "")
    squash = lambda s: re.sub(r"\s+", " ", s)  # noqa: E731
    assert squash(before) == squash(after)


def test_the_csv_export_and_scores_are_unchanged(env, me):
    before = me.get("/portfolio.csv").body
    post_full(me)
    assert me.get("/portfolio.csv").body == before
