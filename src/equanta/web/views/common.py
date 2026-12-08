"""Small helpers the page renderers share.

Everything here returns HTML that is already escaped, or plain text meant to
be escaped by the caller (named in each docstring).
"""

import contextvars
import datetime
import re
from dataclasses import dataclass
from html import escape
from urllib.parse import quote

from ...changes import Badge, badges
from ...config import Config
from ...models import ScoreResult
from ...portfolio import ACTIVE_STAGES, STATUSES
from ...verdict import CALL, MOVE, WATCH

# typed to confirm Delete my account on Settings; the server checks the same text
DELETE_ACCOUNT_PHRASE = "delete my account"

_TICKS = re.compile(r"`([^`\n]+)`")


def with_code(text: str) -> str:
    """Plain text made safe to show, with each `like this` pair of backticks shown as code. The text is
    escaped first, so only the <code> tags added here are markup."""
    return _TICKS.sub(r"<code>\1</code>", escape(text))


# the one button on every empty state (an empty portfolio, an empty shortlist, an empty to-do): where to connect
NEXT_STEP_PATH = "/settings#connect"
NEXT_STEP_LABEL = "Connect your Mac"
NEXT_STEP = "Screen a listing from the extension or with Claude on your Mac (the Equanta connector)."
# when the site has no field reader the extension cannot screen, so only the Mac route is offered
NEXT_STEP_MAC = "Screen a listing with Claude on your Mac (the Equanta connector)."


@dataclass(frozen=True)
class Chrome:
    """What the page shell (nav and footer) needs besides a page's own arguments: the contact address,
    whether the visitor is signed in (account, the form token for Sign out) and whether they own the site.
    The site sets it for each request; a renderer called on its own gets the signed-out default."""

    contact: str = ""
    account: str = ""
    csrf: str = ""
    owner: bool = False


_CHROME: contextvars.ContextVar = contextvars.ContextVar("equanta_chrome", default=Chrome())


def chrome() -> Chrome:
    """The shell facts for the page being drawn now (an object with the fields of Chrome)."""
    return _CHROME.get()


def use_chrome(value):
    """Set the shell facts for this request; give the returned token to reset_chrome when done."""
    return _CHROME.set(value)


def reset_chrome(token) -> None:
    _CHROME.reset(token)


def mailto(address: str) -> str:
    """An escaped mailto link target for a plain address, or "" when there is none. quote() keeps it one
    target (no extra headers or recipients); escape() makes it safe in an attribute."""
    address = address.strip()
    return escape("mailto:" + quote(address, safe="@.+-_"), quote=True) if address else ""


def contact_line(address: str, lead: str = "Questions? Email") -> str:
    """One plain sentence with the contact address as a mailto link, or "" when there is no address."""
    mail = mailto(address)
    return f'{escape(lead)} <a class="link" href="{mail}">{escape(address.strip())}</a>.' if mail else ""


def next_step(screening: bool = True) -> str:
    return NEXT_STEP if screening else NEXT_STEP_MAC

_WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
_VERDICT_KEY = {MOVE: "move", CALL: "call", WATCH: "watch"}  # anything else is "pass"


def e(text: object) -> str:
    """Escape for HTML text and attribute values."""
    return escape(str(text), quote=True)


def icon(name: str, css: str = "") -> str:
    """A line icon from the sprite in layout.SPRITE."""
    return f'<svg class="i{" " + css if css else ""}" aria-hidden="true"><use href="#i-{name}"/></svg>'


def notice(text: str) -> str:
    """A one-line message at the top of a page. The x only dismisses it (app.js);
    without JavaScript the message just stays."""
    if not text:
        return ""
    return (f'<div class="notice" role="status"><span>{e(text)}</span>'
            f'<button class="notice__x" type="button" data-dismiss aria-label="Dismiss">{icon("x")}</button></div>')


def plural(n: int, word: str, many: str = "") -> str:
    return f"{n} {word if n == 1 else (many or word + 's')}"


def count_words(n: int) -> str:
    """One to ten as words, anything else as digits."""
    return _WORDS[n] if 0 <= n <= 10 else str(n)


def sentence_case(text: str) -> str:
    return text[:1].upper() + text[1:]


def listing_id(r: ScoreResult) -> int:
    """The portfolio ID, which the pages use in /listing/<id>."""
    return r.listing.row


def headline(r: ScoreResult) -> float:
    """The score a listing is ranked by: Full picture when it has one."""
    return r.full_total if r.full_total is not None else r.total


def verdict_key(label: str) -> str:
    return _VERDICT_KEY.get(label, "pass")


def flag_count(r: ScoreResult) -> int:
    # the cap reason replaces the margin flag, so the count is the same either way
    return len(r.flags)


def is_active(r: ScoreResult) -> bool:
    return not r.listing.gone


def status_label(r: ScoreResult) -> str:
    """Your status in words, or '' for a CSV row."""
    return STATUSES.get(r.listing.status, "")


def score_text(x: float | None, capped: bool = False) -> str:
    if x is None:
        return "n/a"
    return f"{x:.1f}{'*' if capped else ''}"


def fill(x: float) -> str:
    """The class that fills a meter to x out of 100 (v0 to v100)."""
    return f"v{max(0, min(100, round(x)))}"


def exact(x: float) -> str:
    """Classes that place something at x out of 100 to a tenth: the whole part
    (v0 to v100) and the tenth (f0 to f9). The stylesheet adds them up."""
    tenths = max(0, min(1000, round(x * 10)))
    return f"v{tenths // 10} f{tenths % 10}"


def verdict_chip(label: str) -> str:
    return f'<span class="chip chip--{verdict_key(label)}">{e(label)}</span>'


def badge_chip(b: Badge, cfg: Config) -> str:
    if b.kind == "new":
        # not just "New": that is also a status word. Say it means recently added, and for how long.
        text = f"Added in the last {plural(cfg.recent_days, 'day')}"
        return f'<span class="chip chip--new">{e(text)}</span>'
    if b.kind in ("down", "up"):
        # one down arrow; the up chip turns it round in CSS
        return f'<span class="chip chip--{b.kind}"><svg class="i" aria-hidden="true"><use href="#i-down"/></svg>{e(b.text)}</span>'
    if b.kind == "gone":
        return f'<span class="chip chip--gone">{e(b.text)}</span>'
    return f'<span class="chip chip--data">{e(b.text)}</span>'


def _days_ago(iso: str, today: str) -> int | None:
    try:
        return (datetime.date.fromisoformat(today) - datetime.date.fromisoformat(iso)).days
    except (ValueError, TypeError):
        return None


def recent_badges(r: ScoreResult, today: str, cfg: Config) -> list[Badge]:
    """This week's news on a listing: the badges, but 'No longer listed' only
    when it went gone inside the recent window (the badge itself never expires)."""
    out = []
    for b in badges(r.listing, today, cfg.recent_days):
        if b.kind == "gone":
            age = _days_ago(r.listing.gone, today)
            if age is None or not 0 <= age <= cfg.recent_days:
                continue
        out.append(b)
    return out


# --- the deal pipeline: due dates and time in a stage ----------------------------------------------

def _day(iso) -> datetime.date | None:
    try:
        return datetime.date.fromisoformat(iso) if isinstance(iso, str) and len(iso) == 10 else None
    except ValueError:
        return None


def is_open(l) -> bool:
    """True while the deal is still moving (New through In diligence). A Bought or Passed deal keeps its
    saved next step as plain text, but is never counted as due or overdue."""
    return (l.status or "new") in ACTIVE_STAGES


def due_text(iso: str, today: str) -> str:
    """A due date as "12 Dec", with the year when it is not this year; '' if it is not a real date."""
    d, now = _day(iso), _day(today)
    if d is None:
        return ""
    short = f"{d.day} {d.strftime('%b')}"
    return short if now is None or d.year == now.year else f"{short} {d.year}"


def due_tag(iso: str, today: str) -> str:
    """The "Due 12 Dec" tag. app.js turns it into Overdue or Due today with the visitor's own date, so the
    server never decides (it cannot know the visitor's day); without JavaScript it stays "Due 12 Dec"."""
    text = due_text(iso, today)
    if not text:
        return ""
    return f'<span class="chip chip--src chip--due" data-due="{e(iso)}" data-was="{e(text)}">Due {e(text)}</span>'


def stage_days(l, today: str) -> int | None:
    """Whole days in the current stage: from the last history entry for it, else when the status last
    changed. None when there is no usable date (a listing that was never moved)."""
    since = next((h["date"] for h in reversed(l.status_history) if h.get("status") == l.status), "")
    start, now = _day(since) or _day(l.status_changed), _day(today)
    if start is None or now is None:
        return None
    return max(0, (now - start).days)
