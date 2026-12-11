"""Reset one account's password on the server machine (local admin tool).

    python scripts/reset_password.py --username 13979420615
    python scripts/reset_password.py --username zjx --password "新的口令至少十二位"
    python scripts/reset_password.py --username zjx --dry-run

写入前会把旧哈希备份到 artifacts/password_resets/，并吊销该账号的全部会话。
"""
import argparse
import json
import pathlib
import secrets
import string
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.auth import password_hash  # noqa: E402
from engine.store import Store, accounts, auth_events, sessions  # noqa: E402
from sqlalchemy import delete, select, update  # noqa: E402


def random_password(length=20):
    alphabet = string.ascii_letters + string.digits + "-_"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--username", required=True)
    parser.add_argument("--password", help="不给就生成一个 20 位随机口令")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--database", help="覆盖数据库连接串（默认用 data/catalog.sqlite）")
    args = parser.parse_args()

    store = Store(args.database)
    with store.engine.connect() as conn:
        row = conn.execute(select(accounts).where(
            accounts.c.username == args.username.lower())).mappings().first()
    if not row:
        raise SystemExit(f"没有这个账号：{args.username}")

    password = args.password or random_password()
    if len(password) < 12:
        raise SystemExit("口令至少 12 位")

    print(f"账号：{row['username']}（{row['role']}）")
    print(f"新口令：{password}")
    if args.dry_run:
        print("--dry-run：未写入")
        return

    backup_dir = ROOT / "artifacts" / "password_resets"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    backup = backup_dir / f"{row['username']}_{stamp}.json"
    backup.write_text(json.dumps({
        "username": row["username"],
        "account_id": row["account_id"],
        "old_password_hash": row["password_hash"],
        "reset_at": stamp,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    encoded = password_hash(password)
    with store.engine.begin() as conn:
        conn.execute(update(accounts).where(accounts.c.account_id == row["account_id"])
                     .values(password_hash=encoded))
        revoked = conn.execute(delete(sessions).where(sessions.c.account_id == row["account_id"])).rowcount
        conn.execute(auth_events.insert().values(
            ts=time.time(), kind="password-reset", username=row["username"],
            ip="local", detail=f"本地重置，已吊销 {revoked} 个会话"))

    print(f"已重置；旧哈希备份：{backup}")
    print(f"已吊销会话：{revoked}")
    print("登录后请立刻在账号面板改成自己的口令。")


if __name__ == "__main__":
    main()
