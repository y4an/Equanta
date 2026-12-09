"""The weekly digest: one short email about one person's own portfolio.

Pure: a saved portfolio and today's date go in; a message (subject, plain text, HTML) comes out, or
None when every section is empty (then nothing is sent). No network, no clock, no storage here.

Sections, in this order, each left out when empty: next steps due, price drops, new listings,
no longer listed, pages waiting. Everything comes from what the portfolio already stores (`added`,
`history`, `gone`, the next step and its due date, the queue). The site fetches no listing pages, so a
price drop appears only when the listing was re-added or rechecked from the Mac that week.

Listing text is untrusted: names and next steps are cut, stripped of control characters, and escaped
in the HTML. Links are the site's own pages and carry nothing that identifies the reader. No tracking.
"""

import datetime
import html
from dataclasses import dataclass

from .changes import _money, _pct, nice_date, price_move, short
from .config import Config
from .portfolio import ACTIVE_STAGES, queue_summaries, to_listings
from .report import DISCLAIMER
from .scoring import score_all
from .verdict import verdict
from .web.views.layout import DASHBOARD_PATH

SETTINGS_PATH = "/settings"
WHY = ("You're getting this because you turned on the weekly email in your Equanta settings. "
       "It covers your own portfolio only.")
RECHECK_NOTE = "From your rechecks: a price shows up here only when the listing was re-added or rechecked on your Mac."
OFF_TEXT = "Turn this off in Settings"


@dataclass(frozen=True)
class Digest:
    subject: str
    text: str
    html: str


@dataclass(frozen=True)
class _Line:
    label: str  # the listing's name, cut and cleaned
    detail: str  # what to know about it, plain text
    path: str  # the site page it opens


@dataclass(frozen=True)
class _Section:
    key: str  # the subject word group it counts under
    title: str
    lines: list[_Line]  # at most max_lines, shown
    total: int  # how many there were
    note: str = ""

    @property
    def heading(self) -> str:
        # the pages-waiting line already holds its own count
        return self.title if self.key == "queue" else f"{self.title} ({self.total})"


def _day(text: str) -> datetime.date | None:
    try:
        return datetime.date.fromisoformat(text)
    except (ValueError, TypeError):
        return None


def _within(iso: str, since: datetime.date, today: datetime.date) -> bool:
    # the window is [since, today): from the last email's day up to, not including, today. Today's items go in
    # the next email, whose window starts today, so every date lands in exactly one email
    d = _day(iso)
    return d is not None and since <= d < today


def _clean(text: str, limit: int) -> str:
    # one printable line, cut at limit
    return short("".join(c for c in (text or "") if c.isprintable() or c.isspace()), limit)


def _is_open(listing) -> bool:
    # the dashboard's Next up rule: still moving (New through In diligence) and still listed
    return not listing.gone and (listing.status or "new") in ACTIVE_STAGES


def _due_words(due: datetime.date, today: datetime.date) -> str:
    gap = (due - today).days
    if gap < 0:
        return f"overdue, was due {nice_date(due.isoformat())}"
    return "due today" if gap == 0 else f"due {nice_date(due.isoformat())}"


def _next_steps(results, today, cfg: Config) -> list[tuple[datetime.date, _Line]]:
    last = today + datetime.timedelta(days=cfg.pipeline.due_soon_days)
    found = []
    for r in results:
        due = _day(r.listing.next_action_due)
        if due is None or due > last or not _is_open(r.listing):
            continue
        step = _clean(r.listing.next_action, cfg.digest.text_max_chars) or "No action written"
        found.append((due, _Line(_clean(r.listing.label, cfg.digest.text_max_chars),
                                 f"{step} ({_due_words(due, today)})", f"/listing/{r.listing.row}")))
    return sorted(found, key=lambda t: (t[0], t[1].label))  # overdue first, then soonest


def _price_drop(listing, since, today) -> tuple[float, float] | None:
    # the first old price and the last new price among this week's changes, when the net move is down
    first = last = None
    for entry in listing.history:
        if not _within(entry.get("date", ""), since, today):
            continue
        change = entry.get("changes", {}).get("asking_price")
        if not change or not price_move(*change):
            continue
        old, new = price_move(*change)[:2]
        first = old if first is None else first
        last = new
    if first is None or last is None or last >= first:
        return None
    return first, last


def _section(key: str, title: str, items: list[_Line], cfg: Config, note: str = "") -> _Section | None:
    if not items:
        return None
    return _Section(key, title, items[: cfg.digest.max_lines], len(items), note)


def _sections(results, queued: int, since: datetime.date, today: datetime.date, cfg: Config) -> list[_Section]:
    d = cfg.digest
    listed = [r for r in results if not r.listing.gone]
    drops, new, gone = [], [], []
    for r in listed:
        name = _clean(r.listing.label, d.text_max_chars)
        move = _price_drop(r.listing, since, today)
        if move:
            drops.append(_Line(name, f"{_money(move[0])} → {_money(move[1])} (down {_pct((move[1] - move[0]) / move[0] * 100)})",
                               f"/listing/{r.listing.row}"))
        if _within(r.listing.added, since, today):
            score = f"{r.total:.1f}" + (" capped" if r.capped else "")
            new.append(_Line(name, f"{verdict(r, cfg).label}, On paper {score}", f"/listing/{r.listing.row}"))
    for r in results:
        if r.listing.gone and _within(r.listing.gone, since, today):
            gone.append(_Line(_clean(r.listing.label, d.text_max_chars),
                              f"marked no longer listed {nice_date(r.listing.gone)}", f"/listing/{r.listing.row}"))
    steps = [line for _, line in _next_steps(results, today, cfg)]
    waiting = ([_Line(f"{queued} page{'' if queued == 1 else 's'} waiting for Claude",
                      "Ask Claude on your Mac to screen your Equanta queue.", DASHBOARD_PATH)] if queued else [])
    out = [
        _section("next", "Next steps due", steps, cfg),
        _section("drop", "Price drops", drops, cfg, RECHECK_NOTE),
        _section("new", "New listings", new, cfg),
        _section("gone", "No longer listed", gone, cfg),
        _section("queue", "Pages waiting", waiting, cfg),
    ]
    return [s for s in out if s]


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _subject(sections: list[_Section], queued: int) -> str:
    by = {s.key: s.total for s in sections}
    words = {
        "new": lambda n: f"{n} new",
        "drop": lambda n: _plural(n, "price drop", "price drops"),
        "next": lambda n: _plural(n, "next step due", "next steps due"),
        "gone": lambda n: f"{n} no longer listed",
        "queue": lambda n: _plural(queued, "page waiting", "pages waiting"),  # its one line holds the count
    }
    parts = [words[k](by[k]) for k in ("new", "drop", "next", "gone", "queue") if k in by]
    return "Equanta: " + ", ".join(parts)


def _text(sections: list[_Section], origin: str, today: datetime.date, more_path: str) -> str:
    out = [f"Your Equanta week, {nice_date(today.isoformat())}", ""]
    for s in sections:
        out.append(s.heading.upper())
        if s.note:
            out.append(s.note)
        for line in s.lines:
            out += [f"- {line.label}: {line.detail}", f"  {origin}{line.path}"]
        if s.total > len(s.lines):
            out += [f"  and {s.total - len(s.lines)} more: {origin}{more_path}"]
        out.append("")
    out += ["--", DISCLAIMER, f"{OFF_TEXT}: {origin}{SETTINGS_PATH}", WHY, ""]
    return "\n".join(out)


def _html(sections: list[_Section], origin: str, today: datetime.date, more_path: str) -> str:
    q = lambda s: html.escape(s, quote=True)
    body = [f"<h1 style=\"font-size:18px;margin:0 0 12px\">Your Equanta week, {q(nice_date(today.isoformat()))}</h1>"]
    for s in sections:
        body.append(f"<h2 style=\"font-size:15px;margin:20px 0 6px\">{q(s.heading)}</h2>")
        if s.note:
            body.append(f"<p style=\"margin:0 0 6px;color:#555\">{q(s.note)}</p>")
        items = "".join(
            f"<li style=\"margin:0 0 4px\"><a href=\"{q(origin + line.path)}\">{q(line.label)}</a>: {q(line.detail)}</li>"
            for line in s.lines)
        body.append(f"<ul style=\"margin:0;padding-left:20px\">{items}</ul>")
        if s.total > len(s.lines):
            body.append(f"<p style=\"margin:6px 0 0\"><a href=\"{q(origin + more_path)}\">"
                        f"and {s.total - len(s.lines)} more</a></p>")
    body.append("<hr style=\"margin:24px 0 12px;border:0;border-top:1px solid #ccc\">"
                f"<p style=\"font-size:12px;color:#555;margin:0 0 6px\">{q(DISCLAIMER)}</p>"
                f"<p style=\"font-size:12px;color:#555;margin:0 0 6px\"><a href=\"{q(origin + SETTINGS_PATH)}\">{q(OFF_TEXT)}</a></p>"
                f"<p style=\"font-size:12px;color:#555;margin:0\">{q(WHY)}</p>")
    return ("<!doctype html><html><body style=\"font-family:system-ui,sans-serif;font-size:14px;color:#111;"
            "max-width:560px;margin:0 auto;padding:16px\">" + "".join(body) + "</body></html>")


def build_digest(doc: dict, today: str, cfg: Config, origin: str, since: str = "") -> Digest | None:
    """The email for one portfolio, or None when there is nothing to say.
    `origin` is the site's own https address (no trailing slash): every link starts with it.
    `since` is the day of the account's last email: new listings, price drops and no-longer-listed marks count
    when dated from that day up to, but not including, today. Blank (no earlier email): from window_days days
    before today up to, but not including, today."""
    day = _day(today)
    if day is None:
        raise ValueError("today must be a date like 2026-12-07")
    start = _day(since) if since else None
    if start is None:
        start = day - datetime.timedelta(days=cfg.digest.window_days)
    results = score_all(to_listings(doc, cfg.sanity, today, cfg.outside), cfg)
    queued = len(queue_summaries(doc))
    sections = _sections(results, queued, start, day, cfg)
    if not sections:
        return None
    more = "/portfolio"  # "and N more" opens the portfolio, where every listing is
    return Digest(_subject(sections, queued), _text(sections, origin, day, more), _html(sections, origin, day, more))
