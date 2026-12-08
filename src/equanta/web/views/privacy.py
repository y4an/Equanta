"""The privacy page for the early-access list: same top bar and footer as the
signed-out page, one plain column of text.

contact comes from the site's settings and is shown as a mailto link. When it
is empty the removal line is left out entirely, never printed as a placeholder.
"""

from urllib.parse import quote

from ..assets import asset_url
from .common import e
from .layout import home_path
from .marketing import document, footer

TITLE = "Privacy · Equanta"
DESCRIPTION = "What the Equanta early-access form collects, why, where it is kept, and how to be removed."


def _removal(contact: str) -> str:
    contact = contact.strip()
    if not contact:
        return ""
    # quote() keeps the address one mailto target (no extra headers or recipients); e() escapes both.
    href = "mailto:" + quote(contact, safe="@.+-_")
    return f'<p>Email <a class="link" href="{e(href)}">{e(contact)}</a> and we\'ll remove your address. We keep only a scrambled code, as when you unsubscribe, so you won\'t be added back.</p>'


OPT_OUT_SCRIPT = asset_url("mk-analytics-optout.js")  # sets or clears localStorage "va-disable", which the analytics stub honours


def _statistics(nonce: str) -> str:
    # Only what Vercel's own pages say (vercel.com/docs/analytics/privacy-policy): page views are counted without
    # cookies (the owner's wording), and a visit is a hash of the request, dropped after 24 hours, not tied to an
    # IP address. They do not say what goes into the hash, whether anything else is kept in the browser, or where
    # the data is kept, so this page says that too.
    n = e(nonce)
    return f"""<h2>Visitor statistics</h2>
      <p>We count page views on this site with Vercel Web Analytics, to see which pages are read and roughly where visitors come from. Vercel counts page views without cookies. For each view it records the page address, the referrer, the country, the browser and the device. It says a visit is a hash made from the incoming request, discarded after 24 hours, and that the data is not tied to an IP address.</p>
      <p>The count covers every page of this site, signed-in pages too. It leaves out the unsubscribe and Mac-connect pages, whose addresses hold a private code.</p>
      <p>Vercel's documentation does not say what goes into that hash, whether it keeps anything in your browser, or where the data is stored, so we make no claim about those. Vercel uses the connection's IP address at least to work out the country, and does not say how long it holds it. Vercel may keep the counted data for longer than its reporting window.</p>
      <p>The button saves a small flag (va-disable) in this browser's storage; clearing this site's data undoes it.</p>
      <p id="optout-state" role="status">The opt-out needs JavaScript.</p>
      <p><button type="button" class="btn" id="optout-button" hidden>Don't count my visits</button></p>
      <script type="module" src="{OPT_OUT_SCRIPT}" nonce="{n}"></script>
      """


def render(*, nonce: str, contact: str, analytics: str = "", limits: str = "", csrf_lasts: str = "") -> str:
    removal = _removal(contact)
    csrf_text = f", and it lasts {e(csrf_lasts)}" if csrf_lasts else ""  # from the site's settings, worded by the caller
    limits_text = f" ({e(limits)})" if limits else ""  # the limits come from the site's settings, worded by the caller
    # with analytics on, the cookie sentences claim only what Equanta's own code does
    cookie_claim = ("The unsubscribe page sets no cookies. This page sets no cookies of its own. "
                    "We set no advertising cookies." if analytics
                    else "The unsubscribe page and this page set no cookies. There are no advertising or tracking cookies.")
    statistics = _statistics(nonce) if analytics else ""
    covers = ("the early-access form and the visitor statistics on every page of this site" if analytics
              else "the early-access form on the Equanta home page")
    removal_block = (f'<h2>Removing your email</h2>\n      {removal}' if removal else "")
    main = f"""<main id="top" class="doc">
  <section class="doc__page" aria-labelledby="privacy-h">
    <div class="wrap doc__wrap">
      <h1 id="privacy-h">Privacy for the early-access list</h1>
      <p class="doc__meta">Last updated 8 December 2026. This page covers {covers}.</p>
      <h2>What this form collects</h2>
      <p>Your email address and the time you asked. Nothing else from this form.</p>
      <p>To limit abuse, the server uses your connection's IP address for about an hour. It keeps only a hashed (scrambled) form, in memory, and never writes it to our database. Restarting the server clears it. Our hosting provider may keep its own request logs, which can include IP addresses.</p>
      <h2>Cookies</h2>
      <p>Most pages on this site that have a form, and its short error pages, set one cookie, called __Host-eq_csrf. It checks that a form was sent from this site. It holds a random value and no personal data{csrf_text}.</p>
      <p>{cookie_claim} On the live site every cookie name starts with __Host-. The private site sets a few more:</p>
      <ul>
        <li>Signing in sets eq_at and eq_rt, which keep you signed in, and eq_ses. eq_ses holds your "Keep me signed in" choice and the times you signed in and last visited, signed so they can't be changed. The site uses it to end sign-ins after the limits{limits_text}.</li>
        <li>Google sign-in briefly adds eq_pkce and eq_pkeep while you are away at Google.</li>
        <li>If you open a private page while signed out, eq_next keeps that page's address for a few minutes so signing in can take you back to it, and is deleted once used.</li>
      </ul>
      <p>None of these hold personal data. Using the early-access form sets none of them.</p>
      <h2>Why we keep your email</h2>
      <p>We'll only email you about Equanta's early access and launch. We haven't sent any emails yet. Every email we send will have an unsubscribe link and a one-click unsubscribe header. The link asks you to confirm once; the one-click header removes your address at once. Either way works with no sign-in needed. When you unsubscribe, we delete your email address. We keep only a scrambled code made from it, which can't be turned back into your address without our secret key, so nobody can add you back and we never email you again. Copies the owner already downloaded as a CSV export aren't touched by the link.</p>
      <h2>Where your email is stored</h2>
      <p>With our hosting and database providers. We never sell your email.</p>
      {removal_block}
      {statistics}<h2>Pages you send</h2>
      <p>A page you send with the Chrome extension is kept in your own portfolio until Claude screens it or you remove it.</p>
      <h2>Screening only</h2>
      <p>Equanta screens business listings from the numbers they state. It is not financial advice.</p>
      <p class="doc__back"><a class="link" href="{home_path()}">Back to Equanta</a></p>
    </div>
  </section>
</main>"""
    return document(nonce=nonce, title=TITLE, description=DESCRIPTION, og_title=TITLE,
                    og_description=DESCRIPTION, page="privacy", main=main, foot=footer(contact=contact), analytics=analytics)
