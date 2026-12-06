"""Additional hardening tests: TOTP two-factor, idle timeout, schema migration."""
import time

import pytest
from sqlalchemy import inspect, update

from engine.auth import Accounts, AuthError, IDLE_SECONDS, digest, totp_code
from engine.store import Store, sessions

PASSWORD = "first-passphrase-2026"


@pytest.fixture()
def store(tmp_path):
    store = Store(f"sqlite:///{(tmp_path / 'extra.sqlite').as_posix()}")
    yield store
    store.engine.dispose()


@pytest.fixture()
def accounts(store):
    manager = Accounts(store)
    manager.create("root_admin", PASSWORD, setup=True, local=True)
    return manager


def test_schema_gains_2fa_and_idle_columns(store):
    accounts_columns = {column["name"] for column in inspect(store.engine).get_columns("accounts")}
    session_columns = {column["name"] for column in inspect(store.engine).get_columns("account_sessions")}
    assert {"totp_secret", "totp_enabled", "totp_step"} <= accounts_columns
    assert "idle" in session_columns


def test_totp_enrollment_then_login_requires_one_shot_code(accounts):
    actor = accounts.login("root_admin", PASSWORD)
    started = accounts.start_totp(actor)
    assert started["uri"].startswith("otpauth://totp/")
    secret = started["secret"]
    step = int(time.time()) // 30
    assert accounts.enable_totp(actor, totp_code(secret, step))["enabled"]

    with pytest.raises(AuthError) as missing:
        accounts.login("root_admin", PASSWORD)
    assert missing.value.status == 401 and missing.value.totp_required

    code = totp_code(secret, step + 1)
    assert accounts.login("root_admin", PASSWORD, code=code)["username"] == "root_admin"
    # 同一个时间步不能重放
    with pytest.raises(AuthError):
        accounts.login("root_admin", PASSWORD, code=code)
    # 错码也不会放行
    with pytest.raises(AuthError):
        accounts.login("root_admin", PASSWORD, code="000000")


def test_totp_disable_requires_password(accounts):
    actor = accounts.login("root_admin", PASSWORD)
    accounts.start_totp(actor)
    step = int(time.time()) // 30
    accounts.enable_totp(actor, totp_code(accounts.start_totp(actor)["secret"], step))
    with pytest.raises(AuthError):
        accounts.disable_totp(actor, "wrong-password-1234")


def test_idle_timeout_expires_session_but_activity_keeps_it(accounts):
    actor = accounts.login("root_admin", PASSWORD)
    token, _ = accounts.issue(actor["account_id"])
    assert accounts.session(token)
    with accounts.engine.begin() as conn:
        conn.execute(update(sessions).where(sessions.c.token_hash == digest(token))
                     .values(idle=time.time() - IDLE_SECONDS - 5))
    assert accounts.session(token) is None, "空闲超时后必须失效"

    fresh, _ = accounts.issue(actor["account_id"])
    with accounts.engine.begin() as conn:
        conn.execute(update(sessions).where(sessions.c.token_hash == digest(fresh))
                     .values(idle=time.time() - 60))
    assert accounts.session(fresh), "60 秒活跃间隔不应过期"
    with accounts.engine.begin() as conn:
        idle = conn.execute(sessions.select().where(sessions.c.token_hash == digest(fresh))
                            ).mappings().first()["idle"]
    assert time.time() - idle < 5, "活跃时间应被刷新"
