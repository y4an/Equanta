"""Buyer-factor ratings Claude saves for a listing, each backed by evidence.

Claude rates a few things the listing's numbers can't show (how hands-off
the business is, its risks, how durable its revenue is, whether its claims
hold up). Equanta checks each rating cites the listing's own link or a saved
research source, stores it, and weighs it into the Full picture score.
On paper never uses ratings.
"""

import math
from urllib.parse import urlsplit, urlunsplit

from .config import Config
from .models import Listing
from .portfolio import PortfolioError, safe_url
from .research import _one_line

RATED_FACTORS = ("hands_off", "risk_exposure", "durability", "claims")
FACTOR_LABELS = {
    "hands_off": "Hands-off",
    "risk_exposure": "Risk exposure",
    "durability": "Revenue durability",
    "claims": "Claims hold up",
}
NOT_RATED = "not rated yet"


def norm_url(url: str) -> str:
    """A link in a form two spellings of it share: no #part, no trailing /,
    and the scheme and host in lower case. The path and query keep their case."""
    try:
        p = urlsplit(url.strip())
    except ValueError:  # e.g. a broken [ipv6] host; it matches nothing
        return "invalid:" + url.strip()
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"), p.query, ""))


def footnote(numbers: dict[str, int], url: str) -> int:
    """The footnote number for a link, in order of first use. Two spellings of
    a link (see norm_url) share one number; the dict keeps the first spelling."""
    key = norm_url(url)
    for seen, n in numbers.items():
        if norm_url(seen) == key:
            return n
    numbers[url] = len(numbers) + 1
    return numbers[url]


def _is_score(v) -> bool:
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(v) and 0 <= v <= 100)


def check_ratings(obj) -> None:
    """Check the shape of a listing's saved ratings. Missing is fine."""
    bad = PortfolioError("portfolio file has unexpected ratings")
    if not isinstance(obj, dict) or not set(obj) <= set(RATED_FACTORS):
        raise bad
    for r in obj.values():
        if not (
            isinstance(r, dict)
            and _is_score(r.get("score"))
            and isinstance(r.get("reason"), str)
            and isinstance(r.get("date"), str)
            and isinstance(r.get("evidence"), list)
            and r["evidence"]
            and all(isinstance(u, str) and safe_url(u) for u in r["evidence"])
        ):
            raise bad


def _evidence_pool(entry: dict) -> dict[str, str]:
    # links a rating may cite, as normalised -> the link as saved: the
    # listing's own, plus every research source
    pool = {norm_url(entry["source_url"]): entry["source_url"]} if entry.get("source_url") else {}
    for run in entry.get("research", {}).values():
        for f in run.get("findings", []):
            for s in f.get("sources", []):
                pool.setdefault(norm_url(s["url"]), s["url"])
    return pool


def _clean(name, r, pool: dict[str, str], cfg: Config) -> dict:
    if name not in RATED_FACTORS:
        raise PortfolioError(f'unknown factor "{name}". Rate one of: {", ".join(RATED_FACTORS)}')
    if not isinstance(r, dict):
        raise PortfolioError(f"{name}: a rating needs a score, a reason and evidence")
    if not _is_score(r.get("score")):
        raise PortfolioError(f"{name}: score must be a number from 0 to 100")
    reason = _one_line(r["reason"]) if isinstance(r.get("reason"), str) else ""
    if not reason:
        raise PortfolioError(f"{name}: a rating needs a one-line reason")
    limit = cfg.factors.reason_max_chars
    if len(reason) > limit:
        raise PortfolioError(f"{name}: the reason is {len(reason)} characters; the limit is "
                             f"{limit} (factors.reason_max_chars)")
    evidence = r.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        raise PortfolioError(f"{name}: a rating needs evidence, at least one link")
    max_links = cfg.research.max_sources_per_finding
    if len(evidence) > max_links:
        raise PortfolioError(f"{name}: {len(evidence)} evidence links; the limit is {max_links}")
    urls = []
    for u in evidence:
        u = u.strip() if isinstance(u, str) else ""
        if not safe_url(u) or norm_url(u) not in pool:
            raise PortfolioError(
                f"{name}: evidence must be the listing's own link or a saved research source; "
                "save research first if it isn't")
        urls.append(pool[norm_url(u)])  # the link as saved
    return {"score": r["score"], "reason": reason, "evidence": urls}


def set_ratings(data: dict, listing_id: int, ratings: dict, today: str, *, cfg: Config) -> dict:
    """Save factor ratings on a listing. Each replaces the earlier rating of
    that factor; the others are kept. All are checked before any is saved."""
    entry = next((e for e in data["listings"] if e["id"] == listing_id), None)
    if entry is None:
        raise PortfolioError(f"no listing #{listing_id} in the portfolio")
    if not isinstance(ratings, dict) or not ratings:
        raise PortfolioError(f"give at least one rating, for any of: {', '.join(RATED_FACTORS)}")
    pool = _evidence_pool(entry)
    clean = {name: {**_clean(name, r, pool, cfg), "date": today} for name, r in ratings.items()}
    entry.setdefault("ratings", {}).update(clean)
    return clean


def rated_count(listing: Listing) -> int:
    return sum(1 for k in RATED_FACTORS if k in listing.ratings)
