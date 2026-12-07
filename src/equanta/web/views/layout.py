"""The shared page shell: head, black nav, icon sprite, footer.

Pure functions: strings in, one HTML document out. The server sends a
Content-Security-Policy with a per-request nonce, so the one inline script
(the no-JS/entrance boot) carries it, and nothing else is inline.
"""

from ...report import DISCLAIMER
from ..assets import asset_url
from .common import chrome, contact_line, e, mailto, with_code
from .seo import ICON_LINKS

DASHBOARD_PATH = "/dashboard"  # a signed-in visitor's home; "/" is the front page for everyone else
NAV = (("home", DASHBOARD_PATH, "Dashboard"), ("portfolio", "/portfolio", "Portfolio"), ("settings", "/settings", "Settings"),
       ("pricing", "/pricing", "Pricing"))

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
LENDER_LINE = "Equanta is not a lender or broker."
NOT_AFFILIATED = "Claude and Anthropic are not affiliated with Equanta and do not endorse it."
COPYRIGHT = "© 2026 Equanta"

# the way home at the top of the sign-in style pages (sign-in, connect, error pages)
BACK = '<a class="back" href="/">Back to Equanta</a>'


def home_path() -> str:
    """Where "home" goes for this visitor: their dashboard when signed in, else the front page."""
    return DASHBOARD_PATH if chrome().account else "/"


def back_link() -> str:
    """The way home at the top of a sign-in style page, right for who is looking."""
    return f'<a class="back" href="{home_path()}">Back to Equanta</a>'


def _head(title: str, *, nonce: str, csrf: str) -> str:
    return f"""<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{e(title)} · Equanta</title>
<meta name="csrf" content="{e(csrf)}">
<meta name="robots" content="noindex">
{ICON_LINKS}
<link rel="stylesheet" href="{asset_url("style.css")}">
<link rel="stylesheet" href="{asset_url("mk-usermenu.css")}">
<script nonce="{e(nonce)}">{BOOT}</script>
</head>"""


def _script(nonce: str) -> str:
    n = e(nonce)
    return (f'<script src="{asset_url("app.js")}" defer nonce="{n}"></script>\n'
            f'<script type="module" src="{asset_url("mk-usermenu.js")}" nonce="{n}"></script>')


def account_menu(account: str, csrf: str, owner: bool) -> str:
    """The avatar and its small menu. Without script the avatar is a plain link to Settings and the menu
    stays hidden; mk-usermenu.js turns it into a button that opens the menu. Shared with the public pages'
    signed-in bar (views/marketing.py)."""
    initial = (account.strip()[:1] or "?").upper()
    usage = '<a role="menuitem" href="/settings/usage">Usage</a>' if owner else ""
    return f"""<div class="usermenu" data-usermenu-root>
        <a class="me" href="/settings" data-usermenu aria-label="Account: {e(account)}" aria-controls="usermenu" aria-expanded="false">{e(initial)}</a>
        <div class="usermenu__pop" id="usermenu" role="menu" aria-label="Account" hidden>
          <p class="usermenu__who">{e(account)}</p>
          <a role="menuitem" href="/settings">Settings</a>
          {usage}
          <form method="post" action="/signout"><input type="hidden" name="csrf" value="{e(csrf)}"><button role="menuitem" type="submit">Sign out</button></form>
        </div>
      </div>"""


def sheet_usage(owner: bool) -> str:
    """Usage in the phone menu for the owner (the avatar menu that holds it is hidden there)."""
    return '<a class="nav__link nav__sheet-usage" href="/settings/usage">Usage</a>' if owner else ""


def sheet_sign_out(csrf: str) -> str:
    """Sign out inside the phone menu (the avatar is hidden there)."""
    return (f'<form class="nav__sheet-out" method="post" action="/signout"><input type="hidden" name="csrf" value="{e(csrf)}">'
            '<button type="submit">Sign out</button></form>')


def _nav(current: str, account: str, tag: str, csrf: str) -> str:
    links = "".join(
        f'<a href="{href}"{" aria-current=\"page\"" if key == current else ""}>{label}</a>'
        for key, href, label in NAV
    )
    pill = f'<span class="tagpill">{e(tag)}</span>' if tag else ""
    sheet_pill = f'<span class="tagpill nav__sheet-tag">{e(tag)}</span>' if tag else ""
    owner = chrome().owner
    return f"""<header class="nav">
  <div class="wrap">
    <a class="brand" href="{DASHBOARD_PATH}" aria-label="Equanta, home">{MARK}Equanta</a>
    <nav class="nav__links" id="menu" aria-label="Main">
      {links}
      {sheet_pill}
      {sheet_usage(owner)}
      {sheet_sign_out(csrf)}
    </nav>
    <div class="nav__right">
      {pill}
      {account_menu(account, csrf, owner)}
      <button class="nav__toggle" type="button" aria-expanded="false" aria-controls="menu" aria-label="Menu"><svg class="i bars" aria-hidden="true"><use href="#i-menu"/></svg><svg class="i x" aria-hidden="true"><use href="#i-x"/></svg></button>
    </div>
  </div>
</header>"""


def footer_links(signed_in: bool, contact: str) -> list[tuple[str, str]]:
    """(address, words) for the footer links; Contact only when there is an address to write to."""
    # TODO: add a Terms link here once the Terms are published (they need a lawyer's review first).
    links = ([(DASHBOARD_PATH, "Dashboard"), ("/portfolio", "Portfolio"), ("/settings", "Settings"), ("/about", "About Equanta")]
             if signed_in else [("/sample", "Sample memo")])  # the app pages carry no sample data
    links += [("/pricing", "Pricing"), ("/privacy", "Privacy")]
    if not signed_in:
        links.append(("/signin", "Sign in"))
    if mailto(contact):
        links.append((mailto(contact), "Contact"))
    return links


def _footer(big: bool) -> str:
    links = "".join(f'<a href="{href}">{label}</a>' for href, label in footer_links(True, chrome().contact))
    ask = contact_line(chrome().contact)
    ask = f'\n      <p class="small foot__ask">{ask}</p>' if ask else ""
    return f"""<footer class="foot{' foot--big' if big else ''} on-blue">
  <div class="wrap">
    <div class="foot__top">
      <div class="foot__word" aria-hidden="true">Equanta</div>
      <nav class="foot__links" aria-label="Footer">{links}</nav>
    </div>
    <div class="foot__legal">
      <p class="big">{STATEMENT}</p>
      <p class="small">{e(DISCLAIMER)}</p>
      <p class="small">{NOT_AFFILIATED}</p>{ask}
      <p class="small">{COPYRIGHT}</p>
    </div>
  </div>
</footer>"""


def notice_body(title: str, text: str, links: list[tuple[str, str]]) -> str:
    """The inside of a short page (an error or a refusal) in the signed-in shell: a heading, one plain
    sentence and the ways out. `links` are (escaped address, words); the first is the main button."""
    buttons = "".join(
        f'<a class="btn{"" if i == 0 else " btn--line"}" href="{href}">{e(label)}</a>' for i, (href, label) in enumerate(links))
    return f"""<section class="errpage wrap">
  <h1>{e(title)}</h1>
  <p class="lead">{with_code(text)}</p>
  <p class="btn-row">{buttons}</p>
</section>"""


def page(title: str, current: str, body: str, *, nonce: str, csrf: str, account: str, tag: str = "") -> str:
    """A full page. `body` is trusted HTML the caller built with e(); `current`
    is "home", "portfolio", "settings" or "" (no marker)."""
    return f"""<!doctype html>
<html lang="en" class="no-js" data-type="software" data-radius="sharp" data-buttons="tonal" data-motion>
{_head(title, nonce=nonce, csrf=csrf)}
<body>
{SPRITE}
<a class="skip" href="#top">Skip to content</a>
{_nav(current, account, tag, csrf)}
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
