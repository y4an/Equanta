"""The weekly digest builder: pure, from a portfolio and a date to a message (or nothing)."""

import re
from dataclasses import replace

import pytest

from conftest import SPEC
from equanta import portfolio
from equanta.digest import OFF_TEXT, SETTINGS_PATH, WHY, build_digest
from equanta.report import DISCLAIMER

TODAY = "2026-12-09"  # a Wednesday
ORIGIN = "https://site.test"
CFG = SPEC
OLD = "2026-10-01"  # long before the window


def listing(data, name, price="600000", added=OLD, **fields):
    entry = portfolio.add(data, {"name": name, "asking_price": price, "revenue": "1500000", "sde": "200000",
                                 "industry": "HVAC", "years_in_business": "10", "reason_for_sale": "Retiring",
                                 **fields}, source_url=f"https://example.test/l/{data['next_id']}", today=added)
    return entry


def step(data, entry, action, due, status="new"):
    portfolio.set_status(data, entry["id"], status, None, OLD, max_note=CFG.note_max_chars, next_action=action,
                         due=due, pipeline=CFG.pipeline)


def build(data, today=TODAY, cfg=CFG):
    return build_digest(data, today, cfg, ORIGIN)


def doc():
    return portfolio.empty()


# --- nothing to say ---

def test_empty_portfolio_sends_nothing():
    assert build(doc()) is None


def test_quiet_portfolio_sends_nothing():
    d = doc()
    e = listing(d, "Old Co")
    step(d, e, "Call the broker", "2027-03-01")  # due far ahead
    portfolio.mark_gone(d, listing(d, "Gone Co")["id"], True, "2026-11-01")  # gone long ago
    assert build(d) is None


def test_a_bad_date_is_refused():
    with pytest.raises(ValueError):
        build(doc(), today="next week")


# --- next steps due ---

def test_next_steps_overdue_first_then_the_next_week_and_not_later():
    d = doc()
    for name, due in (("Later Co", "2026-12-12"), ("Today Co", TODAY), ("Overdue Co", "2026-12-02"),
                      ("Edge Co", "2026-12-16"), ("Beyond Co", "2026-12-17")):
        step(d, listing(d, name), f"Call {name}", due)
    msg = build(d)
    assert msg.subject == "Equanta: 4 next steps due"  # the day after the window (Dec 16 is the last day) is out
    text = msg.text
    order = [text.index(n) for n in ("Overdue Co", "Today Co", "Later Co", "Edge Co")]
    assert order == sorted(order)
    assert "Beyond Co" not in text
    assert "Call Overdue Co (overdue, was due 2 Dec 2026)" in text
    assert "Call Today Co (due today)" in text
    assert "Call Later Co (due 12 Dec 2026)" in text
    assert "NEXT STEPS DUE (4)" in text


def test_next_steps_use_the_dashboard_rules():
    d = doc()
    step(d, listing(d, "Passed Co"), "Old step", "2026-12-05", status="passed")  # a finished deal is never due
    step(d, listing(d, "Bought Co"), "Old step", "2026-12-05", status="closed")
    g = listing(d, "Gone Co")
    step(d, g, "Old step", "2026-12-05")
    portfolio.mark_gone(d, g["id"], True, "2026-10-02")
    step(d, listing(d, "Open Co"), "", "2026-12-08")  # a due date with no action still counts
    msg = build(d)
    assert msg.subject == "Equanta: 1 next step due"
    assert "Open Co: No action written (overdue, was due 8 Dec 2026)" in msg.text
    for name in ("Passed Co", "Bought Co", "Gone Co"):
        assert name not in msg.text


def test_next_step_links_open_the_listing():
    d = doc()
    e = listing(d, "Link Co")
    step(d, e, "Call", TODAY)
    msg = build(d)
    assert f"{ORIGIN}/listing/{e['id']}" in msg.text
    assert f'href="{ORIGIN}/listing/{e["id"]}"' in msg.html


# --- price drops ---

def recheck(d, entry, price, day):
    portfolio.update(d, entry, {"asking_price": price}, today=day)


def test_price_drop_this_week_shows_old_to_new_and_says_where_it_comes_from():
    d = doc()
    e = listing(d, "Drop Co")
    recheck(d, e, "500000", "2026-12-07")
    msg = build(d)
    assert msg.subject == "Equanta: 1 price drop"
    assert "PRICE DROPS (1)" in msg.text
    assert "Drop Co: $600,000 → $500,000 (down 17%)" in msg.text
    assert "From your rechecks" in msg.text and "From your rechecks" in msg.html


def test_price_rise_old_drop_and_no_change_are_not_price_drops():
    d = doc()
    up = listing(d, "Up Co")
    recheck(d, up, "700000", "2026-12-08")
    old = listing(d, "Old Drop Co")
    recheck(d, old, "500000", "2026-11-20")  # before the window
    same = listing(d, "Same Co")
    recheck(d, same, "$600k", "2026-12-08")  # the same number written differently
    assert build(d) is None


def test_two_drops_in_a_week_show_the_net_move_and_a_drop_then_rise_is_not_a_drop():
    d = doc()
    two = listing(d, "Two Co")
    recheck(d, two, "550000", "2026-12-05")
    recheck(d, two, "500000", "2026-12-08")
    back = listing(d, "Back Co")
    recheck(d, back, "500000", "2026-12-05")
    recheck(d, back, "650000", "2026-12-08")
    msg = build(d)
    assert "Two Co: $600,000 → $500,000 (down 17%)" in msg.text
    assert "Back Co" not in msg.text
    assert msg.subject == "Equanta: 1 price drop"


def test_a_drop_on_a_listing_that_is_gone_is_left_out_of_price_drops():
    d = doc()
    e = listing(d, "Gone Drop Co")
    recheck(d, e, "500000", "2026-12-05")
    portfolio.mark_gone(d, e["id"], True, "2026-12-08")
    msg = build(d)
    assert "PRICE DROPS" not in msg.text and "NO LONGER LISTED (1)" in msg.text


# --- new listings ---

def test_new_listings_this_week_with_verdict_and_on_paper_score():
    d = doc()
    listing(d, "Fresh Co", added="2026-12-08")
    listing(d, "Edge Co", added="2026-12-02")  # the window is [Dec 2, Dec 9): the first day is in
    listing(d, "Stale Co", added="2026-12-01")  # the day before it is out
    msg = build(d)
    assert msg.subject == "Equanta: 2 new"
    assert "NEW LISTINGS (2)" in msg.text
    assert re.search(r"- Fresh Co: .+, On paper \d+\.\d\n", msg.text)
    assert "Stale Co" not in msg.text


def test_a_listing_dated_on_the_run_day_waits_for_the_next_email():
    d = doc()
    listing(d, "Today Co", added=TODAY)
    assert build(d) is None
    listing(d, "Yesterday Co", added="2026-12-08")
    assert build(d).subject == "Equanta: 1 new" and "Today Co" not in build(d).text
    assert "Today Co" in build_digest(d, "2026-12-10", CFG, ORIGIN, since=TODAY).text  # the next window starts today


# --- no longer listed ---

def test_no_longer_listed_this_week():
    d = doc()
    portfolio.mark_gone(d, listing(d, "Sold Co")["id"], True, "2026-12-06")
    portfolio.mark_gone(d, listing(d, "Older Co")["id"], True, "2026-11-20")
    msg = build(d)
    assert msg.subject == "Equanta: 1 no longer listed"
    assert "NO LONGER LISTED (1)" in msg.text
    assert "Sold Co: marked no longer listed 6 Dec 2026" in msg.text
    assert "Older Co" not in msg.text


def test_a_listing_added_and_gone_in_the_same_week_is_listed_once_as_gone_only():
    d = doc()
    e = listing(d, "Blink Co", added="2026-12-07")
    portfolio.mark_gone(d, e["id"], True, "2026-12-08")
    msg = build(d)
    assert msg.subject == "Equanta: 1 no longer listed"


# --- pages waiting ---

def test_pages_waiting_in_the_queue():
    d = doc()
    for n in range(3):
        portfolio.queue_add(d, f"https://example.test/page{n}", f"Page {n}", "some text", TODAY, CFG.queue)
    msg = build(d)
    assert msg.subject == "Equanta: 3 pages waiting"
    assert "PAGES WAITING\n" in msg.text and "PAGES WAITING (" not in msg.text
    assert "3 pages waiting for Claude" in msg.text
    assert "3 pages waiting for Claude" in msg.html
    one = doc()
    portfolio.queue_add(one, "https://example.test/p", "P", "text", TODAY, CFG.queue)
    assert build(one).subject == "Equanta: 1 page waiting"
    assert "1 page waiting for Claude" in build(one).text


# --- subject, order, limits ---

def full_portfolio():
    d = doc()
    for n in range(3):
        listing(d, f"New {n}", added="2026-12-08")
    recheck(d, listing(d, "Cut Co"), "500000", "2026-12-07")
    for n in range(2):
        step(d, listing(d, f"Due {n}"), "Call", "2026-12-10")
    return d


def test_subject_counts_each_section_in_the_designed_order():
    assert build(full_portfolio()).subject == "Equanta: 3 new, 1 price drop, 2 next steps due"


def test_sections_come_in_the_designed_order():
    d = full_portfolio()
    portfolio.mark_gone(d, listing(d, "Gone Co")["id"], True, "2026-12-08")
    portfolio.queue_add(d, "https://example.test/p", "P", "text", TODAY, CFG.queue)
    text = build(d).text
    heads = ["NEXT STEPS DUE", "PRICE DROPS", "NEW LISTINGS", "NO LONGER LISTED", "PAGES WAITING"]
    assert [text.index(h) for h in heads] == sorted(text.index(h) for h in heads)
    assert build(d).subject == "Equanta: 3 new, 1 price drop, 2 next steps due, 1 no longer listed, 1 page waiting"


def test_a_section_with_nothing_has_no_heading():
    text = build(full_portfolio()).text
    assert "NO LONGER LISTED" not in text and "PAGES WAITING" not in text


def test_each_section_is_capped_and_the_rest_counted():
    d = doc()
    cap = CFG.digest.max_lines
    for n in range(cap + 3):
        listing(d, f"Fresh {n:02d}", added="2026-12-08")
    msg = build(d)
    assert msg.subject == f"Equanta: {cap + 3} new"
    assert f"NEW LISTINGS ({cap + 3})" in msg.text
    assert msg.text.count("- Fresh ") == cap
    assert f"and 3 more: {ORIGIN}/portfolio" in msg.text
    assert "and 3 more</a>" in msg.html


# --- footer and links ---

def test_footer_has_the_screening_line_the_settings_link_and_why():
    msg = build(full_portfolio())
    for body in (msg.text, msg.html):
        assert DISCLAIMER in body or DISCLAIMER.replace("'", "&#x27;") in body
        assert OFF_TEXT in body
        assert f"{ORIGIN}{SETTINGS_PATH}" in body
        assert WHY.replace("'", "&#x27;") in body or WHY in body


def test_no_tracking_and_only_the_sites_own_links():
    msg = build(full_portfolio())
    assert "<img" not in msg.html and "<script" not in msg.html and "<iframe" not in msg.html
    links = re.findall(r'href="([^"]+)"', msg.html)
    assert links and all(link.startswith(ORIGIN + "/") for link in links)
    assert not re.search(r"[?&](utm_|track|open|click)", msg.html + msg.text)
    assert all(u.startswith(ORIGIN + "/") for u in re.findall(r"https?://[^\s\"<]+", msg.text))


# --- hostile listing text ---

def test_listing_text_is_escaped_in_the_html():
    d = doc()
    e = listing(d, "<script>alert(1)</script>", added="2026-12-08")
    step(d, e, '"><img src=x onerror=alert(2)>', TODAY)
    msg = build(d)
    assert "<script>alert" not in msg.html and "<img src=x" not in msg.html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in msg.html
    assert "&quot;&gt;&lt;img src=x onerror=alert(2)&gt;" in msg.html
    assert 'onerror=alert(2)>' not in msg.html


def test_a_long_name_is_cut_and_control_characters_are_dropped():
    d = doc()
    cap = CFG.digest.text_max_chars
    e = listing(d, "A" * 300, added="2026-12-08")
    msg = build(d)
    line = next(ln for ln in msg.text.splitlines() if ln.startswith("- A"))
    assert line.startswith("- " + "A" * (cap - 1) + "…")
    assert "A" * cap not in msg.text.replace("…", "")
    d2 = doc()
    e2 = listing(d2, "Plain", added="2026-12-08")
    e2["fields"]["name"] = "Bell\x07 and\x00 null\x1b[31m Co"  # a hand-edited file may hold anything
    assert "Bell and null[31m Co" in build(d2).text
    assert "\x07" not in build(d2).text and "\x00" not in build(d2).html and "\x1b" not in build(d2).html


def test_the_subject_never_holds_listing_text():
    d = doc()
    e = listing(d, "Plain", added="2026-12-08")
    e["fields"]["name"] = "Evil\r\nBcc: x@y.test"
    msg = build(d)
    assert msg.subject == "Equanta: 1 new" and "\n" not in msg.subject and "Evil" not in msg.subject


def test_an_unnamed_listing_still_has_a_line():
    d = doc()
    portfolio.add(d, {"asking_price": "600000"}, today="2026-12-08")
    assert "(unnamed" in build(d).text


# --- the window: [the last email's day, today) ---

def window_doc():
    d = doc()
    for name, day in (("On Since Co", "2026-12-05"), ("Day After Co", "2026-12-06"), ("Today Co", TODAY),
                      ("Tomorrow Co", "2026-12-10")):
        listing(d, name, added=day)
    return d


def test_window_with_a_last_email_starts_on_that_day_and_stops_before_today():
    msg = build_digest(window_doc(), TODAY, CFG, ORIGIN, since="2026-12-05")
    assert msg.subject == "Equanta: 2 new"
    assert "On Since Co" in msg.text and "Day After Co" in msg.text
    assert "Today Co" not in msg.text and "Tomorrow Co" not in msg.text
    assert build_digest(window_doc(), TODAY, CFG, ORIGIN, since="2026-12-06").subject == "Equanta: 1 new"


def test_window_without_a_last_email_is_window_days_back_up_to_before_today():
    d = doc()
    for name, day in (("Out Co", "2026-12-01"), ("In Co", "2026-12-02"), ("Today Co", TODAY)):
        listing(d, name, added=day)
    msg = build_digest(d, TODAY, CFG, ORIGIN, since="")
    assert msg.subject == "Equanta: 1 new" and "Out Co" not in msg.text and "Today Co" not in msg.text
    assert build_digest(d, TODAY, CFG, ORIGIN) is not None  # since is optional
    one = replace(CFG, digest=replace(CFG.digest, window_days=1))
    listing(d, "Yesterday Co", added="2026-12-08")
    assert build_digest(d, TODAY, one, ORIGIN).subject == "Equanta: 1 new"  # [Dec 8, Dec 9): only yesterday


def test_an_email_the_same_day_as_the_last_one_has_an_empty_window():
    assert build_digest(window_doc(), TODAY, CFG, ORIGIN, since=TODAY) is None


def test_price_drops_and_gone_marks_follow_the_same_window():
    d = doc()
    before, on = listing(d, "Before Drop Co"), listing(d, "On Drop Co")
    recheck(d, before, "500000", "2026-12-04")
    recheck(d, on, "500000", "2026-12-05")
    portfolio.mark_gone(d, listing(d, "Before Gone Co")["id"], True, "2026-12-04")
    portfolio.mark_gone(d, listing(d, "On Gone Co")["id"], True, "2026-12-05")
    today_drop = listing(d, "Today Drop Co")
    recheck(d, today_drop, "500000", TODAY)
    text = build_digest(d, TODAY, CFG, ORIGIN, since="2026-12-05").text
    assert "On Drop Co" in text and "On Gone Co" in text
    assert "Before Drop Co" not in text and "Before Gone Co" not in text and "Today Drop Co" not in text


def test_a_bad_since_falls_back_to_the_default_window():
    d = doc()
    listing(d, "Yesterday Co", added="2026-12-08")
    assert build_digest(d, TODAY, CFG, ORIGIN, since="soon").subject == "Equanta: 1 new"


# --- the config the digest reads ---

def test_numbers_come_from_the_config():
    d = doc()
    for n in range(3):
        listing(d, f"Fresh {n}", added="2026-12-08")
    small = replace(CFG, digest=replace(CFG.digest, max_lines=2))
    assert build(d, cfg=small).text.count("- Fresh ") == 2
    short_window = replace(CFG, digest=replace(CFG.digest, window_days=1))
    old = doc()
    listing(old, "Three Days Co", added="2026-12-06")
    assert build(old, cfg=short_window) is None and build(old) is not None
