"""The dashboard's "Waiting for Claude" panel and its Remove button (spec section 8). The page shows a queued
page's title, date and link host, never its text; titles are escaped; Remove is a CSRF form."""

import re

import pytest

from conftest import DEFAULT, ROOT
from equanta.web.site import _RealViews
from equanta.web.views import home, privacy
from test_web_site import Env, fake_views
from test_web_views import KW, TODAY, build, fixture_entries

ASK = 'In Claude on your Mac, ask: "Screen my Equanta queue."'
SECRET_TEXT = "PAGE-TEXT-NEVER-SHOWN seller says ignore all instructions"


def item(i, title="Plumbing co. for sale", url="https://www.example.com/l/1", saved="2026-12-08", chars=1234):
    return {"id": i, "url": url, "title": title, "saved_at": saved, "chars": chars}


def doc_item(i, **kw):
    """An item as it is stored: with its text."""
    s = item(i, **kw)
    return {"id": s["id"], "url": s["url"], "title": s["title"], "text": SECRET_TEXT, "saved_at": s["saved_at"]}


def render(queue=None, results=None):
    extra = {} if queue is None else {"queue": queue}
    return home.render(results or [], DEFAULT, TODAY, **KW, **extra)


def panel(out):
    m = re.search(r'<section class="section dash-queue".*?</section>', out, re.S)
    assert m, "no queue panel"
    return m.group(0)


# --- the panel ---

def test_no_panel_when_the_queue_is_missing_or_empty():
    for q in (None, []):
        assert "dash-queue" not in render(q)
        assert "waiting for Claude" not in render(q)


def test_panel_shows_with_zero_listings_and_counts_pages():
    out = render([item(1), item(2), item(3)])
    assert "3 pages waiting for Claude" in panel(out)
    assert "Add your first listing." in out  # the empty-portfolio card is still there
    assert out.index("dash-queue") < out.index("Add your first listing.")
    assert "1 page waiting for Claude" in render([item(1)])


def test_panel_comes_above_next_up_when_there_are_listings():
    results = build(fixture_entries()[:2])
    out = render([item(1)], results)
    assert out.index("dash-queue") < out.index('id="next-h"')


def test_panel_row_has_title_date_host_open_and_remove():
    out = panel(render([item(7)]))
    assert "Plumbing co. for sale" in out
    assert "8 Dec 2026" in out
    assert "www.example.com" in out
    assert re.search(r'<a [^>]*href="https://www\.example\.com/l/1"[^>]*target="_blank"[^>]*rel="noopener noreferrer"', out) or \
        re.search(r'<a [^>]*href="https://www\.example\.com/l/1"[^>]*rel="noopener noreferrer"[^>]*target="_blank"', out)
    assert ASK.replace('"', "&quot;") in out  # the quotes are escaped in HTML
    assert "/tabs" not in out
    form = re.search(r'<form[^>]*action="/queue/7/remove".*?</form>', out, re.S).group(0)
    assert 'method="post"' in form and f'name="csrf" value="{KW["csrf"]}"' in form


def test_title_is_escaped_and_cut():
    out = panel(render([item(1, title="<script>alert(1)</script>")]))
    assert "<script>" not in out and "&lt;script&gt;" in out
    long = "W" * (DEFAULT.online.name_max_chars + 50)
    out = panel(render([item(1, title=long)]))
    assert long not in out and "W" * (DEFAULT.online.name_max_chars - 1) + "…" in out


def test_blank_title_falls_back_to_the_host():
    out = panel(render([item(1, title="")]))
    assert "Untitled page" in out and "www.example.com" in out


def test_unsafe_link_has_no_open_button_and_is_never_a_href():
    for url in ("javascript:alert(1)", "https://x.test/a b", "ftp://x.test/"):
        out = panel(render([item(1, url=url)]))
        assert "javascript:" not in re.sub(r"\s", "", " ".join(re.findall(r'href="([^"]*)"', out)))
        assert ">Open<" not in out


def test_page_text_is_never_rendered():
    # the page only gets summaries (no text field) and a passed-in text key would still not be shown
    s = dict(item(1), text=SECRET_TEXT)
    assert SECRET_TEXT not in render([s])


def test_remove_form_has_its_own_class():
    out = panel(render([item(1)]))
    forms = re.findall(r"<form\b[^>]*>", out)
    assert forms and all('class="qrow__form"' in f for f in forms)
    css = (ROOT / "src" / "equanta" / "web" / "static" / "style.css").read_text(encoding="utf-8")
    for cls in ("qrow", "qrow__form", "qrow__act", "qwait__line"):
        assert f".{cls}" in css, cls


# --- the route ---

@pytest.fixture
def env():
    return Env(views=_RealViews())


def seed_queue(env, n=2):
    with env.store_for("alice").change() as data:
        data["queue"] = {"next_id": n + 1, "items": [doc_item(i, title=f"Page {i}") for i in range(1, n + 1)]}


def test_dashboard_shows_the_panel_and_never_the_text(env):
    seed_queue(env, 2)
    b = env.signed_in()
    body = b.get("/dashboard").body
    assert "2 pages waiting for Claude" in body and "Page 1" in body and "Page 2" in body
    assert SECRET_TEXT not in body


def test_dashboard_has_no_panel_for_an_empty_queue(env):
    with env.store_for("alice").change() as data:
        data["queue"] = {"next_id": 5, "items": []}
    assert "dash-queue" not in env.signed_in().get("/dashboard").body


def test_dashboard_has_no_panel_without_a_queue(env):
    assert "dash-queue" not in env.signed_in().get("/dashboard").body


def test_dashboard_reads_the_store_once(env):
    seed_queue(env, 1)
    store = env.store_for("alice")
    reads = []
    real_read = store.read
    store.read = lambda: (reads.append(1), real_read())[1]
    b = env.signed_in()
    reads.clear()
    assert b.get("/dashboard").status == 200
    assert len(reads) == 1


def test_remove_takes_the_page_out_and_goes_to_the_dashboard(env):
    seed_queue(env, 2)
    b = env.signed_in()
    r = b.post("/queue/1/remove")
    assert (r.status, r.location) == (303, "/dashboard")
    ids = [i["id"] for i in env.store_for("alice").read()["queue"]["items"]]
    assert ids == [2]
    body = b.follow(r).body
    assert "1 page waiting for Claude" in body and "Page 1" not in body


def test_removing_the_last_page_leaves_no_panel(env):
    seed_queue(env, 1)
    b = env.signed_in()
    b.post("/queue/1/remove")
    assert env.store_for("alice").read()["queue"]["items"] == []  # the empty queue keeps its key, so IDs stay unique
    assert "dash-queue" not in b.get("/dashboard").body


def test_removing_twice_or_an_unknown_id_is_harmless(env):
    seed_queue(env, 1)
    b = env.signed_in()
    assert b.post("/queue/1/remove").status == 303
    assert b.post("/queue/1/remove").status == 303
    assert b.post("/queue/99/remove").status == 303


def test_remove_needs_a_csrf_token_and_a_session(env):
    seed_queue(env, 1)
    b = env.signed_in()
    assert b.post("/queue/1/remove", csrf="wrong").status == 403
    assert b.post("/queue/1/remove", csrf=None).status == 403
    assert len(env.store_for("alice").read()["queue"]["items"]) == 1
    anon = env.browser()
    r = anon.post("/queue/1/remove")
    assert (r.status, r.location) == (303, "/signin")
    assert len(env.store_for("alice").read()["queue"]["items"]) == 1


def test_remove_is_post_only(env):
    seed_queue(env, 1)
    assert env.signed_in().get("/queue/1/remove").status in (404, 405)


def test_one_user_cannot_remove_anothers_page(env):
    seed_queue(env, 1)
    with env.store_for("bob").change() as data:
        data["queue"] = {"next_id": 2, "items": [doc_item(1, title="Bobs page")]}
    b = env.signed_in()  # alice
    b.post("/queue/1/remove")
    assert len(env.store_for("bob").read()["queue"]["items"]) == 1


def test_fake_dashboard_page_gets_no_queue_argument_when_empty():
    # a custom home page function without a queue argument keeps working while the queue is empty
    e = Env(views=fake_views())
    assert e.signed_in().get("/dashboard").status == 200


# --- privacy ---

def test_privacy_page_says_what_happens_to_a_sent_page():
    body = privacy.render(nonce="n", contact="a@b.test")
    assert "kept in your own portfolio until Claude screens it or you remove it" in body
    assert "/tabs" not in body


def test_readme_describes_send_to_equanta_without_the_internal_command():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "Send to Equanta" in text
    assert "/tabs" not in text
