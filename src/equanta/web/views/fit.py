"""What you're looking for, as the pages show it: the listing card and the portfolio badge.

Display only. The Fit comes from criteria.evaluate; this module only draws it. Every word that came from a
listing goes through e(). A mark (✓ ✗ ?) always sits beside a word, so colour is never the only signal.
"""

from ...criteria import Check, Fit
from .common import e

SETTINGS_LINK = "/settings#criteria"
HEADING = "Fits what you're looking for"
INVITE = "Tell Equanta what you're looking for"
INVITE_MORE = " to see how this listing fits."
FOOT = "Display only: this never changes a score, a verdict or a red flag."
CHANGE = "Change what you're looking for"
UNREADABLE = "Couldn't load what you're looking for; try again."
CASH_UNREADABLE = "Couldn't load your saved cash. Reload the page to try again."

NBSP = "\u00a0"  # keeps a mark with its word on one line
# the word and the mark for each state of one check
WORD = {"meets": "Meets", "misses": "Misses", "unknown": "Not stated"}
MARK = {"meets": "✓", "misses": "✗", "unknown": "?"}
STATUS_KEY = {"fits": "fits", "misses": "misses", "unclear": "unclear"}  # Fit.status, as a data value
# the class names are written out so the stylesheet check can see each one is used
ITEM_CLASS = {"meets": "fit__item--meets", "misses": "fit__item--misses", "unknown": "fit__item--unknown"}
CHIP_CLASS = {"fits": "chip--fit-fits", "misses": "chip--fit-misses", "unclear": "chip--fit-unclear"}


def _item(c: Check) -> str:
    return (f'<li class="fit__item {ITEM_CLASS[c.state]}">'
            f'<span class="fit__state"><span aria-hidden="true">{MARK[c.state]}</span>{NBSP}{WORD[c.state]}</span>'
            f'<span class="fit__what"><b>{e(c.label)}.</b> {e(c.detail)}</span></li>')


def card(fit: Fit | None, unreadable: bool = False) -> str:
    """The card on a listing page. With nothing saved there is no card, only one short line that invites the
    buyer to say; `unreadable` (the saved wishes could not be read just now) says so instead of the invite."""
    if unreadable:
        return f'<p class="fit__line mt-24" id="fit" role="status">{UNREADABLE}</p>'
    if fit is None or not fit.checks:
        return (f'<p class="fit__line mt-24" id="fit"><a class="link" href="{SETTINGS_LINK}">{INVITE}</a>'
                f'{INVITE_MORE}</p>')
    items = "".join(_item(c) for c in fit.checks)
    return (f'<section class="card mt-24 fit" id="fit" aria-labelledby="fit-h">'
            f'<h2 id="fit-h">{HEADING}</h2>'
            f'<p class="fit__status"><b>{e(fit.summary())}</b></p>'
            f'<ul class="fit__list">{items}</ul>'
            f'<p class="small muted mt-12">{FOOT} <a class="link" href="{SETTINGS_LINK}">{CHANGE}</a>.</p></section>')


def badge_text(fit: Fit) -> str:
    """The short badge words: "Fits", "Misses 1 of 4" or "1 of 4 not stated"."""
    if fit.status == "misses":
        return f"Misses {fit.misses} of {len(fit.checks)}"
    if fit.status == "unclear":
        return f"{fit.unknown} of {len(fit.checks)} not stated"
    return "Fits"


def badge(fit: Fit | None) -> str:
    """A small badge for a portfolio row ("" with no criteria saved)."""
    if fit is None or not fit.checks:
        return ""
    mark = {"fits": "✓", "misses": "✗", "unclear": "?"}[fit.status]
    return (f'<span class="chip {CHIP_CLASS[fit.status]}" title="{e(fit.summary())}">'
            f'<span aria-hidden="true">{mark}</span><span class="vh">Fit with what you\'re looking for: </span>'
            f'{e(badge_text(fit))}</span>')
