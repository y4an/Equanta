"""Site-wide daily counters: the store, the safe wrapper, the Supabase version, the schema, and the hooks."""

import datetime
import json
import logging
import re

import pytest

from conftest import DEFAULT
from equanta.web.counters import (KINDS, MemoryCounterStore, SiteCounters, oldest_day, summarize)
from equanta.web.supabase import RestError, SupabaseCounters
from test_web_site import EMAIL, PASSWORD, Env
from test_web_supabase import SCHEMA, FakeRest

KEEP = DEFAULT.usage.keep_months
NOON = datetime.datetime(2026, 11, 29, 12, 0, tzinfo=datetime.timezone.utc).timestamp()


def counters(store=None, clock=lambda: NOON):
    store = store if store is not None else MemoryCounterStore()
    return SiteCounters(store, KEEP, clock), store


def totals(store):
    return {(d, k): n for d, k, n in store.rows("0000-00-00")}


# --- the fixed list ---

def test_the_kinds_are_the_fixed_list():
    assert KINDS == ("screen", "sign_in_ok", "sign_in_failed", "early_access_signup", "account_deleted", "error_5xx")


def test_add_counts_per_day_and_kind():
    c, store = counters()
    for kind in ("screen", "screen", "sign_in_ok"):
        c.add(kind)
    assert totals(store) == {("2026-11-29", "screen"): 2, ("2026-11-29", "sign_in_ok"): 1}


def test_the_day_is_the_utc_day():
    late = datetime.datetime(2026, 11, 29, 23, 59, 59, tzinfo=datetime.timezone.utc).timestamp()
    c, store = counters(clock=lambda: late)
    c.add("screen")
    c2 = SiteCounters(store, KEEP, lambda: late + 2)
    c2.add("screen")
    assert totals(store) == {("2026-11-29", "screen"): 1, ("2026-11-30", "screen"): 1}


def test_an_unknown_kind_is_refused_and_nothing_is_stored():
    c, store = counters()
    with pytest.raises(ValueError):
        c.add("page_view; drop table")
    assert totals(store) == {}


# --- a failure never breaks the request ---

class Broken:
    def bump(self, day, kind, oldest):
        raise RestError(503, "PGRST000")

    def rows(self, since):
        raise RestError(503, "PGRST000")


def test_a_failing_store_is_logged_and_carried_past(caplog):
    c, _ = counters(Broken())
    with caplog.at_level(logging.WARNING):
        c.add("screen")  # does not raise
    assert "counter failed" in caplog.text and "RestError" in caplog.text and "status 503" in caplog.text


def test_a_store_that_throws_anything_is_carried_past(caplog):
    class Odd:
        def bump(self, day, kind, oldest):
            raise RuntimeError("SECRET-DETAIL")

    c, _ = counters(Odd())
    with caplog.at_level(logging.WARNING):
        c.add("screen")
    assert "SECRET-DETAIL" not in caplog.text


# --- one way to write an error into a log ---

def test_the_site_and_the_counters_share_one_log_helper():
    from equanta.web import site as site_mod
    from equanta.web.failure import failure_text
    assert site_mod._failure is failure_text
    assert failure_text(RestError(503, "PGRST000")) == "RestError status 503 code PGRST000"
    assert failure_text(RuntimeError("SECRET-DETAIL")) == "RuntimeError"
    odd = RuntimeError("x")
    odd.status, odd.code = True, "bad code!"  # a bool is not a status; a code with odd characters is dropped
    assert failure_text(odd) == "RuntimeError"


# --- keeping 13 months ---

@pytest.mark.parametrize("today, months, want", [
    ("2026-11-29", 13, "2025-10-01"),
    ("2026-01-05", 13, "2024-12-01"),
    ("2026-03-31", 1, "2026-02-01"),
    ("2026-11-29", 12, "2025-11-01"),
])
def test_oldest_day_is_the_first_of_the_month_that_far_back(today, months, want):
    assert oldest_day(datetime.date.fromisoformat(today), months).isoformat() == want


def test_a_new_day_deletes_rows_older_than_keep_months():
    store = MemoryCounterStore()
    store.bump("2025-09-30", "screen", "0000-00-00")
    store.bump("2025-10-01", "screen", "0000-00-00")
    c, _ = counters(store)
    c.add("screen")
    days = sorted({d for d, _, _ in store.rows("0000-00-00")})
    assert days == ["2025-10-01", "2026-11-29"]


# --- the Supabase version ---

def test_supabase_bump_and_rows_round_trip():
    rest = FakeRest()
    c = SiteCounters(SupabaseCounters(rest), KEEP, lambda: NOON)
    c.add("screen")
    c.add("screen")
    c.add("error_5xx")
    assert sorted(rest.tables["site_counters"], key=lambda r: r["kind"]) == [
        {"day": "2026-11-29", "kind": "error_5xx", "count": 1}, {"day": "2026-11-29", "kind": "screen", "count": 2}]
    assert sorted(c.rows("2026-11-01")) == [("2026-11-29", "error_5xx", 1), ("2026-11-29", "screen", 2)]
    assert c.rows("2026-12-01") == []
    call = rest.calls[0]
    assert call[1] == "rpc/bump_counter"
    assert call[3] == {"p_day": "2026-11-29", "p_kind": "screen", "p_oldest": "2025-10-01"}


def test_supabase_rows_ignore_odd_rows():
    rest = FakeRest()
    rest.tables["site_counters"] += [{"day": "2026-11-29", "kind": "screen", "count": 2},
                                     {"day": "2026-11-29", "kind": "mystery", "count": 9},
                                     {"day": "not a day", "kind": "screen", "count": 1},
                                     {"day": "2026-11-29", "kind": "sign_in_ok", "count": "x"}]
    assert SupabaseCounters(rest).rows("2026-11-01") == [("2026-11-29", "screen", 2)]


# --- the schema ---

def _sql():
    return re.sub(r"--.*", "", SCHEMA.read_text())


def test_schema_has_the_counter_table_locked_down():
    sql = re.sub(r"\s+", " ", _sql().lower())
    assert re.search(r"create table if not exists site_counters \( day date not null, kind text not null check "
                     r"\(kind in \([^)]*\)\), count int not null default 0, primary key \(day, kind\)", sql)
    assert "alter table site_counters enable row level security" in sql
    assert re.search(r"revoke all on table [^;]*site_counters[^;]* from anon, authenticated", sql)
    for kind in KINDS:  # the table itself refuses any other kind
        assert f"'{kind}'" in sql.split("create table if not exists site_counters")[1].split(";")[0]


def test_schema_bump_function_is_atomic_not_definer_and_locked():
    sql = re.sub(r"\s+", " ", _sql().lower())
    assert "security definer" not in sql  # no definer function anywhere: the server's own rights do the work
    fn = sql[sql.index("create or replace function bump_counter"):]
    fn = fn[:fn.index("revoke all on function bump_counter")]
    assert "set search_path = '' as" in fn  # empty, so every name must name its schema
    assert "p_day date, p_kind text, p_oldest date" in fn
    assert "insert into public.site_counters as c (day, kind, count) values (p_day, p_kind, 1)" in fn
    assert "on conflict (day, kind) do update set count = c.count + 1" in fn
    assert "delete from public.site_counters where day < p_oldest" in fn
    assert not re.search(r"(?:from|into|update) site_counters", fn)  # never the bare name
    assert "deliberately not security definer" in re.sub(r"\s+", " ", re.sub(r"\n--", "", SCHEMA.read_text().lower()))
    assert re.search(r"revoke all on function (?:public\.)?bump_counter\(date, text, date\) from public, anon, authenticated", sql)


def test_schema_says_how_to_add_a_kind_to_an_existing_database():
    raw = re.sub(r"\s+", " ", re.sub(r"\n--", "", SCHEMA.read_text()))
    assert "alter table site_counters drop constraint site_counters_kind_check" in raw
    assert "alter table site_counters add constraint site_counters_kind_check" in raw


def test_schema_stores_nothing_personal():
    # the table has exactly a day, a kind and a count: no text from a visitor, no address, no user id
    table = re.sub(r"\s+", " ", _sql().lower()).split("create table if not exists site_counters")[1].split("alter table")[0]
    columns = re.findall(r"(?:^|[(,] ?)(\w+) (?:date|text|int)\b", table)
    assert columns == ["day", "kind", "count"]


# --- the numbers shown ---

def test_summarize_totals_months_and_days():
    rows = [("2026-10-31", "screen", 5), ("2026-11-01", "screen", 2), ("2026-11-29", "screen", 3),
            ("2026-11-29", "sign_in_ok", 1), ("2026-10-02", "error_5xx", 4), ("2026-09-30", "screen", 99)]
    s = summarize(rows, datetime.date(2026, 11, 29), 30)
    assert s.this_month["screen"] == 5 and s.this_month["sign_in_ok"] == 1 and s.this_month["error_5xx"] == 0
    assert s.last_month["screen"] == 5 and s.last_month["error_5xx"] == 4
    assert set(s.this_month) == set(KINDS) == set(s.last_month)  # every kind, even at zero
    assert len(s.days) == 30 and s.days[0][0] == "2026-11-29" and s.days[-1][0] == "2026-10-31"
    assert s.days[0][1]["screen"] == 3 and s.days[1][1]["screen"] == 0
    assert (s.this_label, s.last_label) == ("November 2026", "October 2026")


def test_summarize_handles_january():
    s = summarize([("2025-12-15", "screen", 1)], datetime.date(2026, 1, 3), 5)
    assert s.last_label == "December 2025" and s.last_month["screen"] == 1


# --- the hooks in the site ---

def live_env(**kw):
    store = MemoryCounterStore()
    c = SiteCounters(store, KEEP, lambda: NOON)
    return Env(counters=c, **kw), store


def today_counts(store):
    return {k: n for (_, k), n in totals(store).items()}


def test_signing_in_counts_ok_and_failed_without_who():
    env, store = live_env()
    b = env.browser()
    assert b.login(password="wrong").status == 401
    assert b.login().status == 303
    assert today_counts(store) == {"sign_in_failed": 1, "sign_in_ok": 1}
    blob = json.dumps(store.rows("0000-00-00"))
    assert EMAIL not in blob and PASSWORD not in blob


def test_an_account_that_may_not_use_the_site_counts_as_failed():
    env, store = live_env(allowed_users=["someone.else@mail.test"])
    assert env.browser().login().status == 403
    assert today_counts(store) == {"sign_in_failed": 1}


def test_a_5xx_reply_counts_once():
    env, store = live_env()
    b = env.signed_in()
    env.store_for("alice").read = lambda: (_ for _ in ()).throw(RuntimeError("SECRET"))
    r = b.get("/portfolio")
    assert r.status == 500
    assert today_counts(store).get("error_5xx") == 1


def test_a_counter_that_breaks_does_not_break_the_site():
    c = SiteCounters(Broken(), KEEP, lambda: NOON)
    env = Env(counters=c)
    b = env.browser()
    assert b.login(password="wrong").status == 401
    assert b.login().status == 303


def test_a_site_without_counters_still_works():
    env = Env()
    assert env.signed_in().get("/portfolio").status == 200
