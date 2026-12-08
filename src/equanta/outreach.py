"""Broker outreach kit: a short first message and a call script for one listing.

Built only from the listing's own data and the checks screening already ran.
Plain text, no model, no network. Equanta never sends anything: the buyer
copies the text or opens it in their own email app. Text from the listing is
untrusted; the pages and the memo escape it (e() / md()) when they show it.
"""

import re
from dataclasses import dataclass
from urllib.parse import quote

from .config import Config
from .models import FIELD_NAMES, ScoreResult, gloss
from .portfolio import safe_url
from .report import money
from .scoring import margin_suspect, sanity_flags
from .seller_email import ASKS

HEADING = "Contact the broker"
EXPLAIN = ("Screening only, not financial advice. Built only from this listing's own data; edit before you send. "
           "Equanta never sends anything.")
FOLLOW_UP = "Follow up with the broker"  # the next step Mark as Contacted writes when there is none
GREETING = "Hi,"
SIGN_OFF = "Thanks,\n[your name]"
ABOUT_YOU = "[One line about you: how you plan to pay and when you could move.]"
CALL_ASK = "Could we set up a short call? [your times]"
SUBJECT = "Your listing: {label}"
FALLBACK_LABEL = "your listing"
GAP_LEAD = "A few points I'd like to understand:"
RAW_MAX = 60  # characters of the listing's own text quoted back in a question. ASSUMPTION (design, 2026-12-08):
# enough to recognise the text, short enough to keep the question one line
# stages and states where the kit is not offered: the deal is over or the listing is gone
CLOSED_STAGES = ("closed", "passed")


@dataclass(frozen=True)
class Ask:
    """One question for the broker, with the reason it is asked."""

    key: str
    text: str
    why: str


ALWAYS = (
    Ask("documents", "Which documents can you share now, and which only after an NDA?",
        "Sets what you get before signing."),
    Ask("next_steps", "Is the price firm, and what is the process and timeline if I want to move forward?",
        "Closes the call with a plan."),
)

REASON = Ask("reason", "What is the owner's reason for selling, and when do they want to be done?",
             "The listing gives no reason for sale.")
ADDBACKS = Ask("addbacks", "What add-backs make up the owner earnings (SDE), and what proves each one?",
               "Cash flow looks high next to revenue.")
CHECK = Ask("check", "Can you confirm the asking price, revenue and cash flow (SDE) on the listing are right?",
            "Some numbers look odd next to each other.")
YEARS = Ask("years", "How long has the business traded, and how long has the current owner run it?",
            "The listing gives no years, or only a few.")
REVENUE = Ask("revenue", "What was revenue for the last full year and the year before?",
              "The listing gives no revenue.")
SDE = Ask("sde", "What were the owner earnings (SDE) for the last full year, and how are they worked out?",
          "The listing gives no cash flow (SDE).")
PRICE = Ask("price", "What is the asking price, and what does it include?", "The listing gives no price.")
FINANCING = Ask("financing", "Would the owner finance part of the price, and on what terms?",
                "Loan cover is thin, or the listing is silent on seller financing.")
INDUSTRY = Ask("industry", "What does the business sell, and who are its main customers?",
               "The listing gives no industry.")
UNREADABLE_WHY = "Equanta could not read this field."

# fields a question above already owns, so a Data: issue on them adds nothing
OWNED = {"reason_for_sale", "asking_price", "revenue", "sde", "years_in_business", "industry", "seller_financing_pct"}

_CONTROL = re.compile(r"[\x00-\x1f\x7f\x85  ]+")


def offered(listing) -> bool:
    """The kit is shown only while the listing is still listed and the deal is open."""
    return not listing.gone and listing.status not in CLOSED_STAGES


def _line(text: str) -> str:
    # one line: control characters become a space, runs of spaces shrink
    return " ".join(_CONTROL.sub(" ", text).split())


def _unstated(listing, field: str) -> bool:
    # blank, or only known from an outside estimate: never quoted to the broker as the listing's own
    return getattr(listing, field) is None or field in listing.outside_used


def _field_words(field: str) -> str:
    label = FIELD_NAMES.get(field, field.replace("_", " "))
    return gloss(label) if label.isupper() else label.lower()  # SDE gets its plain words first


def _unreadable(listing) -> list[Ask]:
    seen, out = set(), []
    for issue in listing.issues:
        raw = _line(issue.raw)
        if issue.field in OWNED or issue.field in seen or not raw:
            continue
        seen.add(issue.field)
        text = f'The listing shows "{raw[:RAW_MAX]}" for {_field_words(issue.field)}. What is the right figure?'
        out.append(Ask(f"data_{issue.field}", text, UNREADABLE_WHY))
    return out


def asks(result: ScoreResult, cfg: Config) -> list[Ask]:
    """Every question the listing triggers, in table order, then the two that are always asked."""
    l, m = result.listing, result.metrics
    out = []
    if l.reason_for_sale is None:
        out.append(REASON)
    if margin_suspect(l, cfg):
        out.append(ADDBACKS)
    if sanity_flags(l, m, cfg):
        out.append(CHECK)
    if _unstated(l, "years_in_business") or l.years_in_business < cfg.scoring.min_years:
        out.append(YEARS)
    if _unstated(l, "revenue"):
        out.append(REVENUE)
    if _unstated(l, "sde"):
        out.append(SDE)
    if _unstated(l, "asking_price"):
        out.append(PRICE)
    if (m.dscr is not None and m.dscr < cfg.assumptions.dscr_threshold) or l.seller_financing_pct is None:
        out.append(FINANCING)
    if l.industry is None:
        out.append(INDUSTRY)
    return out + _unreadable(l) + list(ALWAYS)


def call_script(result: ScoreResult, cfg: Config) -> list[Ask]:
    """The questions for the call, at most outreach.script_max; the always-asked two stay last."""
    every = asks(result, cfg)
    room = max(cfg.outreach.script_max - len(ALWAYS), 0)
    return (every[:-len(ALWAYS)][:room] + list(ALWAYS))[-cfg.outreach.script_max:]


def _label(result: ScoreResult) -> str:
    return _line(result.listing.name or "") or FALLBACK_LABEL


def first_message(result: ScoreResult, cfg: Config) -> str:
    """A short plain first message to the broker, ready to edit."""
    l = result.listing
    price = f" (listed at {money(l.asking_price)})" if not _unstated(l, "asking_price") else ""
    link = f" at {l.source_url}" if l.source_url and safe_url(l.source_url) else ""
    gaps = [a for a in asks(result, cfg) if a not in ALWAYS][:cfg.outreach.message_asks]
    lines = [GREETING, "",
             f'I\'m looking at "{_label(result)}"{price}{link}. I\'d like to look closer before deciding.', "",
             "Could you send, or tell me what you can share before an NDA:",
             *[f"- {a}" for a in ASKS], ""]
    if gaps:
        lines += [GAP_LEAD, *[f"- {a.text}" for a in gaps], ""]
    lines += [ABOUT_YOU, "", CALL_ASK, "", SIGN_OFF]
    return "\n".join(lines)


def script_text(result: ScoreResult, cfg: Config) -> str:
    """The call script as plain text, for the Copy script button."""
    parts = [f"{i}. {a.text}\n   Why: {a.why}" for i, a in enumerate(call_script(result, cfg), 1)]
    return "\n".join(parts)


def mailto_href(result: ScoreResult, cfg: Config) -> str:
    """A mailto link with a subject and the message, no recipient. Empty when longer than outreach.mailto_max_chars.
    The text is percent-encoded, so a line break or & in a listing name cannot add a header."""
    subject = SUBJECT.format(label=_label(result))
    href = f"mailto:?subject={quote(subject, safe='')}&body={quote(first_message(result, cfg), safe='')}"
    return href if len(href) <= cfg.outreach.mailto_max_chars else ""
