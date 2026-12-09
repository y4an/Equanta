"""One WSGI entry for the hosted version: /api/... goes to the JSON API, the rest to the pages."""

from collections.abc import Callable

from ..config import Config
from ..store import Store
from .api import make_app as make_api
from .auth import Auth
from .keys import KeyStore
from .site import make_site
from .counters import MemoryCounterStore, SiteCounters
from .digest_run import DIGEST_PATH, DigestRunner, make_digest_app
from .mail import Mailer, ResendMailer
from .usage import Usage


def route(api_app, site_app, digest_app=None):
    """Send /api and /api/... to the API and everything else to the site. The weekly-email run is the one
    /api path that is not the API's: it has no personal key, only the scheduler's secret."""

    def app(environ, start_response):
        path = environ.get("PATH_INFO", "")
        if digest_app is not None and path == DIGEST_PATH:
            return digest_app(environ, start_response)
        if path == "/api" or path.startswith("/api/"):
            return api_app(environ, start_response)
        return site_app(environ, start_response)

    return app


def make_server_app(cfg: Config, stores: Callable[[str], Store], auth: Auth, keys: KeyStore, usage: Usage,
                    reader_client, counters: SiteCounters | None = None, *, mailer: Mailer | None = None,
                    cron_secret: str = "", **site_options):
    """The whole hosted app. site_options go to make_site (secret=, secure_cookies=, ...).
    reader_client None means the site has no field reader: screening on the site is off.
    `mailer` sends the weekly email (none: the run says "not configured"); `cron_secret` is what the
    scheduler must send to start a run (none: every call to the run gets 401)."""
    # one counters object for both halves, so the API's screens and the pages' counts land together
    counters = counters or SiteCounters(MemoryCounterStore(), cfg.usage.keep_months)
    site = make_site(cfg, stores, auth, keys, usage=usage, screening=reader_client is not None,
                     counters=counters, **site_options)
    # the weekly email run uses the site's own switch store, allow-list check and sign-in address lookup
    runner = DigestRunner(
        cfg, site.digest_store,
        mailer if mailer is not None else ResendMailer(None, cfg.digest.api_url, cfg.digest.send_timeout_seconds,
                                                       cfg.digest.idempotency_max_chars),
        stores, allows=site.gate.allows, email_for=getattr(site.account_remover, "email_for", None),
        origin=site.public_origin, today=site.today)
    # the site is the API's guard: it knows the allow-list
    return route(make_api(cfg, stores, keys, usage, reader_client, counters=counters, guard=site), site,
                 make_digest_app(runner, cron_secret, counters))
