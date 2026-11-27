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
}
MONEY_FIELDS = ("asking_price", "revenue", "sde")
UNDER_ONE = "<1%"


@dataclass(frozen=True)
class Badge:
    kind: str  # new, down, up, changed, gone
    text: str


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


def pieces(changes: dict[str, list[str]]) -> list[str]:
    """Plain words for one history entry, one piece per changed field."""
    out = []
    for field in FIELDS:
        if field not in changes:
            continue
        old, new = changes[field]
        text = f"{LABELS[field]} {_shown(field, old)} → {_shown(field, new)}"
        if field == "asking_price":
            move = price_move(old, new)
            if move:
                text += f" ({'down' if move[2] < 0 else 'up'} {_pct(move[2])})"
        out.append(text)
    return out


def summary(changes: dict[str, list[str]]) -> str:
    """For a reply: 'price down 12% ($500,000 → $440,000); revenue ...'."""
    out = []
    for field in FIELDS:
        if field not in changes:
            continue
        old, new = changes[field]
        move = price_move(old, new) if field == "asking_price" else None
        if move:
            out.append(f"price {'down' if move[2] < 0 else 'up'} {_pct(move[2])} "
                       f"({_money(move[0])} → {_money(move[1])})")
        else:
            out.append(f"{LABELS[field]} {_shown(field, old)} → {_shown(field, new)}")
    return "; ".join(out)


def badges(l, today: str, recent_days: int) -> list[Badge]:
    """Badges for a saved listing. A CSV row has no history, so none."""
    out = []
    if _recent(getattr(l, "added", ""), today, recent_days):
        out.append(Badge("new", "New"))
    price = None
    other = False
    for entry in reversed(l.history):  # newest first
        if not _recent(entry["date"], today, recent_days):
            continue
        ch = entry["changes"]
        if "asking_price" in ch:
            move = price_move(*ch["asking_price"])
            if move and price is None:
                price = move
            elif not move:
                other = True
        if set(ch) - {"asking_price"}:
            other = True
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
