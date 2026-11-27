"""Listing links: clean them for saving, and compare two spellings of one link."""

from urllib.parse import urlsplit, urlunsplit

# Known tracking parameters that alert emails and ads add. Nothing else is
# removed, because some sites put the listing ID in the query.
TRACKING_PREFIXES = ("utm_",)
TRACKING_NAMES = frozenset({"gclid", "fbclid", "mc_cid", "mc_eid", "_hsenc", "_hsmi", "mkt_tok"})


def _is_tracking(param: str) -> bool:
    name = param.split("=", 1)[0].lower()
    return name in TRACKING_NAMES or name.startswith(TRACKING_PREFIXES)


def clean_link(url: str) -> str:
    """The link without tracking parameters and without its #part.

    Other query parameters keep their order and spelling. The scheme, host and
    path are left as they are. A link that won't parse is returned unchanged.
    """
    try:
        urlsplit(url)  # only to check it parses
    except ValueError:
        return url
    base = url.partition("#")[0]
    head, has_query, query = base.partition("?")
    if not has_query:
        return base
    kept = [p for p in query.split("&") if not _is_tracking(p)]
    return f"{head}?{'&'.join(kept)}" if kept else head


def norm_url(url: str) -> str:
    """A link in a form two spellings of it share: no #part, no trailing /,
    and the scheme and host in lower case. The path and query keep their case."""
    try:
        p = urlsplit(url.strip())
    except ValueError:  # e.g. a broken [ipv6] host; it matches nothing
        return "invalid:" + url.strip()
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"), p.query, ""))


def same_link(a: str, b: str) -> bool:
    """True when two saved or new links are the same page, ignoring tracking."""
    return norm_url(clean_link(a.strip())) == norm_url(clean_link(b.strip()))
