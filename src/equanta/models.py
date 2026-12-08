"""Plain data types passed between steps."""

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # afford.py imports config and formulas, which import this module
    from .afford import LenderView, PriceLimits

# Input columns, in CSV order. The last three are optional; the last two feed only the
# "Diligence to plan for" section (diligence.py), never a score, a flag or a data issue.
FIELDS = (
    "name",
    "asking_price",
    "revenue",
    "sde",
    "industry",
    "years_in_business",
    "reason_for_sale",
    "seller_financing_pct",
    "established_year",
    "lease_years_remaining",
    "owner_hours_per_week",
)
# Spelled out, not sliced, so adding an optional field to FIELDS can never change these.
REQUIRED_FIELDS = (
    "name", "asking_price", "revenue", "sde", "industry", "years_in_business", "reason_for_sale",
)
# The two optional fields only the diligence section reads. They have no Listing attribute, no
# ingest check and no row in the "Numbers and quotes" tables; the text lives in listing.raw.
DILIGENCE_FIELDS = ("lease_years_remaining", "owner_hours_per_week")
# The 8 fields completeness is counted over. established_year only feeds years_in_business.
SCORED_FIELDS = REQUIRED_FIELDS + ("seller_financing_pct",)

# The fields' names as the pages show them (the "Numbers and quotes" table).
FIELD_NAMES = {
    "name": "Name", "asking_price": "Asking price", "revenue": "Revenue", "sde": "SDE",
    "industry": "Industry", "years_in_business": "Years in business",
    "reason_for_sale": "Reason for sale", "seller_financing_pct": "Seller financing",
    "established_year": "Established year", "lease_years_remaining": "Lease years remaining",
    "owner_hours_per_week": "Owner hours per week",
}

# the calculated numbers' names as the memo shows them (flags start with the raw name)
METRIC_NAMES = {
    "multiple": "Multiple", "price_to_revenue": "Price to revenue", "cash_flow_for_debt": "Cash flow for debt",
    "loan": "Bank loan", "dscr": "DSCR", "cash_return": "Cash return",
}

_FIELD_WORD = re.compile(r"\b(" + "|".join(FIELDS) + r")\b")
_METRIC_LEAD = re.compile(r"^(" + "|".join(METRIC_NAMES) + r"):")


def friendly(text: str) -> str:
    """A flag's text in plain words: field names (years_in_business -> years in business)
    and a leading metric name (price_to_revenue: -> Price to revenue:). Display only."""
    def plain(m: re.Match) -> str:
        label = FIELD_NAMES[m.group(1)]
        return label if label.isupper() else label.lower()  # SDE stays in capitals
    # a Data: flag ends with the listing's own value in quotes; it stays word for word
    quoted = ""
    cut = text.find(' ("')
    if cut != -1 and text.endswith('")'):
        text, quoted = text[:cut], text[cut:]
    text = _METRIC_LEAD.sub(lambda m: METRIC_NAMES[m.group(1)] + ":", text)
    return _FIELD_WORD.sub(plain, text) + quoted

# Jargon in running text, as plain words first and the term second. Display only (pages).
# "cash flow" is what the SDE field means (FIELD_NAMES); "loan cover" is what the DSCR metric is called on pages.
_GLOSS = {"sde": "cash flow (SDE)", "dscr": "loan cover (DSCR)", "p/r": "price ÷ sales (P/R)",
          "multiple": "price ÷ earnings (multiple)"}
_JARGON = re.compile(r"(?<![\w/])(SDE|DSCR|P/R|multiple)(?![\w/])", re.IGNORECASE)


def gloss(text: str) -> str:
    """Text with each bare SDE, DSCR, P/R or multiple written as plain words first and the term
    in brackets: 'SDE is 62%' -> 'Cash flow (SDE) is 62%'. Inside brackets it is the plain words
    only, so brackets never nest. A term already in brackets, or
    followed by its own explanation in brackets, is left alone."""
    def plain(m: re.Match) -> str:
        after, before = text[m.end():], text[:m.start()]
        if (before.endswith("(") and after.startswith(")")) or after.startswith(" ("):
            return m.group(0)
        words = _GLOSS[m.group(1).lower()]
        if before.count("(") > before.count(")"):  # already inside brackets: plain words only
            return words.split(" (")[0]
        # a capital when it starts the text or a sentence
        return words[0].upper() + words[1:] if not before.strip() or before.rstrip().endswith((".", "!", "?")) else words
    return _JARGON.sub(plain, text)


PCT_PLACES = 2  # display only: most decimals shown for a percent


def pct_text(share: float) -> str:
    """A share as a percent, no trailing zeros: 0.125 -> 12.5%, 0.1 -> 10%."""
    text = f"{share * 100:.{PCT_PLACES}f}".rstrip("0").rstrip(".")
    return f"{text}%"


@dataclass(frozen=True)
class Issue:
    """A missing or bad input value."""

    field: str
    raw: str
    message: str


# Outside figures (see outside.py): kinds best first, and the ones that are not checked accounts.
KINDS = ("reported", "derived", "estimate", "benchmark")
KIND_WORDS = {"reported": "Reported", "derived": "Derived", "estimate": "Estimate", "benchmark": "Benchmark"}
WEAK_KINDS = ("estimate", "benchmark")
OUTSIDE_FIELDS = ("revenue", "sde", "asking_price", "years_in_business", "established_year")
OLD_FIGURE = "old figure"


@dataclass(frozen=True)
class OutsideFigure:
    """One saved figure from outside the listing, as it was read and scored."""

    field: str
    value: str  # as written in the source
    kind: str  # as saved
    eff_kind: str  # as counted: one lower when the figure is old
    stale: bool
    quote: str
    source_url: str
    source_title: str
    as_of: str  # YYYY or YYYY-MM-DD
    added: str
    note: str = ""  # the arithmetic, for a derived figure
    used: bool = False  # it filled a blank on the listing
    unreadable: bool = False  # its value no longer parses (a hand-edited file), so it can't be used
    # a figure stated in another currency (see outside.py): Equanta converts it on read from config
    currency: str = ""  # ISO code; blank means US dollars
    fx_year: str = ""  # the calendar year whose average rate applies
    amount: str = ""  # the original amount for display, e.g. "€33.5M"
    rate_text: str = ""  # the rate as the source quotes it, e.g. "1.0824 USD/EUR"
    rate_source: str = ""  # e.g. "Fed G.5A 2024 average" or "AED peg, CBUAE"
    usd: float | None = None  # the converted amount, full precision
    usd_value: str = ""  # the converted amount as text the listing parser reads
    fx_problem: str = ""  # why it could not be converted; then it is unreadable
    # a source that states its figures in thousands, millions or billions: `value` stays as written
    scale: str = ""  # thousands, millions or billions; blank when the value is the full amount
    scaled_text: str = ""  # e.g. "205.82 million (source states figures in millions)"
    full_value: str = ""  # the full amount as text the listing parser reads (US dollar figures)
    # a saved dollar figure that fails today's strict wording check (see outside.wording_warning); display only
    wording_warning: str = ""
    saved_kind: str = ""  # the kind exactly as saved (a converted figure's `kind` above is raised to derived)
    filed_by: str = ""  # the mark written only by code that built it from filed accounts (outside.FILED_BY)

    @property
    def converted(self) -> bool:
        return bool(self.currency)

    @property
    def parse_value(self) -> str:
        """The text the listing parser reads: the converted US dollar amount, or the value as saved."""
        if self.converted and not self.fx_problem:
            return self.usd_value
        return self.full_value or self.value

    @property
    def shown_value(self) -> str:
        """The amount to show: US dollars to the whole dollar for a converted figure (the math keeps every digit)."""
        if self.converted and self.usd is not None:
            return f"${self.usd:,.0f}"
        if self.converted:
            return self.amount
        return self.scaled_text or self.value

    @property
    def fx_note(self) -> str:
        """e.g. "converted from €33.5M at 1.0824 USD/EUR (Fed G.5A 2024 average)"; empty for US dollars."""
        if not self.converted:
            return ""
        if self.fx_problem:
            return f"{self.amount} could not be converted"
        return f"converted from {self.amount} at {self.rate_text} ({self.rate_source})"

    @property
    def counted_sentence(self) -> str:
        """e.g. "Counted as derived." or "Counted as estimate because it is an old figure." (the real counted kind)"""
        old = f" because it is an {OLD_FIGURE}" if self.stale and self.eff_kind != self.kind else ""
        return f"Counted as {self.eff_kind}{old}."

    @property
    def target(self) -> str:
        """The listing field it fills (an established year gives years in business)."""
        return "years_in_business" if self.field == "established_year" else self.field

    @property
    def chip(self) -> str:
        """e.g. "Reported 2024 · Companies House"; an old figure says so."""
        return self.short_chip(len(self.source_title), full_fx=True)

    def short_chip(self, title_chars: int, full_fx: bool = False) -> str:
        """The chip with a long source title cut to title_chars, ending in an ellipsis.
        A converted figure says so: in full (rate and its source), or just "from €33.5M" when short."""
        old = f" · {OLD_FIGURE}" if self.stale else ""
        title = self.source_title
        if len(title) > title_chars:
            title = title[: max(title_chars - 1, 0)].rstrip() + "…"
        fx = ""
        if self.converted:
            fx = f" · {self.fx_note}" if full_fx else f" · from {self.amount}"
        return f"{KIND_WORDS[self.kind]} {self.as_of[:4]} · {title}{old}{fx}"


@dataclass
class Listing:
    """One parsed CSV row. Bad values are None and noted in issues."""

    row: int  # line number in the CSV
    name: str | None = None
    asking_price: float | None = None
    revenue: float | None = None
    sde: float | None = None
    industry: str | None = None
    years_in_business: float | None = None
    reason_for_sale: str | None = None
    seller_financing_pct: float | None = None  # share, e.g. 0.10
    established_year: int | None = None  # a valid stated founding year
    years_derived: bool = False  # years_in_business was worked out from established_year
    raw: dict[str, str] = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)
    origin: str = ""  # e.g. "portfolio #3"; blank means a CSV row
    source_url: str = ""  # where the listing was found
    quotes: dict[str, str] = field(default_factory=dict)  # field -> source text
    status: str = ""  # your own status (portfolio only), e.g. "contacted"
    note: str = ""  # your own note (portfolio only)
    status_changed: str = ""  # date the status last changed
    next_action: str = ""  # your next step on the deal (portfolio only)
    next_action_due: str = ""  # YYYY-MM-DD it is due, or blank
    status_history: list = field(default_factory=list)  # [{"status", "date"}], oldest first
    research: dict = field(default_factory=dict)  # "quick"/"deep" -> saved run
    ratings: dict = field(default_factory=dict)  # factor -> saved rating
    dossier: dict = field(default_factory=dict)  # the saved buyer's dossier; blank if none
    added: str = ""  # date it was saved (portfolio only)
    history: list = field(default_factory=list)  # [{"date", "changes"}], oldest first
    gone: str = ""  # date it was marked no longer listed; blank if still listed
    last_checked: str = ""  # date the link was last re-added
    outside: list = field(default_factory=list)  # every saved OutsideFigure; `used` says which filled a blank
    addbacks: list = field(default_factory=list)  # the buyer's add-backs, as afford.AddBack rows (portfolio only)
    addbacks_as_of: str = ""  # the buyer's note on where they came from, e.g. "CIM 2025"

    @property
    def outside_used(self) -> dict:
        """listing field -> the outside figure that filled it."""
        return {f.target: f for f in self.outside if f.used}

    @property
    def weak_outside(self) -> list:
        """Used figures that are only an estimate or benchmark, as counted."""
        return [f for f in self.outside if f.used and f.eff_kind in WEAK_KINDS]

    @property
    def where(self) -> str:
        return self.origin or f"CSV line {self.row}"

    @property
    def years_source(self) -> str:
        """Where a derived years_in_business came from; blank when it was stated."""
        if not self.years_derived:
            return ""
        quote = " ".join(self.quotes.get("established_year", "").split())
        return f"from '{quote}'" if quote else f"from established year {self.established_year}"

    @property
    def label(self) -> str:
        return self.name or f"(unnamed, {self.origin or f'row {self.row}'})"


@dataclass
class Metrics:
    """Calculated values. None means n/a; notes says why."""

    multiple: float | None = None
    price_to_revenue: float | None = None
    manager_salary: float | None = None
    manager_salary_how: str = ""
    cash_flow_for_debt: float | None = None
    seller_financing: float | None = None
    loan: float | None = None
    annual_rate: float | None = None  # bank rate used
    monthly_payment: float | None = None  # bank loan
    annual_debt_service: float | None = None  # bank loan
    seller_annual_debt_service: float | None = None  # after standby
    total_debt_service: float | None = None  # what dscr divides by
    dscr: float | None = None
    dscr_bank_only: float | None = None  # e.g. during seller note standby
    breakeven_sde: float | None = None  # lowest sde that still meets the dscr threshold
    sde_cushion: float | None = None  # (sde - breakeven_sde) / sde; negative = already short
    cash_return: float | None = None  # yearly cash after all debt / down payment
    notes: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ScorePart:
    """One weighted part of the total score."""

    name: str
    raw: str  # the input value, shown as text
    score: float  # 0-100
    weight: float  # 0-1
    note: str = ""
    urls: tuple[str, ...] = ()  # evidence links, for rated factors

    @property
    def points(self) -> float:
        return self.score * self.weight


@dataclass
class ScoreResult:
    listing: Listing
    metrics: Metrics
    parts: list[ScorePart]
    red_flags: list[str]
    cap: float | None = None  # max total, if a cap rule applies
    cap_reason: str = ""
    margin_flag: str = ""  # the SDE-margin red flag, which the cap reason restates
    cap_flags: tuple = ()  # outside-figure flags the cap reason restates
    cap_kind: str = ""  # "margin" or "outside": what the cap guards against
    factors: list[ScorePart] = field(default_factory=list)  # Full picture; empty for CSV
    lender: "LenderView | None" = None  # the buyer's add-backs as a lender would count them (see afford.py)
    limits: "PriceLimits | None" = None  # the highest price the earnings support (lender-view SDE when applied)

    @property
    def raw_total(self) -> float:
        return sum(p.points for p in self.parts)

    @property
    def total(self) -> float:
        if self.cap is None:
            return self.raw_total
        return min(self.raw_total, self.cap)

    @property
    def capped(self) -> bool:
        return self.cap is not None and self.raw_total > self.cap

    @property
    def full_raw_total(self) -> float | None:
        return sum(p.points for p in self.factors) if self.factors else None

    @property
    def full_total(self) -> float | None:
        raw = self.full_raw_total
        if raw is None or self.cap is None:
            return raw
        return min(raw, self.cap)

    @property
    def full_capped(self) -> bool:
        raw = self.full_raw_total
        return raw is not None and self.cap is not None and raw > self.cap

    @property
    def flags(self) -> list[str]:
        # Red flags as shown. When the cap applies, its reason stands in for the
        # SDE-margin flag, so that one problem is listed and counted once.
        if not (self.capped or self.full_capped):
            return list(self.red_flags)
        rest = [f for f in self.red_flags if f != self.margin_flag and f not in self.cap_flags]
        return [self.cap_reason] + rest

    @property
    def shown_flags(self) -> list[str]:
        # the same flags in plain words, for pages and memos; `flags` keeps the raw reasons
        return [friendly(f) for f in self.flags]

    @property
    def has_data_issues(self) -> bool:
        # an estimate or benchmark filling a blank keeps the row in the data-issues group
        return bool(self.listing.issues) or bool(self.listing.weak_outside)

    @property
    def uses_outside(self) -> bool:
        return any(f.used for f in self.listing.outside)
