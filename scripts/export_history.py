"""Extract sanitized source-only snapshots of every historical version.

    python scripts/export_history.py --out dist/movie-catalog-lab/history
"""
import argparse
import pathlib
import shutil
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
VERSIONS = ROOT.parent / "movie_catalog_lab_versions"

TEXT_EXT = {".py", ".js", ".cjs", ".css", ".html", ".md", ".json", ".toml", ".cmd",
            ".tla", ".cfg", ".txt", ".sql", ".gitignore", ".svg"}
SKIP_SUFFIX = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".sqlite", ".zip", ".pyc",
               ".log", ".pem", ".key", ".woff", ".woff2", ".ttf"}

SANITIZE = [
    ("117.55.228.109", "<ENTRY_IP>"),
    ("117-55-228-109.sslip.io", "<ENTRY_HOST>"),
    ("TAILSCALE_IP_PLACEHOLDER", "<HOME_TAILSCALE_IP>"),
    ("LAN_IP_PLACEHOLDER", "<LAN_IP>"),
    ("REDACTED_PASSWORD", "<REDACTED>"),
    ("REDACTED_PASSWORD", "<REDACTED>"),
    ("C:\\Users\\29751", "<USER_HOME>"),
]

DESCRIPTIONS = {
    "single_user_security": "单人版 + 本地安全加固（CSRF、Host/Origin 校验、导入协议）",
    "lan_accounts_v1": "局域网多人账号版：注册登录、独立档案、管理员管理",
    "before_dataset_tags": "增加通用电影标签之前",
    "dataset_tags_v1": "通用电影标签 v1：18 种类型、外部数据集映射",
    "before_tls_hardening": "TLS 与账号加固之前",
    "tls_hardening_v1": "nginx HTTPS、Secure Cookie、登录退避、改密、审计表",
    "two_factor_v1": "TOTP 两步验证、会话空闲超时、旧库自动补列",
    "before_recovery_and_backoff": "恢复码与持久退避之前",
    "recovery_codes_v1": "DPAPI 加密 TOTP 密钥、一次性恢复码、退避持久化",
    "public_entry_v1": "VPS + Caddy 公网入口、SSH 反向隧道、局域网私网放行",
}


def describe(name):
    for key, text in DESCRIPTIONS.items():
        if key in name:
            return text
    return "历史快照"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    out = pathlib.Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    rows, total = [], 0
    for version_dir in sorted(VERSIONS.iterdir()):
        if not version_dir.is_dir() or "historical" in version_dir.name:
            continue
        archive = version_dir / "previous_source.zip"
        if not archive.exists():
            archive = version_dir / "application.zip"
        if not archive.exists():
            continue
        target = out / version_dir.name
        count = 0
        with zipfile.ZipFile(archive) as zf:
            for entry in zf.infolist():
                if entry.is_dir():
                    continue
                inner = pathlib.PurePosixPath(entry.filename)
                if any(part in {".venv", "__pycache__", "data", "artifacts"} for part in inner.parts):
                    continue
                if inner.suffix.lower() in SKIP_SUFFIX:
                    continue
                if inner.suffix.lower() == "" and inner.name not in {".gitignore"}:
                    continue
                relative = pathlib.PurePosixPath(*inner.parts[1:])  # 去掉 movie_catalog_lab/ 前缀
                if not relative.parts:
                    continue
                try:
                    text = zf.read(entry).decode("utf-8")
                except UnicodeDecodeError:
                    continue
                for old, new in SANITIZE:
                    text = text.replace(old, new)
                destination = target / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_text(text, encoding="utf-8")
                count += 1
        size = sum(p.stat().st_size for p in target.rglob("*")) if count else 0
        total += size
        rows.append((version_dir.name, describe(version_dir.name), count, size))

    lines = ["# 历史版本（仅源码）", "",
             "每个目录是一次历史快照的源码，已剔除数据库、实验产物、海报图片，",
             "并把内网地址、主机名与凭据替换为占位符。", "",
             "| 版本 | 内容 | 文件数 | 大小 |", "| --- | --- | --- | --- |"]
    for name, desc, count, size in rows:
        lines.append(f"| `{name}` | {desc} | {count} | {size/1024:.0f} KB |")
    (out / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"exported {len(rows)} versions, {total/1024/1024:.1f} MB total")
    for name, desc, count, size in rows:
        print(f"  {name:45s} {count:4d} files {size/1024:6.0f} KB")


if __name__ == "__main__":
    main()
