"""The Sign-in page: no nav, an existing account only. People without one are pointed at early access."""

from ...report import DISCLAIMER
from .common import chrome, e
from .layout import BACK, MARK, STATEMENT, bare, footer_links

# the early-access form on the public page
EARLY_ACCESS = "/#access-hero"


def render(*, error: str = "", google: bool = True, email: str = "", csrf: str, nonce: str, retry_in: int = 0) -> str:
    """The sign-in page. After a refused try, `email` fills the email field again (escaped) and the password field
    takes focus. The password is never sent back to the page. `retry_in` is the whole seconds left of a lockout:
    the message keeps its plain words (they are all a reader without script sees), carries the seconds for app.js
    to count down, and the Sign in button is off until the lockout ends (app.js turns it back on; the server
    still refuses a try that comes too early)."""
    locked = retry_in > 0 and bool(error)
    token = f'<input type="hidden" name="csrf" value="{e(csrf)}">'
    value = f' value="{e(email)}"' if email else ""
    focus = " autofocus" if email else ""
    if locked:  # a polite live region: app.js speaks the time left every so often, not every second
        alert = (f'<div class="signin__error" role="status" aria-live="polite" data-retry-in="{int(retry_in)}">'
                 f'{e(error)}</div>')
    else:
        alert = f'<div class="signin__error" role="alert">{e(error)}</div>' if error else ""
    hold = ' disabled data-locked="1"' if locked else ""
    # One form holds both buttons, so the "keep me signed in" choice reaches Google too. The Google button
    # posts to its own address (formaction) and skips the field checks. The box comes before the hidden 0:
    # a ticked box sends 1 first and the server reads the first value; an unticked box sends only 0.
    google_button = (
        '<p class="signin__or" aria-hidden="true">or</p>'
        '<button class="btn btn--line signin__google" type="submit" formaction="/signin/google" formnovalidate data-busy="Opening Google…">'
        'Continue with Google</button>'
        if google else ""
    )
    # the public pages' footer words (not Sign in: this is that page), so the way on is the same everywhere
    links = "".join(f'<a class="link link--tap" href="{href}">{label}</a>'
                    for href, label in footer_links(False, chrome().contact) if href != "/signin")
    body = f"""<main id="top" class="signin ground-blue on-blue">
  <div class="wrap">
    {BACK}
    <a class="brand" href="/" aria-label="Equanta, home">{MARK}Equanta</a>
    <h1>Sign in</h1>
    <p class="signin__sub">For early-access members. New here? <a class="link" href="{EARLY_ACCESS}">Request early access</a>.</p>
    <div class="win signin__card">
      <form method="post" action="/signin">
        {token}
        {alert}
        <div class="field"><label for="si-email">Email</label><input class="txt" id="si-email" name="email" type="email" autocomplete="username"{value} required></div>
        <div class="field"><label for="si-password">Password</label><input class="txt" id="si-password" name="password" type="password" autocomplete="current-password"{focus} required>
          <button class="pw__toggle" type="button" aria-pressed="false" aria-controls="si-password">Show password</button></div>
        <div class="check"><input id="si-keep" name="keep" type="checkbox" value="1" checked><label for="si-keep">Keep me signed in on this computer</label></div>
        <input type="hidden" name="keep" value="0">
        <button class="btn" type="submit" data-busy="Signing in…"{hold}>Sign in</button>
        {google_button}
      </form>
    </div>
    <nav class="signin__links" aria-label="Footer">{links}</nav>
    <div class="signin__legal">
      <p class="big">{STATEMENT}</p>
      <p class="small">{e(DISCLAIMER)}</p>
    </div>
  </div>
</main>"""
    return bare("Sign in", body, nonce=nonce, csrf=csrf)
