"""Download, validate and freeze MovieLens inputs; no inferred ratings."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
ARTIFACTS = ROOT / "artifacts"
SOURCE = "https://files.grouplens.org/datasets/movielens/ml-100k.zip"
READ_ME = "https://files.grouplens.org/datasets/movielens/ml-100k-README.txt"


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def download() -> Path:
    target = DATA / "ml-100k"
    if all((target / f).exists() for f in ["u.data", "u.item", "u.user", "u.genre", "README"]):
        return target
    DATA.mkdir(parents=True, exist_ok=True)
    archive = DATA / "ml-100k.zip"
    if not archive.exists():
        temporary = archive.with_suffix(".part")
        req = urllib.request.Request(SOURCE, headers={"User-Agent": "MovieCatalog/0.1 (course research)"})
        try:
            with urllib.request.urlopen(req, timeout=90) as response:
                payload = response.read(20_000_001)
            temporary.write_bytes(payload)
        except urllib.error.URLError:
            # Windows curl uses the OS certificate store. Never disable TLS checks.
            curl = shutil.which("curl.exe") if sys.platform == "win32" else None
            if not curl:
                raise RuntimeError(f"自动下载失败，请从 {SOURCE} 下载为 {archive} 后重试") from None
            subprocess.run([curl, "--fail", "--location", "--max-time", "90", "--silent", "--show-error", "--output", str(temporary), SOURCE], check=True, timeout=100)
        if temporary.stat().st_size > 20_000_000:
            raise ValueError("数据文件超过预期大小，已停止下载")
        with zipfile.ZipFile(temporary) as check:
            if "ml-100k/u.data" not in check.namelist():
                raise ValueError("下载内容不包含预期评分文件")
        temporary.replace(archive)
    target.mkdir(parents=True, exist_ok=True)
    # Extract explicit expected files only; never trust arbitrary ZIP member paths.
    with zipfile.ZipFile(archive) as zf:
        for name in ["u.data", "u.item", "u.user", "u.genre", "README"]:
            payload = zf.read(f"ml-100k/{name}")
            (target / name).write_bytes(payload)
    write_json(DATA / "source.json", {
        "url": SOURCE, "readme": READ_ME,
        "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "downloaded_at": datetime.now(timezone.utc).isoformat(),
        "license": "仅本地研究使用；数据不得随代码重新分发，具体以官方 README 为准。",
    })
    return target


@dataclass
class Dataset:
    ratings: pd.DataFrame
    users: pd.DataFrame
    movies: pd.DataFrame
    genres: pd.DataFrame
    movie_genres: pd.DataFrame
    report: dict

    @property
    def shape(self):
        return int(self.users.user_id.max()), int(self.movies.movie_id.max())


def load_dataset(directory: Path | None = None) -> Dataset:
    directory = directory or DATA / "ml-100k"
    ratings = pd.read_csv(directory / "u.data", sep="\t", names=["user_id", "movie_id", "rating", "timestamp"])
    users = pd.read_csv(directory / "u.user", sep="|", encoding="latin-1", names=["user_id", "age", "gender", "occupation", "zip_code"])
    movie_raw = pd.read_csv(directory / "u.item", sep="|", encoding="latin-1", header=None)
    movies = movie_raw.iloc[:, :5].copy()
    movies.columns = ["movie_id", "title", "release_date", "video_date", "imdb_url"]
    movies["release_date"] = pd.to_datetime(movies.release_date, format="%d-%b-%Y", errors="coerce").dt.strftime("%Y-%m-%d")
    movies = movies[["movie_id", "title", "release_date", "imdb_url"]].fillna("")
    genres = pd.read_csv(directory / "u.genre", sep="|", encoding="latin-1", names=["name", "genre_id"]).dropna()
    genres["genre_id"] = genres.genre_id.astype(int)
    links = []
    for row in movie_raw.itertuples(index=False, name=None):
        for g in genres.genre_id:
            if int(row[5 + g]) == 1:
                links.append({"movie_id": int(row[0]), "genre_id": int(g)})
    movie_genres = pd.DataFrame(links)
    original = len(ratings)
    valid = ratings.rating.between(1, 5) & ratings.user_id.isin(users.user_id) & ratings.movie_id.isin(movies.movie_id)
    invalid = int((~valid).sum())
    ratings = ratings.loc[valid].sort_values(["timestamp", "user_id", "movie_id"], kind="stable")
    duplicates = int(ratings.duplicated(["user_id", "movie_id"]).sum())
    ratings = ratings.drop_duplicates(["user_id", "movie_id"], keep="last").astype("int64").reset_index(drop=True)
    # Hash the clean observations rather than filesystem timestamps.
    digest = hashlib.sha256(ratings.to_csv(index=False, lineterminator="\n").encode()).hexdigest()
    report = {
        "source_rows": original, "clean_rows": len(ratings), "invalid_rows": invalid,
        "duplicates_removed": duplicates, "users": len(users), "movies": len(movies),
        "missing_release_dates": int((movies.release_date == "").sum()),
        "density": len(ratings) / (len(users) * len(movies)), "clean_sha256": digest,
    }
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    write_json(ARTIFACTS / "cleaning_report.json", report)
    return Dataset(ratings, users, movies, genres, movie_genres, report)


def split_ratings(ratings: pd.DataFrame, seed=42) -> pd.DataFrame:
    """Per-user random 70/15/15 split; static recommendation, not forecasting."""
    result = ratings.copy()
    result["subset"] = "train"
    rng = np.random.default_rng(seed)
    for _, group in result.groupby("user_id", sort=True):
        indexes = rng.permutation(group.index.to_numpy())
        n_train = max(1, int(len(indexes) * 0.70))
        n_valid = int(len(indexes) * 0.15)
        result.loc[indexes[n_train:n_train + n_valid], "subset"] = "valid"
        result.loc[indexes[n_train + n_valid:], "subset"] = "test"
    return result


def to_matrix(ratings: pd.DataFrame, shape) -> np.ndarray:
    matrix = np.zeros(shape, dtype=np.float32)
    if len(ratings):
        matrix[ratings.user_id.to_numpy(int) - 1, ratings.movie_id.to_numpy(int) - 1] = ratings.rating.to_numpy(np.float32)
    return matrix


def retain_training(ratings: pd.DataFrame, fraction: float, seed=42) -> pd.DataFrame:
    """Drop observations for fitting, retaining >=2 per user where available."""
    rng = np.random.default_rng(seed)
    indexes = []
    for _, group in ratings.groupby("user_id", sort=True):
        count = min(len(group), max(2, round(len(group) * fraction)))
        indexes.extend(rng.choice(group.index.to_numpy(), size=count, replace=False).tolist())
    return ratings.loc[indexes].copy()
