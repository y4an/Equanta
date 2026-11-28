"""Sign-in: MemoryAuth and SupabaseAuth (a fake opener only, no network)."""

import base64
import hashlib
import io
import json
import re
import urllib.error
import urllib.parse

import pytest

from conftest import DEFAULT, SPEC
from equanta.portfolio import PortfolioError
from equanta.web.auth import Auth, AuthError, MemoryAuth, Session, SupabaseAuth

URL = "https://proj.supabase.co"
ANON = "anon-key-SECRET-123"
PASSWORD = "hunter2-SECRET"
EMAIL = "me@example.com"
ONLINE = SPEC.online
NOW = 1_700_000_000


class Clock:
    def __init__(self, t=NOW):
        self.t = t

    def __call__(self):
        return self.t


# ---------- MemoryAuth ----------

def mem(**kw):
    clock = kw.pop("clock", Clock())
    kw.setdefault("ttl_seconds", 3600)
    return MemoryAuth(EMAIL, PASSWORD, clock=clock, **kw), clock


def test_memory_is_an_auth():
    a, _ = mem()
    assert isinstance(a, Auth) or hasattr(a, "password")
    assert a.google_enabled is False


def test_memory_password_ok_and_wrong():
    a, _ = mem(user_id="u1")
    s = a.password(EMAIL, PASSWORD)
    assert (s.user_id, s.email) == ("u1", EMAIL)
    assert a.password(EMAIL, "wrong") is None
    assert a.password("other@example.com", PASSWORD) is None
    assert a.password("", "") is None
    assert a.password(None, PASSWORD) is None  # type: ignore[arg-type]


def test_memory_email_ignores_case_and_spaces():
    a, _ = mem()
    assert a.password("  Me@Example.COM ", PASSWORD) is not None
    assert a.password(EMAIL, PASSWORD + " ") is None  # the password is exact


def test_memory_default_user_id_is_local():
    a, _ = mem()
    assert a.password(EMAIL, PASSWORD).user_id == "local"


def test_memory_uses_constant_time_compare(monkeypatch):
    calls = []
    real = __import__("hmac").compare_digest

    def spy(x, y):
        calls.append(1)
        return real(x, y)

    monkeypatch.setattr("equanta.web.auth.hmac.compare_digest", spy)
    a, _ = mem()
    a.password("nobody@example.com", "wrong")
    assert len(calls) == 2  # both checked, no early exit


def test_memory_tokens_are_random_and_user_works():
    a, _ = mem()
    s1, s2 = a.password(EMAIL, PASSWORD), a.password(EMAIL, PASSWORD)
    assert len({s1.access_token, s1.refresh_token, s2.access_token, s2.refresh_token}) == 4
    assert len(s1.access_token) >= 32
    assert a.user(s1.access_token) == ("local", EMAIL)
    assert a.user("nope") is None
    assert a.user("") is None


def test_memory_access_token_expires():
    a, clock = mem(ttl_seconds=100)
    s = a.password(EMAIL, PASSWORD)
    assert s.expires_at == NOW + 100
    clock.t = NOW + 99
    assert a.user(s.access_token) is not None
    clock.t = NOW + 100
    assert a.user(s.access_token) is None


def test_memory_ttl_must_be_given():
    with pytest.raises(TypeError):
        MemoryAuth(EMAIL, PASSWORD)
    a, _ = mem(ttl_seconds=DEFAULT.site.preview_session_seconds)
    assert a.password(EMAIL, PASSWORD).expires_at == NOW + DEFAULT.site.preview_session_seconds


def test_memory_refresh_rotates():
    a, clock = mem(ttl_seconds=100)
    s = a.password(EMAIL, PASSWORD)
    clock.t = NOW + 500  # access token is long expired, refresh still works
    s2 = a.refresh(s.refresh_token)
    assert s2.refresh_token != s.refresh_token and s2.access_token != s.access_token
    assert s2.expires_at == NOW + 600
    assert a.refresh(s.refresh_token) is None  # the old one is dead
    assert a.user(s2.access_token) == ("local", EMAIL)
    assert a.user(s.access_token) is None
    assert a.refresh(s2.refresh_token) is not None
    assert a.refresh("garbage") is None


def test_memory_sign_out_revokes_both():
    a, _ = mem()
    s = a.password(EMAIL, PASSWORD)
    other = a.password(EMAIL, PASSWORD)
    assert a.sign_out(s.access_token) is None
    assert a.user(s.access_token) is None
    assert a.refresh(s.refresh_token) is None
    assert a.user(other.access_token) is not None  # another session is untouched
    a.sign_out("unknown")  # never raises
    a.sign_out(s.access_token)


def test_memory_google_off_raises():
    a, _ = mem()
    with pytest.raises(ValueError, match="Google sign-in is not set up."):
        a.google_start("http://127.0.0.1:8000/auth/callback")


def test_memory_google_flow():
    a, _ = mem(google_enabled=True)
    assert a.google_enabled is True
    url, verifier = a.google_start("http://127.0.0.1:8000/auth/callback")
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    code = q["code"][0]
    assert url.startswith("http://127.0.0.1:8000/auth/callback?")
    assert a.google_finish(code, "wrong-verifier") is None
    # a wrong try burns the code
    assert a.google_finish(code, verifier) is None
    url, verifier = a.google_start("http://127.0.0.1:8000/auth/callback?x=1")
    code = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["code"][0]
    s = a.google_finish(code, verifier)
    assert s is not None and a.user(s.access_token) == ("local", EMAIL)
    assert a.google_finish(code, verifier) is None  # one use only
    assert a.google_finish("nope", verifier) is None


def test_memory_google_finish_off_is_none():
    a, _ = mem()
    assert a.google_finish("x", "y") is None


# ---------- Session and AuthError ----------

def test_session_repr_hides_tokens():
    s = Session("ACCESS-SECRET", "REFRESH-SECRET", "u1", EMAIL, 5)
    for text in (repr(s), str(s), f"{s}"):
        assert "ACCESS-SECRET" not in text and "REFRESH-SECRET" not in text
    assert s.expires_at == 5


def test_session_is_frozen():
    s = Session("a", "r", "u", EMAIL, 5)
    with pytest.raises(AttributeError):
        s.access_token = "x"  # type: ignore[misc]


def test_auth_error_shape():
    assert issubclass(AuthError, PortfolioError)
    assert AuthError.unavailable is True
    e = AuthError(502, "bad_gateway")
    assert (e.status, e.code) == (502, "bad_gateway")
    assert "502" in str(e) and "bad_gateway" in str(e)
    assert AuthError(None).status is None


# ---------- SupabaseAuth over a fake opener ----------

class FakeResp:
    def __init__(self, body: bytes):
        self._body = body

    def read(self, n=-1):
        return self._body if n is None or n < 0 else self._body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOpener:
    """Records each request and plays back canned replies (or raises them)."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def open(self, req, timeout=None):
        self.calls.append((req, timeout))
        r = self.replies.pop(0)
        if isinstance(r, BaseException):
            raise r
        return FakeResp(r if isinstance(r, bytes) else json.dumps(r).encode())

    @property
    def req(self):
        return self.calls[-1][0]


def http_error(status, body=b"", url=URL + "/secret/path"):
    if not isinstance(body, bytes):
        body = json.dumps(body).encode()
    return urllib.error.HTTPError(url, status, "msg", {}, io.BytesIO(body))


def sb(*replies, **kw):
    op = FakeOpener(*replies)
    kw.setdefault("timeout", ONLINE.auth_timeout_seconds)
    kw.setdefault("max_response_bytes", ONLINE.auth_max_response_bytes)
    return SupabaseAuth(URL, ANON, opener=op, clock=Clock(), **kw), op


TOKEN_REPLY = {
    "access_token": "AT-1", "refresh_token": "RT-1", "expires_at": NOW + 3600, "expires_in": 3600,
    "user": {"id": "uid-1", "email": EMAIL},
}


def body_of(req):
    return json.loads(req.data)


def test_sb_password_request_and_session():
    a, op = sb(TOKEN_REPLY)
    s = a.password(EMAIL, PASSWORD)
    assert s == Session("AT-1", "RT-1", "uid-1", EMAIL, NOW + 3600)
    req, timeout = op.calls[0]
    assert req.get_method() == "POST"
    assert req.full_url == f"{URL}/auth/v1/token?grant_type=password"
    assert body_of(req) == {"email": EMAIL, "password": PASSWORD}
    h = {k.lower(): v for k, v in req.header_items()}
    assert h["apikey"] == ANON
    assert h["content-type"] == "application/json"
    assert "authorization" not in h
    assert timeout == ONLINE.auth_timeout_seconds


def test_sb_session_uses_expires_in_when_no_expires_at():
    reply = {k: v for k, v in TOKEN_REPLY.items() if k != "expires_at"}
    a, _ = sb(reply)
    assert a.password(EMAIL, PASSWORD).expires_at == NOW + 3600


@pytest.mark.parametrize("status", [400, 401])
@pytest.mark.parametrize("code", ["invalid_grant", "invalid_credentials"])
def test_sb_password_bad_credentials_is_none(status, code):
    a, _ = sb(http_error(status, {"error_code": code, "msg": "Invalid login credentials"}))
    assert a.password(EMAIL, "wrong") is None


@pytest.mark.parametrize("bad", [
    {}, {"access_token": "a"}, {**TOKEN_REPLY, "user": {}}, {**TOKEN_REPLY, "user": "x"},
    {**TOKEN_REPLY, "access_token": ""}, {**TOKEN_REPLY, "refresh_token": 5},
    {**TOKEN_REPLY, "expires_at": "soon", "expires_in": None}, {**TOKEN_REPLY, "expires_at": True, "expires_in": 0},
    {k: v for k, v in TOKEN_REPLY.items() if k not in ("expires_at", "expires_in")},
    {**TOKEN_REPLY, "user": {"id": "u", "email": None}},
    [1, 2],
])
def test_sb_odd_success_reply_is_auth_error(bad):
    a, _ = sb(bad)
    with pytest.raises(AuthError):
        a.password(EMAIL, PASSWORD)


@pytest.mark.parametrize("status", [500, 502, 503, 429, 404, 302])
def test_sb_server_trouble_is_auth_error(status):
    a, _ = sb(http_error(status, {"error_code": "over_request_rate_limit"}))
    with pytest.raises(AuthError) as ei:
        a.password(EMAIL, PASSWORD)
    assert ei.value.status == status
    assert ei.value.unavailable is True


def test_sb_error_code_kept_only_if_plain():
    a, _ = sb(http_error(503, {"error_code": "unexpected_failure"}), http_error(503, {"error_code": "has space & SECRET"}))
    with pytest.raises(AuthError) as ei:
        a.password(EMAIL, PASSWORD)
    assert ei.value.code == "unexpected_failure"
    with pytest.raises(AuthError) as ei:
        a.password(EMAIL, PASSWORD)
    assert ei.value.code is None


@pytest.mark.parametrize("exc", [
    urllib.error.URLError("boom " + URL + " " + ANON),
    TimeoutError("t " + PASSWORD),
    ConnectionResetError("r " + ANON),
    OSError("o " + URL),
    ValueError("Invalid header value " + ANON),
])
def test_sb_network_failure_is_auth_error_without_secrets(exc):
    a, _ = sb(exc)
    with pytest.raises(AuthError) as ei:
        a.password(EMAIL, PASSWORD)
    assert ei.value.status is None
    text = str(ei.value) + repr(ei.value)
    for secret in (ANON, PASSWORD, URL, "proj.supabase.co", EMAIL):
        assert secret not in text
    assert ei.value.__cause__ is None and ei.value.__suppress_context__


def test_sb_not_json_is_auth_error():
    a, _ = sb(b"<html>hi</html>", b"")
    for _ in range(2):
        with pytest.raises(AuthError):
            a.password(EMAIL, PASSWORD)


def test_sb_oversize_reply_is_auth_error():
    big = json.dumps({**TOKEN_REPLY, "pad": "x" * 500}).encode()
    a, _ = sb(big, max_response_bytes=len(big) - 1)
    with pytest.raises(AuthError):
        a.password(EMAIL, PASSWORD)
    a, _ = sb(big, max_response_bytes=len(big))
    assert a.password(EMAIL, PASSWORD) is not None


def test_sb_oversize_error_body_still_gives_status():
    a, _ = sb(http_error(500, b"x" * 1000), max_response_bytes=10)
    with pytest.raises(AuthError) as ei:
        a.password(EMAIL, PASSWORD)
    assert ei.value.status == 500


# PKCE

def _challenge(verifier):
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def test_sb_google_start_pkce():
    a, op = sb()
    redirect = "https://app.example.com/auth/callback?next=/a b"
    url, verifier = a.google_start(redirect)
    assert re.fullmatch(r"[A-Za-z0-9\-._~]{43,128}", verifier)
    parts = urllib.parse.urlsplit(url)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "proj.supabase.co", "/auth/v1/authorize")
    q = urllib.parse.parse_qs(parts.query, keep_blank_values=True)
    assert q == {
        "provider": ["google"],
        "redirect_to": [redirect],
        "code_challenge": [_challenge(verifier)],
        "code_challenge_method": ["s256"],
    }
    assert ANON not in url
    assert op.calls == []  # nothing is sent: the browser goes there


def test_sb_google_start_gives_new_verifier_each_time():
    a, _ = sb()
    assert a.google_start("https://x.example/cb")[1] != a.google_start("https://x.example/cb")[1]


@pytest.mark.parametrize("bad", ["", "javascript:alert(1)", "/relative", "https://x.example/a\r\nb", 5, None])
def test_sb_google_start_rejects_bad_redirect(bad):
    a, _ = sb()
    with pytest.raises(ValueError):
        a.google_start(bad)


def test_sb_google_disabled():
    a, _ = sb(google_enabled=False)
    assert a.google_enabled is False
    with pytest.raises(ValueError, match="Google sign-in is not set up."):
        a.google_start("https://x.example/cb")
    assert sb()[0].google_enabled is True


def test_sb_google_finish_request():
    a, op = sb(TOKEN_REPLY)
    s = a.google_finish("the-code", "the-verifier")
    assert s.user_id == "uid-1"
    req = op.req
    assert req.get_method() == "POST"
    assert req.full_url == f"{URL}/auth/v1/token?grant_type=pkce"
    assert body_of(req) == {"auth_code": "the-code", "code_verifier": "the-verifier"}
    assert dict((k.lower(), v) for k, v in req.header_items())["apikey"] == ANON


@pytest.mark.parametrize("status,body", [
    (400, {"error_code": "bad_code_verifier"}),
    (400, {}),
    (401, {}),
    (403, {}),
    (404, {"error_code": "flow_state_not_found"}),
])
def test_sb_google_finish_bad_code_is_none(status, body):
    a, _ = sb(http_error(status, body))
    assert a.google_finish("c", "v") is None


def test_sb_google_finish_plain_404_is_error():
    a, _ = sb(http_error(404, {}))
    with pytest.raises(AuthError):
        a.google_finish("c", "v")


def test_sb_google_finish_server_error():
    a, _ = sb(http_error(500))
    with pytest.raises(AuthError):
        a.google_finish("c", "v")


# user, refresh, sign_out

def test_sb_user_request_and_result():
    a, op = sb({"id": "uid-1", "email": EMAIL, "aud": "authenticated"})
    assert a.user("AT-1") == ("uid-1", EMAIL)
    req = op.req
    assert req.get_method() == "GET"
    assert req.full_url == f"{URL}/auth/v1/user"
    assert req.data is None
    h = {k.lower(): v for k, v in req.header_items()}
    assert h["authorization"] == "Bearer AT-1"
    assert h["apikey"] == ANON


@pytest.mark.parametrize("status", [401, 403])
def test_sb_user_bad_token_is_none(status):
    a, _ = sb(http_error(status, {"error_code": "bad_jwt"}))
    assert a.user("AT-1") is None


@pytest.mark.parametrize("token", ["", "a b", "a\r\nX: y", "tok\n", None, 5])
def test_sb_user_odd_token_is_none_without_a_call(token):
    a, op = sb()
    assert a.user(token) is None
    assert op.calls == []


def test_sb_user_errors():
    a, _ = sb(http_error(500), {"id": "x"}, {"email": "x"}, b"nope")
    for _ in range(4):
        with pytest.raises(AuthError):
            a.user("AT-1")


def test_sb_refresh_request_and_result():
    a, op = sb({**TOKEN_REPLY, "access_token": "AT-2", "refresh_token": "RT-2"})
    s = a.refresh("RT-1")
    assert (s.access_token, s.refresh_token) == ("AT-2", "RT-2")
    req = op.req
    assert req.get_method() == "POST"
    assert req.full_url == f"{URL}/auth/v1/token?grant_type=refresh_token"
    assert body_of(req) == {"refresh_token": "RT-1"}
    assert dict((k.lower(), v) for k, v in req.header_items())["apikey"] == ANON


@pytest.mark.parametrize("status", [400, 401])
def test_sb_refresh_dead_token_is_none(status):
    a, _ = sb(http_error(status, {"error_code": "refresh_token_not_found"}))
    assert a.refresh("RT-1") is None


def test_sb_refresh_server_error():
    a, _ = sb(http_error(503))
    with pytest.raises(AuthError):
        a.refresh("RT-1")


def test_sb_sign_out_request():
    a, op = sb(b"")
    assert a.sign_out("AT-1") is None
    req = op.req
    assert req.get_method() == "POST"
    assert req.full_url == f"{URL}/auth/v1/logout?scope=local"  # only this browser
    h = {k.lower(): v for k, v in req.header_items()}
    assert h["authorization"] == "Bearer AT-1" and h["apikey"] == ANON
    assert op.calls[0][1] == ONLINE.auth_timeout_seconds


@pytest.mark.parametrize("reply", [
    http_error(401), http_error(500), urllib.error.URLError("x"), TimeoutError(), OSError(),
    ValueError("v"), b"<html>", RuntimeError("odd"),
])
def test_sb_sign_out_never_raises(reply):
    a, _ = sb(reply)
    assert a.sign_out("AT-1") is None


def test_sb_sign_out_odd_token_never_raises():
    a, op = sb()
    assert a.sign_out("a\r\nb") is None
    assert a.sign_out("") is None
    assert op.calls == []


# URL rules

@pytest.mark.parametrize("url", [
    "https://proj.supabase.co", "https://proj.supabase.co/", "http://127.0.0.1:54321", "http://localhost:9999",
])
def test_sb_url_ok(url):
    SupabaseAuth(url, ANON, timeout=5, max_response_bytes=1000)


@pytest.mark.parametrize("url", [
    "http://proj.supabase.co", "ftp://proj.supabase.co", "proj.supabase.co", "", "https://",
    "https://user:pw@proj.supabase.co", "https://user@proj.supabase.co",
    "https://proj.supabase.co?x=1", "https://proj.supabase.co/?x=1", "https://proj.supabase.co#frag",
    "https://proj.supabase.co?", "https://proj.supabase.co#",
    "http://127.0.0.1.evil.com", "http://localhost.evil.com",
])
def test_sb_url_refused(url):
    with pytest.raises(ValueError) as ei:
        SupabaseAuth(url, ANON, timeout=5, max_response_bytes=1000)
    assert "pw" not in str(ei.value) and ANON not in str(ei.value)


@pytest.mark.parametrize("key", ["", "a b", "k\r\nX: y", None])
def test_sb_anon_key_checked_without_leaking(key):
    with pytest.raises(ValueError) as ei:
        SupabaseAuth(URL, key, timeout=5, max_response_bytes=1000)
    assert "X: y" not in str(ei.value)


def test_sb_url_with_path_prefix_kept():
    op = FakeOpener(TOKEN_REPLY)
    a = SupabaseAuth("https://h.example/sub/", ANON, opener=op, clock=Clock(), timeout=5, max_response_bytes=1000)
    a.password(EMAIL, PASSWORD)
    assert op.req.full_url == "https://h.example/sub/auth/v1/token?grant_type=password"


def test_sb_default_opener_never_follows_redirects():
    import urllib.request
    from equanta.web import auth

    a = SupabaseAuth(URL, ANON, timeout=5, max_response_bytes=1000)
    handlers = [type(h).__name__ for h in a._opener.handlers]
    assert "_NoRedirect" in handlers
    assert auth._NoRedirect().redirect_request(
        urllib.request.Request(URL), None, 302, "Found", {}, "https://evil.example/") is None


def test_sb_timeout_and_limit_are_required():
    with pytest.raises(TypeError):
        SupabaseAuth(URL, ANON)  # type: ignore[call-arg]


def test_sb_no_secret_in_any_error_across_paths():
    """Every AuthError path, with the secrets in play, shows none of them."""
    replies = [http_error(500, {"error_code": "x", "msg": PASSWORD + ANON}), b"not json " + PASSWORD.encode(), TOKEN_REPLY | {"user": {}}]
    a, _ = sb(*replies)
    for _ in replies:
        with pytest.raises(AuthError) as ei:
            a.password(EMAIL, PASSWORD)
        text = str(ei.value)
        for secret in (PASSWORD, ANON, URL, "AT-1", "RT-1"):
            assert secret not in text


def test_supabase_auth_origin_is_scheme_and_host_only():
    op = FakeOpener()
    a = SupabaseAuth("https://h.example/sub/", ANON, opener=op, clock=Clock(), timeout=5, max_response_bytes=1000)
    assert a.origin == "https://h.example"
    b = SupabaseAuth("http://127.0.0.1:54321", ANON, opener=op, clock=Clock(), timeout=5, max_response_bytes=1000)
    assert b.origin == "http://127.0.0.1:54321"


def test_memory_expired_access_check_keeps_the_refresh_token_good():
    a, clock = mem(ttl_seconds=100)
    s = a.password(EMAIL, PASSWORD)
    clock.t = NOW + 100
    assert a.user(s.access_token) is None  # asking about an expired token must not end the login
    s2 = a.refresh(s.refresh_token)
    assert s2 is not None and a.user(s2.access_token) == ("local", EMAIL)
