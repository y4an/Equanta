"""Which address counts as the visitor: the connection's own, or one a trusted proxy reported."""

import tomllib
from types import SimpleNamespace

import pytest

from conftest import DEFAULT, ROOT
from equanta.config import ConfigError, parse_config
from test_web_site import Env


def _address(env, xff="1.2.3.4", remote="10.0.0.1"):
    req = SimpleNamespace(environ={"REMOTE_ADDR": remote, "HTTP_X_FORWARDED_FOR": xff})
    return env.app._client_address(req)


def test_vercel_trusts_one_hop(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    assert _address(Env()) == "1.2.3.4"


def test_vercel_uses_the_last_entry_so_a_faked_first_one_is_ignored(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    assert _address(Env(), xff="6.6.6.6, 1.2.3.4") == "1.2.3.4"


@pytest.mark.parametrize("value", [None, "", "0", "true"])
def test_off_vercel_the_header_is_ignored(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("VERCEL", raising=False)
    else:
        monkeypatch.setenv("VERCEL", value)
    assert _address(Env()) == "10.0.0.1"


def test_vercel_setting_is_in_config_and_checked():
    assert DEFAULT.site.trusted_proxy_hops == 0 and DEFAULT.site.trusted_proxy_hops_vercel == 1
    with (ROOT / "config.toml").open("rb") as f:
        data = tomllib.load(f)
    for bad in (-1, "1", True, 1.5, None):
        data["site"]["trusted_proxy_hops_vercel"] = bad
        with pytest.raises(ConfigError, match="site.trusted_proxy_hops_vercel"):
            parse_config(data)
