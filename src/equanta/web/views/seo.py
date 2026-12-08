"""Link previews, canonical links, icons, robots.txt, sitemap.xml and the web manifest.

Pure functions: strings in, strings out. The site address comes from the settings
([site].base_url) and is passed in; nothing here knows it.
"""

import json
import re
from html import escape

from ..assets import asset_url

SHARE_FILE = "mk-share-card.png"  # in web/static/
SHARE_WIDTH, SHARE_HEIGHT = 1200, 630  # the size link scrapers expect (1.91:1); a test reads the real file
SHARE_ALT = "The Equanta mark and name on a dark background"
SITE_NAME = "Equanta"

# Root addresses browsers and bots ask for -> (file in web/static/icons/, content type).
ICON_FILES = {
    "/favicon.ico": ("favicon.ico", "image/x-icon"),
    "/favicon-16x16.png": ("favicon-16x16.png", "image/png"),
    "/favicon-32x32.png": ("favicon-32x32.png", "image/png"),
    "/apple-touch-icon.png": ("apple-touch-icon.png", "image/png"),
    "/android-chrome-192x192.png": ("android-chrome-192x192.png", "image/png"),
    "/android-chrome-512x512.png": ("android-chrome-512x512.png", "image/png"),
}
MANIFEST_PATH = "/site.webmanifest"
MANIFEST_TYPE = "application/manifest+json"
ROBOTS_TYPE = "text/plain; charset=utf-8"
SITEMAP_TYPE = "application/xml; charset=utf-8"

# The tab icon's link carries the file's version, like every other static file a page loads.
FAVICON_LINK = f'<link rel="icon" href="{asset_url("favicon.svg")}" type="image/svg+xml">'

# Same on every page, so it is a plain string. Paths are relative: icons load from the page's own site.
ICON_LINKS = "\n".join((
    '<link rel="icon" href="/favicon.ico" sizes="48x48">',
    FAVICON_LINK,
    '<link rel="icon" href="/favicon-32x32.png" type="image/png" sizes="32x32">',
    '<link rel="icon" href="/favicon-16x16.png" type="image/png" sizes="16x16">',
    '<link rel="apple-touch-icon" href="/apple-touch-icon.png" sizes="180x180">',
    f'<link rel="manifest" href="{MANIFEST_PATH}">',
))

# Paths no crawler should fetch: signed-in pages, forms, the API and private links.
DISALLOWED = ("/api/", "/dashboard", "/portfolio", "/listing/", "/queue/", "/settings", "/connect/", "/export", "/signout",
              "/signin/", "/auth/", "/unsubscribe/", "/account-deleted", "/early-access")

# Tags this module owns. They are removed from a page before its own block goes in, so the
# result is the same however many times it runs and whatever the page already had.
_OWNED = re.compile(
    r'<meta\s+(?:property="og:(?:image|url|site_name|type)[^"]*"|name="twitter:[^"]*")[^>]*>\s*'
    r'|<link\s+rel="(?:icon|apple-touch-icon|manifest|canonical)"[^>]*>\s*')


def _content(head: str, attr: str, key: str) -> str:
    found = re.search(rf'<meta\s+{attr}="{re.escape(key)}"\s+content="([^"]*)"', head)
    return found.group(1) if found else ""


def decorate(page: str, base_url: str, path: str) -> str:
    """Give a public page its canonical link, full link-preview tags and icons.

    The title, description and og title/description are read from the page, so the
    wording stays with the page. A page without a <head> is returned unchanged."""
    start, end = page.find("<head>"), page.find("</head>")
    if start < 0 or end < start:
        return page
    head = page[start:end]
    title = re.search(r"<title>([^<]*)</title>", head)
    description = _content(head, "name", "description")
    og_title = _content(head, "property", "og:title") or (title.group(1) if title else "")
    og_description = _content(head, "property", "og:description") or description
    url = escape(base_url + path, quote=True)
    image = escape(f"{base_url}{asset_url(SHARE_FILE)}", quote=True)
    tags = [
        f'<link rel="canonical" href="{url}">',
        '<meta property="og:type" content="website">',
        f'<meta property="og:site_name" content="{SITE_NAME}">',
        f'<meta property="og:url" content="{url}">',
        f'<meta property="og:image" content="{image}">',
        f'<meta property="og:image:width" content="{SHARE_WIDTH}">',
        f'<meta property="og:image:height" content="{SHARE_HEIGHT}">',
        f'<meta property="og:image:alt" content="{escape(SHARE_ALT, quote=True)}">',
        '<meta name="twitter:card" content="summary_large_image">',
        f'<meta name="twitter:title" content="{og_title}">',
        f'<meta name="twitter:description" content="{og_description}">',
        f'<meta name="twitter:image" content="{image}">',
        f'<meta name="twitter:image:alt" content="{escape(SHARE_ALT, quote=True)}">',
        ICON_LINKS,
    ]
    head = _OWNED.sub("", head).rstrip("\n")
    return page[:start] + head + "\n" + "\n".join(tags) + "\n" + page[end:]


_THEME = re.compile(r'<meta\s+name="theme-color"[^>]*>\s*')


def theme(page: str, color: str) -> str:
    """Put the browser-bar colour (from the settings) in a page's head, replacing any the page had.
    A page without a <head> is returned unchanged."""
    end = page.find("</head>")
    if end < 0:
        return page
    head = _THEME.sub("", page[:end]).rstrip("\n")
    return f'{head}\n<meta name="theme-color" content="{escape(color, quote=True)}">\n{page[end:]}'


def robots(base_url: str) -> str:
    rules = "\n".join(f"Disallow: {p}" for p in DISALLOWED)
    return f"User-agent: *\n{rules}\n\nSitemap: {base_url}/sitemap.xml\n"


def sitemap(base_url: str, paths) -> str:
    urls = "\n".join(f"  <url><loc>{escape(base_url + p)}</loc></url>" for p in paths)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + urls + "\n</urlset>\n")


def manifest(theme_color: str, background_color: str) -> str:
    icons = [{"src": p, "sizes": s, "type": "image/png"}
             for p, s in (("/android-chrome-192x192.png", "192x192"), ("/android-chrome-512x512.png", "512x512"))]
    return json.dumps({"name": SITE_NAME, "short_name": SITE_NAME, "start_url": "/", "display": "standalone",
                       "theme_color": theme_color, "background_color": background_color, "icons": icons}, indent=2) + "\n"
