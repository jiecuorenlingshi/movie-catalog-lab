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


def test_backoff_scoped_by_ip_prevents_account_lockout(accounts):
    attacker_ip = "203.0.113.5"
    owner_ip = "198.51.100.8"
    for _ in range(5):
        with pytest.raises(AuthError) as error:
            accounts.login("root_admin", "wrong-password-1234", ip=attacker_ip)
        assert error.value.status == 401
    with pytest.raises(AuthError) as blocked:
        accounts.login("root_admin", PASSWORD, ip=attacker_ip)
    assert blocked.value.status == 429
    # 真主人从正常 IP 登录不受恶意 IP 锁号影响
    actor = accounts.login("root_admin", PASSWORD, ip=owner_ip)
    assert actor["username"] == "root_admin"
    # 主人登录成功不会顺手帮攻击者 IP 解封
    with pytest.raises(AuthError) as still_blocked:
        accounts.login("root_admin", PASSWORD, ip=attacker_ip)
    assert still_blocked.value.status == 429


def test_distributed_attack_backs_off_public_but_preserves_local_admin(accounts):
    for idx in range(30):
        accounts.note_failure("root_admin", ip=f"203.0.113.{idx + 1}")
    with pytest.raises(AuthError) as blocked:
        accounts.login("root_admin", PASSWORD, ip="198.51.100.99")
    assert blocked.value.status == 429
    # 服务器本机回环运维登录始终保留应急通道
    actor = accounts.login("root_admin", PASSWORD, ip="127.0.0.1")
    assert actor["username"] == "root_admin"


def test_auth_hashing_does_not_block_browsing_lock(proxied, monkeypatch):
    import json
    import urllib.request

    in_hash = threading.Event()
    release_hash = threading.Event()
    original = auth_module.hashlib.scrypt

    def slow_scrypt(*args, **kwargs):
        in_hash.set()
        release_hash.wait(5)
        return original(*args, **kwargs)

    port = proxied.server_address[1]
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    boot_req = urllib.request.Request(f"http://127.0.0.1:{port}/api/bootstrap", headers={
        "Host": "127.0.0.1:8443", "X-Forwarded-Host": "127.0.0.1:8443", "X-Forwarded-Proto": "https"})
    with opener.open(boot_req, timeout=10) as resp:
        cookie = resp.headers.get("Set-Cookie", "").split(";", 1)[0]
        csrf = json.loads(resp.read().decode())["csrf_token"]

    monkeypatch.setattr(auth_module.hashlib, "scrypt", slow_scrypt)
    login_done = {}

    def do_login():
        body = json.dumps({"username": "root_admin", "password": PASSWORD}).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/auth/login", data=body, headers={
            "Host": "127.0.0.1:8443", "Origin": "https://127.0.0.1:8443",
            "X-Forwarded-Host": "127.0.0.1:8443", "X-Forwarded-Proto": "https",
            "Content-Type": "application/json", "X-CSRF-Token": csrf, "Cookie": cookie})
        with opener.open(req, timeout=15) as r:
            login_done["status"] = r.status

    worker = threading.Thread(target=do_login, daemon=True)
    worker.start()
    try:
        assert in_hash.wait(5), "登录请求未进入 scrypt"
        # 在 scrypt 正在执行期间，app.lock 不能被持有，其他请求必须立即响应
        t0 = time.perf_counter()
        status, _ = fetch(proxied, "https")
        elapsed = time.perf_counter() - t0
        assert status == 200 and elapsed < 1.0
    finally:
        release_hash.set()
        worker.join(10)
    assert login_done.get("status") == 200


def test_request_budget_evicts_stale_keys_under_key_flood():
    budget = RequestBudget(max_keys=16)
    for idx in range(100):
        assert budget.allow(("anonymous", f"203.0.113.{idx}"), 5, 60)
    assert len(budget.events) <= 16


def test_anonymous_session_is_stateless_and_tamper_proof(accounts):
    from sqlalchemy import func, select
    from engine.store import sessions

    token, row = accounts.issue(None)
    assert token.startswith("anon.")
    with accounts.engine.connect() as conn:
        count = conn.scalar(select(func.count()).select_from(sessions))
    assert count == 0, "匿名会话不应写入 SQLite sessions 表"
    verified = accounts.session(token)
    assert verified and verified["csrf"] == row["csrf"] and verified["account"] is None
    # 篡改签名或 CSRF 字段必须被拒绝
    parts = token.split(".")
    tampered = ".".join([parts[0], parts[1], parts[2], "0" * 32])
    assert accounts.session(tampered) is None


def test_trusted_proxies_blocks_untrusted_peer(proxied):
    import urllib.request
    proxied.trusted_proxies = {"198.51.100.40"}
    url = f"http://127.0.0.1:{proxied.server_address[1]}/api/health"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with pytest.raises(Exception):
        opener.open(urllib.request.Request(url, headers={"Host": "127.0.0.1:8501"}), timeout=3)
    proxied.trusted_proxies = {"127.0.0.1"}
    with opener.open(urllib.request.Request(url, headers={"Host": "127.0.0.1:8501"}), timeout=3) as resp:
        assert resp.status == 200


def test_server_survives_24_slow_connections(proxied):
    import socket
    import urllib.request
    port = proxied.server_address[1]
    socks = []
    try:
        for _ in range(24):
            s = socket.create_connection(("127.0.0.1", port), timeout=2)
            s.sendall(b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\n")
            socks.append(s)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(urllib.request.Request(f"http://127.0.0.1:{port}/api/health",
                                                headers={"Host": "127.0.0.1:8501"}), timeout=3) as resp:
            assert resp.status == 200
    finally:
        for s in socks:
            try:
                s.close()
            except Exception:
                pass
