"""What moved on a saved listing between checks.

History holds raw text only. Prices, percents and badges are worked out
here when shown. Every string returned is plain text: callers escape it.
"""

import datetime
from dataclasses import dataclass

from .ingest import to_number  # same parsing as a CSV amount
from .models import FIELDS

LABELS = {
    "name": "name", "asking_price": "asking price", "revenue": "revenue", "sde": "SDE",
    "industry": "industry", "years_in_business": "years in business",
    "reason_for_sale": "reason for sale", "seller_financing_pct": "seller financing",
    "established_year": "established year", "lease_years_remaining": "lease years remaining",
    "owner_hours_per_week": "owner hours per week",
}
MONEY_FIELDS = ("asking_price", "revenue", "sde")
UNDER_ONE = "<1%"


@dataclass(frozen=True)
class Badge:
    kind: str  # new, down, up, changed, gone
    text: str


def short(text: str, limit: int = 80) -> str:
    # listing text echoed back: one line, bounded length
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def nice_date(iso: str) -> str:
    try:
        d = datetime.date.fromisoformat(iso)
    except ValueError:
        return iso
    return f"{d.day} {d.strftime('%b %Y')}"


def _age(iso: str, today: str) -> int | None:
    # days from iso to today; None if either isn't a date
    try:
        return (datetime.date.fromisoformat(today) - datetime.date.fromisoformat(iso)).days
    except (ValueError, TypeError):
        return None


def _recent(iso: str, today: str, days: int) -> bool:
    age = _age(iso, today)
    return age is not None and 0 <= age <= days


def _money(x: float) -> str:
    return f"${x:,.0f}"


def price_move(old_raw: str, new_raw: str) -> tuple[float, float, float] | None:
    """(old, new, percent change) of two price texts, or None if either isn't a price."""
    old, new = to_number(old_raw or ""), to_number(new_raw or "")
    if old is None or new is None or old <= 0 or new <= 0 or old == new:
        return None
    return old, new, (new - old) / old * 100


def _pct(x: float) -> str:
    x = abs(x)
    if round(x) == 0:
        return UNDER_ONE
    return f"{int(x + 0.5)}%"  # half rounds up (plain round() goes to even)


def _shown(field: str, raw: str) -> str:
    # money fields show as dollars when they parse; other text in quotes
    if not raw.strip():
        return "(blank)"
    if field in MONEY_FIELDS:
        n = to_number(raw)
        if n is not None:
            return _money(n)
    return f'"{" ".join(raw.split())}"'


def _was(field: str, raw: str) -> str:
    # the saved text of a cleared field: a number as saved, other text in quotes
    text = " ".join(raw.split())
    if field in MONEY_FIELDS and to_number(raw) is not None:
        return text
    return f'"{text}"'


def _is_cleared(old: str, new: str) -> bool:
    return bool(old.strip()) and not new.strip()


def cleared_list(changes: dict[str, list[str]]) -> str:
    """'revenue (was $1.2M), SDE (was 400k)' for the fields a clear emptied."""
    return ", ".join(f"{LABELS[f]} (was {_was(f, changes[f][0])})" for f in FIELDS if f in changes)


def blank_words(fields: list[str]) -> str:
    """'revenue is already blank' for fields a clear found empty; '' for none."""
    names = [LABELS[f] for f in fields]
    if not names:
        return ""
    if len(names) == 1:
        return f"{names[0]} is already blank"
    return f"{', '.join(names[:-1])} and {names[-1]} are already blank"


def pieces(changes: dict[str, list[str]]) -> list[str]:
    """Plain words for one history entry, one piece per changed field."""
    out = []
    for field in FIELDS:
        if field not in changes:
            continue
        old, new = changes[field]
        if _is_cleared(old, new):
            out.append(f"{LABELS[field]} cleared (was {_was(field, old)})")
            continue
        text = f"{LABELS[field]} {_shown(field, old)} → {_shown(field, new)}"
        if field == "asking_price":
            move = price_move(old, new)
            if move:
                text += f" ({'down' if move[2] < 0 else 'up'} {_pct(move[2])})"
        out.append(text)
    return out


def total_move(history: list[dict], current_raw: str) -> tuple[float, float, float] | None:
    """Price move from the original asking price (earliest recorded old value) to now."""
    for entry in history:
        if "asking_price" in entry["changes"]:
            return price_move(entry["changes"]["asking_price"][0], current_raw)
    return None


def _since_first(history: list[dict], current_raw: str, step: str) -> str:
    # ' (down 12% since first saved)' when the total differs from this step
    move = total_move(history, current_raw)
    if not move:
        return ""
    total = f"{'down' if move[2] < 0 else 'up'} {_pct(move[2])}"
    return "" if total == step else f" ({total} since first saved)"


def summary(changes: dict[str, list[str]], history: list[dict] | None = None,
            current_price: str = "") -> str:
    """For a reply: 'price down 12% ($500,000 → $440,000); revenue ...'.

    With history and the current price, a price step also says the total
    change since first saved when that differs.
    """
    out = []
    for field in FIELDS:
        if field not in changes:
            continue
        old, new = changes[field]
        move = price_move(old, new) if field == "asking_price" else None
        if _is_cleared(old, new):
            out.append(f"{LABELS[field]} cleared (was {_was(field, old)})")
        elif move:
            step = f"{'down' if move[2] < 0 else 'up'} {_pct(move[2])}"
            more = _since_first(history, current_price, step) if history else ""
            out.append(f"price {step} ({_money(move[0])} → {_money(move[1])}){more}")
        else:
            out.append(f"{LABELS[field]} {_shown(field, old)} → {_shown(field, new)}")
    return "; ".join(out)


def badges(l, today: str, recent_days: int) -> list[Badge]:
    """Badges for a saved listing. A CSV row has no history, so none."""
    out = []
    if _recent(getattr(l, "added", ""), today, recent_days):
        out.append(Badge("new", "New"))
    price_recent = False
    other = False
    for entry in reversed(l.history):  # newest first
        if not _recent(entry["date"], today, recent_days):
            continue
        ch = entry["changes"]
        if "asking_price" in ch:
            if price_move(*ch["asking_price"]):
                price_recent = True
            else:
                other = True
        if set(ch) - {"asking_price"}:
            other = True
    # the badge shows the total change from the original price
    price = total_move(l.history, l.raw.get("asking_price", "")) if price_recent else None
    if price_recent and not price:
        other = True  # back at the original price: just "Changed"
    if price:
        word = "down" if price[2] < 0 else "up"
        out.append(Badge(word, f"Price {word} {_pct(price[2])}"))
    if other:
        out.append(Badge("changed", "Changed"))
    if l.gone:
        out.append(Badge("gone", "No longer listed"))
    return out


def badge_text(l, today: str, recent_days: int) -> str:
    return ", ".join(b.text for b in badges(l, today, recent_days))


def history_lines(l) -> list[str]:
    """One plain line per history entry, oldest first, then the gone note."""
    lines = [f"{nice_date(h['date'])}: {'; '.join(pieces(h['changes']))}" for h in l.history]
    if l.gone:
        lines.append(f"No longer listed since {nice_date(l.gone)}.")
    return lines
