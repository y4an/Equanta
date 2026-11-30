"""The counters in the API, and how the live site and the preview wire them."""

import datetime

from conftest import DEFAULT
from equanta.web.counters import MemoryCounterStore, SiteCounters
from equanta.web.supabase import SupabaseCounters
from test_web_api import PAGE, URL, World

KEEP = DEFAULT.usage.keep_months
NOON = datetime.datetime(2026, 11, 29, 12, 0, tzinfo=datetime.timezone.utc).timestamp()


def _with_counters(world):
    from equanta.web.api import make_app
    store = MemoryCounterStore()
    world.app = make_app(world.cfg, lambda u: world.stores[u], world.keys, world.usage, world.client,
                         month=lambda: "2026-11", counters=SiteCounters(store, KEEP, lambda: NOON))
    return store


def counts(store):
    return {k: n for (_, k, n) in store.rows("0000-00-00")}


def test_a_screen_counts_once_and_a_refused_one_does_not():
    w = World()
    store = _with_counters(w)
    assert w.post("/api/screen", {"page_text": PAGE, "source_url": URL})[0] == 200
    assert w.post("/api/screen", {"page_text": PAGE, "source_url": "javascript:alert(1)"})[0] == 400
    assert counts(store) == {"screen": 1}


def test_a_screen_over_the_cap_is_not_counted():
    w = World()
    store = _with_counters(w)
    for _ in range(DEFAULT.online.monthly_screens_max):
        w.usage.bump("alice", "2026-11")
    assert w.post("/api/screen", {"page_text": PAGE, "source_url": URL})[0] == 429
    assert counts(store) == {}


def test_screening_switched_off_is_not_an_error():
    w = World(reader=False)
    store = _with_counters(w)
    assert w.post("/api/screen", {"page_text": PAGE, "source_url": URL})[0] == 503
    assert counts(store) == {}


def test_an_api_failure_counts_as_a_5xx():
    w = World()
    store = _with_counters(w)
    w.stores["alice"].read = lambda: (_ for _ in ()).throw(RuntimeError("SECRET"))
    assert w.get("/api/listings")[0] == 500
    assert counts(store) == {"error_5xx": 1}


def test_the_live_site_counts_in_the_database(monkeypatch):
    from equanta.web import live
    from test_web_live import GOOD
    seen = {}
    real = live.make_server_app

    def spy(*a, **k):
        seen.update(k)
        return real(*a, **k)

    monkeypatch.setattr(live, "make_server_app", spy)
    live.build_live_app(GOOD, DEFAULT, "")
    assert isinstance(seen["counters"], SiteCounters) and isinstance(seen["counters"].store, SupabaseCounters)
    assert seen["counters"].keep_months == KEEP
    # its own short wait, not the 10-second one the portfolio uses
    assert seen["counters"].store._rest._timeout == DEFAULT.usage.timeout_seconds
    assert DEFAULT.usage.timeout_seconds < DEFAULT.online.db_timeout_seconds


def test_the_preview_counts_in_memory(monkeypatch, tmp_path):
    from equanta.web import preview
    seen = {}
    real = preview.make_server_app

    def spy(*a, **k):
        seen.update(k)
        return real(*a, **k)

    monkeypatch.setattr(preview, "make_server_app", spy)
    preview.build_preview(tmp_path, DEFAULT, "")
    assert isinstance(seen["counters"].store, MemoryCounterStore)
