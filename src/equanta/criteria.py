"""What you're looking for: the buyer's saved wishes, and how one listing fits them.

Display only. Nothing here reads a score, verdict or red flag, and nothing here changes one: evaluate()
reads the listing's own figures and returns a Fit that pages show beside the score. No I/O.

scoring is imported inside the functions that need it: scoring imports ratings, which imports portfolio,
and portfolio imports this module.
"""

import math
from dataclasses import dataclass

from .afford import cash_limits, highest
from .config import HOURS_IN_WEEK, Config
from .ingest import to_number
from .models import DILIGENCE_FIELDS

OWNER_HOURS_FIELD = DILIGENCE_FIELDS[1]  # owner_hours_per_week: read from the listing's own text
KEYS = ("max_price", "min_cash_flow", "industries", "max_owner_hours")
WORDS = {"max_price": "highest asking price", "min_cash_flow": "least yearly earnings",
         "industries": "industries", "max_owner_hours": "most owner hours a week"}


@dataclass(frozen=True)
class Criteria:
    max_price: float | None = None
    min_cash_flow: float | None = None
    industries: tuple[str, ...] = ()  # normalized with scoring.industry_name, unique, sorted
    max_owner_hours: float | None = None

    def empty(self) -> bool:
        return (self.max_price is None and self.min_cash_flow is None and not self.industries
                and self.max_owner_hours is None)


@dataclass(frozen=True)
class Check:
    key: str  # "price" | "cash_flow" | "industry" | "owner_hours" | "cash"
    label: str  # plain words, e.g. "Asking price"
    state: str  # "meets" | "misses" | "unknown"
    detail: str  # a plain sentence; listing text is NOT escaped here (pages escape)


@dataclass(frozen=True)
class Fit:
    checks: tuple[Check, ...]

    def _count(self, state: str) -> int:
        return sum(1 for c in self.checks if c.state == state)

    @property
    def meets(self) -> int:
        return self._count("meets")

    @property
    def misses(self) -> int:
        return self._count("misses")

    @property
    def unknown(self) -> int:
        return self._count("unknown")

    @property
    def status(self) -> str:
        """"none" (no checks), "misses" (any miss), "unclear" (no miss, something not stated), else "fits"."""
        if not self.checks:
            return "none"
        if self.misses:
            return "misses"
        return "unclear" if self.unknown else "fits"

    def summary(self) -> str:
        """e.g. "Fits all 4", "Misses 1 of 4", "Fits so far; 1 not stated"."""
        status = self.status
        if status == "none":
            return ""
        if status == "misses":
            return f"Misses {self.misses} of {len(self.checks)}"
        if status == "unclear":
            return f"Fits so far; {self.unknown} not stated"
        return f"Fits all {len(self.checks)}"


def _money(x: float) -> str:
    return f"${x:,.0f}"


def _hours(x: float) -> str:
    return f"{x:g}"


def _key(name: str) -> str:
    # industries match whatever the capitals ("plumbing" is "Plumbing")
    return " ".join(name.split()).casefold()


def _owner_hours(listing) -> float | None:
    """The hours a week the listing states for the owner, or None if blank or not a usable number.
    Read from the listing's own text, as the diligence section does: more than 0, at most a week."""
    raw = listing.raw.get(OWNER_HOURS_FIELD)
    if not isinstance(raw, str) or not raw.strip():
        return None
    value = to_number(raw)
    return value if value is not None and 0 < value <= HOURS_IN_WEEK else None


def _check(key: str, label: str, ok: bool | None, meets: str, misses: str, unknown: str) -> Check:
    if ok is None:
        return Check(key, label, "unknown", unknown)
    return Check(key, label, "meets" if ok else "misses", meets if ok else misses)


def _price(listing, c: Criteria) -> Check:
    ask, top = listing.asking_price, c.max_price
    ok = None if ask is None else ask <= top
    return _check("price", "Asking price", ok, f"Asking {_money(ask or 0)}; your maximum is {_money(top)}.",
                  f"Asking {_money(ask or 0)}, above your maximum of {_money(top)}.", "Asking price not stated.")


def _cash_flow(listing, c: Criteria) -> Check:
    sde, low = listing.sde, c.min_cash_flow
    ok = None if sde is None else sde >= low
    return _check("cash_flow", "Yearly earnings", ok,
                  f"Earnings {_money(sde or 0)} (as listed); your minimum is {_money(low)}.",
                  f"Earnings {_money(sde or 0)} (as listed), below your minimum of {_money(low)}.", "Earnings not stated.")


def _cash(listing, cash: float, cfg: Config) -> Check:
    ask = listing.asking_price
    if ask is None:
        return Check("cash", "Your cash", "unknown", "Asking price not stated.")
    from .scoring import score_listing

    # the listing page's own "Can you afford this deal?" figures: the same limits, the same highest()
    limits = score_listing(listing, cfg).limits
    top = highest(limits, cash_limits(cash, cfg)).price if limits is not None else None
    if top is None:
        return Check("cash", "Your cash", "unknown",
                     "The highest price you can reach is not worked out yet; the listing's earnings are missing "
                     "or too small to carry a loan.")
    ok = ask <= top
    return Check("cash", "Your cash", "meets" if ok else "misses",
                 f"Asking {_money(ask)}; the highest price you can reach is {_money(top)}." if ok
                 else f"Asking {_money(ask)}, above the {_money(top)} you can reach.")


def _industry(listing, c: Criteria) -> Check:
    name = (listing.industry or "").strip()
    if not name:
        return Check("industry", "Industry", "unknown", "Industry not stated.")
    from .scoring import industry_name

    shown = industry_name(name)
    if _key(shown) in {_key(i) for i in c.industries}:
        return Check("industry", "Industry", "meets", f"Industry: {shown}, one you chose.")
    return Check("industry", "Industry", "misses", f"Industry is {shown}, not one you chose.")


def _hours_check(listing, c: Criteria) -> Check:
    hours, top = _owner_hours(listing), c.max_owner_hours
    ok = None if hours is None else hours <= top
    return _check("owner_hours", "Owner's weekly hours", ok,
                  f"The owner works {_hours(hours or 0)} hours a week; your maximum is {_hours(top)}.",
                  f"The owner works {_hours(hours or 0)} hours a week, above your maximum of {_hours(top)}.",
                  "Not stated; ask the broker.")


def evaluate(listing, criteria: Criteria | None, cash: float | None, cfg: Config) -> Fit:
    """How one listing fits the buyer's wishes. A wish not set makes no check. With no wishes saved (None or
    empty) there are no checks at all, cash or not: the cash check only shows beside saved wishes. Order:
    price, cash flow, cash (only when cash is saved), industry, owner hours."""
    c = criteria
    if c is None or c.empty():
        return Fit(())
    checks = []
    if c.max_price is not None:
        checks.append(_price(listing, c))
    if c.min_cash_flow is not None:
        checks.append(_cash_flow(listing, c))
    if cash is not None:
        checks.append(_cash(listing, cash, cfg))
    if c.industries:
        checks.append(_industry(listing, c))
    if c.max_owner_hours is not None:
        checks.append(_hours_check(listing, c))
    return Fit(tuple(checks))


# --- saving and reading the wishes ---

def _amount(key: str, v, cfg: Config) -> float:
    word = WORDS[key]
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"The {word} must be a number.")
    try:
        x = float(v)
    except OverflowError:
        raise ValueError(f"The {word} is too big.") from None
    if not math.isfinite(x) or x <= 0:
        raise ValueError(f"The {word} must be a number above 0.")
    if key == "max_owner_hours":
        if x > cfg.criteria.max_hours:
            raise ValueError(f"The {word} is too big; the most is {_hours(cfg.criteria.max_hours)}.")
    elif x > cfg.criteria.max_amount:
        raise ValueError(f"The {word} is too big; the most is {_money(cfg.criteria.max_amount)}.")
    return int(x) if x.is_integer() else x


def _industries(v, cfg: Config) -> tuple[str, ...]:
    if isinstance(v, (str, bytes)) or not isinstance(v, (list, tuple)):
        raise ValueError("The industries must be a list of names.")
    from .scoring import industry_name

    seen: dict[str, str] = {}
    for item in v:
        if not isinstance(item, str):
            raise ValueError("Each industry must be a name in text.")
        name = " ".join(item.split())
        if not name or not name.isprintable():
            raise ValueError("An industry name can't be blank or hold control characters.")
        if len(name) > cfg.criteria.industry_max_chars:
            raise ValueError(f"An industry name is {len(name)} characters; the most is "
                             f"{cfg.criteria.industry_max_chars}.")
        seen.setdefault(_key(name), industry_name(name))
    if len(seen) > cfg.criteria.max_industries:
        raise ValueError(f"Too many industries: {len(seen)}; the most is {cfg.criteria.max_industries}.")
    return tuple(sorted(seen.values(), key=lambda n: (_key(n), n)))


def parse_criteria(raw: dict, cfg: Config) -> Criteria:
    """The wishes in `raw` (max_price, min_cash_flow, industries, max_owner_hours; each optional, None is
    not set), or ValueError with a plain message. Numbers only, above 0, within the limits in [criteria]."""
    if not isinstance(raw, dict):
        raise ValueError("What you're looking for must be an object.")
    unknown = sorted(str(k) for k in set(raw) - set(KEYS))
    if unknown:
        raise ValueError(f"Unknown item: {', '.join(unknown)[:100]}. Use {', '.join(KEYS)}.")
    values = {}
    for key in ("max_price", "min_cash_flow", "max_owner_hours"):
        if raw.get(key) is not None:
            values[key] = _amount(key, raw[key], cfg)
    if raw.get("industries") is not None:
        values["industries"] = _industries(raw["industries"], cfg)
    return Criteria(**values)


def criteria_to_dict(c: Criteria) -> dict:
    """The set wishes only, as saved."""
    out: dict = {}
    if c.max_price is not None:
        out["max_price"] = c.max_price
    if c.min_cash_flow is not None:
        out["min_cash_flow"] = c.min_cash_flow
    if c.industries:
        out["industries"] = list(c.industries)
    if c.max_owner_hours is not None:
        out["max_owner_hours"] = c.max_owner_hours
    return out


def read_criteria(raw, cfg: Config) -> Criteria | None:
    """Saved wishes read back: a part that is not valid now (a hand edit, or a limit that changed) is
    ignored on its own. None if nothing usable is left."""
    if not isinstance(raw, dict):
        return None
    good = {}
    for key in KEYS:
        if key in raw:
            try:
                good.update(criteria_to_dict(parse_criteria({key: raw[key]}, cfg)))
            except ValueError:
                pass
    c = parse_criteria(good, cfg)
    return None if c.empty() else c
