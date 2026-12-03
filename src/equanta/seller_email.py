"""Questions to send the seller: a plain email built from the memo's red flags.

Nothing new is claimed. Each question is a red flag the memo already lists,
in the memo's plain words, plus a plain question for each outside estimate we
used (never naming where we looked) and the dossier's own seller questions.
Our own "Data:" flags (a field we couldn't read) are left out: they are about
our data, not the seller's business. Display only; Equanta never sends anything.
"""

from .models import ScoreResult, friendly
from .outside import weak_flag
from .scoring import DATA_PREFIX

HEADING = "Questions to send the seller"
EXPLAIN = ("A plain email you can edit and send. It is built from the red flags above "
           "and any seller questions saved with the research.")
GREETING = "Hi [seller's name],"
SIGN_OFF = "Thanks,\n[your name]"
# what the memo's closing line says to verify, as requests
ASKS = ("Tax returns", "Bank statements",
        "A breakdown of the add-backs behind the owner earnings (SDE)")
# an outside figure we leaned on becomes a plain question; the email never says where we looked
OUTSIDE_QUESTIONS = {
    "asking_price": "What is the asking price, and what does it include?",
    "revenue": "What was the revenue for the last full year?",
    "sde": "What were the owner earnings (SDE) for the last full year?",
    "years_in_business": "How many years has the business traded?",
}


def _outside_flags(result: ScoreResult) -> dict[str, str]:
    # the red flag of each outside figure we used as an estimate, mapped to its field
    return {weak_flag(f): f.target for f in result.listing.weak_outside}


def questions(result: ScoreResult) -> list[str]:
    """The red flags worth putting to a seller, as the memo words them.
    Left out: the n/a notes for a missing input ("loan: missing ...", which
    are our own working notes), the "Data:" flags (our own reading problems) and
    the flags about an outside figure (those become plain questions, see outside_questions)."""
    notes = result.metrics.notes
    outside = _outside_flags(result)
    return [f for f in result.red_flags
            if not f.startswith(DATA_PREFIX) and f not in outside and f.partition(": ")[0] not in notes]


def outside_questions(result: ScoreResult) -> list[str]:
    """One plain question for each field we filled from an outside estimate (never naming the source)."""
    return [OUTSIDE_QUESTIONS[t] for t in dict.fromkeys(_outside_flags(result).values()) if t in OUTSIDE_QUESTIONS]


def dossier_questions(result: ScoreResult) -> list[str]:
    """The saved dossier's "Questions for the seller" points, if there is a dossier."""
    sections = (result.listing.dossier or {}).get("sections", [])
    return [p["text"] for s in sections if s["key"] == "questions" for p in s["points"]]


def email_body(result: ScoreResult) -> str:
    """Plain text, ready to paste: greeting, the questions, the documents, a sign-off."""
    asked = [friendly(f) for f in questions(result)] + outside_questions(result) + dossier_questions(result)
    name = f'I\'m looking at "{result.listing.label}"'
    if asked:
        lines = [GREETING, "", f"{name} and have a few questions before I go further.", "",
                 "Could you help me understand these points?", "", *[f"- {q}" for q in asked], "",
                 "Could you also send:"]
    else:
        lines = [GREETING, "", f"{name} and I'd like a few documents before I go further.", "", "Could you send:"]
    lines += ["", *[f"- {a}" for a in ASKS], "", SIGN_OFF]
    return "\n".join(lines)
