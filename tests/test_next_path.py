"""safe_next: the only way a "go back to where you were" path is accepted.

A wrong answer here is an open redirect, so the cases are many and plain."""

import pytest

from equanta.web.nextpath import decode_cookie, encode_cookie, safe_next

LIMIT = 300  # a test value; the site's own comes from config

GOOD = ["/portfolio", "/listing/12", "/settings", "/settings/usage", "/connect/mac?port=5000&state=abc-DEF_123",
        "/portfolio?undo=3", "/listing/1#why"]

BAD = [
    "", "portfolio", "listing/1", "//evil.example", "//evil.example/x", "///evil.example", "/\\evil.example",
    "/\\/evil.example", "\\evil.example", "\\\\evil.example", "https://evil.example", "http://evil.example/x",
    "javascript:alert(1)", "data:text/html,x", "mailto:a@b.c", "/%2Fevil.example", "/%2f/evil.example",
    "/%5Cevil.example", "/%5cevil.example", "/%252F/evil.example", "/%255Cevil.example", "/%2525252Fevil",
    "/\t/evil.example", "/\n/evil.example", "/\r\n/evil.example", "/%09/evil.example", "/%0d%0aSet-Cookie:x=1",
    "/%0a/evil.example", "/ /evil.example", "/%20/evil.example", "/\x00x", "/%00x", "/∕evil.example",
    "/a b", "/../..//evil.example", "/portfolio/../..//evil.example", "/%2e%2e/%2e%2e//evil.example",
    "/.\\evil.example", "/http://evil.example", "/x@evil.example:80", "/a:b", "/?next=//evil.example",
    "/" + "a" * LIMIT, None, 5, b"/portfolio", ["/portfolio"],
]


@pytest.mark.parametrize("path", GOOD)
def test_good_paths_pass_unchanged(path):
    assert safe_next(path, LIMIT) == path


@pytest.mark.parametrize("path", BAD)
def test_everything_else_becomes_nothing(path):
    assert safe_next(path, LIMIT) == ""


def test_a_path_just_inside_the_limit_passes():
    p = "/" + "a" * (LIMIT - 1)
    assert safe_next(p, LIMIT) == p


def test_the_fixed_point_a_decoded_path_never_turns_into_a_host():
    # whatever passes, a browser resolving it against the site stays on the site
    from urllib.parse import unquote, urljoin
    for p in GOOD:
        for step in (p, unquote(p), unquote(unquote(p))):
            assert urljoin("https://site.test/", step).startswith("https://site.test/")


def test_cookie_round_trip_and_junk():
    assert decode_cookie(encode_cookie("/listing/3?a=1", LIMIT), LIMIT) == "/listing/3?a=1"
    assert encode_cookie("//evil.example", LIMIT) == ""  # never even stored
    for junk in ("", "!!!", "not base64 at all", encode_cookie("/x", LIMIT) + "=="):
        assert decode_cookie(junk, LIMIT) in ("", "/x")
    import base64
    evil = base64.urlsafe_b64encode(b"//evil.example").decode()
    assert decode_cookie(evil, LIMIT) == ""
    evil = base64.urlsafe_b64encode(b"/\\evil.example").decode()
    assert decode_cookie(evil, LIMIT) == ""
    assert decode_cookie(base64.urlsafe_b64encode("é/x".encode()).decode(), LIMIT) == ""
    assert decode_cookie(base64.urlsafe_b64encode(b"\xff\xfe").decode(), LIMIT) == ""
