"""Action verdict: what to do with a listing, in plain investor words."""

from dataclasses import dataclass

from .config import Config
from .glance import glance
from .models import ScoreResult
from .portfolio import safe_url
from .ratings import RATED_FACTORS, norm_url, rated_count

MOVE, CALL, WATCH, PASS = "Strong on paper", "Worth a call", "Keep watching", "Likely a pass"
MEANINGS = {
    MOVE: "strong on every count; competition likely",
    CALL: "promising, a few things to check first",
    WATCH: "mixed; wait for more data or a price drop",
    PASS: "weak numbers or serious red flags",
}


@dataclass(frozen=True)
class Verdict:
    label: str
    meaning: str
    reason: str


def _dscr_ok(r: ScoreResult, cfg: Config) -> bool:
    m = r.metrics
    if m.dscr is None:
        return m.notes.get("dscr") == "no debt"
    return m.dscr >= cfg.assumptions.dscr_threshold


def _label(r: ScoreResult, cfg: Config) -> str:
    v = cfg.verdict
    score = r.full_total if r.full_total is not None else r.total
    clean = not r.has_data_issues and not r.capped and not r.full_capped
    rated_ok = not r.factors or rated_count(r.listing) >= min(v.min_rated_to_rush, len(RATED_FACTORS))
    if score >= v.move_at and clean and _dscr_ok(r, cfg) and rated_ok:
        return MOVE
    if score >= v.call_at and clean:
        return CALL
    if score >= v.watch_at:
        return WATCH
    return PASS


def verdict(result: ScoreResult, cfg: Config) -> Verdict:
    label = _label(result, cfg)
    meaning = MEANINGS[label]
    favour, checking = glance(result, cfg)
    points = favour if label in (MOVE, CALL) else checking
    return Verdict(label, meaning, points[0].text if points else meaning)


def verdict_sources(result: ScoreResult, cfg: Config) -> list[tuple[str, str]]:
    """What the verdict rests on: (name, url), the listing's own link first,
    then the evidence of ratings that count toward Full picture. Only http(s)
    links, no repeats (two spellings of a link count as one), at most verdict.max_sources."""
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    l = result.listing
    if l.source_url and safe_url(l.source_url):
        found.append(("listing", l.source_url))
        seen.add(norm_url(l.source_url))
    for p in result.factors:
        for u in p.urls:
            if norm_url(u) not in seen and safe_url(u):
                found.append(("", u))
                seen.add(norm_url(u))
    return found[: cfg.verdict.max_sources]
