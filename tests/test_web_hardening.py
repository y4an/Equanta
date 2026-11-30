"""Small-screen fixes, extra security headers and the email-with-a-space message."""

import re
import tomllib
from dataclasses import replace

import pytest

import equanta.web.site as site_mod
from conftest import DEFAULT, ROOT
from equanta.config import ConfigError, parse_config
from equanta.web.counters import KINDS, Summary
from equanta.web.site import _RealViews
from equanta.web.views import usage as usage_view
from test_web_site import Env

STATIC = ROOT / "src" / "equanta" / "web" / "static"
CSS = (STATIC / "style.css").read_text()
JS = (STATIC / "mk-site.js").read_text()


def _data():
    with (ROOT / "config.toml").open("rb") as f:
        return tomllib.load(f)


# ---------------------------------------------------------------- headers

def test_header_settings_are_in_config():
    s = DEFAULT.site
    assert s.hsts_max_age_seconds > 0
    assert {"camera", "microphone", "geolocation", "payment", "usb"} <= set(s.permissions_denied)


@pytest.mark.parametrize("bad", [0, -1, 1.5, True, "60"])
def test_hsts_max_age_must_be_a_positive_whole_number(bad):
    data = _data()
    data["site"]["hsts_max_age_seconds"] = bad
    with pytest.raises(ConfigError, match="site.hsts_max_age_seconds"):
        parse_config(data)


@pytest.mark.parametrize("bad", [[], "camera", [""], ["Camera"], ["camera()"], ["a b"], [1], ["camera", "camera"]])
def test_permissions_denied_must_be_feature_names(bad):
    data = _data()
    data["site"]["permissions_denied"] = bad
    with pytest.raises(ConfigError, match="site.permissions_denied"):
        parse_config(data)


def test_feature_names_may_hold_digits():
    data = _data()
    data["site"]["permissions_denied"] = ["camera", "ch-ua-model2", "web-share"]
    assert parse_config(data).site.permissions_denied == ("camera", "ch-ua-model2", "web-share")


def test_every_reply_has_the_extra_security_headers():
    b = Env(views=_RealViews()).browser()
    s = DEFAULT.site
    for r in (b.get("/"), b.get("/privacy"), b.get("/signin"), b.get("/no-such-page"), b.get("/portfolio"),
              b.get("/static/style.css"), b.get("/robots.txt")):
        assert r.header("Strict-Transport-Security") == f"max-age={s.hsts_max_age_seconds}; includeSubDomains"
        pp = r.header("Permissions-Policy")
        for feat in s.permissions_denied:
            assert f"{feat}=()" in pp
        assert "camera=()" in pp and "microphone=()" in pp and "geolocation=()" in pp
        assert r.header("Cross-Origin-Opener-Policy") == "same-origin"


def test_header_values_follow_config():
    cfg = replace(DEFAULT, site=replace(DEFAULT.site, hsts_max_age_seconds=123, permissions_denied=("camera", "usb")))
    r = Env(views=_RealViews(), cfg=cfg).browser().get("/privacy")
    assert r.header("Strict-Transport-Security") == "max-age=123; includeSubDomains"
    assert r.header("Permissions-Policy") == "camera=(), usb=()"


# ---------------------------------------------------------------- usage table

def test_the_usage_tables_scroll_by_keyboard():
    zero = {k: 0 for k in KINDS}
    s = Summary(this_month=zero, last_month=zero, this_label="Nov", last_label="Oct",
                days=[("2026-11-30", {k: 1 for k in KINDS})])
    doc = usage_view.render(s, DEFAULT, nonce="n", csrf="c", account="a@b.co")
    wraps = [w for w in doc.split("<div") if w.lstrip().startswith('class="tblwrap"')]
    assert len(wraps) == 2
    for w in wraps:
        head = w.split(">", 1)[0]
        assert 'tabindex="0"' in head and 'role="region"' in head and 'aria-label="' in head
    labels = [w.split('aria-label="', 1)[1].split('"', 1)[0] for w in wraps]
    assert len(set(labels)) == 2  # each region has its own name


def test_a_scroll_region_shows_focus():
    assert ".tblwrap:focus-visible" in CSS


# ---------------------------------------------------------------- portfolio at phone width

def test_portfolio_rows_stack_on_small_screens():
    phone = CSS.split("@media (max-width: 639px) {")
    rules = [p.split("\n", 1)[0] for p in phone if ".row {" in p.split("\n", 1)[0]]
    assert rules, "no phone-width rule for .row"
    assert "c-verdict" in rules[0] and "grid-template-areas" in rules[0]


# ---------------------------------------------------------------- email with a space

def test_the_form_says_so_when_the_address_has_a_space():
    assert "Enter an email address without spaces" in JS


def test_the_server_says_so_when_the_address_has_a_space():
    assert site_mod.EMAIL_SPACES == "Enter an email address without spaces."
