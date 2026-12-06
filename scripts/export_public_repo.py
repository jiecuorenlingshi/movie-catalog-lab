"""Export a publishable copy of the project (no personal data, no secrets).

    python scripts/export_public_repo.py --out D:\\dist\\movie-catalog-lab
"""
import argparse
import pathlib
import re
import shutil

ROOT = pathlib.Path(__file__).resolve().parents[1]

INCLUDE_DIRS = ["engine", "tests", "scripts", "deploy", "sql", "formal", "docs", "web"]
INCLUDE_FILES = ["README.md", "app.py", "requirements.txt", "requirements-lock.txt", "requirements-dev.txt",
                 ".gitignore", "启动演示.cmd", "启动局域网多人版.cmd", "启动反向代理版.cmd",
                 "安装依赖.cmd", "训练与实验.cmd"]
SKIP_PARTS = {".venv", "__pycache__", ".pytest_cache", ".tmp", "artifacts", "data", "certs"}
SKIP_SUFFIX = {".sqlite", ".pyc", ".pem", ".key", ".pfx", ".zip"}
SKIP_NAMES = {"movie.crt", "movie.key"}

# 个人/环境信息替换成占位符
REPLACE = [
    ("117.55.228.109", "<ENTRY_IP>"),
    ("117-55-228-109.sslip.io", "<ENTRY_HOST>"),
    ("<HOME_TAILSCALE_IP>", "<HOME_TAILSCALE_IP>"),
    ("<LAN_IP>", "<LAN_IP>"),
    ("id_ed25519", "id_ed25519"),
    ("C:\\Users\\29751\\Desktop\\新建文件夹\\movie_catalog_lab", "<PROJECT_ROOT>"),
    ("C:\\nginx", "<NGINX_HOME>"),
]

# 绝对不该出现在公开仓库里的字符串：发现就跳过该文件并报告
FORBIDDEN = ["<REDACTED>", "Htz20070615", "password_hash=", "BEGIN OPENSSH PRIVATE KEY"]


def keep(rel: pathlib.Path) -> bool:
    if any(part in SKIP_PARTS for part in rel.parts):
        return False
    if rel.suffix.lower() in SKIP_SUFFIX or rel.name in SKIP_NAMES:
        return False
    if rel.suffix.lower() in {".jpg", ".jpeg", ".png"} and rel.parts[0] == "web":
        return False  # 海报图片不随仓库分发
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    out = pathlib.Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    copied, skipped, sanitized = 0, [], 0
    for name in INCLUDE_DIRS:
        source_dir = ROOT / name
        for path in sorted(source_dir.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(ROOT)
            if not keep(rel):
                skipped.append(str(rel))
                continue
            text = path.read_bytes()
            try:
                content = text.decode("utf-8")
            except UnicodeDecodeError:
                target = out / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(text)
                copied += 1
                continue
            if any(word in content for word in FORBIDDEN):
                skipped.append(f"{rel} (含敏感串)")
                continue
            for old, new in REPLACE:
                if old in content:
                    content = content.replace(old, new)
                    sanitized += 1
            target = out / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            copied += 1

    for name in INCLUDE_FILES:
        source = ROOT / name
        if not source.exists():
            continue
        content = source.read_text(encoding="utf-8")
        for old, new in REPLACE:
            content = content.replace(old, new)
        (out / name).write_text(content, encoding="utf-8")
        copied += 1

    print(f"exported {copied} files to {out}")
    print(f"sanitized {sanitized} string occurrences")
    if skipped:
        print(f"skipped {len(skipped)} files, for example:")
        for item in skipped[:12]:
            print("  -", item)


if __name__ == "__main__":
    main()
