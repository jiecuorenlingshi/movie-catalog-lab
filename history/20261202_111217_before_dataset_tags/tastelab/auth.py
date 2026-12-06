"""Accounts, opaque revocable sessions and owner-scoped collections."""
import hashlib
import re
import secrets
import time
import uuid
from sqlalchemy import select, insert, update, delete, func
from sqlalchemy.exc import IntegrityError
from .store import (accounts, sessions, settings, account_records, account_favorites,
                    personal_records, favorite_movies, now)

COOKIE = "taste_session"
SESSION_SECONDS = 8 * 3600


class AuthError(ValueError):
    def __init__(self, message, status=403):
        super().__init__(message)
        self.status = status


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def password_hash(password, salt=None):
    if not isinstance(password, str) or not 12 <= len(password) <= 128:
        raise ValueError("密码需要 12—128 个字符，可使用一句容易记住的话")
    salt = salt or secrets.token_hex(16)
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
        return {k:row[k] for k in ("account_id","username","role","active")}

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

    def login(self, username, password):
        if not isinstance(username,str): raise AuthError("账号或密码不正确",401)
        with self.engine.connect() as conn:
            row = conn.execute(select(accounts).where(accounts.c.username == username.lower())).mappings().first()
        valid = verify_password(password,row["password_hash"] if row else self.dummy)
        if not row or not valid or not row["active"]: raise AuthError("账号或密码不正确",401)
        return self.public(row)

    def issue(self, account_id=None, old_token=None):
        token = secrets.token_urlsafe(32)
        row = dict(token_hash=digest(token),account_id=account_id,csrf=secrets.token_urlsafe(32),
                   expires=time.time()+(SESSION_SECONDS if account_id else 1800))
        with self.engine.begin() as conn:
            conn.execute(delete(sessions).where(sessions.c.expires <= time.time()))
            if old_token: conn.execute(delete(sessions).where(sessions.c.token_hash == digest(old_token)))
            conn.execute(insert(sessions),row)
        return token,row

    def session(self, token):
        if not isinstance(token,str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}",token): return None
        with self.engine.connect() as conn:
            row = conn.execute(select(sessions).where(sessions.c.token_hash == digest(token),
                               sessions.c.expires > time.time())).mappings().first()
            if not row: return None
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
