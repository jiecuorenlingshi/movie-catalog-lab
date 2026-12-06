"""Reverse-proxy mode: forwarded headers, Host whitelist and Origin matching."""
import email.message
import json
import threading
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from engine.security import LocalHTTPServer, RequestBudget
from engine.web import CinemaHandler


def make_handler(**headers):
    handler = object.__new__(CinemaHandler)
    handler.server = SimpleNamespace(
        behind_proxy=True, allowed_hosts={"127.0.0.1", "localhost"}, tls=False,
        server_address=("127.0.0.1", 8501))
    handler.headers = email.message.Message()
    for name, value in headers.items():
        for item in (value if isinstance(value, list) else [value]):
            handler.headers[name.replace("_", "-")] = item
    handler.client_address = ("127.0.0.1", 54321)
    return handler


def test_proxy_host_check_ignores_proxy_port_but_rejects_foreign_names():
    assert make_handler(Host="127.0.0.1:8080").local_host()
    assert make_handler(Host="localhost:8080").local_host()
    assert not make_handler(Host="evil.example:8080").local_host()
    duplicate = make_handler(Host=["127.0.0.1:8080", "evil.example"])
    assert len(duplicate.headers.get_all("Host")) == 2
    assert not duplicate.local_host()


def test_proxy_origin_must_match_forwarded_host():
    ok = make_handler(X_Forwarded_Proto="http", X_Forwarded_Host="127.0.0.1:8080",
                      Origin="http://127.0.0.1:8080")
    assert ok.same_origin()
    wrong_origin = make_handler(X_Forwarded_Proto="http", X_Forwarded_Host="127.0.0.1:8080",
                                Origin="http://evil.example")
    assert not wrong_origin.same_origin()
    wrong_scheme = make_handler(X_Forwarded_Proto="https", X_Forwarded_Host="127.0.0.1:8080",
                                Origin="http://127.0.0.1:8080")
    assert not wrong_scheme.same_origin()
    assert not make_handler(Origin="http://127.0.0.1:8080", X_Forwarded_Proto="ftp",
                            X_Forwarded_Host="127.0.0.1:8080").same_origin()


def test_proxy_client_ip_uses_forwarded_hop_for_locality():
    remote = make_handler(X_Forwarded_For="203.0.113.9")
    assert remote.client_ip() == "203.0.113.9"
    assert not remote.is_local()
    local = make_handler(X_Forwarded_For="127.0.0.1")
    assert local.is_local()
    spoofed = make_handler(X_Forwarded_For="203.0.113.9, 127.0.0.1")
    assert spoofed.client_ip() == "127.0.0.1"  # last hop is the one the proxy appended
    broken = make_handler(X_Forwarded_For="not-an-ip")
    assert broken.client_ip() == "127.0.0.1"


@pytest.fixture
def proxied():
    class Stub:
        csrf_token = "test-token"
        request_budget = RequestBudget()
        lock = threading.RLock()
        calls = 0
        def job_status(self): pass
        def reload(self): pass
        def bootstrap(self): return {"csrf_token": self.csrf_token}
        def set_favorite(self, body):
            self.calls += 1
            return {"saved": True}
    class Quiet(CinemaHandler):
        def log_message(self, *args): pass
    server = LocalHTTPServer(("127.0.0.1", 0), Quiet)
    server.cinema = Stub()
    server.behind_proxy = True
    server.allowed_hosts = {"127.0.0.1", "localhost"}
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown(); server.server_close(); thread.join(3)


def call(server, origin=None, host=None, forwarded_host=None, forwarded_for="127.0.0.1"):
    url = f"http://127.0.0.1:{server.server_address[1]}/api/favorite"
    fields = {"Content-Type": "application/json", "X-CSRF-Token": "test-token"}
    if origin is not None: fields["Origin"] = origin
    if host is not None: fields["Host"] = host
    if forwarded_host is not None: fields["X-Forwarded-Host"] = forwarded_host
    if forwarded_for is not None: fields["X-Forwarded-For"] = forwarded_for
    fields["X-Forwarded-Proto"] = "http"
    request = urllib.request.Request(url, data=json.dumps({"movie": 1}).encode(), headers=fields)
    try:
        response = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=8)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        return response.status, response.read()


def test_proxied_write_passes_with_external_origin(proxied):
    status, body = call(proxied, origin="http://127.0.0.1:8080", host="127.0.0.1:8080",
                        forwarded_host="127.0.0.1:8080")
    assert status == 200, body
    assert proxied.cinema.calls == 1


@pytest.mark.parametrize("kwargs", [
    {"origin": "http://evil.example", "host": "127.0.0.1:8080",
     "forwarded_host": "127.0.0.1:8080"},
    {"origin": "http://127.0.0.1:8080", "host": "evil.example:8080",
     "forwarded_host": "evil.example:8080"},
    {"origin": "https://127.0.0.1:8080", "host": "127.0.0.1:8080",
     "forwarded_host": "127.0.0.1:8080"},
])
def test_proxied_write_rejects_cross_site_and_foreign_hosts(proxied, kwargs):
    status, _ = call(proxied, **kwargs)
    assert status == 403
    assert proxied.cinema.calls == 0
