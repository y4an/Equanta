"""Weighted 0-100 score and red flags for each listing."""

from .config import Config
from .formulas import compute_metrics
from .models import FIELDS, Listing, Metrics, ScorePart, ScoreResult


def _clamp(x: float) -> float:
    return max(0.0, min(100.0, x))


def linear_low_is_good(x: float, best: float, worst: float) -> float:
    # best or lower -> 100, worst or higher -> 0
    return _clamp(100 * (worst - x) / (worst - best))


def linear_high_is_good(x: float, best: float, worst: float) -> float:
    # best or higher -> 100, worst or lower -> 0
    return _clamp(100 * (x - worst) / (best - worst))


def sde_share(listing: Listing) -> float | None:
    # sde as a share of revenue, or None if it can't be worked out
    if listing.sde is None or not listing.revenue:
        return None
    return listing.sde / listing.revenue


def risk_flags(listing: Listing, cfg: Config) -> list[str]:
    """The three spec risk checks. A check is skipped if its inputs are missing."""
    s = cfg.scoring
    flags = []
    share = sde_share(listing)
    if share is not None:
        if share > s.sde_revenue_max:
            flags.append(
                f"SDE is {share:.0%} of revenue (over {s.sde_revenue_max:.0%}); "
                "check add-backs"
            )
    if listing.years_in_business is not None and listing.years_in_business < s.min_years:
        flags.append(
            f"Only {listing.years_in_business:g} "
            f"year{'' if listing.years_in_business == 1 else 's'} in business "
            f"(under {s.min_years:g})"
        )
    if listing.reason_for_sale is None:
        flags.append("No reason for sale given")
    return flags


def completeness(listing: Listing) -> tuple[int, int]:
    # fields present and valid / all fields (blank optional pct counts as valid)
    bad = {i.field for i in listing.issues}
    return len(FIELDS) - len(bad), len(FIELDS)


def score_parts(listing: Listing, m: Metrics, risks: list[str], cfg: Config) -> list[ScorePart]:
    w, s = cfg.weights, cfg.scoring
    parts = []

    if m.multiple is None:
        parts.append(ScorePart("Multiple", "n/a", 0.0, w.multiple, m.notes.get("multiple", "")))
    else:
        score = linear_low_is_good(m.multiple, s.multiple_best, s.multiple_worst)
        parts.append(ScorePart("Multiple", f"{m.multiple:.2f}x", score, w.multiple))

    if m.dscr is not None:
        score = linear_high_is_good(m.dscr, s.dscr_best, s.dscr_worst)
        parts.append(ScorePart("DSCR", f"{m.dscr:.2f}", score, w.dscr))
    elif m.notes.get("dscr") == "no bank debt":
        parts.append(ScorePart("DSCR", "n/a", 100.0, w.dscr, "no bank debt"))
    else:
        parts.append(ScorePart("DSCR", "n/a", 0.0, w.dscr, m.notes.get("dscr", "")))

    if listing.industry is None:
        parts.append(ScorePart("Industry fit", "missing", s.industry_default, w.industry, "default score"))
    else:
        key = listing.industry.strip().lower()
        known = key in cfg.industry_scores
        score = cfg.industry_scores.get(key, s.industry_default)
        note = "" if known else "not in table, default score"
        parts.append(ScorePart("Industry fit", listing.industry, score, w.industry, note))

    parts.append(
        ScorePart(
            "Risk flags",
            f"{len(risks)} flag{'s' if len(risks) != 1 else ''}",
            _clamp(100 - s.risk_flag_penalty * len(risks)),
            w.risk,
        )
    )

    have, total = completeness(listing)
    parts.append(ScorePart("Data completeness", f"{have}/{total} fields", 100 * have / total, w.completeness))
    return parts


def red_flags(listing: Listing, m: Metrics, risks: list[str], cfg: Config) -> list[str]:
    """Everything a buyer should check, in one list."""
    flags = list(risks)
    t = cfg.assumptions.dscr_threshold
    if m.dscr is not None and m.dscr < t:
        flags.append(f"DSCR {m.dscr:.2f} is below {t:g}; profit may not cover the loan")
    for metric, note in m.notes.items():
        if note != "no bank debt":
            flags.append(f"{metric}: {note}")
    for issue in listing.issues:
        raw = f' ("{issue.raw}")' if issue.raw.strip() else ""
        flags.append(f"Data: {issue.field} {issue.message}{raw}")
    return flags


def score_listing(listing: Listing, cfg: Config) -> ScoreResult:
    m = compute_metrics(listing, cfg.assumptions)
    risks = risk_flags(listing, cfg)
    result = ScoreResult(
        listing=listing,
        metrics=m,
        parts=score_parts(listing, m, risks, cfg),
        red_flags=red_flags(listing, m, risks, cfg),
    )
    # Inflated sde makes multiple and dscr look too good, so cap the total.
    share, s = sde_share(listing), cfg.scoring
    if share is not None and share > s.sde_revenue_max:
        result.cap = s.suspect_sde_cap
        result.cap_reason = (
            f"SDE is {share:.0%} of revenue, so multiple and DSCR may be "
            f"inflated; total capped at {s.suspect_sde_cap:g}"
        )
    return result


def rank(results: list[ScoreResult]) -> list[ScoreResult]:
    # Clean rows first, then rows with data issues; each by score, high to low.
    return sorted(results, key=lambda r: (r.has_data_issues, -r.total, r.listing.label))


def score_all(listings: list[Listing], cfg: Config) -> list[ScoreResult]:
    return rank([score_listing(l, cfg) for l in listings])
