"""The live assembly: settings come only from the environment, and no value is ever echoed."""

import io
import socket
import threading

import pytest

from conftest import DEFAULT
from equanta.web import live
from equanta.web.live import FIXED_REPLY, LiveApp, LiveConfigError, build_live_app

SECRETS = {
    "SUPABASE_SERVICE_ROLE_KEY": "service-ROLE-secret-value-111",
    "SUPABASE_ANON_KEY": "anon-secret-value-222",
    "ANTHROPIC_API_KEY": "sk-ant-secret-value-333",
    "EQUANTA_SECRET": "ab" * 32,
}
GOOD = {
    "SUPABASE_URL": "https://project-ref.supabase.co",
    "EQUANTA_PUBLIC_ORIGIN": "https://equanta.example",
    "EQUANTA_ALLOWED_USERS": "Owner@Example.com, second@example.com",
    "EQUANTA_OWNER_EMAILS": "OWNER@example.com",
    **SECRETS,
}
NAMES = sorted(GOOD)
OPTIONAL = {"ANTHROPIC_API_KEY"}  # the site works without it (screening on the site is then off)
REQUIRED = [n for n in NAMES if n not in OPTIONAL]


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    # building the app and serving the public page must not touch the network
    def refuse(*a, **k):
        raise AssertionError("network used")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


def call(app, path="/", method="GET", host="equanta.example"):
    seen = {}

    def start(status, headers):
        seen["status"], seen["headers"] = status, dict(headers)

    environ = {
        "REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": "", "SERVER_NAME": host,
        "SERVER_PORT": "443", "HTTP_HOST": host, "wsgi.url_scheme": "https", "REMOTE_ADDR": "203.0.113.5",
        "wsgi.input": io.BytesIO(b""), "CONTENT_LENGTH": "0",
    }
    body = b"".join(app(environ, start))
    return seen["status"], seen["headers"], body.decode("utf-8")


def problem_names(env):
    with pytest.raises(LiveConfigError) as info:
        build_live_app(env, DEFAULT, "")
    return info.value


# --- a good environment ---

def test_a_good_environment_builds_an_app_that_shows_the_public_page():
    app = build_live_app(GOOD, DEFAULT, "")
    status, headers, body = call(app)
    assert status.startswith("200") and "Equanta" in body
    assert headers["Cache-Control"] == "private, no-store"  # the front page depends on the cookie


def test_the_app_is_live_so_its_cookies_are_secure():
    app = build_live_app(GOOD, DEFAULT, "")
    cookies = []
    environ = {"REQUEST_METHOD": "GET", "PATH_INFO": "/", "QUERY_STRING": "", "HTTP_HOST": "equanta.example",
               "SERVER_NAME": "equanta.example", "SERVER_PORT": "443", "wsgi.url_scheme": "https",
               "wsgi.input": io.BytesIO(b""), "REMOTE_ADDR": "203.0.113.5"}
    app(environ, lambda s, h: cookies.extend(v for k, v in h if k == "Set-Cookie"))
    assert cookies and all("Secure" in c for c in cookies)


def test_the_public_address_is_the_one_from_the_environment():
    app = build_live_app(GOOD, DEFAULT, "")
    status, _, _ = call(app, host="other.example")  # a wrong Host header still gets the page, not an error
    assert status.startswith("200")


def test_only_the_given_mapping_is_read(monkeypatch):
    for name in GOOD:
        monkeypatch.setenv(name, "from-os-environ")
    build_live_app(GOOD, DEFAULT, "")  # os.environ holds junk; the mapping given is what counts


# --- every missing variable is named ---

@pytest.mark.parametrize("name", REQUIRED)
def test_a_missing_variable_is_named(name):
    env = {k: v for k, v in GOOD.items() if k != name}
    err = problem_names(env)
    assert err.names == [name]
    assert name in str(err)


def test_every_problem_is_named_at_once():
    err = problem_names({})
    assert err.names == REQUIRED
    assert all(n in str(err) for n in REQUIRED)


@pytest.mark.parametrize("name", REQUIRED)
def test_a_blank_variable_counts_as_missing(name):
    err = problem_names({**GOOD, name: "   "})
    assert err.names == [name]


# --- the Anthropic key is optional: no key means screening on the site is off ---

def _never_built(monkeypatch):
    def refuse(**kw):
        raise AssertionError("an Anthropic client was built")
    monkeypatch.setattr(live.anthropic, "Anthropic", refuse)


@pytest.mark.parametrize("env", [
    {k: v for k, v in GOOD.items() if k != "ANTHROPIC_API_KEY"},
    {**GOOD, "ANTHROPIC_API_KEY": ""},
    {**GOOD, "ANTHROPIC_API_KEY": "   "},
], ids=["absent", "empty", "blank"])
def test_the_site_builds_without_an_anthropic_key_and_builds_no_client(monkeypatch, env):
    _never_built(monkeypatch)
    app = build_live_app(env, DEFAULT, "")
    status, _, body = call(app)
    assert status.startswith("200")
    assert "tab's text goes" not in body  # the public page does not claim site screening that is off
    assert "through Anthropic" not in body


def test_a_live_app_without_a_key_answers_screen_with_503_and_the_plain_message(monkeypatch):
    # through the real wiring: a real key store, no reader, a valid personal key
    import json
    from equanta.web import keys as keys_mod
    from equanta.web.api import SCREEN_OFF
    store = keys_mod.MemoryKeyStore()
    store.add("alice", keys_mod.hash_key("eq_live_key"), "test")
    monkeypatch.setattr(live, "SupabaseKeys", lambda rest: store)
    # no network: the key's owner is on the allow-list
    monkeypatch.setattr(live.SupabaseAdmin, "email_for", lambda self, uid: "owner@example.com")
    _never_built(monkeypatch)
    env = {k: v for k, v in GOOD.items() if k != "ANTHROPIC_API_KEY"}
    app = build_live_app(env, DEFAULT, "")
    body = b'{"page_text": "x", "source_url": "https://example.com/a"}'
    seen = {}
    environ = {"REQUEST_METHOD": "POST", "PATH_INFO": "/api/screen", "QUERY_STRING": "", "HTTP_HOST": "equanta.example",
               "SERVER_NAME": "equanta.example", "SERVER_PORT": "443", "wsgi.url_scheme": "https",
               "wsgi.input": io.BytesIO(body), "CONTENT_LENGTH": str(len(body)), "REMOTE_ADDR": "203.0.113.5",
               "HTTP_AUTHORIZATION": "Bearer eq_live_key"}
    out = b"".join(app(environ, lambda s, h: seen.update(status=s)))
    assert seen["status"].startswith("503")
    assert json.loads(out)["error"] == SCREEN_OFF
    assert "/equanta" not in SCREEN_OFF and "Equanta connector" in SCREEN_OFF


def test_the_public_page_describes_site_screening_when_a_key_is_given():
    status, _, body = call(build_live_app(GOOD, DEFAULT, ""))
    assert status.startswith("200") and "through Anthropic" in body


def test_a_malformed_anthropic_key_is_still_an_error_and_is_not_echoed():
    # a pasted typo must not quietly switch the feature off
    err = problem_names({**GOOD, "ANTHROPIC_API_KEY": "sk-ant bad\nkey"})
    assert err.names == ["ANTHROPIC_API_KEY"]
    assert "sk-ant" not in str(err)


def test_a_missing_key_does_not_hide_other_problems():
    env = {k: v for k, v in GOOD.items() if k not in OPTIONAL}
    assert problem_names({**env, "SUPABASE_URL": "nope"}).names == ["SUPABASE_URL"]


# --- bad values are refused, and never echoed ---

@pytest.mark.parametrize("origin", [
    "http://equanta.example", "https://equanta.example/", "https://equanta.example/app",
    "https://equanta.example?x=1", "https://equanta.example#top", "equanta.example", "https://user@equanta.example",
    # browsers send the Origin header without the default port, so a site address with :443 would never match
    "https://equanta.example:443",
    # a non-ASCII host must be written in its ASCII (punycode) form
    "https://équanta.example", "https://equanta.examplе", "https://equanta.example：8443",
])
def test_the_origin_must_be_a_plain_https_origin(origin):
    err = problem_names({**GOOD, "EQUANTA_PUBLIC_ORIGIN": origin})
    assert err.names == ["EQUANTA_PUBLIC_ORIGIN"]
    assert origin not in str(err)


def test_an_https_origin_with_a_port_is_fine():
    build_live_app({**GOOD, "EQUANTA_PUBLIC_ORIGIN": "https://equanta.example:8443"}, DEFAULT, "")


@pytest.mark.parametrize("secret", [
    "ab" * 31,  # 31 bytes
    "ab" * 31 + "a",  # odd length
    "zz" * 32,  # not hex
    "short",
])
def test_the_secret_must_be_hex_and_at_least_32_bytes(secret):
    err = problem_names({**GOOD, "EQUANTA_SECRET": secret})
    assert err.names == ["EQUANTA_SECRET"]
    assert secret not in str(err)


def test_a_secret_of_exactly_the_minimum_is_fine():
    assert DEFAULT.site.secret_min_bytes == 32
    build_live_app({**GOOD, "EQUANTA_SECRET": "0f" * 32}, DEFAULT, "")


def test_the_minimum_comes_from_the_config():
    from dataclasses import replace
    cfg = replace(DEFAULT, site=replace(DEFAULT.site, secret_min_bytes=40))
    with pytest.raises(LiveConfigError) as info:
        build_live_app(GOOD, cfg, "")
    assert info.value.names == ["EQUANTA_SECRET"]


@pytest.mark.parametrize("users", [",", " , ,", "not-an-email", "a@b.co, nope"])
def test_allowed_users_must_be_a_list_of_emails(users):
    err = problem_names({**GOOD, "EQUANTA_ALLOWED_USERS": users})
    assert err.names == ["EQUANTA_ALLOWED_USERS"]
    assert "nope" not in str(err)


@pytest.mark.parametrize("owners", [",", "not-an-email", "stranger@example.com",
                                    "owner@example.com, stranger@example.com"])
def test_owners_must_be_emails_that_may_sign_in(owners):
    err = problem_names({**GOOD, "EQUANTA_OWNER_EMAILS": owners})
    assert err.names == ["EQUANTA_OWNER_EMAILS"]
    assert "stranger" not in str(err) and "not-an-email" not in str(err)


def test_owners_are_matched_ignoring_case():
    build_live_app({**GOOD, "EQUANTA_OWNER_EMAILS": " SECOND@Example.COM , owner@example.com"}, DEFAULT, "")


def test_the_owner_list_reaches_the_site(monkeypatch):
    seen = {}
    real = live.make_server_app

    def spy(*a, **k):
        seen.update(k)
        return real(*a, **k)

    monkeypatch.setattr(live, "make_server_app", spy)
    build_live_app(GOOD, DEFAULT, "")
    assert seen["owners"] == ["owner@example.com"]


def test_the_site_can_delete_a_sign_in_user_with_the_service_key(monkeypatch):
    seen = {}
    real = live.make_server_app

    def spy(*a, **k):
        seen.update(k)
        seen["args"] = a
        return real(*a, **k)

    monkeypatch.setattr(live, "make_server_app", spy)
    build_live_app(GOOD, DEFAULT, "")
    admin = seen["account_remover"]
    assert isinstance(admin, live.SupabaseAdmin)
    assert admin._key == GOOD["SUPABASE_SERVICE_ROLE_KEY"]  # the service key, not the public one
    assert isinstance(seen["args"][4], live.SupabaseUsage)  # the real usage store, so the route never answers 501


def test_the_live_site_always_has_what_delete_account_needs(monkeypatch):
    seen = {}
    from equanta.web import server
    real = server.make_site

    def spy(*a, **k):
        seen.update(k)
        return real(*a, **k)

    monkeypatch.setattr(server, "make_site", spy)
    build_live_app(GOOD, DEFAULT, "")
    assert isinstance(seen["usage"], live.SupabaseUsage) and isinstance(seen["account_remover"], live.SupabaseAdmin)


def _reader_client(cfg):
    seen = {}
    real = live.anthropic.Anthropic

    def spy(**kw):
        seen.update(kw)
        return real(**kw)

    return seen, spy


def test_the_reader_client_gets_its_timeout_and_retries_from_the_config(monkeypatch):
    from dataclasses import replace
    cfg = replace(DEFAULT, online=replace(DEFAULT.online, reader_timeout_seconds=17, reader_max_retries=1))
    seen, spy = _reader_client(cfg)
    monkeypatch.setattr(live.anthropic, "Anthropic", spy)
    build_live_app(GOOD, cfg, "")
    assert seen["timeout"] == 17 and seen["max_retries"] == 1


def test_the_reader_client_ignores_proxy_environment_variables(monkeypatch):
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://proxy.invalid:3128")
    made = []
    real = live.anthropic.Anthropic

    def spy(**kw):
        made.append(real(**kw))
        return made[-1]

    monkeypatch.setattr(live.anthropic, "Anthropic", spy)
    build_live_app(GOOD, DEFAULT, "")
    http = made[0]._client
    assert http.trust_env is False and not http._mounts  # no proxy transport was built from the environment
    # control: the SDK's own default client would have picked the proxy up
    assert live.anthropic.DefaultHttpxClient()._mounts


def test_the_reader_does_not_retry_by_default(monkeypatch):
    seen, spy = _reader_client(DEFAULT)
    monkeypatch.setattr(live.anthropic, "Anthropic", spy)
    build_live_app(GOOD, DEFAULT, "")
    assert seen["max_retries"] == 0 == DEFAULT.online.reader_max_retries


@pytest.mark.parametrize("url", ["http://project.supabase.co", "project.supabase.co", "https://p.supabase.co/rest/v1",
                                 "ftp://p.supabase.co", "https://p.supabase.co?x=1"])
def test_the_database_url_must_be_a_plain_https_origin(url):
    err = problem_names({**GOOD, "SUPABASE_URL": url})
    assert err.names == ["SUPABASE_URL"]
    assert url not in str(err)


@pytest.mark.parametrize("name", ["SUPABASE_ANON_KEY", "SUPABASE_SERVICE_ROLE_KEY", "ANTHROPIC_API_KEY"])
def test_a_key_with_odd_characters_is_refused(name):
    err = problem_names({**GOOD, name: "bad key\nwith spaces"})
    assert err.names == [name]
    assert "bad key" not in str(err)


def test_no_secret_value_is_ever_in_the_message():
    # every secret is bad at once, and a few other settings too
    env = {**GOOD, "EQUANTA_SECRET": "xx-secret-not-hex-" + "q" * 40, "SUPABASE_ANON_KEY": "anon secret with spaces",
           "SUPABASE_SERVICE_ROLE_KEY": "service secret with spaces", "ANTHROPIC_API_KEY": "claude secret spaces",
           "EQUANTA_PUBLIC_ORIGIN": "http://leaky.example/path", "SUPABASE_URL": "http://leaky-db.example"}
    err = problem_names(env)
    text = str(err) + repr(err) + repr(err.names) + repr(err.args)
    for value in env.values():
        assert value not in text
    assert "leaky" not in text and "secret" not in text.replace("EQUANTA_SECRET", "")


def test_a_good_secret_is_not_echoed_when_something_else_is_wrong():
    err = problem_names({**GOOD, "SUPABASE_URL": "nope"})
    assert all(v not in str(err) for v in SECRETS.values())


# --- the lazy app for the host ---

def test_the_module_level_app_exists_and_is_lazy():
    assert callable(live.app) and isinstance(live.app, LiveApp)
    assert live.app._app is None  # nothing is built at import


def test_an_empty_environment_answers_500_with_the_fixed_line(capsys):
    app = LiveApp(env={}, config_path=None)
    status, headers, body = call(app)
    assert status.startswith("500")
    assert body == FIXED_REPLY == "The site is not set up yet."
    assert headers["Content-Type"] == "text/plain; charset=utf-8"
    assert headers["Cache-Control"] == "no-store"
    err = capsys.readouterr().err
    for name in REQUIRED:
        assert name in err
    assert "ANTHROPIC_API_KEY" not in err  # optional, so never reported as missing


def test_the_log_has_names_only_never_values(capsys):
    env = {**GOOD, "EQUANTA_SECRET": "short-secret-VALUE", "SUPABASE_URL": "http://leaky.example"}
    status, _, body = call(LiveApp(env=env, config_path=None))
    err = capsys.readouterr().err
    assert status.startswith("500")
    assert "EQUANTA_SECRET" in err and "SUPABASE_URL" in err
    for value in env.values():
        assert value not in err and value not in body


def test_the_lazy_app_builds_on_the_first_request_and_keeps_the_app():
    app = LiveApp(env=GOOD, config_path=None)
    assert app._app is None
    assert call(app)[0].startswith("200")
    built = app._app
    assert built is not None
    assert call(app)[0].startswith("200") and app._app is built


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


WAIT = DEFAULT.site.live_retry_seconds


def test_a_failed_build_waits_for_the_cooldown_then_is_retried(capsys):
    env, clock = {}, Clock()
    app = LiveApp(env=env, config_path=None, clock=clock)
    assert call(app)[0].startswith("500")
    env.update(GOOD)  # the host fixed its settings
    clock.now += WAIT - 1
    status, _, body = call(app)
    assert status.startswith("500") and body == FIXED_REPLY  # still cooling down: no rebuild
    assert app._app is None
    clock.now += 1
    assert call(app)[0].startswith("200")
    capsys.readouterr()


def test_nothing_is_rebuilt_during_the_cooldown(monkeypatch, capsys):
    builds = []

    def failing(*a, **k):
        builds.append(1)
        raise LiveConfigError(["EQUANTA_SECRET"])

    monkeypatch.setattr(live, "build_live_app", failing)
    clock = Clock()
    app = LiveApp(env=GOOD, config_path=None, clock=clock)
    for _ in range(5):
        assert call(app)[0].startswith("500")
    assert len(builds) == 1
    clock.now += WAIT
    call(app)
    assert len(builds) == 2  # one new try after the wait
    capsys.readouterr()


def test_only_the_first_failure_in_each_cooldown_is_logged(capsys):
    clock = Clock()
    app = LiveApp(env={}, config_path=None, clock=clock)
    for _ in range(4):
        call(app)
    first = capsys.readouterr().err
    assert first.count("site not set up") == 1
    clock.now += WAIT
    for _ in range(3):
        call(app)
    assert capsys.readouterr().err.count("site not set up") == 1  # one more, for the next cooldown


def test_a_good_build_is_not_slowed_by_an_old_failure(capsys):
    env, clock = {}, Clock()
    app = LiveApp(env=env, config_path=None, clock=clock)
    call(app)
    env.update(GOOD)
    clock.now += WAIT
    assert call(app)[0].startswith("200")
    clock.now += 1
    assert call(app)[0].startswith("200")  # built once and kept
    capsys.readouterr()


def test_a_bad_config_file_is_retried_without_a_wait_and_logged_once(tmp_path, capsys):
    path = tmp_path / "config.toml"
    path.write_text("not = [valid")
    app = LiveApp(env=GOOD, config_path=path, clock=Clock())
    for _ in range(3):
        assert call(app)[0].startswith("500")
    assert capsys.readouterr().err.count("EQUANTA_CONFIG") == 1
    path.write_text(live.REPO_CONFIG.read_text())  # the file is fixed
    assert call(app)[0].startswith("200")


def test_the_build_is_thread_safe(monkeypatch):
    builds = []
    real = live.build_live_app
    gate = threading.Barrier(6)

    def counting(*a, **k):
        builds.append(1)
        return real(*a, **k)

    monkeypatch.setattr(live, "build_live_app", counting)
    app = LiveApp(env=GOOD, config_path=None)
    results = []

    def go():
        gate.wait()
        results.append(call(app)[0])

    threads = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(builds) == 1 and all(r.startswith("200") for r in results)


def test_the_config_path_can_be_set_by_the_environment(tmp_path, capsys):
    bad = tmp_path / "config.toml"
    bad.write_text("not = [valid")
    status, _, body = call(LiveApp(env={**GOOD, "EQUANTA_CONFIG": str(bad)}))
    err = capsys.readouterr().err
    assert status.startswith("500") and body == FIXED_REPLY
    assert "EQUANTA_CONFIG" in err and str(bad) not in err


def test_a_missing_config_file_is_reported_by_name(tmp_path, capsys):
    status, _, _ = call(LiveApp(env={**GOOD, "EQUANTA_CONFIG": str(tmp_path / "nope.toml")}))
    assert status.startswith("500") and "EQUANTA_CONFIG" in capsys.readouterr().err


def test_the_repo_config_is_the_default():
    from pathlib import Path
    assert live.REPO_CONFIG == Path(__file__).resolve().parent.parent / "config.toml"
    assert call(LiveApp(env=GOOD))[0].startswith("200")  # reads the real config.toml


def test_an_unexpected_build_error_is_logged_by_type_only(monkeypatch, capsys):
    def boom(*a, **k):
        raise RuntimeError("SECRET-INSIDE " + GOOD["EQUANTA_SECRET"])

    monkeypatch.setattr(live, "build_live_app", boom)
    status, _, body = call(LiveApp(env=GOOD, config_path=None))
    err = capsys.readouterr().err
    assert status.startswith("500") and body == FIXED_REPLY
    assert "RuntimeError" in err and "SECRET-INSIDE" not in err and GOOD["EQUANTA_SECRET"] not in err


def test_the_live_site_keeps_opt_outs_in_the_database_and_documents_the_secret(monkeypatch):
    from equanta.web.supabase import SupabaseDoNotEmail
    seen = {}
    real = live.make_server_app

    def spy(*a, **k):
        seen.update(k)
        return real(*a, **k)

    monkeypatch.setattr(live, "make_server_app", spy)
    build_live_app(GOOD, DEFAULT, "")
    assert isinstance(seen["do_not_email"], SupabaseDoNotEmail)
    # rotating the secret changes every unsubscribe key, so the list stops matching: the settings say so
    assert "NEVER ROTATE" in live.__doc__ and "do_not_email" in live.__doc__
