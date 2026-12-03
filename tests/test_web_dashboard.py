"""The signed-in front page (dashboard): shortlist first, a changes strip only when something changed,
quick actions, one next step when empty, and a plain link to the public page at /about."""

import re
from dataclasses import replace

import pytest

from conftest import DEFAULT, ROOT
from equanta.report import DISCLAIMER
from equanta.verdict import verdict
from equanta.web.views import home
from equanta.web.views.layout import e
from test_web_early_access import make
from test_web_site import Env, fake_views
from test_web_views import KW, TODAY, build, fixture_entries, numbered, section, text

DOWN = {"history": [{"date": "2026-11-24", "changes": {"asking_price": ["400000", "360000"]}}], "price": "360000"}

STATIC = ROOT / "src" / "equanta" / "web" / "static"


def render(res, **kw):
    return home.render(res, DEFAULT, TODAY, **KW, **kw)


def cards(out):
    """The shortlist cards in page order: (listing id, name)."""
    return [(int(i), n) for i, n in re.findall(r'<a class="rank" href="/listing/(\d+)">.*?<h3>([^<]*)</h3>', out, re.S)]


def card_of(out, row):
    """The HTML of one shortlist card."""
    start = out.index(f'<a class="rank" href="/listing/{row}">')
    return out[start: out.index("</a>", start)]


# --- 0, 1, 5 and 32 listings --------------------------------------------------

def test_zero_listings_gives_one_next_step_and_no_essay():
    out = render([])
    assert "Add your first listing." in text(out)
    assert out.count('<a class="btn"') == 1 and 'href="/settings#connect">Connect your Mac<' in out
    for absent in ('class="rank"', 'id="short-h"', "New and changed", "Download CSV", "Assumptions in use", "data-pin"):
        assert absent not in out, absent
    assert len(re.findall(r"<p\b", section(out, 'id="empty-h"'))) == 1  # one short paragraph, not an essay
    assert DISCLAIMER in out and 'href="/about"' in out


def test_one_listing_is_one_card_with_score_and_verdict():
    res = build(numbered(1))
    out = render(res)
    assert cards(out) == [(res[0].listing.row, "Biz 0")]
    assert "Top 5 in ranked order." in out and "See all 1 ranked" in out
    card = card_of(out, res[0].listing.row)
    assert verdict(res[0], DEFAULT).label in card
    shown = res[0].full_total if res[0].full_total is not None else res[0].total
    assert f"{shown:.1f}" in card


def test_five_listings_fill_the_shortlist():
    res = build(numbered(5))
    out = render(res)
    assert [n for _, n in cards(out)] == [r.listing.label for r in res]


def test_thirty_two_listings_show_the_top_five_in_ranked_order_and_link_to_all():
    res = build(numbered(32))
    out = render(res)
    assert [i for i, _ in cards(out)] == [r.listing.row for r in res[:5]]
    assert "See all 32 ranked" in out and 'href="/portfolio"' in out
    assert re.search(r"<b>32</b><span>saved</span>", out)


def test_shortlist_is_clean_rows_first():
    res = build(fixture_entries())
    clean = [r for r in res if not r.has_data_issues and not r.listing.gone]
    messy = [r for r in res if r.has_data_issues and not r.listing.gone]
    assert clean and messy
    out = render(res)
    assert [n for _, n in cards(out)] == [r.listing.label for r in [*clean, *messy][:5]]


def test_shortlist_size_is_the_config_number():
    cfg = replace(DEFAULT, online=replace(DEFAULT.online, shortlist_size=2))
    out = home.render(build(numbered(6), cfg), cfg, TODAY, **KW)
    assert len(cards(out)) == 2 and "Top 2 in ranked order." in out


# --- badges and the changes strip ---------------------------------------------

def test_cards_carry_new_and_price_down_badges():
    res = build(fixture_entries(A={"added": TODAY}, F=DOWN))
    out = render(res)
    new = next(r for r in res if r.listing.label.endswith("A") or "Test Business A" in r.listing.label)
    down = next(r for r in res if "Test Business F" in r.listing.label)
    shown = {row for row, _ in cards(out)}
    assert new.listing.row in shown and down.listing.row in shown
    assert "chip--new" in card_of(out, new.listing.row)
    assert "chip--down" in card_of(out, down.listing.row)
    quiet = next(r for r in res if r.listing.row in shown and r not in (new, down))
    assert "chip--new" not in card_of(out, quiet.listing.row) and "chip--down" not in card_of(out, quiet.listing.row)


def test_changes_strip_lists_new_down_and_gone():
    res = build(fixture_entries(A={"added": TODAY}, D={"gone": "2026-11-26", "status": "passed"}, F=DOWN))
    out = render(res)
    strip = section(out, "New and changed")
    assert "chip--new" in strip and "chip--down" in strip and "chip--gone" in strip
    assert f"last {DEFAULT.recent_days} days" in strip
    gone = next(r for r in res if r.listing.gone)
    assert f'href="/listing/{gone.listing.row}"' in strip
    # a listing no longer listed is never on the shortlist
    assert f'class="rank" href="/listing/{gone.listing.row}"' not in out


def test_no_changes_means_no_strip():
    out = render(build(fixture_entries()))
    assert "New and changed" not in out and "dash-changes" not in out


def test_shortlist_comes_first_then_the_strip():
    out = render(build(fixture_entries(A={"added": TODAY}, F=DOWN)))
    assert out.index('id="dash-h"') < out.index('id="short-h"') < out.index("New and changed")


# --- quick actions and the public link ----------------------------------------

def test_quick_actions_are_real_links():
    out = render(build(numbered(3)))
    bar = re.search(r'<div class="btn-row dash__actions">(.*?)</div>', out, re.S).group(1)
    links = re.findall(r'<a class="btn[^"]*" href="([^"]+)">([^<]+)</a>', bar)
    assert links == [("/portfolio", "View full portfolio"), ("/portfolio.csv", "Download CSV"),
                     ("/settings#connect", "Connect your Mac"), ("/settings", "Settings")]


@pytest.mark.parametrize("n", [0, 1, 5, 32])
def test_link_to_the_public_page_is_on_every_dashboard(n):
    out = render(build(numbered(n)))
    assert re.search(r'<a class="link link--tap" href="/about">About Equanta</a>', out)


def test_dashboard_is_not_the_public_page():
    out = render(build(numbered(3)))
    assert "early-access" not in out and "Request early access" not in out
    assert "<title>Your dashboard" in out


# --- plain words, the shell, the security rules -------------------------------

def test_sde_and_dscr_are_plain_words_first():
    res = build([(dict(numbered(1)[0][0], sde=""), {})])  # a missing SDE puts the word in the to-do list
    todo = text(section(render(res), 'id="todo-h"'))
    assert "cash flow (SDE)" in todo
    assert not re.search(r"(?<![\w(])SDE(?![\w)])", todo)  # never bare


def test_the_assumptions_caption_says_loan_cover_first():
    out = render(build(numbered(2)))
    caption = text(re.search(r'<p class="small muted assume-line">(.*?)</p>', out, re.S).group(1))
    assert caption.count("loan cover (DSCR)") == 1 and caption.count("DSCR") == 1  # named once
    assert caption.endswith(f"flagged below {DEFAULT.assumptions.dscr_threshold:g}×.")
    assert "seller note 7.00% over 7 yrs counted in loan cover (DSCR)" in caption


def test_caption_rewrite_still_matches_the_memo_line():
    # home._caption rewrites the end of report.assumptions_line; if that line changes, this fails here
    from equanta.report import assumptions_line
    assert assumptions_line(DEFAULT).endswith(f", DSCR threshold {DEFAULT.assumptions.dscr_threshold:g}")


def test_no_separate_jargon_explainer_line():
    assert "todo__gloss" not in render(build(numbered(2))) and not hasattr(home, "GLOSS")


@pytest.mark.parametrize("n", [0, 3, 32])
def test_shell_and_rules_hold(n):
    out = render(build(numbered(n)))
    assert DISCLAIMER in out and '<main id="top">' in out and 'class="foot' in out
    assert 'class="nav' in out and "aria-controls" in out  # the mobile menu button
    assert not re.search(r"\sstyle=|\son[a-z]+=|<style|javascript:", out)
    assert not re.search(r'(src|href|action)="https?://', out)
    assert all(f'nonce="{KW["nonce"]}"' in t for t in re.findall(r"<script\b[^>]*>", out))


def test_listing_text_is_escaped_on_the_dashboard():
    evil = "<script>alert(1)</script>"
    entries = numbered(2, new=2)
    entries[0][0]["name"] = evil
    out = render(build(entries))
    assert "<script>alert" not in out and e(evil) in out


# --- the site: /dashboard is the dashboard when signed in, /about is the public page ---

def test_signed_in_dashboard_is_the_dashboard_and_about_is_the_public_page():
    env, _ = make()
    b = env.signed_in()
    assert "<h1>home</h1>" in b.get("/dashboard").body
    r = b.get("/about")
    assert r.status == 200 and "<h1>marketing</h1>" in r.body and "<h1>home</h1>" not in r.body
    assert r.header("Vary") == "Cookie" and r.header("Cache-Control") == "no-store"


def test_about_works_signed_out_too():
    env, _ = make()
    r = env.browser().get("/about")
    assert r.status == 200 and "<h1>marketing</h1>" in r.body


def test_signed_out_root_is_unchanged():
    env, _ = make()
    r = env.browser().get("/")
    assert r.status == 200 and "<h1>marketing</h1>" in r.body


# --- a big import is not a wall -------------------------------------------------

def test_strip_stops_at_the_shortlist_size_and_links_to_the_rest():
    res = build(numbered(32, new=32))
    out = render(res)
    strip = section(out, "New and changed")
    assert strip.count('class="item"') == DEFAULT.online.shortlist_size
    assert "and 22 more new or changed." in strip and 'href="/portfolio"' in strip  # 5 are on the shortlist above


def test_strip_puts_price_moves_and_gone_before_plain_new_ones():
    entries = numbered(12, new=12)
    entries[11][1].update(DOWN)  # the lowest-ranked listing has a price drop
    entries[11][1]["price"] = "360000"
    res = build(entries)
    strip = section(render(res), "New and changed")
    down = next(r for r in res if r.listing.label == "Biz 11")
    assert strip.index(f'href="/listing/{down.listing.row}"') < strip.index(f'href="/listing/{res[0].listing.row}"')


# --- names, nav label, canonical -----------------------------------------------

def test_lead_and_todo_links_use_the_full_name_so_listings_stay_apart():
    res = build(fixture_entries(A={"added": TODAY}, B={"added": TODAY}))
    out = render(res)
    lead = text(re.search(r'<p class="lead dash__lead">(.*?)</p>', out, re.S).group(1))
    b = next(r for r in res if r.listing.label.startswith("Test Business B"))
    assert b.listing.label in lead and "Test Business B - " in lead
    assert f"Open {b.listing.label}" in text(section(out, 'id="todo-h"'))


def test_the_nav_calls_the_dashboard_the_dashboard():
    out = render(build(numbered(2)))
    assert '<a href="/dashboard" aria-current="page">Dashboard</a>' in out and ">Home<" not in out


def test_about_has_the_front_page_as_its_canonical_link_and_is_not_in_the_sitemap():
    def marketing(*, csrf, nonce, state="", error="", cfg=None):
        return ('<!doctype html><html><head><title>Equanta</title></head><body>'
                f'<script nonce="{nonce}">1</script><h1>marketing</h1></body></html>')
    env = Env(views=fake_views(marketing=marketing))  # the fake page has a head, so the canonical link can be added
    for browser in (env.browser(), env.signed_in()):
        r = browser.get("/about")
        assert f'<link rel="canonical" href="{DEFAULT.site.base_url}/">' in r.body
    assert "/about" not in DEFAULT.site.sitemap_paths


# --- review fixes ---------------------------------------------------------------

NOT_ADVICE = "Screening only, not financial advice."


def lead_text(out):
    return text(re.search(r'<p class="lead dash__lead">(.*?)</p>', out, re.S).group(1))


def test_the_head_says_screening_only_with_no_listings_some_and_all_gone():
    gone = build(numbered(2))
    for r in gone:
        r.listing.gone = "2026-11-26"
    for res in ([], build(numbered(3)), gone):
        head = section(render(res), 'id="dash-h"')
        assert NOT_ADVICE in text(head)
        assert 'class="small muted dash__note"' in head and "style=" not in head
        if res:  # the line sits under the quick actions
            assert head.index("dash__actions") < head.index(NOT_ADVICE)


def test_the_strip_counts_the_rest_as_new_or_changed():
    entries = numbered(12, new=12)
    entries[11][1].update(DOWN)  # one price move, so the strip also lists a non-new item
    entries[11][1]["price"] = "360000"
    out = render(build(entries))
    more = text(re.search(r'<p class="win__more small">(.*?)</p>', out, re.S).group(1))
    assert more.startswith("and 7 more new or changed.") and "more changed" not in more


def test_when_every_item_is_new_the_strip_does_not_repeat_the_shortlist():
    out = render(build(numbered(32, new=32)))
    short = {row for row, _ in cards(out)}
    strip = section(out, "New and changed")
    listed = {int(i) for i in re.findall(r'<a class="item" href="/listing/(\d+)"', strip)}
    assert listed and not listed & short
    assert f"and {32 - len(short) - len(listed)} more new or changed." in strip
    # every new listing is already on the shortlist: nothing is left to show, so no strip
    assert "New and changed" not in render(build(numbered(3, new=3)))


def test_the_strip_keeps_shortlisted_listings_when_something_else_changed():
    strip = section(render(build(fixture_entries(A={"added": TODAY}, F=DOWN))), "New and changed")
    assert "chip--new" in strip and "chip--down" in strip


def test_two_long_names_with_the_same_start_stay_apart_and_keep_their_tail():
    base = "Sample Co B - Residential Plumbing and Heating Service"
    entries = numbered(3, new=3)
    for entry, suffix in zip(entries, ("", " (copy 2)", " (copy 3)")):
        entry[0]["name"] = base + suffix
    res = build(entries)
    by_label = {r.listing.label: home._name(r, DEFAULT) for r in res}  # the rows are ranked, not in input order
    shown = [by_label[base + s] for s in ("", " (copy 2)", " (copy 3)")]
    limit = DEFAULT.online.name_max_chars
    assert len(set(shown)) == 3 and all(len(n) <= limit for n in shown)
    assert shown[1].endswith("(copy 2)") and shown[2].endswith("(copy 3)")
    assert all(n.startswith("Sample Co B") and "…" in n for n in shown)
    lead = lead_text(render(res))  # the lead and the To do links use the same cut
    assert shown[1] in lead and shown[2] in lead


def test_a_long_name_without_a_tail_is_cut_in_the_middle_and_short_names_stay_whole():
    limit = DEFAULT.online.name_max_chars
    assert home._name(build(numbered(1))[0], DEFAULT) == "Biz 0"
    entries = numbered(2)
    entries[0][0]["name"] = "A" * limit + "-one"
    entries[1][0]["name"] = "A" * limit + "-two"
    one, two = (home._name(r, DEFAULT) for r in build(entries))
    assert one != two and len(one) <= limit and one.endswith("one") and two.endswith("two")


def test_the_assumptions_caption_dates_the_prime_rate_like_the_tile():
    out = render(build(numbered(2)))
    box = text(section(out, 'id="as-h"'))
    assert "last checked 26 Nov 2026" in box  # the tile
    assert "(checked 26 Nov 2026)" in box and "2026-11-26" not in box


def test_every_ranked_row_keeps_room_for_the_capped_stars_so_the_bars_match():
    # "On paper 50.0*" is wider than "On paper 71.2": the label holds one width, so each row's bar is as long
    out = render(build(numbered(2)))
    assert out.count('class="small muted num rank__paper"') >= 1
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    rule = re.search(r"\.rank__paper \{([^}]*)\}", css).group(1)
    assert "min-width: 15ch" in rule and "text-align: right" in rule


def test_the_four_buttons_sit_two_by_two_on_a_tablet():
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    media = re.search(r"@media \(min-width: 640px\) and \(max-width: 1023px\) \{ \.dash__actions \{([^}]*)\}", css)
    assert media and "grid-template-columns: repeat(2, minmax(0, 1fr))" in media.group(1)
