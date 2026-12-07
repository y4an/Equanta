"""Real-website basics: link previews, canonical links, robots.txt, sitemap.xml, icons and the manifest.

The pages here are the real ones (not the fake renderers other site tests use)."""

import json
import re
import struct
import xml.etree.ElementTree as ET
from dataclasses import replace
from pathlib import Path

import pytest

from conftest import DEFAULT, ROOT, SPEC
from equanta.config import ConfigError, load_config, parse_config
from equanta.web.assets import asset_url
from equanta.web.site import _RealViews
from equanta.web.views import seo
from test_vercel_entry import ignored
from test_web_site import Env

STATIC = ROOT / "src" / "equanta" / "web" / "static"
BASE = DEFAULT.site.base_url
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def png_size(data: bytes) -> tuple[int, int]:
    assert data[:8] == PNG_MAGIC
    return struct.unpack(">II", data[16:24])


def meta(doc: str, key: str, attr: str = "property") -> str:
    found = re.findall(rf'<meta {attr}="{re.escape(key)}" content="([^"]*)"', doc)
    assert len(found) == 1, (key, found)
    return found[0]


def link(doc: str, rel: str) -> list[str]:
    return re.findall(rf'<link rel="{re.escape(rel)}"[^>]*>', doc)


@pytest.fixture(scope="module")
def site():
    return Env(views=_RealViews())


@pytest.fixture(scope="module")
def home(site):
    r = site.browser().get("/")
    assert r.status == 200
    return r.body


@pytest.fixture(scope="module")
def priv(site):
    r = site.browser().get("/privacy")
    assert r.status == 200
    return r.body


# ---------------------------------------------------------------- config

def test_shipped_base_url_and_colours():
    s = load_config(ROOT / "config.toml").site
    assert s.base_url == "https://equanta.co"
    assert s.theme_color == "#0a0a0a" and s.background_color == "#0a0a0a"
    assert s.sitemap_paths == ("/", "/pricing", "/privacy", "/sample")
    assert SPEC.site.base_url == "https://equanta.example"  # the frozen spec has its own placeholder


@pytest.mark.parametrize("bad", ["", "http://equanta.co", "https://equanta.co/", "https://equanta.co/x", "equanta.co", 5, None])
def test_base_url_must_be_a_plain_https_origin(bad):
    data = _data()
    data["site"]["base_url"] = bad
    with pytest.raises(ConfigError, match="site.base_url"):
        parse_config(data)


@pytest.mark.parametrize("key", ["theme_color", "background_color"])
@pytest.mark.parametrize("bad", ["", "black", "#fff", "0a0a0a", "#0a0a0g", 5])
def test_colours_must_be_hex(key, bad):
    data = _data()
    data["site"][key] = bad
    with pytest.raises(ConfigError, match=f"site.{key}"):
        parse_config(data)


@pytest.mark.parametrize("bad", [[], "/", ["privacy"], ["/a b"], ["/<x>"], ["//x"], [5], ["/?q=1"]])
def test_sitemap_paths_must_be_plain_site_paths(bad):
    data = _data()
    data["site"]["sitemap_paths"] = bad
    with pytest.raises(ConfigError, match="site.sitemap_paths"):
        parse_config(data)


@pytest.mark.parametrize("bad", [["/.."], ["/a/../b"], ["/./x"], ["/", "/a/.."]])
def test_sitemap_paths_refuse_dot_segments(bad):
    data = _data()
    data["site"]["sitemap_paths"] = bad
    with pytest.raises(ConfigError, match=r"site.sitemap_paths must not contain"):
        parse_config(data)


@pytest.mark.parametrize("prefix", seo.DISALLOWED)
def test_sitemap_paths_refuse_anything_robots_disallows(prefix):
    data = _data()
    data["site"]["sitemap_paths"] = ["/", prefix.rstrip("/") + ("/x" if prefix.endswith("/") else "")]
    with pytest.raises(ConfigError, match="robots.txt disallows"):
        parse_config(data)


def test_the_shipped_sitemap_paths_pass_the_robots_check():
    data = _data()
    data["site"]["sitemap_paths"] = ["/", "/privacy", "/signin", "/terms"]  # /signin is crawlable
    assert parse_config(data).site.sitemap_paths == ("/", "/privacy", "/signin", "/terms")


@pytest.mark.parametrize("bad", [0, -1, 1.5, True, "60"])
def test_discovery_cache_must_be_a_positive_whole_number(bad):
    data = _data()
    data["site"]["discovery_cache_seconds"] = bad
    with pytest.raises(ConfigError, match="site.discovery_cache_seconds"):
        parse_config(data)


def _data():
    import tomllib
    with (ROOT / "config.toml").open("rb") as f:
        return tomllib.load(f)


def test_no_site_address_in_the_web_code():
    for path in (ROOT / "src" / "equanta" / "web").glob("**/*.py"):
        assert "equanta.co" not in path.read_text(), path.name


# ---------------------------------------------------------------- link previews and canonical

@pytest.mark.parametrize("which,path", [("home", "/"), ("priv", "/privacy")])
def test_preview_tags_are_absolute_and_complete(which, path, home, priv):
    doc = home if which == "home" else priv
    image = f"{BASE}{asset_url('mk-share-card.png')}"
    assert meta(doc, "og:image") == image and meta(doc, "twitter:image", "name") == image
    assert meta(doc, "og:url") == BASE + path
    assert meta(doc, "og:site_name") == "Equanta"
    assert meta(doc, "og:type") == "website"
    assert (meta(doc, "og:image:width"), meta(doc, "og:image:height")) == ("1200", "630")
    assert meta(doc, "og:image:alt") and meta(doc, "twitter:image:alt", "name")
    assert meta(doc, "twitter:card", "name") == "summary_large_image"
    assert meta(doc, "twitter:title", "name") == meta(doc, "og:title")
    assert meta(doc, "twitter:description", "name") == meta(doc, "og:description")
    assert link(doc, "canonical") == [f'<link rel="canonical" href="{BASE + path}">']


def test_no_relative_share_image_is_left(home, priv):
    for doc in (home, priv):
        assert 'content="/static/' not in doc
        assert doc.count("og:image\"") == 1 and doc.count("twitter:card") == 1


def test_each_public_page_has_its_own_title_and_description(home, priv):
    titles = [re.search(r"<title>([^<]+)</title>", d).group(1) for d in (home, priv)]
    descs = [meta(d, "description", "name") for d in (home, priv)]
    assert all(titles) and all(descs)
    assert len(set(titles)) == 2 and len(set(descs)) == 2
    for d in (home, priv):
        assert d.count("<title>") == 1 and d.count('name="description"') == 1


def test_signed_out_home_with_a_query_still_points_at_the_clean_address(site):
    doc = site.browser().get("/", query="requested=1").body
    assert link(doc, "canonical") == [f'<link rel="canonical" href="{BASE}/">']


def test_signed_in_and_signin_pages_have_no_canonical_and_stay_noindex(site):
    r = site.browser().get("/signin")
    assert 'rel="canonical"' not in r.body and "noindex" in r.body
    me = site.signed_in()
    r = me.get("/dashboard")
    assert r.status == 200 and 'rel="canonical"' not in r.body and "noindex" in r.body


def test_share_image_is_1200_by_630_and_served(site):
    r = site.browser().get("/static/mk-share-card.png")
    assert r.status == 200 and r.header("Content-Type") == "image/png"
    assert png_size(r.raw) == (seo.SHARE_WIDTH, seo.SHARE_HEIGHT) == (1200, 630)
    assert len(r.raw) < 300_000  # link scrapers skip big images


def test_decorate_does_nothing_to_a_page_without_a_head():
    page = "<html><body>x</body></html>"
    assert seo.decorate(page, BASE, "/") == page


def test_decorate_twice_gives_the_same_page(home):
    # the site puts the theme colour last, after the other tags
    assert seo.theme(seo.decorate(home, BASE, "/"), DEFAULT.site.theme_color) == home


# ---------------------------------------------------------------- icons and manifest

ICONS = {
    "/favicon.ico": ("image/x-icon", None),
    "/favicon-16x16.png": ("image/png", (16, 16)),
    "/favicon-32x32.png": ("image/png", (32, 32)),
    "/apple-touch-icon.png": ("image/png", (180, 180)),
    "/android-chrome-192x192.png": ("image/png", (192, 192)),
    "/android-chrome-512x512.png": ("image/png", (512, 512)),
}


@pytest.mark.parametrize("path", sorted(ICONS))
def test_icon_routes(site, path):
    ctype, size = ICONS[path]
    r = site.browser().get(path)
    assert r.status == 200 and r.header("Content-Type") == ctype
    assert r.header("Cache-Control") == f"public, max-age={DEFAULT.site.discovery_cache_seconds}"
    assert r.header("X-Content-Type-Options") == "nosniff"
    if size:
        assert png_size(r.raw) == size
    else:  # an .ico file: reserved 0, type 1, then the image count
        assert r.raw[:4] == b"\x00\x00\x01\x00" and struct.unpack("<H", r.raw[4:6])[0] >= 2


def test_icon_routes_take_get_and_head_only(site):
    b = site.browser()
    assert b.request("HEAD", "/favicon.ico").status == 200
    r = b.request("POST", "/favicon.ico")
    assert r.status in (403, 405)


def test_manifest(site):
    r = site.browser().get("/site.webmanifest")
    assert r.status == 200 and r.header("Content-Type") == "application/manifest+json"
    assert r.header("Cache-Control") == f"public, max-age={DEFAULT.site.discovery_cache_seconds}"
    m = json.loads(r.raw)
    assert m["name"] == "Equanta" and m["short_name"] == "Equanta"
    assert m["theme_color"] == DEFAULT.site.theme_color and m["background_color"] == DEFAULT.site.background_color
    assert m["start_url"] == "/" and m["display"] == "standalone"
    sizes = {i["sizes"]: i for i in m["icons"]}
    assert set(sizes) == {"192x192", "512x512"}
    for i in m["icons"]:
        assert i["type"] == "image/png" and site.browser().get(i["src"]).status == 200


def test_manifest_uses_the_configured_colours():
    cfg = replace(DEFAULT, site=replace(DEFAULT.site, theme_color="#112233", background_color="#445566"))
    env = Env(views=_RealViews(), cfg=cfg)
    m = json.loads(env.browser().get("/site.webmanifest").raw)
    assert (m["theme_color"], m["background_color"]) == ("#112233", "#445566")


def test_the_theme_colour_in_the_page_matches_the_manifest(home):
    assert meta(home, "theme-color", "name") == DEFAULT.site.theme_color


def test_the_theme_colour_comes_from_the_settings_on_every_page():
    cfg = replace(DEFAULT, site=replace(DEFAULT.site, theme_color="#112233"))
    env = Env(views=_RealViews(), cfg=cfg)
    me = env.signed_in()
    pages = [env.browser().get("/"), env.browser().get("/privacy"), env.browser().get("/signin"),
             env.browser().get("/nowhere"), me.get("/dashboard"), me.get("/portfolio"), me.get("/settings")]
    for r in pages:
        assert r.status in (200, 404), r.status
        assert meta(r.body, "theme-color", "name") == "#112233"
        assert "#0a0a0a" not in re.findall(r'<meta name="theme-color" content="([^"]*)"', r.body)


def test_no_view_hardcodes_the_theme_colour():
    for name in ("layout.py", "marketing.py", "privacy.py", "signin.py"):
        assert 'name="theme-color"' not in (ROOT / "src/equanta/web/views" / name).read_text(), name


def test_theme_leaves_a_page_without_a_head_alone():
    assert seo.theme("<p>x</p>", "#112233") == "<p>x</p>"
    assert seo.theme("<head></head>", "#112233").count("theme-color") == 1


EXPECTED_LINKS = [
    '<link rel="icon" href="/favicon.ico" sizes="48x48">',
    f'<link rel="icon" href="{asset_url("favicon.svg")}" type="image/svg+xml">',
    '<link rel="icon" href="/favicon-32x32.png" type="image/png" sizes="32x32">',
    '<link rel="icon" href="/favicon-16x16.png" type="image/png" sizes="16x16">',
    '<link rel="apple-touch-icon" href="/apple-touch-icon.png" sizes="180x180">',
    '<link rel="manifest" href="/site.webmanifest">',
]


@pytest.mark.parametrize("path", ["/", "/privacy", "/signin", "/nowhere", "/portfolio"])
def test_every_page_has_the_icon_links(site, path):
    b = site.signed_in() if path == "/portfolio" else site.browser()
    doc = b.get(path).body
    head = doc.split("</head>")[0]
    for tag in EXPECTED_LINKS:
        assert head.count(tag) == 1, (path, tag)


def test_icon_links_point_at_served_files(site, home):
    for href in re.findall(r'<link rel="(?:icon|apple-touch-icon|manifest)" href="([^"]+)"', home):
        path, _, query = href.partition("?")
        assert site.browser().get(path, query=query).status == 200, href


def test_manifest_is_allowed_by_the_csp(site):
    # default-src is 'none', so a manifest needs its own allowance
    assert "manifest-src 'self'" in site.browser().get("/").csp


# ---------------------------------------------------------------- robots.txt and sitemap.xml

def test_robots(site):
    r = site.browser().get("/robots.txt")
    assert r.status == 200 and r.header("Content-Type") == "text/plain; charset=utf-8"
    assert r.header("Cache-Control") == f"public, max-age={DEFAULT.site.discovery_cache_seconds}"
    lines = r.body.splitlines()
    assert "User-agent: *" in lines
    assert f"Sitemap: {BASE}/sitemap.xml" in lines
    disallowed = {ln.split(": ", 1)[1] for ln in lines if ln.startswith("Disallow: ")}
    for path in ("/api/", "/portfolio", "/listing/", "/settings", "/connect/", "/export", "/signout", "/unsubscribe/"):
        assert path in disallowed, path
    # no rule may cover a public page or file (a rule blocks every address that starts with it);
    # /signin stays crawlable so its noindex is seen, and only /signin/ (the Google start) is blocked
    for path in ("/", "/privacy", "/signin", "/static/mk-share-card.png", "/static/mk-site.css", "/sitemap.xml",
                 "/robots.txt", "/favicon.ico", "/site.webmanifest"):
        assert not any(path.startswith(d) for d in disallowed), path
    assert "/signin/" in disallowed
    assert "Disallow: /" not in lines


def test_every_session_route_is_disallowed_in_robots(site):
    body = site.browser().get("/robots.txt").body
    disallowed = [ln.split(": ", 1)[1] for ln in body.splitlines() if ln.startswith("Disallow: ")]
    for pattern, _handlers, needs_session in site.app.routes:
        if not needs_session:
            continue
        # a concrete address that the route matches
        sample = pattern.pattern.replace("([0-9]{1,18})", "1").replace("([0-9a-f]{16})", "0" * 16).replace("\\.", ".")
        assert pattern.fullmatch(sample), sample
        assert any(sample.startswith(d) for d in disallowed), sample


def test_sitemap(site):
    r = site.browser().get("/sitemap.xml")
    assert r.status == 200 and r.header("Content-Type") == "application/xml; charset=utf-8"
    assert r.header("Cache-Control") == f"public, max-age={DEFAULT.site.discovery_cache_seconds}"
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    root = ET.fromstring(r.raw)
    urls = [u.text for u in root.findall("s:url/s:loc", ns)]
    assert urls == [BASE + p for p in ("/", "/pricing", "/privacy", "/sample")]
    assert r.raw.startswith(b'<?xml version="1.0" encoding="UTF-8"?>')


def test_every_sitemap_page_exists_and_names_itself_canonical(site):
    urls = [u.text for u in ET.fromstring(site.browser().get("/sitemap.xml").raw)
            .findall("{http://www.sitemaps.org/schemas/sitemap/0.9}url/{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
    for url in urls:
        path = url[len(BASE):]
        doc = site.browser().get(path).body
        assert f'<link rel="canonical" href="{url}">' in doc


def test_sitemap_follows_the_configured_base_and_paths():
    cfg = replace(DEFAULT, site=replace(DEFAULT.site, base_url="https://a.example", sitemap_paths=("/", "/privacy", "/terms")))
    env = Env(views=_RealViews(), cfg=cfg)
    body = env.browser().get("/sitemap.xml").body
    assert "<loc>https://a.example/terms</loc>" in body
    assert "equanta.co" not in body
    assert "Sitemap: https://a.example/sitemap.xml" in env.browser().get("/robots.txt").body


def test_discovery_files_take_get_and_head_only(site):
    b = site.browser()
    for path in ("/robots.txt", "/sitemap.xml", "/site.webmanifest"):
        assert b.request("HEAD", path).status == 200
        assert b.request("POST", path).status in (403, 405)


def test_discovery_files_need_no_sign_in_and_set_no_cookie(site):
    for path in ("/robots.txt", "/sitemap.xml", "/site.webmanifest", "/favicon.ico"):
        r = site.browser().get(path)
        assert r.status == 200 and not r.set_cookies, path


# ---------------------------------------------------------------- reachable on the host

def test_every_served_file_exists_in_the_static_folder():
    assert set(seo.ICON_FILES) == set(ICONS)
    for name, _ctype in seo.ICON_FILES.values():
        assert (STATIC / "icons" / name).is_file(), name
    assert (STATIC / seo.SHARE_FILE).is_file()


def test_vercelignore_keeps_the_new_files():
    lines = [ln.strip() for ln in (ROOT / ".vercelignore").read_text().splitlines()
             if ln.strip() and not ln.startswith("#")]
    found = [p.relative_to(ROOT).as_posix() for p in STATIC.glob("icons/*")] + ["src/equanta/web/static/mk-share-card.png"]
    assert len(found) == 7
    assert [f for f in found if ignored(f, lines)] == []


@pytest.mark.parametrize("path,ctype", [("/robots.txt", "text/plain"), ("/sitemap.xml", "application/xml"),
                                        ("/favicon.ico", "image/x-icon"), ("/site.webmanifest", "application/manifest+json"),
                                        ("/apple-touch-icon.png", "image/png")])
def test_the_vercel_entry_serves_the_files(tmp_path, path, ctype):
    # the real root app.py, built from settings, in a fresh process with another working folder
    import subprocess
    import sys
    from test_vercel_entry import GOOD_ENV
    code = (
        "import importlib.util, io, sys\n"
        "spec = importlib.util.spec_from_file_location('entry', sys.argv[1])\n"
        "mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)\n"
        "seen = {}\n"
        "environ = {'REQUEST_METHOD': 'GET', 'PATH_INFO': sys.argv[2], 'QUERY_STRING': '', 'SERVER_NAME': 'x.example',\n"
        "  'SERVER_PORT': '443', 'HTTP_HOST': 'x.example', 'wsgi.url_scheme': 'https', 'REMOTE_ADDR': '203.0.113.5',\n"
        "  'wsgi.input': io.BytesIO(b''), 'CONTENT_LENGTH': '0'}\n"
        "body = b''.join(mod.app(environ, lambda s, h: seen.update(s=s, h=dict(h))))\n"
        "print(seen['s'].split()[0], seen['h']['Content-Type'], len(body))\n"
    )
    env = {k: v for k, v in GOOD_ENV.items() if k != "ANTHROPIC_API_KEY"}
    proc = subprocess.run([sys.executable, "-c", code, str(ROOT / "app.py"), path], cwd=tmp_path, env=env,
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    status, rest = proc.stdout.split(None, 1)
    got, _, size = rest.strip().rpartition(" ")
    assert status == "200" and got.startswith(ctype) and int(size) > 50, proc.stdout
