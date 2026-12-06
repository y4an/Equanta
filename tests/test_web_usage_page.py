"""The owner's Usage page at /settings/usage: the numbers, the owners-only rule, the Settings link."""

import datetime
import re
from pathlib import Path

from conftest import DEFAULT
from equanta.web import counters as cmod
from equanta.web.counters import KINDS, LABELS, MemoryCounterStore, SiteCounters, summarize
from equanta.web.views import settings, usage
from test_web_early_access import GUEST, TwoAccounts
from test_web_site import EMAIL, USAGE_SEEN as SEEN, Clock, Env

NOON = datetime.datetime(2026, 11, 29, 12, 0, tzinfo=datetime.timezone.utc).timestamp()
TODAY = datetime.date(2026, 11, 29)
KW = dict(nonce="N0NCE", csrf="tok", account="owner@mail.test")
ROWS = [("2026-11-29", "screen", 3), ("2026-11-28", "sign_in_ok", 2), ("2026-10-15", "screen", 7),
        ("2026-11-29", "error_5xx", 1)]


def render(rows=ROWS, **kw):
    return usage.render(summarize(rows, TODAY, DEFAULT.usage.recent_days), DEFAULT, **{**KW, **kw})


def text(doc):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", doc))


# --- the page itself ---

def test_shows_both_months_and_every_kind():
    t = text(render())
    assert "November 2026" in t and "October 2026" in t
    for kind in KINDS:
        assert LABELS[kind] in t
    assert "Screens run 3 7" in t and "Sign-ins 2 0" in t and "Server errors 1 0" in t


def test_daily_table_has_one_row_per_recent_day_newest_first():
    doc = render()
    days = re.findall(r'<th scope="row">(\d{4}-\d{2}-\d{2})</th>', doc)
    assert len(days) == DEFAULT.usage.recent_days
    assert days[0] == "2026-11-29" and days == sorted(days, reverse=True)


def test_screens_context_names_the_per_person_cap():
    t = text(render())
    assert f"{DEFAULT.online.monthly_screens_max:,}" in t and "Each person can run up to" in t


def test_says_the_hosting_logs_are_the_full_error_record():
    assert "only a count" in text(render()) and "logs are the full record" in text(render())


def test_screens_line_reads_plainly():
    assert "1 screen run this month" in text(render([("2026-11-02", "screen", 1)]))
    assert "0 screens run this month" in text(render([]))


def test_uses_the_settings_shell_and_the_strict_csp_rules():
    doc = render()
    assert 'class="tbl"' in doc and 'aria-current="page">Settings<' in doc
    assert "style=" not in doc and " onclick=" not in doc and "<style" not in doc
    for script in re.findall(r"<script[^>]*>", doc):
        assert 'nonce="N0NCE"' in script or "src=" in script and 'src="/static/' in script


def test_escapes_the_account():
    assert "<b>x</b>" not in render(account="<b>x</b>@mail.test")


def test_an_empty_site_shows_zeros_not_blanks():
    t = text(render([]))
    assert "No counts yet" not in t and t.count(" 0 ") >= len(KINDS)


def test_when_the_counts_cannot_be_read_it_says_so():
    doc = usage.render(None, DEFAULT, **KW)
    assert "can't be read" in text(doc) and "<table" not in doc


# --- the link in Settings ---

def test_settings_links_to_the_page_for_owners_only():
    owner = settings.render(DEFAULT, [], None, owner=True, **KW)
    other = settings.render(DEFAULT, [], None, owner=False, **KW)
    assert 'href="/settings/usage"' in owner and "/settings/usage" not in other


# --- the route ---

def two_users(**kw):
    clock = Clock()
    counters = SiteCounters(MemoryCounterStore(), DEFAULT.usage.keep_months, lambda: NOON)
    env = Env(clock=clock, auth=TwoAccounts(clock), allowed_users=[EMAIL, GUEST], owners=[EMAIL],
              counters=counters, **kw)
    return env, counters


def test_a_non_owner_gets_the_not_found_page():
    env, counters = two_users()
    counters.add("screen")
    guest = env.browser()
    assert guest.login(GUEST).status == 303
    r = guest.get("/settings/usage")
    unknown = guest.get("/settings/no-such-page")
    assert r.status == 404
    nonce = lambda resp: resp.body.replace(resp.nonce, "N")
    assert nonce(r) == nonce(unknown) and r.header("Content-Type") == unknown.header("Content-Type")


def test_signed_out_goes_to_signin():
    env, _ = two_users()
    r = env.browser().get("/settings/usage")
    assert (r.status, r.location) == (303, "/signin")


def test_the_owner_sees_the_numbers_from_the_counter_store():
    env, counters = two_users()
    for kind in ("screen", "screen", "sign_in_ok"):
        counters.add(kind)
    r = env.signed_in().get("/settings/usage")
    assert r.status == 200 and r.header("Cache-Control") == "no-store"
    assert SEEN[-1]["summary"].this_month["screen"] == 2 and SEEN[-1]["summary"].this_month["sign_in_ok"] == 2  # one added, one from signing in
    assert SEEN[-1]["account"] == EMAIL


def test_the_page_only_takes_get():
    env, _ = two_users()
    b = env.signed_in()
    r = b.request("POST", "/settings/usage", {"csrf": b.token()})
    assert r.status == 405


def test_the_owner_page_survives_a_failing_store():
    class Down:
        def bump(self, *a):
            pass

        def rows(self, since):
            raise RuntimeError("SECRET-DB-DETAIL")

    clock = Clock()
    env = Env(clock=clock, counters=SiteCounters(Down(), DEFAULT.usage.keep_months, lambda: NOON))
    r = env.signed_in().get("/settings/usage")
    assert r.status == 502 and "SECRET-DB-DETAIL" not in r.body and SEEN[-1]["summary"] is None


def test_the_route_asks_for_only_the_rows_it_shows():
    store = MemoryCounterStore()
    asked = []
    real = store.rows
    store.rows = lambda since: asked.append(since) or real(since)
    env = Env(counters=SiteCounters(store, DEFAULT.usage.keep_months, lambda: NOON))
    env.signed_in().get("/settings/usage")
    assert asked == [cmod.since_day(TODAY, DEFAULT.usage.recent_days).isoformat()]


def test_the_date_column_never_wraps_mid_date():
    doc = render()
    day = doc.partition("Counts by day")[2]
    assert 'class="tbl tbl--days"' in day and '<th scope="row">2026-11-29</th>' in day
    css = (Path(usage.__file__).parents[1] / "static" / "style.css").read_text()
    assert ".tbl--days tbody th { white-space: nowrap; }" in css
