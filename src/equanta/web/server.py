"""One WSGI entry for the hosted version: /api/... goes to the JSON API, the rest to the pages."""

from collections.abc import Callable

from ..config import Config
from ..store import Store
from .api import make_app as make_api
from .auth import Auth
from .keys import KeyStore
from .site import make_site
from .counters import MemoryCounterStore, SiteCounters
from .usage import Usage


def route(api_app, site_app):
    """Send /api and /api/... to the API and everything else to the site."""

    def app(environ, start_response):
        path = environ.get("PATH_INFO", "")
        if path == "/api" or path.startswith("/api/"):
            return api_app(environ, start_response)
        return site_app(environ, start_response)

    return app


def make_server_app(cfg: Config, stores: Callable[[str], Store], auth: Auth, keys: KeyStore, usage: Usage,
                    reader_client, counters: SiteCounters | None = None, **site_options):
    """The whole hosted app. site_options go to make_site (secret=, secure_cookies=, ...).
    reader_client None means the site has no field reader: screening on the site is off."""
    # one counters object for both halves, so the API's screens and the pages' counts land together
    counters = counters or SiteCounters(MemoryCounterStore(), cfg.usage.keep_months)
    site = make_site(cfg, stores, auth, keys, usage=usage, screening=reader_client is not None,
                     counters=counters, **site_options)
    # the site is the API's guard: it knows the allow-list
    return route(make_api(cfg, stores, keys, usage, reader_client, counters=counters, guard=site), site)
