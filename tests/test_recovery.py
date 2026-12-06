import pathlib
import time

import pytest

from engine import vault
from engine.auth import Accounts, AuthError, new_totp_secret, totp_code
from engine.store import Store, recovery_codes

PASSWORD = "first-passphrase-2026"


@pytest.fixture()
def store(tmp_path):
    store = Store(f"sqlite:///{(tmp_path / 'recovery.sqlite').as_posix()}")
    yield store
    store.engine.dispose()


@pytest.fixture()
def accounts(store):
    manager = Accounts(store)
    manager.create("root_admin", PASSWORD, setup=True, local=True)
    return manager


def test_vault_roundtrip_and_tamper():
    secret = new_totp_secret()
    blob = vault.protect(secret)
    assert blob != secret and secret not in blob
    assert vault.unprotect(blob) == secret
    with pytest.raises(Exception):
        vault.unprotect(blob[:-4] + "AAAA")


def test_totp_secret_is_not_stored_in_plaintext(accounts):
    actor = accounts.login("root_admin", PASSWORD)
    started = accounts.start_totp(actor)
    with accounts.engine.connect() as conn:
        stored = conn.exec_driver_sql("select totp_secret from accounts").scalar()
    assert stored and started["secret"] not in stored
    assert stored.startswith(("dpapi:v1:", "plain:v1:"))


def test_recovery_codes_are_single_use_and_hashed(accounts):
    actor = accounts.login("root_admin", PASSWORD)
    secret = accounts.start_totp(actor)["secret"]
    enabled = accounts.enable_totp(actor, totp_code(secret, int(time.time()) // 30))
    codes = enabled["recovery_codes"]
    assert len(codes) == 10 and all(len(code) == 11 and "-" in code for code in codes)

    with accounts.engine.connect() as conn:
        stored = conn.execute(recovery_codes.select()).mappings().all()
    hashes = [row["code_hash"] for row in stored]
    assert len(hashes) == 10
    assert not any(code.replace("-", "") in "".join(hashes) for code in codes)

    accounts.login("root_admin", PASSWORD, code=codes[0])
    with pytest.raises(AuthError):
        accounts.login("root_admin", PASSWORD, code=codes[0])   # 一次性
    assert accounts.login("root_admin", PASSWORD, code=codes[1])


def test_regenerating_recovery_codes_revokes_the_old_batch(accounts):
    actor = accounts.login("root_admin", PASSWORD)
    secret = accounts.start_totp(actor)["secret"]
    first = accounts.enable_totp(actor, totp_code(secret, int(time.time()) // 30))["recovery_codes"]
    second = accounts.regenerate_recovery(actor, PASSWORD)["codes"]
    assert set(first).isdisjoint(second)
    with pytest.raises(AuthError):
        accounts.login("root_admin", PASSWORD, code=first[0])
    assert accounts.login("root_admin", PASSWORD, code=second[0])


def test_login_backoff_survives_restart(store, accounts):
    for _ in range(5):
        with pytest.raises(AuthError):
            accounts.login("root_admin", "wrong-password-1234")
    restarted = Accounts(store)   # 新实例 = 重启后的进程
    with pytest.raises(AuthError) as blocked:
        restarted.login("root_admin", PASSWORD)
    assert blocked.value.status == 429


def test_recovery_requires_correct_password(accounts):
    actor = accounts.login("root_admin", PASSWORD)
    with pytest.raises(AuthError):
        accounts.regenerate_recovery(actor, "wrong-password-1234")
