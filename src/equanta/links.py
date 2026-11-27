"""Listing links: clean them for saving, and compare two spellings of one link."""

from urllib.parse import urlsplit, urlunsplit

# Known tracking parameters that alert emails and ads add. Nothing else is
# removed, because some sites put the listing ID in the query.
TRACKING_PREFIXES = ("utm_",)
TRACKING_NAMES = frozenset({"gclid", "fbclid", "mc_cid", "mc_eid", "_hsenc", "_hsmi", "mkt_tok"})


def _is_tracking(param: str) -> bool:
    name = param.split("=", 1)[0].lower()
    return name in TRACKING_NAMES or name.startswith(TRACKING_PREFIXES)


def _drop_tracking(text: str) -> str:
    """'path?query' without its tracking parameters (and without empty ones)."""
    head, has_query, query = text.partition("?")
    if not has_query:
        return text
    kept = [p for p in query.split("&") if p and not _is_tracking(p)]
    return f"{head}?{'&'.join(kept)}" if kept else head


def _is_route(fragment: str) -> bool:
    # #/listing/123 and #!/listing/123 hold the page's address, not an anchor
    return fragment.startswith(("/", "!"))


def clean_link(url: str) -> str:
    """The link without tracking parameters and without a plain #anchor.

    A #/route or #!route part is kept (some sites put the listing ID there),
    and loses its tracking parameters too. Other query parameters keep their
    order and spelling. The scheme, host and path are left as they are. A link
    that won't parse is returned unchanged.
    """
    try:
        urlsplit(url)  # only to check it parses
    except ValueError:
        return url
    base, _, fragment = url.partition("#")
    base = _drop_tracking(base)
    return f"{base}#{_drop_tracking(fragment)}" if _is_route(fragment) else base


def norm_url(url: str) -> str:
    """A link in a form two spellings of it share: no tracking parameters, no
    plain #anchor, no trailing /, and the scheme and host in lower case. The
    path, query and #/route keep their case."""
    url = clean_link(url.strip())
    try:
        p = urlsplit(url)
    except ValueError:  # e.g. a broken [ipv6] host; it matches nothing
        return "invalid:" + url
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"), p.query,
                       p.fragment.rstrip("/")))


def same_link(a: str, b: str) -> bool:
    """True when two saved or new links are the same page, ignoring tracking."""
    return norm_url(a) == norm_url(b)
