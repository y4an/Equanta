"""Weighted 0-100 score and red flags for each listing."""

import re
from dataclasses import replace

from .afford import lender_view, price_limits
from .config import Config, Industry
from .formulas import compute_metrics
from .ratings import FACTOR_LABELS, NOT_RATED, RATED_FACTORS
from .models import SCORED_FIELDS, Listing, Metrics, ScorePart, ScoreResult
from .outside import cap_figures, weak_flag

# On paper part names, as shown to people
PRICE, CASH, DEBT = "Price vs market", "Cash return", "Debt safety"
DATA_PREFIX = "Data:"  # starts a red flag about a field we could not read


def _clamp(x: float) -> float:
    return max(0.0, min(100.0, x))


def linear_low_is_good(x: float, best: float, worst: float) -> float:
    # best or lower -> 100, worst or higher -> 0
    return _clamp(100 * (worst - x) / (worst - best))


def linear_high_is_good(x: float, best: float, worst: float) -> float:
    # best or higher -> 100, worst or lower -> 0
    return _clamp(100 * (x - worst) / (best - worst))


# industry names shown in capitals
ACRONYMS = frozenset({"hvac", "it"})


def industry_name(name: str) -> str:
    """An industry as written, with an acronym in capitals: "Hvac" and "hvac" show as "HVAC"."""
    return " ".join(w.upper() if w.lower() in ACRONYMS else w for w in name.split())


def industry_for(listing: Listing, cfg: Config) -> Industry | None:
    if listing.industry is None:
        return None
    return cfg.industries.get(listing.industry.strip().lower())


def multiple_range(ind: Industry | None, cfg: Config) -> tuple[float, float, str]:
    """(best, worst, where from). The industry benchmark (median or average) if known, else defaults."""
    s = cfg.scoring
    if ind is not None and ind.multiple_median is not None:
        med = ind.multiple_median
        return (
            med * s.benchmark_best_ratio,
            med * s.benchmark_worst_ratio,
            f"industry {ind.multiple_basis} {med:g}x",
        )
    return s.multiple_best, s.multiple_worst, "default range"


def margin_limit(ind: Industry | None, cfg: Config) -> tuple[float, str]:
    """SDE / revenue above this is suspicious."""
    s = cfg.scoring
    if ind is not None and ind.sde_margin_typical is not None:
        return (
            ind.sde_margin_typical * s.margin_flag_ratio,
            f"typical {ind.sde_margin_typical:.0%} for the industry",
        )
    return s.sde_revenue_max, "default limit"


def sde_share(listing: Listing) -> float | None:
    # sde as a share of revenue, or None if it can't be worked out
    if listing.sde is None or not listing.revenue:
        return None
    return listing.sde / listing.revenue


def margin_suspect(listing: Listing, cfg: Config) -> str | None:
    # text explaining the high margin, or None if it looks normal
    share = sde_share(listing)
    if share is None:
        return None
    limit, why = margin_limit(industry_for(listing, cfg), cfg)
    if share <= limit:
        return None
    return f"SDE is {share:.0%} of revenue (over {limit:.0%}; {why})"


def risk_flags(listing: Listing, cfg: Config) -> list[str]:
    """The three spec risk checks. A check is skipped if its inputs are missing."""
    s = cfg.scoring
    flags = []
    margin = margin_suspect(listing, cfg)
    if margin:
        flags.append(f"{margin}; check add-backs")
    if listing.years_in_business is not None and listing.years_in_business < s.min_years:
        flags.append(
            f"Only {listing.years_in_business:g} "
            f"year{'' if listing.years_in_business == 1 else 's'} in business "
            f"(under {s.min_years:g})"
        )
    if listing.reason_for_sale is None:
        flags.append("No reason for sale given")
    return flags


def sanity_flags(listing: Listing, m: Metrics, cfg: Config) -> list[str]:
    """Numbers that look like typos or are outside normal ranges."""
    c = cfg.sanity
    flags = []
    if listing.sde is not None and listing.revenue is not None and listing.sde > listing.revenue > 0:
        flags.append("Check: SDE is larger than revenue, which is not possible")
    if m.multiple is not None:
        if m.multiple < c.min_multiple:
            flags.append(f"Check: price is only {m.multiple:.2f}x SDE (under {c.min_multiple:g}x); typo or missing details?")
        elif m.multiple > c.max_multiple:
            flags.append(f"Check: price is {m.multiple:.1f}x SDE (over {c.max_multiple:g}x); typo?")
    if m.price_to_revenue is not None and m.price_to_revenue > c.max_price_to_revenue:
        flags.append(f"Check: price is {m.price_to_revenue:.1f}x revenue (over {c.max_price_to_revenue:g}x); typo?")
    if listing.years_in_business is not None and listing.years_in_business > c.max_years:
        flags.append(f"Check: {listing.years_in_business:g} years in business looks like a typo")
    raw_pct = listing.raw.get("seller_financing_pct", "")
    if listing.seller_financing_pct == 1 and "%" not in raw_pct:
        flags.append(f"Check: seller financing \"{raw_pct.strip()}\" was read as 100%; check it is not meant to be 1%")
    return flags


def completeness(listing: Listing, outside=None) -> tuple[float, int]:
    # fields present and valid / all fields (blank optional pct counts as valid).
    # A field filled from outside counts as present x its kind's weight (outside = [outside] settings).
    bad = {i.field for i in listing.issues if i.field in SCORED_FIELDS}
    have: float = len(SCORED_FIELDS) - len(bad)
    if outside is not None:
        for target, fig in listing.outside_used.items():
            if target in SCORED_FIELDS:
                have -= 1 - outside.weight(fig.eff_kind)
    return (int(have) if have == int(have) else have), len(SCORED_FIELDS)


def industry_part(listing: Listing, weight: float, cfg: Config) -> ScorePart:
    # your own view of the industry, from [industries]
    ind, default = industry_for(listing, cfg), cfg.scoring.industry_default
    if listing.industry is None:
        return ScorePart("Industry fit", "missing", default, weight, "default score")
    if ind is None:
        return ScorePart("Industry fit", listing.industry, default, weight, "not in table, default score")
    return ScorePart("Industry fit", listing.industry, ind.fit, weight)


def factor_parts(listing: Listing, on_paper: float, cfg: Config) -> list[ScorePart]:
    """Full picture parts: On paper, each rated factor, and industry fit."""
    f = cfg.factors
    parts = [ScorePart("On paper", f"{on_paper:.1f}", on_paper, f.paper, "the listing's own numbers")]
    for key in RATED_FACTORS:
        r = listing.ratings.get(key)
        if r is None:
            parts.append(ScorePart(FACTOR_LABELS[key], NOT_RATED, f.unrated_score, getattr(f, key), NOT_RATED))
        else:
            parts.append(ScorePart(FACTOR_LABELS[key], r["reason"], float(r["score"]), getattr(f, key),
                                   f"rated {r['date']}".strip(), tuple(r["evidence"])))
    parts.append(industry_part(listing, f.industry_fit, cfg))
    return parts


def score_parts(listing: Listing, m: Metrics, risks: list[str], cfg: Config) -> list[ScorePart]:
    w, s = cfg.weights, cfg.scoring
    ind = industry_for(listing, cfg)
    parts = []

    if m.multiple is None:
        parts.append(ScorePart(PRICE, "n/a", 0.0, w.multiple, m.notes.get("multiple", "")))
    else:
        best, worst, why = multiple_range(ind, cfg)
        score = linear_low_is_good(m.multiple, best, worst)
        note = f"{why}: 100 at {best:.2f}x, 0 at {worst:.2f}x"
        parts.append(ScorePart(PRICE, f"{m.multiple:.2f}x", score, w.multiple, note))

    if m.cash_return is None:
        parts.append(ScorePart(CASH, "n/a", 0.0, w.cash_return, m.notes.get("cash_return", "")))
    else:
        score = linear_high_is_good(m.cash_return, s.cash_return_best, s.cash_return_worst)
        parts.append(ScorePart(CASH, f"{m.cash_return:.0%} a year", score, w.cash_return,
                               "cash after manager and all loan payments ÷ down payment"))

    if m.dscr is not None:
        score = linear_high_is_good(m.dscr, s.dscr_best, s.dscr_worst)
        parts.append(ScorePart(DEBT, f"{m.dscr:.2f}", score, w.dscr))
    elif m.notes.get("dscr") == "no debt":
        parts.append(ScorePart(DEBT, "n/a", 100.0, w.dscr, "no debt"))
    else:
        parts.append(ScorePart(DEBT, "n/a", 0.0, w.dscr, m.notes.get("dscr", "")))

    parts.append(industry_part(listing, w.industry, cfg))

    parts.append(
        ScorePart(
            "Risk flags",
            f"{len(risks)} flag{'s' if len(risks) != 1 else ''}",
            _clamp(100 - s.risk_flag_penalty * len(risks)),
            w.risk,
        )
    )

    have, total = completeness(listing, cfg.outside)
    note = f"{len(listing.outside_used)} from outside figures" if listing.outside_used else ""
    parts.append(ScorePart("Data completeness", f"{have:g}/{total} fields", 100 * have / total, w.completeness, note))
    # a part with no weight doesn't count, so don't show it
    return [p for p in parts if p.weight > 0]


def red_flags(listing: Listing, m: Metrics, risks: list[str], cfg: Config) -> list[str]:
    """Everything a buyer should check, in one list."""
    flags = list(risks)
    t = cfg.assumptions.dscr_threshold
    if m.dscr is not None and m.dscr < t:
        flags.append(f"DSCR {m.dscr:.2f} is below {t:g}; profit may not cover the debt")
    flags += sanity_flags(listing, m, cfg)
    for metric, note in m.notes.items():
        if note == "no debt":
            continue
        # cash return is unscored in SPEC mode, and the dscr note already
        # explains missing inputs, so don't flag either again
        if metric == "cash_return" and (cfg.weights.cash_return == 0 or note == m.notes.get("dscr")):
            continue
        # the earnings cushion is display only; its n/a reasons repeat notes above
        if metric == "sde_cushion":
            continue
        flags.append(f"{metric}: {note}")
    # a missing field that another flag already names isn't listed again
    said = set()
    if "No reason for sale given" in flags:
        said.add("reason_for_sale")
    for f in flags:
        _, _, note = f.partition(": ")
        if note.startswith("missing "):
            said.update(note[len("missing "):].split(", "))
    for issue in listing.issues:
        if issue.message == "missing" and issue.field in said:
            continue
        raw = f' ("{issue.raw}")' if issue.raw.strip() else ""
        flags.append(f"{DATA_PREFIX} {issue.field} {issue.message}{raw}")
    # a field filled from an estimate or benchmark is not checked: say so
    flags += [weak_flag(f) for f in listing.weak_outside]
    return flags


def _on_paper(listing: Listing, cfg: Config) -> ScoreResult:
    """On paper from the listing's own numbers, with its caps. No Full picture and no add-backs here."""
    m = compute_metrics(listing, cfg)
    risks = risk_flags(listing, cfg)
    result = ScoreResult(
        listing=listing,
        metrics=m,
        parts=score_parts(listing, m, risks, cfg),
        red_flags=red_flags(listing, m, risks, cfg),
    )
    # Inflated sde makes multiple and dscr look too good, so cap the total.
    margin = margin_suspect(listing, cfg)
    weak = [weak_flag(f) for f in cap_figures(listing)]
    # the lower cap wins; on a tie the margin cap, which came first
    caps = ([(cfg.scoring.suspect_sde_cap, "margin")] if margin else []) \
        + ([(cfg.outside.estimate_cap, "outside")] if weak else [])
    if caps:
        cap, kind = min(caps, key=lambda c: c[0])
        result.cap, result.cap_kind = cap, kind
        if kind == "margin":
            result.margin_flag = f"{margin}; check add-backs"
            result.cap_reason = f"{margin}, so multiple and DSCR may be inflated; scores capped at {cap:g}"
        else:
            result.cap_flags = tuple(weak)
            result.cap_reason = f"{'; '.join(weak)}; scores capped at {cap:g}"
    return result


def score_listing(listing: Listing, cfg: Config) -> ScoreResult:
    result = _on_paper(listing, cfg)  # On paper never reads the buyer's add-backs
    lv = lender_view(listing.sde, listing.addbacks, cfg)
    result.lender = lv
    start, cash_flow = result.total, result.metrics.cash_flow_for_debt
    if lv.applied and lv.rejected_total > 0:
        # Full picture starts from On paper run again on the SDE a lender would count. That run is
        # _on_paper on a copy with no add-backs, so it can't come back here: one pass, no recursion.
        lender_run = _on_paper(replace(listing, sde=lv.lender_sde, addbacks=[]), cfg)
        # Rejected add-backs must never raise Full picture: if the lower SDE escapes a margin cap, the
        # re-run could score higher, so keep the lower of the two (Chairman, CEO decision 2026-12-08).
        start, cash_flow = min(lender_run.total, result.total), lender_run.metrics.cash_flow_for_debt
        # the labels without their bracketed part, so the flag has no brackets inside brackets
        labels = ", ".join(re.sub(r"\s*\([^)]*\)", "", cfg.addbacks.categories[k].label).strip()
                           for k in lv.rejected_categories)
        result.red_flags.append(f"Lender view drops ${lv.rejected_total:,.0f} of add-backs ({labels})")
    elif lv.flag:  # saved rows that are not used (more than the SDE, or no SDE): said with the other flags
        result.red_flags.append(lv.flag)
    result.limits = price_limits(cash_flow, cfg)
    # Full picture starts from the capped On paper, so inflated SDE can't lift it
    if listing.origin:  # saved listings only; a CSV has no ratings
        result.factors = factor_parts(listing, start, cfg)
    return result


def rank(results: list[ScoreResult]) -> list[ScoreResult]:
    # Clean rows first, then rows with data issues; each by Full picture
    # (saved listings), then On paper, high to low.
    def key(r: ScoreResult):
        full = r.full_total if r.full_total is not None else r.total
        return (r.has_data_issues, -full, -r.total, r.listing.label)

    return sorted(results, key=key)


def score_all(listings: list[Listing], cfg: Config) -> list[ScoreResult]:
    return rank([score_listing(l, cfg) for l in listings])
