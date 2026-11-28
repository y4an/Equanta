"""The Sign-in page: no nav, an existing account only (no sign-up link)."""

from ...report import DISCLAIMER
from .common import e
from .layout import MARK, STATEMENT, bare


def render(*, error: str = "", google: bool = True, csrf: str, nonce: str) -> str:
    token = f'<input type="hidden" name="csrf" value="{e(csrf)}">'
    alert = f'<div class="signin__error" role="alert">{e(error)}</div>' if error else ""
    google_form = (
        f'<form method="post" action="/signin/google">{token}'
        '<button class="btn btn--line signin__google" type="submit">Continue with Google</button></form>'
        '<p class="signin__or" aria-hidden="true">or</p>'
        if google else ""
    )
    body = f"""<main id="top" class="signin ground-blue on-blue">
  <div class="wrap">
    <a class="brand" href="/signin" aria-label="Equanta">{MARK}Equanta</a>
    <h1>Sign in</h1>
    <div class="win signin__card">
      {google_form}
      <form method="post" action="/signin">
        {token}
        {alert}
        <div class="field"><label for="si-email">Email</label><input class="txt" id="si-email" name="email" type="email" autocomplete="username" required></div>
        <div class="field"><label for="si-password">Password</label><input class="txt" id="si-password" name="password" type="password" autocomplete="current-password" required></div>
        <button class="btn" type="submit">Sign in</button>
      </form>
    </div>
    <div class="signin__legal">
      <p class="big">{STATEMENT}</p>
      <p class="small">{e(DISCLAIMER)}</p>
    </div>
  </div>
</main>"""
    return bare("Sign in", body, nonce=nonce, csrf=csrf)
