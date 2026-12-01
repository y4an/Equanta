"""At a glance: what works in a listing's favour and what's worth checking.

Built only from Equanta's own data (score parts, ratings, red flags and
research signals), in plain sentences with the numbers in them.
"""

from dataclasses import dataclass

from .config import Config
from .models import ScorePart, ScoreResult, friendly
from .research import shown_run
from .stress import stress_sentence
from .scoring import CASH, DEBT, PRICE, industry_for, industry_name, multiple_range


@dataclass(frozen=True)
class Point:
    text: str
    urls: tuple[str, ...] = ()  # sources, shown as numbered links


def _price(r: ScoreResult, cfg: Config) -> str:
    m = r.metrics.multiple
    ind = industry_for(r.listing, cfg)
    if ind is not None and ind.multiple_median is not None:
        bench = f"the {ind.multiple_basis} {industry_name(r.listing.industry)} sale is {ind.multiple_median:.2f}×"
    else:
        best, worst, _ = multiple_range(None, cfg)
        bench = f"Equanta's default range is {best:g}–{worst:g}×"
    return f"Price is {m:.2f}× a year's earnings; {bench}."  # two decimals, like the score table


def _cash(r: ScoreResult, cfg: Config) -> str:
    x = r.metrics.cash_return
    if x < 0:
        return f"After a manager and every loan payment, it loses {-x:.0%} a year on the money put in."
    return f"A cash return of {x:.0%} a year on the money put in."


def _debt(r: ScoreResult, cfg: Config) -> str:
    return (f"Earns ${r.metrics.dscr:.2f} for every $1 of loan payment; "
            f"Equanta flags DSCR under {cfg.assumptions.dscr_threshold:g}× by default.")


def _sentence(p: ScorePart, r: ScoreResult, cfg: Config, good: bool) -> str | None:
    # one plain sentence for an On paper part, or None to leave it out
    m = r.metrics
    if p.name == PRICE and m.multiple is not None:
        return _price(r, cfg)
    if p.name == CASH and m.cash_return is not None:
        return _cash(r, cfg)
    if p.name == DEBT:
        if p.note == "no debt":
            return "No loan needed."
        return _debt(r, cfg) if m.dscr is not None else None
    if p.name == "Risk flags" and p.raw == "0 flags":
        return "No warning signs in the margin, history or sale reason."
    if p.name == "Data completeness":
        have, total = (float(x) for x in p.raw.split()[0].split("/"))
        outside = bool(r.listing.outside_used)  # some fields come from outside figures, partly counted
        if have == total:
            return "Every number is filled in, some from outside figures." if outside \
                else "Every number on the listing is filled in."
        what = "missing, unclear or only partly backed by outside figures" if outside else "missing or unclear"
        return None if good else f"{total - have:g} of {total:g} fields {what}."
    if p.name == "Industry fit" and p.note == "" and p.raw != "missing":
        return industry_sentence(p)
    return None  # n/a parts are already in the red flags


def industry_sentence(p: ScorePart) -> str:
    # the rating is the one in the user's settings; the industry keeps its capitals (HVAC)
    return f"Your settings rate {industry_name(p.raw)} at {p.score:g} of 100."


def glance(result: ScoreResult, cfg: Config) -> tuple[list[Point], list[Point]]:
    """(working in its favour, worth checking), each at most max_points long."""
    g = cfg.glance
    favour: list[tuple[float, Point]] = []
    concern: list[tuple[float, Point]] = []

    def place(score: float, point: Point) -> None:
        if score >= g.good_at:
            favour.append((score, point))
        elif score <= g.concern_at:
            concern.append((score, point))

    for p in result.parts:
        if p.score >= g.good_at or p.score <= g.concern_at:
            text = _sentence(p, result, cfg, p.score >= g.good_at)
            if text:
                place(p.score, Point(text))
    for p in result.factors:
        if p.urls:  # a rated factor
            place(p.score, Point(f"{p.name}: {p.raw}", p.urls))
        elif p.name == "Industry fit" and not any(q.name == p.name for q in result.parts):
            text = _sentence(p, result, cfg, p.score >= g.good_at)
            if text:
                place(p.score, Point(text))

    found = shown_run(result.listing.research)
    good_notes, bad_notes = [], []
    if found:
        for f in found[1]["findings"]:
            point = Point(f"{f['topic'].capitalize()}: {f['text']}", tuple(s["url"] for s in f["sources"]))
            {"good": good_notes, "concern": bad_notes}.get(f.get("signal", "info"), []).append(point)

    # Earnings cushion (display only). If the DSCR sentence is on the same
    # side, join them into one point so the same fact isn't said twice.
    cushion = result.metrics.sde_cushion
    if cushion is not None and (cushion < cfg.stress.concern_below or cushion >= cfg.stress.good_at):
        side = favour if cushion >= cfg.stress.good_at else concern
        i = next((i for i, (_, t) in enumerate(side) if t.text.startswith("Earns $")), None)
        if i is not None:
            score, t = side[i]
            side[i] = (score, Point(f"{t.text} {stress_sentence(result.metrics, cfg, joined=True)}"))
        else:
            side.append((cushion * 100, Point(stress_sentence(result.metrics, cfg))))

    # the plain debt sentence takes the technical DSCR flag's place
    debt = next((t for _, t in concern if t.text.startswith("Earns $")), None)
    flags = []
    for f in result.red_flags:
        if debt is not None and f.startswith("DSCR "):
            flags.append(debt)
        else:
            flags.append(Point(friendly(f)))
    if debt in flags:
        concern = [(sc, t) for sc, t in concern if t is not debt]

    favour.sort(key=lambda x: -x[0])
    concern.sort(key=lambda x: x[0])
    fav = [p for _, p in favour] + good_notes
    chk = flags + [p for _, p in concern] + bad_notes
    return fav[: g.max_points], chk[: g.max_points]
