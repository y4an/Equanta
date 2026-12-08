"""The words of the "Can you afford it?" panel, built once for the website, the local page and the memo.

Pure: a ScoreResult (and maybe the buyer's cash) in, plain text pieces out. No numbers of its own;
every limit comes from config.toml ([sba], [addbacks]) or from the result. Screening only.
"""

from dataclasses import dataclass

from .afford import cash_limits, highest
from .config import Config
from .models import ScoreResult
from .report import money
from .scoring import margin_suspect

TITLE = "Can you afford it?"
NEEDS_CASH = "Add the cash you can put in, in Settings, to see what your cash covers."
NEEDS_CASH_FILE = 'Add your cash on the website or with "equanta profile --cash" to see what your cash covers.'
LEDE = ("The price an SBA 7(a) loan (the US government-backed bank loan most small-business buyers use) "
        "could carry on these earnings.")
EARNOUT = ("Earnouts (part of the price paid later only if the business hits targets) aren't allowed with an "
           "SBA loan.")
VALUATION = "The loan can't be more than the lender's valuation of the business."
OWNER_NOTE = ("Equanta already takes out a manager's salary, so keeping the owner's salary add-back "
              "isn't double counting.")
ESTIMATE = "SDE here is an estimate."
MARGIN = "The listing's SDE looks high for its revenue, so this price may be too high."
FOOTER = "Screening only, not financial advice."
COLUMNS = ("Add-back", "Amount", "Lenders usually", "Proof")
LIMITS = {"earnings": "the earnings", "cash": "your cash", "cap": "the SBA loan limit"}
TREATMENT = {"accepted": "accept", "needs_proof": "need proof", "rejected": "reject"}

# where the panel is shown: "web" (signed in), "local" (the page served on this Mac), both the buyer's
# own screen, so their cash may show; "file" (memo, saved page): files get shared, so never the cash
WEB, LOCAL, FILE = "web", "local", "file"


@dataclass(frozen=True)
class Row:
    label: str  # what the buyer typed
    amount: str  # money text
    treatment: str  # accept, need proof or reject
    proof: str
    source: str  # the category's source link, or ""


@dataclass(frozen=True)
class Afford:
    lede: str  # what the panel works out, in plain words
    headline: str
    caution: str  # said next to the price when the listing's SDE looks too high, else ""
    limited: str  # "Limited by: ..." or ""
    assumes: str
    ask: str
    cash: list[str]  # the cash lines, or the one line asking for it
    notes: list[str]
    rows: list[Row]
    as_of: str
    totals: str
    flag: str  # why the saved rows are not used, or ""
    estimate: str
    owner_note: str
    footer: str


def _pct(x: float) -> str:
    return f"{x:.0%}"


def _assumes(cfg: Config) -> str:
    s = cfg.sba
    return (f"This assumes the SBA minimum: {_pct(s.min_equity_injection)} down, a {s.max_term_years_business:g}-year "
            "loan, no seller payments during the loan.")


def _ask_line(r: ScoreResult) -> str:
    ask, earn = r.listing.asking_price, r.limits.earnings
    if ask is None or earn is None:
        return ""
    # earnings at the loan limit were cut to it: the loan limit is then what the asking price meets
    what = "the most a standard SBA 7(a) loan reaches" if earn >= r.limits.cap else "what the earnings support"
    gap = ask - earn
    if gap == 0:
        return f"Asking {money(ask)} is right at {what}."
    where = "above" if gap > 0 else "below"
    return f"Asking {money(ask)} is {money(abs(gap))} ({abs(gap) / earn * 100:.0f}%) {where} {what}."


def _notes(r: ScoreResult, cfg: Config) -> list[str]:
    s, ask = cfg.sba, r.listing.asking_price
    notes = [EARNOUT, f"The seller can stay on as a paid consultant for up to {s.seller_consultant_max_months} months."]
    if ask is not None and ask >= s.qoe_price_threshold:
        notes.append(f"A quality-of-earnings review is required at {money(s.qoe_price_threshold)} or more.")
    return [*notes, VALUATION]


def _cash_lines(cash: float, cfg: Config, top) -> list[str]:
    s = cfg.sba
    c = cash_limits(cash, cfg)
    down = _pct(s.min_equity_injection)
    if top.price is not None and c.at_min_down > top.price:
        # the cash reaches further than the loan allows: say what holds the price down
        why = "the SBA loan limit keeps" if top.limit == "cap" else "the earnings keep"
        first = (f"Your cash covers the {down} down payment on a price up to {money(c.at_min_down)}, "
                 f"but {why} the price to {money(top.price)} in total.")
    else:
        first = f"Your cash covers up to {money(c.at_min_down)} at {down} down."
    return [first,
            f"If the seller agrees to carry {_pct(s.min_equity_injection * s.max_limited_equity_share)} on full "
            f"standby (no payments for the life of the loan), your cash covers the down payment on a price up to "
            f"{money(c.with_standby_note)}."]


def _rows(r: ScoreResult, cfg: Config) -> list[Row]:
    out = []
    for a in r.listing.addbacks:
        cat = cfg.addbacks.categories.get(a.category)
        word = TREATMENT[cat.treatment] if cat else TREATMENT["needs_proof"]
        src = cat.source if cat and cat.source.startswith("http") else ""
        out.append(Row(a.label, money(a.amount), word, cat.proof if cat else "", src))
    return out


def afford(r: ScoreResult, cfg: Config, cash: float | None = None, where: str = FILE) -> Afford | None:
    """The panel for one listing, or None for a result that was not scored by score_listing (no limits).
    `cash` is used only where the buyer's own screen shows it."""
    if r.limits is None:
        return None
    show_cash = where in (WEB, LOCAL) and cash is not None
    limits, lv = r.limits, r.lender
    c = cash_limits(cash, cfg) if show_cash else None
    top = highest(limits, c)
    if top.price is None:
        headline, limited = limits.note, ""
    else:
        kind = "you can reach" if show_cash else "the earnings support"
        headline = f"Highest price {kind}: {money(top.price)}"
        # with no cash set, "the earnings" is already in the headline
        limited = "" if top.limit == "earnings" and not show_cash else f"Limited by: {LIMITS[top.limit]}."
    cash_lines = _cash_lines(cash, cfg, top) if show_cash else [NEEDS_CASH if where == WEB else NEEDS_CASH_FILE]
    rows = _rows(r, cfg)
    totals = ""
    if rows and lv is not None and lv.applied:
        totals = (f"Earnings a lender would count: {money(lv.lender_sde)} (of {money(r.listing.sde)}). "
                  f"Without proof: {money(lv.strict_sde)}.")
    estimate = ESTIMATE if any(f.target == "sde" for f in r.listing.weak_outside) else ""
    return Afford(LEDE, headline, MARGIN if margin_suspect(r.listing, cfg) else "", limited, _assumes(cfg), _ask_line(r), cash_lines, _notes(r, cfg), rows,
                  r.listing.addbacks_as_of, totals, lv.flag if lv else "", estimate,
                  OWNER_NOTE if rows else "", FOOTER)
