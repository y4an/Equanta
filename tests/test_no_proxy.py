"""Every opener the product builds ignores proxy settings in the environment."""

import urllib.request

import pytest

from equanta import remote
from equanta.web import supabase
from equanta.web.auth import SupabaseAuth
from equanta.web.supabase import _NoRedirect


def _proxy_handlers(opener):
    return [h for h in opener.handlers if isinstance(h, urllib.request.ProxyHandler)]


@pytest.fixture(autouse=True)
def proxy_env(monkeypatch):
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://proxy.invalid:3128")


def _auth_opener():
    auth = SupabaseAuth("https://x.supabase.co", "anon-key", timeout=5, max_response_bytes=1000)
    return auth._opener


@pytest.mark.parametrize("make", [supabase.make_opener, remote._default_opener, _auth_opener])
def test_opener_ignores_proxy_environment(make):
    opener = make()
    # an empty ProxyHandler registers nothing, so no proxy handler with proxies may be left
    assert all(h.proxies == {} for h in _proxy_handlers(opener))
    assert any(isinstance(h, _NoRedirect) or type(h).__name__ == "_NoRedirect" for h in opener.handlers)


def test_the_default_opener_would_pick_up_the_proxy():
    # control: without the empty ProxyHandler, urllib reads the environment
    plain = urllib.request.build_opener(_NoRedirect)
    assert any(h.proxies for h in _proxy_handlers(plain))


def test_the_shared_rest_opener_has_no_proxies():
    assert all(h.proxies == {} for h in _proxy_handlers(supabase._OPENER))
