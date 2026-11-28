"""The one WSGI entry: /api goes to the API, everything else to the pages."""

import io
import json

from conftest import DEFAULT
from equanta.store import MemoryStore
from equanta.web.auth import MemoryAuth
from equanta.web.keys import MemoryKeyStore, hash_key
from equanta.web.server import make_server_app, route
from equanta.web.usage import MemoryUsage


def call(app, method, path, headers=None):
    environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": "", "HTTP_HOST": "localhost",
               "wsgi.url_scheme": "http", "wsgi.input": io.BytesIO(b""), "CONTENT_LENGTH": "0"}
    environ.update(headers or {})
    seen = {}
    body = b"".join(app(environ, lambda s, h: seen.update(status=int(s.split()[0]), headers=dict(h))))
    return seen["status"], seen["headers"], body


def test_route_splits_api_from_pages():
    hit = []

    def make(name):
        def app(environ, start_response):
            hit.append(name)
            start_response("200 OK", [])
            return [b""]
        return app

    app = route(make("api"), make("site"))
    for path, who in [("/api", "api"), ("/api/listings", "api"), ("/api/", "api"), ("/apix", "site"),
                      ("/", "site"), ("/portfolio", "site"), ("/static/api/x", "site"), ("/API/listings", "site")]:
        hit.clear()
        call(app, "GET", path)
        assert hit == [who], path


def test_the_whole_app():
    stores = {}
    keys = MemoryKeyStore()
    keys.add("alice", hash_key("eq_mine"), "laptop")
    app = make_server_app(
        DEFAULT, lambda uid: stores.setdefault(uid, MemoryStore()), MemoryAuth("a@b.test", "pw-123456", ttl_seconds=100),
        keys, MemoryUsage(), None, secret=b"s" * 32, secure_cookies=False)
    status, headers, body = call(app, "GET", "/api/listings")
    assert status == 401 and json.loads(body)["error"]
    assert headers["Content-Type"].startswith("application/json")
    status, headers, body = call(app, "GET", "/api/listings", {"HTTP_AUTHORIZATION": "Bearer eq_mine"})
    assert status == 200 and json.loads(body)["listings"] == []
    status, headers, _ = call(app, "GET", "/portfolio")
    assert (status, headers["Location"]) == (303, "/signin")
    assert "Content-Security-Policy" in headers
    status, _, body = call(app, "GET", "/signin")
    assert status == 200 and b"Sign in" in body
