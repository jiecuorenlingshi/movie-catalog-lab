"""Package only source and documentation; exclude research data and local state."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
excluded = {".venv", ".tmp", ".git", "__pycache__", ".pytest_cache", "data", "artifacts"}
output = ROOT.parent / "movie_catalog_lab_source.zip"
files = [p for p in ROOT.rglob("*") if p.is_file() and not any(part in excluded for part in p.relative_to(ROOT).parts)
         and p.name != ".env" and not p.name.endswith(".log")]
with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
    for path in sorted(files):
        archive.write(path, (Path(ROOT.name) / path.relative_to(ROOT)).as_posix())
print(f"{output}\n{len(files)} source files; {output.stat().st_size:,} bytes")
