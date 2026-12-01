"""Sourced research Claude saves next to a listing.

Claude does the web work; Equanta only checks, stores and shows it. Research
is background: it never changes a score, a rank or a red flag. Text comes
from web pages, so it's cleaned here and escaped wherever it's shown.
"""

import re

from .config import ResearchLimits
from .portfolio import PortfolioError, safe_url

TOPICS = ("market", "claims", "comparables", "brand", "risks", "country", "competitors", "valuation")
DEPTHS = ("quick", "deep")
SIGNALS = ("good", "concern", "info")  # good or bad for a buyer, or just background


def _one_line(text: str) -> str:
    text = re.sub(r"[\x00-\x1f\x7f\x85  ]+", " ", text)
    return " ".join(text.split())


def _check_finding(f, where: str) -> None:
    # structure only; used for saved files, which may be hand-edited
    bad = PortfolioError(f"portfolio file has unexpected research in {where}")
    if not (
        isinstance(f, dict)
        and f.get("topic") in TOPICS
        and f.get("signal", "info") in SIGNALS
        and isinstance(f.get("text"), str)
        and isinstance(f.get("sources"), list)
        and f["sources"]
    ):
        raise bad
    for s in f["sources"]:
        if not (
            isinstance(s, dict)
            and isinstance(s.get("title"), str)
            and isinstance(s.get("url"), str)
            and safe_url(s["url"])
        ):
            raise bad


def check_research(obj) -> None:
    """Check the shape of a listing's saved research. Missing is fine."""
    if not isinstance(obj, dict) or not set(obj) <= set(DEPTHS):
        raise PortfolioError("portfolio file has unexpected research")
    for depth, run in obj.items():
        if not (
            isinstance(run, dict)
            and isinstance(run.get("date"), str)
            and isinstance(run.get("researchers"), int)
            and not isinstance(run.get("researchers"), bool)
            and isinstance(run.get("brand", ""), str)
            and isinstance(run.get("findings"), list)
            and run["findings"]
        ):
            raise PortfolioError(f"portfolio file has unexpected research ({depth})")
        for f in run["findings"]:
            _check_finding(f, depth)


def _clean(findings, limits: ResearchLimits) -> list[dict]:
    # new research from Claude: clean it, then hold it to the config limits
    if not isinstance(findings, list) or not findings:
        raise PortfolioError("research needs at least one finding")
    if len(findings) > limits.max_findings:
        raise PortfolioError(f"{len(findings)} findings; the limit is {limits.max_findings} (research.max_findings)")
    out = []
    for f in findings:
        if not isinstance(f, dict) or f.get("topic") not in TOPICS:
            raise PortfolioError(f"each finding needs a topic, one of: {', '.join(TOPICS)}")
        if not isinstance(f.get("text"), str):
            raise PortfolioError("a finding's text must be text")
        text = _one_line(f["text"])
        if not text:
            raise PortfolioError("a finding has no text")
        if len(text) > limits.finding_max_chars:
            raise PortfolioError(f"a finding is {len(text)} characters; the limit is "
                                 f"{limits.finding_max_chars} (research.finding_max_chars)")
        sources = f.get("sources")
        if not isinstance(sources, list) or not sources:
            raise PortfolioError("every finding needs at least one source")
        if len(sources) > limits.max_sources_per_finding:
            raise PortfolioError(f"a finding has {len(sources)} sources; the limit is "
                                 f"{limits.max_sources_per_finding} (research.max_sources_per_finding)")
        clean_sources = []
        for s in sources:
            if not isinstance(s, dict):
                raise PortfolioError("each source needs a title and a link")
            url = str(s.get("url", "")).strip()
            if not safe_url(url):
                raise PortfolioError("source link must start with http:// or https:// and have no spaces or < >")
            if len(url) > limits.url_max_chars:
                raise PortfolioError(f"a source link is {len(url)} characters; the limit is "
                                     f"{limits.url_max_chars} (research.url_max_chars)")
            title = s.get("title")
            title = (_one_line(title) if isinstance(title, str) else "") or url
            if len(title) > limits.source_title_max_chars:
                raise PortfolioError(f"a source title is {len(title)} characters; the limit is "
                                     f"{limits.source_title_max_chars} (research.source_title_max_chars)")
            clean_sources.append({"title": title, "url": url})
        signal = f.get("signal", "info")
        if signal not in SIGNALS:
            raise PortfolioError(f"a finding's signal must be one of: {', '.join(SIGNALS)}")
        out.append({"topic": f["topic"], "text": text, "signal": signal, "sources": clean_sources})
    return out


def check_researchers(researchers, limits: ResearchLimits) -> None:
    if not (isinstance(researchers, int) and not isinstance(researchers, bool)
            and 1 <= researchers <= limits.max_researchers):
        raise PortfolioError(f"researchers must be 1 to {limits.max_researchers} (research.max_researchers)")


def set_research(
    data: dict,
    listing_id: int,
    depth: str,
    findings: list[dict],
    researchers: int,
    today: str,
    *,
    limits: ResearchLimits,
    brand: str = "",
) -> dict:
    """Save a research run on a listing, replacing the earlier run of that depth."""
    if depth not in DEPTHS:
        raise PortfolioError(f'unknown research depth "{depth}". Use one of: {", ".join(DEPTHS)}')
    check_researchers(researchers, limits)
    entry = next((e for e in data["listings"] if e["id"] == listing_id), None)
    if entry is None:
        raise PortfolioError(f"no listing #{listing_id} in the portfolio")
    run = {"date": today, "researchers": researchers, "findings": _clean(findings, limits)}
    brand = _one_line(brand)[: limits.source_title_max_chars]
    old = entry.get("research", {}).get(depth, {})
    if not brand and depth == "deep":
        brand = old.get("brand", "")  # a rerun without a name keeps the one we had
    if brand:
        run["brand"] = brand
    entry.setdefault("research", {})[depth] = run
    return run


def run_summary(run: dict) -> tuple[int, int]:
    """(findings, unique source links) in a run."""
    urls = {s["url"] for f in run.get("findings", []) for s in f.get("sources", [])}
    return len(run.get("findings", [])), len(urls)


def shown_run(research: dict) -> tuple[str, dict] | None:
    """The run to show: the deep dive if there is one, else the quick read."""
    for depth in ("deep", "quick"):
        if research.get(depth):
            return depth, research[depth]
    return None


def run_label(depth: str, run: dict) -> str:
    """e.g. "Deep dive, 4 researchers, 14 sources" (no date)."""
    _, n_src = run_summary(run)
    sources = f"{n_src} source{'' if n_src == 1 else 's'}"
    if depth == "deep":
        n = run["researchers"]
        return f"Deep dive, {n} researcher{'' if n == 1 else 's'}, {sources}"
    return f"Quick read, {sources}"


def needs_brand_note(run: dict) -> bool:
    return not run.get("brand") and not any(f["topic"] == "brand" for f in run["findings"])


BRAND_NOTE = "Brand: not researched yet, name revealed after NDA."
BACKGROUND = "Background. It never changes On paper; ratings drawn from it shape Full picture."
