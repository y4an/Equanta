"""Versioned static addresses: a link carries ?v=<hash>, and only that exact address is cached for a year."""

import hashlib
import re

import pytest

from conftest import DEFAULT, ROOT
import equanta.web.site as site_mod
from equanta.web import assets
from equanta.web.assets import asset_url, file_hash, plain_url
from equanta.web.site import _RealViews
from test_web_site import Env

STATIC = ROOT / "src" / "equanta" / "web" / "static"
LONG = f"public, max-age={DEFAULT.site.static_immutable_seconds}, immutable"
SHORT = f"public, max-age={DEFAULT.site.static_cache_seconds}"
BARE = {"mk-moment-lib.js"}  # imported by its bare name inside mk-moments.js, so its preload must match


@pytest.fixture(scope="module")
def site():
    return Env(views=_RealViews())


def fetch(browser, url):
    path, _, query = url.partition("?")
    return browser.get(path, query=query)


# --- the helper ---

def test_asset_url_carries_the_start_of_the_files_sha256():
    want = hashlib.sha256((STATIC / "style.css").read_bytes()).hexdigest()[:assets.HASH_CHARS]
    assert asset_url("style.css") == f"/static/style.css?v={want}"
    assert re.fullmatch(r"/static/style\.css\?v=[0-9a-f]{10}", asset_url("style.css"))


def test_the_hash_is_worked_out_once(monkeypatch):
    assets.forget()
    calls = []
    real = assets.read
    monkeypatch.setattr(assets, "read", lambda n: calls.append(n) or real(n))
    assert asset_url("app.js") == asset_url("app.js")
    assert calls == ["app.js"]
    assets.forget()


def test_a_changed_file_gets_a_new_address(monkeypatch):
    assets.forget()
    monkeypatch.setattr(assets, "read", lambda n: b"one")
    first = asset_url("x.css")
    assets.forget()
    monkeypatch.setattr(assets, "read", lambda n: b"two")
    assert asset_url("x.css") != first
    assets.forget()


def test_a_missing_file_has_no_address():
    with pytest.raises(OSError):
        asset_url("mk-not-there.css")


def test_plain_url_has_no_version():
    assert plain_url("mk-moment-lib.js") == "/static/mk-moment-lib.js"


# --- the cache header ---

@pytest.mark.parametrize("name", ["style.css", "app.js", "favicon.svg", "mk-site.css", "mk-site.js", "mk-usermenu.js"])
def test_the_current_version_is_kept_a_year(site, name):
    r = fetch(site.browser(), asset_url(name))
    assert r.status == 200 and r.header("Cache-Control") == LONG
    assert r.raw == (STATIC / name).read_bytes()
    assert r.header("X-Content-Type-Options") == "nosniff"


@pytest.mark.parametrize("query", ["", "v=", "v=0000000000", "v=" + "a" * 64, "x=1", "v=1&v=2"])
def test_a_missing_or_old_version_still_answers_but_is_kept_briefly(site, query):
    r = site.browser().get("/static/style.css", query=query)
    assert r.status == 200 and r.header("Cache-Control") == SHORT
    assert r.raw == (STATIC / "style.css").read_bytes()


def test_an_edited_file_under_its_old_version_is_kept_briefly(site, monkeypatch):
    # the file changes while the server runs and the kept hash is not refreshed (the local preview)
    old = asset_url("style.css").split("?v=")[1]
    new = b"body { color: red }"
    monkeypatch.setattr(site_mod, "_static_bytes", lambda name: new)
    r = site.browser().get("/static/style.css", query=f"v={old}")
    assert r.status == 200 and r.raw == new and r.header("Cache-Control") == SHORT
    fresh = site.browser().get("/static/style.css", query=f"v={assets.digest(new)}")
    assert fresh.header("Cache-Control") == LONG


def test_one_files_version_does_not_unlock_another(site):
    v = file_hash("style.css")
    r = site.browser().get("/static/app.js", query=f"v={v}")
    assert r.status == 200 and r.header("Cache-Control") == SHORT


def test_the_version_does_not_make_a_refused_name_servable(site):
    v = file_hash("style.css")
    assert site.browser().get("/static/__init__.py", query=f"v={v}").status == 404
    assert site.browser().get("/static/mk-nothing.css", query=f"v={v}").status == 404


def test_the_csp_is_the_same_with_a_version(site):
    plain = site.browser().get("/static/style.css")
    versioned = fetch(site.browser(), asset_url("style.css"))
    def bare(csp):
        return re.sub(r"'nonce-[^']*'", "'nonce'", csp)  # each reply has its own nonce

    assert bare(plain.csp) == bare(versioned.csp) and "default-src 'none'" in versioned.csp


# --- every page's static links ---

def static_links(doc):
    return re.findall(r'\b(?:href|src|content)="((?:https://[^/"]+)?/static/[^"]*)"', doc)


def pages(site):
    out = {p: site.browser().get(p).body for p in ("/", "/pricing", "/privacy", "/signin", "/nowhere", "/sample")}
    me = site.signed_in()
    out.update({f"{p} (signed in)": me.get(p).body for p in ("/", "/portfolio", "/settings", "/nowhere")})
    return out


def test_every_page_links_static_files_with_a_version(site):
    seen = 0
    for path, doc in pages(site).items():
        for url in static_links(doc):
            name = url.split("/static/", 1)[1].split("?", 1)[0]
            seen += 1
            if name in BARE:
                assert "?" not in url, (path, url)
                continue
            assert url.endswith(f"?v={file_hash(name)}"), (path, url)
    assert seen > 20


def test_every_versioned_link_gets_the_long_cache(site):
    done = set()
    for doc in pages(site).values():
        for url in static_links(doc):
            if "?" in url and url not in done and url.startswith("/"):
                done.add(url)
                r = fetch(site.browser(), url)
                assert r.status == 200 and r.header("Cache-Control") == LONG, url
    assert len(done) >= 8


def test_the_share_image_address_is_absolute_and_versioned(site):
    doc = site.browser().get("/").body
    image = re.search(r'property="og:image" content="([^"]+)"', doc).group(1)
    assert image == DEFAULT.site.base_url + asset_url("mk-share-card.png")


def test_the_page_and_its_preload_name_the_same_script(site):
    doc = site.browser().get("/").body
    url = asset_url("mk-moments.js")
    assert f'<link rel="modulepreload" href="{url}"' in doc and f'<script type="module" src="{url}"' in doc


def test_no_page_code_writes_a_static_link_by_hand():
    # the one place that spells the address is the helper module and the route
    for path in (ROOT / "src" / "equanta" / "web").rglob("*.py"):
        if path.name in ("assets.py",):
            continue
        for n, line in enumerate(path.read_text().splitlines(), 1):
            if '"/static/' in line or "'/static/" in line:
                assert "re.compile" in line, (path.name, n, line)
