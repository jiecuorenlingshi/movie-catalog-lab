"""Exercise defenses on the actual HTTP adapter with isolated state."""
import json
import socket
import threading
import urllib.request
import urllib.error
from types import SimpleNamespace

import pytest

from engine.security import LocalHTTPServer, RequestBudget, strict_json
from engine.web import CinemaHandler


def test_windows_lan_detection_uses_adapters_when_dns_points_to_vpn(monkeypatch):
    from engine import security
    monkeypatch.setattr(security.sys,'platform','win32')
    monkeypatch.setattr(security.socket,'getaddrinfo',lambda *args:[(0,0,0,'',('100.64.1.2',0))])
    monkeypatch.setattr(security.subprocess,'run',lambda *args,**kwargs:SimpleNamespace(
        returncode=0,stdout=b'["10.1.2.3","192.168.1.2","172.16.1.2","127.0.0.1","198.18.0.1","169.254.1.1"]'))
    assert security.lan_addresses()==['10.1.2.3','172.16.1.2','192.168.1.2']


@pytest.fixture
def service():
    # Rejected requests must never reach ANY business method.
    class Stub:
        csrf_token = "test-token"
        request_budget = RequestBudget()
        lock = threading.RLock()
        calls = 0
        def job_status(self): pass
        def reload(self): pass
        def bootstrap(self): return {"csrf_token":self.csrf_token}
        def set_favorite(self, body):
            self.calls += 1
            return {"saved":True}
        def preview_import(self, body):
            self.calls += 1
            return {"rows":[]}
    class Quiet(CinemaHandler):
        def log_message(self, *args): pass
    server = LocalHTTPServer(("127.0.0.1",0), Quiet)
    server.cinema = Stub()
    thread = threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    yield server
    server.shutdown(); server.server_close(); thread.join(3)


def call(server, path="/api/favorite", data=b"{}", headers=None):
    base = f"http://127.0.0.1:{server.server_address[1]}"
    fields = {"Content-Type":"application/json","Origin":base,"X-CSRF-Token":"test-token"}
    fields.update(headers or {})
    fields = {k:v for k,v in fields.items() if v is not None}
    request = urllib.request.Request(base + path,data=data,headers=fields)
    try:
        response = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request,timeout=8)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        return response.status, response.read(), response.headers


@pytest.mark.parametrize("headers",[
    {"X-CSRF-Token":None},{"X-CSRF-Token":"wrong"},{"X-CSRF-Token":"é"},
    {"Origin":"null"},{"Origin":"https://unrelated.example"},
    {"Origin":None,"Sec-Fetch-Site":"cross-site"},{"Sec-Fetch-Site":"same-site"},
    {"Host":"evil.example"}])
def test_browser_write_guards_reject_without_mutation(service,headers):
    assert call(service,headers=headers)[0] == 403
    assert service.cinema.calls == 0


@pytest.mark.parametrize("data",[b'{"a":1,"a":2}',b'{"a":NaN}',b'{"a":Infinity}',b'[]',b'\xff',b'['*1100+b']'*1100])
def test_malformed_json_rejected(service,data):
    assert call(service,data=data)[0] == 400
    assert service.cinema.calls == 0


def test_success_headers_private_read_and_operation_budget(service):
    status, body, headers = call(service)
    assert status == 200 and service.cinema.calls == 1
    assert "base-uri 'none'" in headers["Content-Security-Policy"]
    assert headers["Cross-Origin-Resource-Policy"] == "same-origin"
    assert call(service,"/api/bootstrap",data=None,headers={"Sec-Fetch-Site":"cross-site"})[0] == 403
    assert call(service,"/%61pi/bootstrap",data=None,headers={"Sec-Fetch-Site":"cross-site"})[0] == 403
    assert json.loads(call(service,"/api/bootstrap",data=None)[1])["csrf_token"] == "test-token"
    for _ in range(12):
        assert call(service,"/api/import/preview")[0] == 200
    assert call(service,"/api/import/preview")[0] == 429
    # Expensive-operation quota doesn't disable browsing or liking.
    assert call(service)[0] == 200


@pytest.mark.parametrize("extra",[
    "Content-Length: 2\r\nContent-Length: 2\r\n",
    "Content-Length: 2\r\nTransfer-Encoding: chunked\r\n",
    "Content-Length: 8193\r\n",
])
def test_ambiguous_or_oversized_body_rejected_before_read(service,extra):
    port = service.server_address[1]
    with socket.create_connection(("127.0.0.1",port),timeout=3) as sock:
        text = (f"POST /api/favorite HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                "Content-Type: application/json\r\nX-CSRF-Token: test-token\r\n" + extra + "\r\n")
        sock.sendall(text.encode())
        assert b" 400 " in sock.recv(4096).split(b"\r\n")[0]
    assert service.cinema.calls == 0


def test_slow_body_times_out_and_thread_limit_is_enforced(service):
    port = service.server_address[1]
    with socket.create_connection(("127.0.0.1",port),timeout=8) as sock:
        sock.sendall((f"POST /api/favorite HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
          "Content-Type: application/json\r\nX-CSRF-Token: test-token\r\nContent-Length: 2\r\n\r\n{").encode())
        assert b" 408 " in sock.recv(4096).split(b"\r\n")[0]
    # Hold all capacity slots without spawning many slow sockets.
    for _ in range(service.max_connections):
        assert service.slots.acquire(timeout=2)
    try:
        assert call(service)[0] == 503
    finally:
        for _ in range(service.max_connections): service.slots.release()
