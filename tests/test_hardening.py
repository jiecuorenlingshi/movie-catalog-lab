"""Hardening: login backoff, hashing gate, password change, TLS-aware cookie."""
import threading
import time

import pytest

from engine import auth as auth_module
from engine.auth import Accounts, AuthError, COOKIE
from engine.security import LocalHTTPServer, RequestBudget
from engine.store import Store, auth_events
from engine.web import CinemaHandler

PASSWORD = "first-passphrase-2026"
NEW_PASSWORD = "second-passphrase-2026"


@pytest.fixture()
def store(tmp_path):
    store = Store(f"sqlite:///{(tmp_path / 'auth.sqlite').as_posix()}")
    yield store
    store.engine.dispose()


@pytest.fixture()
def accounts(store):
    manager = Accounts(store)
    manager.create("root_admin", PASSWORD, setup=True, local=True)
    return manager


def test_repeated_failures_back_off_per_account(accounts):
    for _ in range(5):
        with pytest.raises(AuthError) as error:
            accounts.login("root_admin", "wrong-password-1234")
        assert error.value.status == 401
    with pytest.raises(AuthError) as blocked:
        accounts.login("root_admin", PASSWORD)
    assert blocked.value.status == 429
    # 其他账号不受牵连，也不能借此判断账号是否存在
    with pytest.raises(AuthError) as other:
        accounts.login("someone_else", PASSWORD)
    assert other.value.status == 401


def test_password_change_requires_old_secret_and_revokes_sessions(accounts):
    actor = accounts.login("root_admin", PASSWORD)
    token, _ = accounts.issue(actor["account_id"])
    assert accounts.session(token)
    with pytest.raises(AuthError):
        accounts.change_password(actor, "not-the-old-one", NEW_PASSWORD)
    assert accounts.session(token), "失败的改密不能吊销会话"
    accounts.change_password(actor, PASSWORD, NEW_PASSWORD)
    assert accounts.session(token) is None, "改密后旧会话必须全部失效"
    with pytest.raises(AuthError):
        accounts.login("root_admin", PASSWORD)
    assert accounts.login("root_admin", NEW_PASSWORD)["username"] == "root_admin"


def test_short_new_password_rejected(accounts):
    actor = accounts.login("root_admin", PASSWORD)
    with pytest.raises(ValueError):
        accounts.change_password(actor, PASSWORD, "short")


def test_audit_table_records_security_events(accounts):
    with pytest.raises(AuthError):
        accounts.login("root_admin", "wrong-password-1234")
    actor = accounts.login("root_admin", PASSWORD)
    accounts.change_password(actor, PASSWORD, NEW_PASSWORD)
    with accounts.engine.connect() as conn:
        kinds = [row.kind for row in conn.execute(auth_events.select()).mappings()]
    assert "login-failed" in kinds and "login-ok" in kinds and "password-changed" in kinds
    with accounts.engine.connect() as conn:
        rows = list(conn.execute(auth_events.select()).mappings())
    assert all("wrong-password" not in (row.detail or "") for row in rows)


def test_hashing_gate_caps_concurrent_scrypt(monkeypatch):
    state = {"now": 0, "peak": 0}
    lock = threading.Lock()
    original = auth_module.hashlib.scrypt

    def slow_scrypt(*args, **kwargs):
        with lock:
            state["now"] += 1
            state["peak"] = max(state["peak"], state["now"])
        time.sleep(0.15)
        with lock:
            state["now"] -= 1
        return b"x" * 32

    monkeypatch.setattr(auth_module.hashlib, "scrypt", slow_scrypt)
    threads = [threading.Thread(target=auth_module.password_hash, args=("passphrase-1234",))
               for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    monkeypatch.setattr(auth_module.hashlib, "scrypt", original)
    assert state["peak"] <= 2, f"并发哈希达到 {state['peak']}，超过闸门"


class Stub:
    request_budget = RequestBudget()
    lock = threading.RLock()


@pytest.fixture()
def proxied(store, accounts):
    class Quiet(CinemaHandler):
        def log_message(self, *args): pass

    server = LocalHTTPServer(("127.0.0.1", 0), Quiet)
    server.cinema = Stub()
    server.auth = accounts
    server.behind_proxy = True
    server.allowed_hosts = {"127.0.0.1", "localhost"}
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown(); server.server_close(); thread.join(3)


def fetch(server, proto="https"):
    import urllib.request
    url = f"http://127.0.0.1:{server.server_address[1]}/api/bootstrap"
    request = urllib.request.Request(url, headers={
        "Host": "127.0.0.1:8443", "Origin": f"{proto}://127.0.0.1:8443",
        "X-Forwarded-Host": "127.0.0.1:8443", "X-Forwarded-Proto": proto})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=20) as response:
        return response.status, response.headers


def test_cookie_is_secure_behind_https_proxy(proxied):
    status, headers = fetch(proxied, "https")
    cookie = headers.get("Set-Cookie", "")
    assert status == 200
    assert COOKIE in cookie and "Secure" in cookie and "HttpOnly" in cookie
    assert "SameSite=Strict" in cookie


def test_cookie_is_not_secure_over_plain_http(proxied):
    _, headers = fetch(proxied, "http")
    assert "Secure" not in headers.get("Set-Cookie", "")


def test_security_headers_and_server_banner(proxied):
    import urllib.request
    url = f"http://127.0.0.1:{proxied.server_address[1]}/api/health"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(urllib.request.Request(url, headers={"Host": "127.0.0.1:8501"}), timeout=20) as response:
        assert response.headers["Server"] == "Cinema"
        assert response.headers["X-Frame-Options"] == "DENY"
        assert "script-src 'self'" in response.headers["Content-Security-Policy"]
