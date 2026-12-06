"""Append-only local release snapshots, including a consistent SQLite backup."""
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from contextlib import closing
import hashlib
import json
import shutil
import sqlite3
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def snapshot(label):
    versions = ROOT.parent / "movie_catalog_lab_versions"
    stamp = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d_%H%M%S")
    target = versions / (stamp + "_" + label)
    target.mkdir(parents=True, exist_ok=False)
    database = ROOT / "data/catalog.sqlite"
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as src, closing(sqlite3.connect(target/"database.sqlite")) as dst:
        src.backup(dst)
        dst.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        dst.execute("PRAGMA journal_mode=DELETE")
        assert dst.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    ignored = {".venv", ".tmp", "__pycache__", ".pytest_cache", ".git"}
    with zipfile.ZipFile(target/"application.zip", "w", zipfile.ZIP_DEFLATED) as out:
        for path in sorted(ROOT.rglob("*")):
            relative = path.relative_to(ROOT)
            if not path.is_file() or any(p in ignored for p in relative.parts): continue
            if path.suffix in {".log"} or path.name.endswith(("-wal","-shm")) or path.name in {"demo_server.json", ".env"}: continue
            if path == database: continue
            out.write(path, (Path(ROOT.name)/relative).as_posix())
        out.write(target/"database.sqlite", "movie_catalog_lab/data/catalog.sqlite")
    prior_source = ROOT.parent/"movie_catalog_lab_source.zip"
    if prior_source.exists(): shutil.copy2(prior_source,target/"previous_source.zip")
    files = {p.name:{"bytes":p.stat().st_size,"sha256":hashlib.sha256(p.read_bytes()).hexdigest()}
             for p in target.iterdir() if p.is_file()}
    (target/"manifest.json").write_text(json.dumps({"label":label,"created":stamp,"files":files},indent=2),encoding="utf-8")
    print(target)
    return target


if __name__ == "__main__":
    import sys
    snapshot(sys.argv[1] if len(sys.argv)>1 else "snapshot")
