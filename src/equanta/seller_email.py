"""Questions to send the seller: a plain email built from the memo's red flags.

Nothing new is claimed. Each question is a red flag the memo already lists,
in the memo's plain words. Our own "Data:" flags (a field we couldn't read) are
left out: they are about our data, not the seller's business. Display only;
Equanta never sends anything.
"""

from .models import ScoreResult, friendly
from .scoring import DATA_PREFIX

HEADING = "Questions to send the seller"
GREETING = "Hi [seller's name],"
SIGN_OFF = "Thanks,\n[your name]"
# what the memo's closing line says to verify, as requests
ASKS = ("Tax returns", "Bank statements",
        "A breakdown of the add-backs behind the SDE (the owner earnings figure)")


def questions(result: ScoreResult) -> list[str]:
    """The red flags worth putting to a seller, as the memo words them.
    Left out: the n/a notes for a missing input ("loan: missing ...", which
    are our own working notes), the "Data:" flags (our own reading problems) and
    the DSCR flag (the buyer's own loan math)."""
    notes = result.metrics.notes
    return [f for f in result.red_flags
            if not f.startswith(("DSCR ", DATA_PREFIX)) and f.partition(": ")[0] not in notes]


def email_body(result: ScoreResult) -> str:
    """Plain text, ready to paste: greeting, the flags, the documents, a sign-off."""
    lines = [GREETING, "", f"I'm looking at \"{result.listing.label}\" and have a few questions before I go further.", ""]
    flags = questions(result)
    if flags:
        lines += ["Could you help me understand these points?", "", *[f"- {friendly(f)}" for f in flags], ""]
    lines += ["Could you also send:", "", *[f"- {a}" for a in ASKS], "", SIGN_OFF]
    return "\n".join(lines)
