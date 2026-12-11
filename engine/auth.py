"""Accounts, opaque revocable sessions and owner-scoped collections."""
import base64
import hashlib
import hmac
import re
import secrets
import struct
import threading
import time
import uuid
from sqlalchemy import select, insert, update, delete, func
from sqlalchemy.exc import IntegrityError
from . import vault
from .store import (accounts, sessions, settings, account_records, account_favorites,
                    auth_events, login_failures, recovery_codes, personal_records,
                    favorite_movies, now)

COOKIE = "catalog_session"
SESSION_SECONDS = 8 * 3600
IDLE_SECONDS = 2 * 3600
TOTP_STEP = 30
TOTP_DIGITS = 6
# 每次 scrypt 约 128 MB；只允许两个并发，避免一轮登录洪水把内存顶满。
_HASH_SLOTS = threading.BoundedSemaphore(2)


class AuthError(ValueError):
    def __init__(self, message, status=403):
        super().__init__(message)
        self.status = status


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def new_totp_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def totp_code(secret, step):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{value % 10 ** TOTP_DIGITS:0{TOTP_DIGITS}d}"


def totp_match(secret, code, last_step=0, window=1):
    """Return the matched time step, or None. Rejects reused steps."""
    if not secret or not isinstance(code, str):
        return None
    code = code.strip().replace(" ", "")
    if not re.fullmatch(r"\d{%d}" % TOTP_DIGITS, code):
        return None
    now = int(time.time()) // TOTP_STEP
    for step in range(now - window, now + window + 1):
        if step <= (last_step or 0):
            continue
        if hmac.compare_digest(code, totp_code(secret, step)):
            return step
    return None


def password_hash(password, salt=None):
    if not isinstance(password, str) or not 12 <= len(password) <= 128:
        raise ValueError("密码需要 12—128 个字符，可使用一句容易记住的话")
    salt = salt or secrets.token_hex(16)
    with _HASH_SLOTS:
        key = hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=131072,r=8,p=1,
                             maxmem=192*1024*1024,dklen=32)
    return f"scrypt$131072$8$1${salt}${key.hex()}"


def verify_password(password, encoded):
    if not isinstance(password,str) or not 12 <= len(password) <= 128: return False
    try:
        return secrets.compare_digest(password_hash(password,encoded.split("$")[4]),encoded)
    except (ValueError,IndexError): return False


class Accounts:
    def __init__(self, store):
        self.store = store
        self.engine = store.engine
        # Constant dummy work for unknown usernames, once per service instance.
        self.dummy = password_hash(secrets.token_urlsafe(24))

    def initialized(self):
        with self.engine.connect() as conn:
            return conn.scalar(select(settings.c.value).where(settings.c.name == "admin_initialized")) is not None

    def public(self, row):
        return {k:row[k] for k in ("account_id","username","role","active")} | {
            "totp_enabled": bool(row.get("totp_enabled"))}

    def create(self, username, password, *, setup=False, local=False):
        if not isinstance(username,str) or not re.fullmatch(r"[a-zA-Z0-9_]{3,24}",username):
            raise ValueError("账号使用 3—24 位字母、数字或下划线")
        username = username.lower()
        if setup and not local: raise AuthError("请在服务器本机初始化管理员")
        if not setup and not self.initialized(): raise AuthError("请先由服务器本机创建管理员")
        encoded = password_hash(password)
        row = dict(account_id=uuid.uuid4().hex,username=username,password_hash=encoded,
                   role="admin" if setup else "member",active=True,created_at=now())
        try:
            with self.engine.begin() as conn:
                if setup:
                    conn.execute(insert(settings),dict(name="admin_initialized",value=row["account_id"]))
                conn.execute(insert(accounts),row)
        except IntegrityError:
            raise ValueError("账号已存在，或管理员已经初始化") from None
        return self.public(row)

    # 失败次数按账号累计（含不存在的账号，避免用它做枚举）；窗口 15 分钟。
    BACKOFF = ((12, 900), (8, 300), (5, 60))
    FAILURE_WINDOW = 900

    def backoff(self, username):
        if not isinstance(username, str): return 0
        cutoff = time.time() - self.FAILURE_WINDOW
        with self.engine.connect() as conn:
            count = conn.scalar(select(func.count()).select_from(login_failures).where(
                login_failures.c.username == username.lower(), login_failures.c.ts > cutoff)) or 0
        for need, seconds in self.BACKOFF:
            if count >= need: return seconds
        return 0

    def note_failure(self, username, ip=None):
        if not isinstance(username, str): return
        name = username.lower()[:64]
        with self.engine.begin() as conn:
            conn.execute(delete(login_failures).where(login_failures.c.ts < time.time() - 86400))
            conn.execute(insert(login_failures), dict(username=name, ts=time.time()))
        self.audit("login-failed", name[:32], ip)

    def clear_failures(self, username):
        if isinstance(username, str):
            with self.engine.begin() as conn:
                conn.execute(delete(login_failures).where(login_failures.c.username == username.lower()))

    def audit(self, kind, username=None, ip=None, detail=""):
        try:
            with self.engine.begin() as conn:
                conn.execute(insert(auth_events), dict(ts=time.time(), kind=kind,
                    username=username, ip=ip, detail=str(detail)[:200]))
        except Exception:
            pass

    def start_totp(self, account):
        secret = new_totp_secret()
        with self.engine.begin() as conn:
            conn.execute(update(accounts).where(accounts.c.account_id == account["account_id"])
                         .values(totp_secret=vault.protect(secret), totp_enabled=False, totp_step=0))
        self.audit("totp-started", account.get("username"))
        label = f"movie-catalog:{account.get('username')}"
        return {"secret": secret,
                "uri": f"otpauth://totp/{label}?secret={secret}&issuer=movie-catalog&digits=6&period=30"}

    @staticmethod
    def _totp_secret(row):
        try:
            return vault.unprotect(row["totp_secret"]) if row["totp_secret"] else None
        except (ValueError, OSError):
            return None

    def issue_recovery_codes(self, account, count=10):
        """Return the plaintext codes once; only SHA-256 hashes stay in the database."""
        fresh = [secrets.token_hex(5).upper() for _ in range(count)]
        rows = [dict(account_id=account["account_id"],
                     code_hash=hashlib.sha256(code.encode()).hexdigest(),
                     created_at=time.time()) for code in fresh]
        with self.engine.begin() as conn:
            conn.execute(delete(recovery_codes).where(recovery_codes.c.account_id == account["account_id"]))
            conn.execute(insert(recovery_codes), rows)
        return ["-".join([code[:5], code[5:]]) for code in fresh]

    def regenerate_recovery(self, account, password, ip=None):
        with self.engine.connect() as conn:
            row = conn.execute(select(accounts).where(
                accounts.c.account_id == account["account_id"])).mappings().first()
        if not row or not verify_password(password, row["password_hash"]):
            raise AuthError("当前密码不正确", 403)
        codes = self.issue_recovery_codes(row)
        self.audit("recovery-regenerated", row["username"], ip)
        return {"codes": codes}

    def use_recovery_code(self, account_id, code):
        if not isinstance(code, str): return False
        normalized = re.sub(r"[^0-9A-Z]", "", code.upper())
        if len(normalized) != 10: return False
        digest_value = hashlib.sha256(normalized.encode()).hexdigest()
        with self.engine.begin() as conn:
            row = conn.execute(select(recovery_codes.c.code_hash).where(
                recovery_codes.c.code_hash == digest_value,
                recovery_codes.c.account_id == account_id,
                recovery_codes.c.used_at.is_(None))).first()
            if not row: return False
            conn.execute(update(recovery_codes).where(recovery_codes.c.code_hash == digest_value)
                         .values(used_at=time.time()))
        return True

    def enable_totp(self, account, code, ip=None):
        with self.engine.connect() as conn:
            row = conn.execute(select(accounts).where(
                accounts.c.account_id == account["account_id"])).mappings().first()
        secret = self._totp_secret(row)
        if not secret:
            raise AuthError("请先生成两步验证密钥", 400)
        step = totp_match(secret, code, row["totp_step"] or 0)
        if step is None:
            raise AuthError("验证码不正确", 403)
        with self.engine.begin() as conn:
            conn.execute(update(accounts).where(accounts.c.account_id == account["account_id"])
                         .values(totp_enabled=True, totp_step=step))
        codes = self.issue_recovery_codes(row)
        self.audit("totp-enabled", row["username"], ip)
        return {"enabled": True, "recovery_codes": codes}

    def disable_totp(self, account, password, ip=None):
        with self.engine.connect() as conn:
            row = conn.execute(select(accounts).where(
                accounts.c.account_id == account["account_id"])).mappings().first()
        if not row or not verify_password(password, row["password_hash"]):
            self.audit("totp-disable-failed", row["username"] if row else None, ip, "密码不正确")
            raise AuthError("当前密码不正确", 403)
        with self.engine.begin() as conn:
            conn.execute(update(accounts).where(accounts.c.account_id == account["account_id"])
                         .values(totp_secret=None, totp_enabled=False, totp_step=None))
        self.audit("totp-disabled", row["username"], ip)
        return {"enabled": False}

    def change_password(self, account, old, new, ip=None):
        with self.engine.connect() as conn:
            row = conn.execute(select(accounts).where(
                accounts.c.account_id == account["account_id"])).mappings().first()
        if not row: raise AuthError("账号不存在", 401)
        if not verify_password(old, row["password_hash"]):
            self.audit("password-change-failed", row["username"], ip, "旧密码不正确")
            raise AuthError("当前密码不正确", 403)
        encoded = password_hash(new)
        with self.engine.begin() as conn:
            conn.execute(update(accounts).where(accounts.c.account_id == row["account_id"])
                         .values(password_hash = encoded))
            conn.execute(delete(sessions).where(sessions.c.account_id == row["account_id"]))
        self.audit("password-changed", row["username"], ip)
        return {"changed": True}

    def login(self, username, password, ip=None, code=None):
        if not isinstance(username,str): raise AuthError("账号或密码不正确",401)
        wait = self.backoff(username)
        if wait: raise AuthError(f"尝试过于频繁，请 {wait} 秒后再试", 429)
        with self.engine.connect() as conn:
            row = conn.execute(select(accounts).where(accounts.c.username == username.lower())).mappings().first()
        valid = verify_password(password,row["password_hash"] if row else self.dummy)
        if not row or not valid or not row["active"]:
            self.note_failure(username, ip)
            raise AuthError("账号或密码不正确",401)
        recovery_used = False
        if row["totp_enabled"]:
            secret = self._totp_secret(row)
            step = totp_match(secret, code, row["totp_step"] or 0) if secret else None
            if step is None:
                if not self.use_recovery_code(row["account_id"], code):
                    self.note_failure(username, ip)
                    error = AuthError("两步验证码不正确", 401)
                    error.totp_required = True
                    raise error
                recovery_used = True
                self.audit("recovery-used", row["username"], ip)
            else:
                with self.engine.begin() as conn:
                    conn.execute(update(accounts).where(accounts.c.account_id == row["account_id"])
                                 .values(totp_step=step))
        self.clear_failures(username)
        self.audit("login-ok", row["username"], ip)
        result = self.public(row)
        result["recovery_used"] = recovery_used
        return result

    def issue(self, account_id=None, old_token=None):
        token = secrets.token_urlsafe(32)
        now = time.time()
        row = dict(token_hash=digest(token),account_id=account_id,csrf=secrets.token_urlsafe(32),
                   expires=now+(SESSION_SECONDS if account_id else 1800),idle=now)
        with self.engine.begin() as conn:
            conn.execute(delete(sessions).where(sessions.c.expires <= time.time()))
            if old_token: conn.execute(delete(sessions).where(sessions.c.token_hash == digest(old_token)))
            conn.execute(insert(sessions),row)
        return token,row

    def session(self, token):
        if not isinstance(token,str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}",token): return None
        now = time.time()
        with self.engine.connect() as conn:
            row = conn.execute(select(sessions).where(sessions.c.token_hash == digest(token),
                               sessions.c.expires > now)).mappings().first()
            if not row: return None
            idle = row.get("idle")
            if idle is None:
                idle = row["expires"] - (SESSION_SECONDS if row["account_id"] else 1800)
            if now - idle > IDLE_SECONDS:
                return None
            if now - idle > 30:
                # 每次请求都写库太吵，最多每 30 秒刷新一次活跃时间。
                with self.engine.begin() as write:
                    write.execute(update(sessions).where(sessions.c.token_hash == digest(token)).values(idle=now))
            result = dict(row)
            if row["account_id"]:
                account = conn.execute(select(accounts).where(accounts.c.account_id == row["account_id"],
                                           accounts.c.active.is_(True))).mappings().first()
                if not account: return None
                result["account"] = self.public(account)
            else: result["account"] = None
            return result

    def revoke(self, token):
        if token:
            with self.engine.begin() as conn:
                conn.execute(delete(sessions).where(sessions.c.token_hash == digest(token)))

    def list_accounts(self):
        with self.engine.connect() as conn:
            return [self.public(r) for r in conn.execute(select(accounts).order_by(accounts.c.created_at)).mappings()]

    def set_active(self, actor, target, active):
        if actor["role"] != "admin": raise AuthError("需要管理员权限")
        if type(active) is not bool: raise ValueError("状态必须为 true 或 false")
        with self.engine.begin() as conn:
            row = conn.execute(select(accounts).where(accounts.c.account_id == target)).mappings().first()
            if not row or row["role"] == "admin": raise ValueError("不能通过此入口停用管理员")
            conn.execute(update(accounts).where(accounts.c.account_id == target).values(active=active))
            conn.execute(delete(sessions).where(sessions.c.account_id == target))

    def legacy_status(self):
        with self.engine.connect() as conn:
            return {"claimed":conn.scalar(select(settings.c.value).where(settings.c.name == "legacy_claimed")) is not None,
                    "records":conn.scalar(select(func.count()).select_from(personal_records)),
                    "favorites":conn.scalar(select(func.count()).select_from(favorite_movies).where(favorite_movies.c.liked.is_(True)))}

    def claim_legacy(self, actor, *, local):
        if actor["role"] != "admin" or not local: raise AuthError("旧档案只能由管理员在服务器本机认领")
        try:
            with self.engine.begin() as conn:
                conn.execute(insert(settings),dict(name="legacy_claimed",value=actor["account_id"]))
                if conn.scalar(select(func.count()).select_from(account_records).where(account_records.c.account_id == actor["account_id"])):
                    raise ValueError("请在新管理员账号尚无观影记录时认领，避免覆盖")
                for row in conn.execute(select(personal_records)).mappings():
                    values = dict(row); values.update(record_id=uuid.uuid4().hex,account_id=actor["account_id"])
                    conn.execute(insert(account_records),values)
                for row in conn.execute(select(favorite_movies)).mappings():
                    old = conn.execute(select(account_favorites).where(account_favorites.c.account_id == actor["account_id"],
                                    account_favorites.c.movie_id == row["movie_id"])).first()
                    if not old: conn.execute(insert(account_favorites),dict(row,account_id=actor["account_id"]))
        except IntegrityError: raise ValueError("旧档案已经认领，不能重复迁移") from None


class ScopedStore:
    def __init__(self, store, account_id):
        self.base,self.account_id = store,account_id
    def __getattr__(self,name): return getattr(self.base,name)
    def favorites(self):
        with self.engine.connect() as conn:
            return [dict(r) for r in conn.execute(select(account_favorites).where(
                account_favorites.c.account_id == self.account_id,account_favorites.c.liked.is_(True))
                .order_by(account_favorites.c.updated_at.desc(),account_favorites.c.movie_id)).mappings()]
    def set_favorite(self,movie_id,liked):
        if type(liked) is not bool: raise ValueError("喜欢状态必须为 true 或 false")
        with self.engine.begin() as conn:
            condition = (account_favorites.c.account_id == self.account_id) & (account_favorites.c.movie_id == movie_id)
            old = conn.execute(select(account_favorites.c.liked).where(condition)).first()
            if old is None:
                conn.execute(insert(account_favorites),dict(account_id=self.account_id,movie_id=movie_id,liked=liked,updated_at=now()))
            elif old.liked != liked:
                conn.execute(update(account_favorites).where(condition).values(liked=liked,updated_at=now()))
