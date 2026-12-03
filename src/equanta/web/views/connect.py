"""Connect this Mac: the question page and the handoff page.

Pure functions. `port` and `state` arrive already checked by the server; they
are escaped here as well. The handoff page holds the new key in one hidden
input, and nowhere else.
"""

from ...report import DISCLAIMER
from .common import e
from .layout import MARK, STATEMENT, back_link, bare, home_path


def _legal() -> str:
    return f"""<div class="signin__legal">
      <p class="big">{STATEMENT}</p>
      <p class="small">{e(DISCLAIMER)}</p>
    </div>"""


def ask(*, port: int, state: str, label: str, account: str, csrf: str, nonce: str, confirm_seconds: int) -> str:
    """"Connect this Mac to Equanta?" Approve opens a step whose final button wakes after
    `confirm_seconds` (app.js), like Remove, so a double click cannot approve by accident."""
    token = f'<input type="hidden" name="csrf" value="{e(csrf)}">'
    body = f"""<main id="top" class="signin ground-blue on-blue">
  <div class="wrap">
    {back_link()}
    <a class="brand" href="{home_path()}" aria-label="Equanta">{MARK}Equanta</a>
    <h1>Connect this Mac to Equanta?</h1>
    <div class="win signin__card">
      <p>You are signed in as {e(account)}. Approving makes a key named <strong>{e(label)}</strong> and hands it to
      Equanta running on this Mac, which then uses your online portfolio. Only do this if you just ran
      <code>equanta login</code> yourself. You can revoke the key in Settings at any time.</p>
      <div class="btn-row"><button class="btn" type="button" data-confirm="ap">Approve</button><a class="btn btn--line" href="{home_path()}">Cancel</a></div>
    </div>
    <form class="win confirm" id="ap" data-confirm-seconds="{int(confirm_seconds)}" method="post" action="/connect/mac">
      {token}
      <input type="hidden" name="port" value="{port}">
      <input type="hidden" name="state" value="{e(state)}">
      <p><strong>Connect this Mac?</strong> This makes the key and sends it to this Mac.</p>
      <div class="btn-row"><button class="btn" type="submit" data-yes>Yes, connect this Mac</button><button class="btn btn--line" type="button" data-no>Not now</button></div>
    </form>
    {_legal()}
  </div>
</main>"""
    return bare("Connect this Mac", body, nonce=nonce, csrf=csrf)


def handoff(*, port: int, state: str, key: str, label: str, csrf: str, nonce: str) -> str:
    """The page that posts the key to the listener on this Mac. app.js submits it;
    the button is the fallback. No csrf value goes in the form: the Mac never sees it."""
    body = f"""<main id="top" class="signin ground-blue on-blue">
  <div class="wrap">
    {back_link()}
    <a class="brand" href="{home_path()}" aria-label="Equanta">{MARK}Equanta</a>
    <h1>Finishing the connection.</h1>
    <div class="win signin__card">
      <p>Sending the key to Equanta on this Mac. If nothing happens in a moment, press the button.</p>
      <form method="post" action="http://127.0.0.1:{port}/callback" data-autosubmit>
        <input type="hidden" name="key" value="{e(key)}">
        <input type="hidden" name="state" value="{e(state)}">
        <button class="btn" type="submit">Finish connecting</button>
      </form>
      <p class="small muted">If this didn't finish, revoke the {e(label)} key in Settings.</p>
    </div>
    {_legal()}
  </div>
</main>"""
    return bare("Connect this Mac", body, nonce=nonce, csrf=csrf)
