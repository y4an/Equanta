"""The shared page shell: head, black nav, icon sprite, footer.

Pure functions: strings in, one HTML document out. The server sends a
Content-Security-Policy with a per-request nonce, so the one inline script
(the no-JS/entrance boot) carries it, and nothing else is inline.
"""

from ...report import DISCLAIMER
from .common import e

NAV = (("home", "/", "Home"), ("portfolio", "/portfolio", "Portfolio"), ("settings", "/settings", "Settings"))

# Runs before first paint: leaves no-JS mode, and turns on the entrance
# motion unless the visitor asked for less motion.
BOOT = (
    "document.documentElement.classList.remove('no-js');"
    "if(!matchMedia('(prefers-reduced-motion: reduce)').matches){"
    "document.documentElement.classList.add('enter');"
    "setTimeout(function(){document.documentElement.classList.add('enter-done')},900)}"
)

# Line icons in the Lucide style (ISC). Pages draw them with <use href="#i-name">.
SPRITE = """<svg class="sprite" width="0" height="0" aria-hidden="true" focusable="false"><defs>
<symbol id="i-check" viewBox="0 0 24 24"><path d="M20 6 9 17l-5-5"/></symbol>
<symbol id="i-alert" viewBox="0 0 24 24"><path d="m21.73 18-8-14a2 2 0 0 0-3.46 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/></symbol>
<symbol id="i-go" viewBox="0 0 24 24"><path d="M7 7h10v10"/><path d="M7 17 17 7"/></symbol>
<symbol id="i-chev" viewBox="0 0 24 24"><path d="m9 18 6-6-6-6"/></symbol>
<symbol id="i-down" viewBox="0 0 24 24"><path d="M12 5v14"/><path d="m19 12-7 7-7-7"/></symbol>
<symbol id="i-dl" viewBox="0 0 24 24"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5"/><path d="M12 15V3"/></symbol>
<symbol id="i-trash" viewBox="0 0 24 24"><path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></symbol>
<symbol id="i-out" viewBox="0 0 24 24"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5"/><path d="M21 12H9"/></symbol>
<symbol id="i-copy" viewBox="0 0 24 24"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></symbol>
<symbol id="i-browser" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18"/><path d="M7 6.5h.01"/></symbol>
<symbol id="i-laptop" viewBox="0 0 24 24"><path d="M20 16V7a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v9m16 0H4m16 0 1.28 2.55a1 1 0 0 1-.9 1.45H3.62a1 1 0 0 1-.9-1.45L4 16"/></symbol>
<symbol id="i-menu" viewBox="0 0 24 24"><path d="M4 6h16"/><path d="M4 12h16"/><path d="M4 18h16"/></symbol>
<symbol id="i-x" viewBox="0 0 24 24"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></symbol>
<symbol id="i-key" viewBox="0 0 24 24"><path d="m21 2-9.6 9.6"/><path d="m15.5 7.5 3 3L22 7l-3-3"/><circle cx="7.5" cy="15.5" r="5.5"/></symbol>
</defs></svg>"""

MARK = ('<svg class="mark" viewBox="0 0 26 26" aria-hidden="true"><circle cx="13" cy="13" r="8.5" fill="none" '
        'stroke="currentColor" stroke-width="3"/><circle cx="21.5" cy="13" r="3.5" fill="#8ea0ff"/></svg>')

STATEMENT = "Screening only, not financial advice."

# the way home at the top of the sign-in style pages (sign-in, connect, error pages)
BACK = '<a class="back" href="/">Back to Equanta</a>'


def _head(title: str, *, nonce: str, csrf: str) -> str:
    return f"""<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Equanta: {e(title)}</title>
<meta name="csrf" content="{e(csrf)}">
<meta name="theme-color" content="#0a0a0a">
<meta name="robots" content="noindex">
<link rel="icon" href="/static/favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="/static/style.css">
<script nonce="{e(nonce)}">{BOOT}</script>
</head>"""


def _script(nonce: str) -> str:
    return f'<script src="/static/app.js" defer nonce="{e(nonce)}"></script>'


def _nav(current: str, account: str, tag: str) -> str:
    links = "".join(
        f'<a href="{href}"{" aria-current=\"page\"" if key == current else ""}>{label}</a>'
        for key, href, label in NAV
    )
    pill = f'<span class="tagpill">{e(tag)}</span>' if tag else ""
    sheet_pill = f'<span class="tagpill nav__sheet-tag">{e(tag)}</span>' if tag else ""
    initial = (account.strip()[:1] or "?").upper()
    return f"""<header class="nav">
  <div class="wrap">
    <a class="brand" href="/" aria-label="Equanta, home">{MARK}Equanta</a>
    <nav class="nav__links" id="menu" aria-label="Main">
      {links}
      {sheet_pill}
    </nav>
    <div class="nav__right">
      {pill}
      <a class="me" href="/settings" aria-label="Account: {e(account)}">{e(initial)}</a>
      <button class="nav__toggle" type="button" aria-expanded="false" aria-controls="menu" aria-label="Menu"><svg class="i bars" aria-hidden="true"><use href="#i-menu"/></svg><svg class="i x" aria-hidden="true"><use href="#i-x"/></svg></button>
    </div>
  </div>
</header>"""


def _footer(big: bool) -> str:
    return f"""<footer class="foot{' foot--big' if big else ''} on-blue">
  <div class="wrap">
    <div class="foot__top">
      <div class="foot__word" aria-hidden="true">Equanta</div>
      <nav class="foot__links" aria-label="Footer"><a href="/">Home</a><a href="/portfolio">Portfolio</a><a href="/settings">Settings</a></nav>
    </div>
    <div class="foot__legal">
      <p class="big">{STATEMENT}</p>
      <p class="small">{e(DISCLAIMER)}</p>
    </div>
  </div>
</footer>"""


def page(title: str, current: str, body: str, *, nonce: str, csrf: str, account: str, tag: str = "") -> str:
    """A full page. `body` is trusted HTML the caller built with e(); `current`
    is "home", "portfolio", "settings" or "" (no marker)."""
    return f"""<!doctype html>
<html lang="en" class="no-js" data-type="software" data-radius="sharp" data-buttons="tonal" data-motion>
{_head(title, nonce=nonce, csrf=csrf)}
<body>
{SPRITE}
<a class="skip" href="#top">Skip to content</a>
{_nav(current, account, tag)}
<main id="top">
{body}
</main>
{_footer(current == "home")}
{_script(nonce)}
</body>
</html>
"""


def bare(title: str, body: str, *, nonce: str, csrf: str) -> str:
    """A page with no nav and no footer (Sign-in). The caller's body carries
    the disclaimer and the <main id="top"> element."""
    return f"""<!doctype html>
<html lang="en" class="no-js" data-type="software" data-radius="sharp" data-buttons="tonal" data-motion>
{_head(title, nonce=nonce, csrf=csrf)}
<body class="bare">
{SPRITE}
<a class="skip" href="#top">Skip to content</a>
{body}
{_script(nonce)}
</body>
</html>
"""
