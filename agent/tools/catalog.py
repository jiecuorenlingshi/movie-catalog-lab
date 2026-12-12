"""Read the published database and model without initializing the original Store."""
from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from threading import Lock
from zipfile import BadZipFile

from agent.config import PROJECT_ROOT

GENRE_ALIASES = {
    "动作": "Action", "冒险": "Adventure", "动画": "Animation", "儿童": "Children's",
    "喜剧": "Comedy", "犯罪": "Crime", "纪录片": "Documentary", "剧情": "Drama",
    "奇幻": "Fantasy", "黑色电影": "Film-Noir", "恐怖": "Horror", "歌舞": "Musical",
    "悬疑": "Mystery", "爱情": "Romance", "科幻": "Sci-Fi", "惊悚": "Thriller",
    "战争": "War", "西部": "Western", "未知": "unknown",
}
GENRE_DISPLAY = {value.casefold(): key for key, value in GENRE_ALIASES.items()}


class CatalogueError(RuntimeError):
    pass


def sqlite_source(database_url):
    if not database_url:
        path = PROJECT_ROOT / "data" / "catalog.sqlite"
    else:
        value = database_url.removeprefix("sqlite:///")
        if not value or value == ":memory:":
            raise CatalogueError("请指定已存在的 SQLite 文件")
        path = (PROJECT_ROOT / value).resolve()
    if not path.is_file():
        raise CatalogueError(f"找不到 SQLite 数据库 {path}")
    return path.as_uri() + "?mode=ro"


def postgres_source(database_url):
    try:
        from sqlalchemy import create_engine, event, text
        from sqlalchemy.exc import SQLAlchemyError
    except ImportError:
        raise CatalogueError("请安装 agent/requirements.txt 中的 PostgreSQL 依赖") from None

    if database_url.startswith("postgresql://"):
        database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    try:
        engine = create_engine(database_url, connect_args={"connect_timeout": 5})
    except (SQLAlchemyError, ImportError, ValueError) as exc:
        raise CatalogueError(f"PostgreSQL 配置无法使用（{type(exc).__name__}）") from None

    @event.listens_for(engine, "begin")
    def read_only_transaction(connection):
        connection.exec_driver_sql("SET TRANSACTION READ ONLY")

    return engine, text, SQLAlchemyError


def title_key(title):
    return " ".join(re.findall(r"[^\W_]+", title.casefold()))


class ReadOnlyCatalogue:
    def __init__(self, database_url="", manifest_path=None):
        self.sqlite_uri = None
        self.postgres = None
        if not database_url or database_url.startswith("sqlite:///"):
            self.sqlite_uri = sqlite_source(database_url)
        elif database_url.startswith(("postgresql://", "postgresql+psycopg://")):
            self.postgres = postgres_source(database_url)
        else:
            raise CatalogueError("请使用 sqlite:/// 或 postgresql:// 数据库地址")
        self.manifest_path = manifest_path or PROJECT_ROOT / "artifacts" / "latest.json"
        self.model = None
        self.model_key = None
        self.model_lock = Lock()
        try:
            self._load_catalogue()
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.postgres:
            self.postgres[0].dispose()

    def _rows(self, statement, **params):
        if self.sqlite_uri:
            try:
                with closing(sqlite3.connect(self.sqlite_uri, uri=True, timeout=5)) as connection:
                    connection.row_factory = sqlite3.Row
                    return connection.execute(statement, params).fetchall()
            except sqlite3.Error as exc:
                raise CatalogueError(self._query_error(exc)) from None
        engine, sql_text, error_type = self.postgres
        try:
            with engine.connect() as connection:
                return connection.execute(sql_text(statement), params).mappings().all()
        except error_type as exc:
            raise CatalogueError(self._query_error(exc)) from None

    @staticmethod
    def _query_error(exc):
        return f"只读查询失败（{type(exc).__name__}）。请检查数据库路径、权限和原工程表结构。"

    def _load_catalogue(self):
        genres = defaultdict(list)
        for row in self._rows("SELECT mg.movie_id,g.name FROM movie_genres mg JOIN genres g ON mg.genre_id=g.genre_id ORDER BY g.genre_id"):
            genres[row["movie_id"]].append(row["name"])
        self.genre_names = {row["name"].casefold(): row["name"] for row in self._rows("SELECT name FROM genres")}
        self.movies = {}
        for row in self._rows("SELECT movie_id,title,release_date FROM movies ORDER BY movie_id"):
            movie_id, title = row["movie_id"], row["title"]
            match = re.search(r"\((\d{4})\)$", title) or re.match(r"(\d{4})-", row["release_date"] or "")
            self.movies[movie_id] = {"id": movie_id, "title": title,
                                     "year": int(match[1]) if match else None,
                                     "genre_keys": genres[movie_id],
                                     "genres": [GENRE_DISPLAY.get(g.casefold(), g) for g in genres[movie_id]]}
        self.aliases = {}
        try:
            assets = json.loads((PROJECT_ROOT / "web" / "assets" / "posters.json").read_text(encoding="utf-8-sig"))
            for movie_id in self.movies:
                entry = assets.get(str(movie_id), {})
                if isinstance(entry, dict) and isinstance(entry.get("title_zh"), str):
                    self.aliases[movie_id] = entry["title_zh"]
        except (OSError, ValueError, AttributeError):
            pass  # Aliases are optional, the database title remains authoritative.

    def validate_user(self, user_id):
        if type(user_id) is not int or user_id < 1:
            raise ValueError("请输入正整数 MovieLens 用户 ID")
        if not self._rows("SELECT user_id FROM users WHERE user_id=:user_id", user_id=user_id):
            raise ValueError(f"数据库中没有 MovieLens 用户 {user_id}")

    def validate_profile(self, profile):
        """Validate a MovieLens demo id or an authenticated website account id."""
        if type(profile) is int:
            self.validate_user(profile)
            return
        if not isinstance(profile, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", profile):
            raise ValueError("网站账号标识无效")
        rows = self._rows(
            "SELECT account_id FROM accounts WHERE account_id=:account_id AND active=TRUE",
            account_id=profile,
        )
        if not rows:
            raise ValueError("当前网站账号不存在或已停用")

    def profile_identity(self, profile):
        if type(profile) is int:
            self.validate_user(profile)
            return {"kind": "movielens", "label": f"MovieLens 演示用户 #{profile}"}
        self.validate_profile(profile)
        row = self._rows(
            "SELECT username FROM accounts WHERE account_id=:account_id",
            account_id=profile,
        )[0]
        return {"kind": "account", "label": f"网站账号 {row['username']}"}

    @staticmethod
    def _keys(movie, alias=""):
        title = movie["title"]
        bare = re.sub(r"\s*\(\d{4}\)$", "", title)
        natural = re.sub(r"^(.*), (The|A|An)$", r"\2 \1", bare)
        return [title_key(value) for value in (title, bare, natural, f"{natural} {movie['year'] or ''}", alias) if value]

    def search_movies(self, query):
        if query.isdecimal() and len(query) <= 9:
            movie = self.movies.get(int(query))
            return [movie] if movie else []
        query_key = title_key(query)
        if not query_key:
            return []
        exact, partial = [], []
        for movie in self.movies.values():
            keys = self._keys(movie, self.aliases.get(movie["id"], ""))
            if query_key in keys:
                exact.append(movie)
            elif any(query_key in key for key in keys):
                partial.append(movie)
        return (exact or partial)[:12]

    def _matching_movies(self, genre, exclude_genre, year_from, year_to):
        def normalize(name):
            if name is None:
                return None
            key = GENRE_ALIASES.get(name, name).casefold()
            if key not in self.genre_names:
                raise ValueError(f"数据库中没有影片类型“{name}”")
            return self.genre_names[key]

        include, exclude = normalize(genre), normalize(exclude_genre)
        return {movie_id for movie_id, movie in self.movies.items()
                if (include is None or include in movie["genre_keys"])
                and (exclude is None or exclude not in movie["genre_keys"])
                and (year_from is None or (movie["year"] or 0) >= year_from)
                and (year_to is None or movie["year"] is not None and movie["year"] <= year_to)}

    def _ratings(self, user_id):
        return self._rows("SELECT movie_id,rating,timestamp FROM ratings WHERE user_id=:user_id", user_id=user_id)

    @staticmethod
    def _decode_genres(value):
        if isinstance(value, list):
            return value
        if isinstance(value, str):
            try:
                decoded = json.loads(value)
            except ValueError:
                decoded = []
            if isinstance(decoded, list):
                return [item for item in decoded if isinstance(item, str)]
        return []

    def _account_records(self, account_id, *, favorites=True):
        self.validate_profile(account_id)
        rows = self._rows(
            "SELECT movie_id,title,original_title,year,genres,status,rating,marked_at,updated_at "
            "FROM account_records WHERE account_id=:account_id",
            account_id=account_id,
        )
        records = []
        by_movie = {}
        for row in rows:
            record = dict(row)
            record["genres"] = self._decode_genres(record.get("genres"))
            record["liked"] = False
            records.append(record)
            if record.get("movie_id"):
                by_movie[record["movie_id"]] = record
        if not favorites:
            return records
        liked = self._rows(
            "SELECT movie_id,updated_at FROM account_favorites "
            "WHERE account_id=:account_id AND liked=TRUE",
            account_id=account_id,
        )
        for row in liked:
            movie_id = row["movie_id"]
            if movie_id not in self.movies:
                continue
            if movie_id in by_movie:
                by_movie[movie_id]["liked"] = True
                continue
            movie = self.movies[movie_id]
            records.append({
                "movie_id": movie_id,
                "title": movie["title"],
                "original_title": movie["title"],
                "year": movie["year"],
                "genres": movie["genre_keys"],
                "status": "watched",
                "rating": None,
                "marked_at": "",
                "updated_at": row["updated_at"] or "",
                "liked": True,
            })
        return records

    def _account_taste(self, account_id, model):
        try:
            from engine.personal import PersonalTaste
        except ImportError:
            raise CatalogueError("网站账号个性化推荐依赖原工程的 PersonalTaste") from None
        films = {
            movie_id: {"id": movie_id, "english_title": movie["title"], "year": movie["year"]}
            for movie_id, movie in self.movies.items()
        }
        genre_names = {
            name: GENRE_DISPLAY.get(name.casefold(), name)
            for name in self.genre_names.values()
        }
        genre_names.update({name: name for name in genre_names.values()})
        displayed = {movie_id: movie["genres"] for movie_id, movie in self.movies.items()}
        return PersonalTaste(model, self._account_records(account_id), films, genre_names, displayed)

    def history(self, user_id, *, title_query=None, genre=None, exclude_genre=None,
                year_from=None, year_to=None, min_rating=1, max_rating=5, sort="recent", limit=20):
        self.validate_profile(user_id)
        allowed = self._matching_movies(genre, exclude_genre, year_from, year_to)
        if title_query:
            key = title_key(title_query)
            allowed = {i for i in allowed if key and any(key in name for name in self._keys(self.movies[i], self.aliases.get(i, "")))}
        rows = self._ratings(user_id) if type(user_id) is int else self._account_records(user_id, favorites=False)
        items = [dict(self.movies[row["movie_id"]], rating=row["rating"],
                      timestamp=row["timestamp"] if type(user_id) is int else row["marked_at"] or row["updated_at"] or "")
                 for row in rows if row["movie_id"] in allowed and row["rating"] is not None
                 and min_rating <= row["rating"] <= max_rating]
        items.sort(key=lambda item: (item["timestamp"], -item["id"]), reverse=True)
        if sort != "recent":
            items.sort(key=lambda item: item["rating"], reverse=sort == "highest")
        return items[:limit]

    def _manifest(self):
        try:
            manifest_path = Path(self.manifest_path).resolve()
            manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            run_id = manifest["serving_run_id"]
            if not isinstance(run_id, str) or not run_id:
                raise ValueError
            path = Path(manifest["model_path"])
            if not path.is_absolute():
                # A standard latest.json lives in <runtime-root>/artifacts/ and
                # stores model_path relative to that runtime root. Resolving it
                # beside the manifest lets a Git checkout safely reuse data and
                # model artifacts kept in a separate deployment directory.
                path = manifest_path.parent.parent / path
            path = path.resolve()
        except (OSError, ValueError, KeyError, TypeError):
            raise CatalogueError("无法读取 AGENT_MANIFEST 指定的演示清单。请提供原工程训练生成的 latest.json。") from None
        return manifest, run_id, path

    def _serving_run(self):
        manifest, run_id, path = self._manifest()
        runs = self._rows("SELECT stale FROM model_runs WHERE run_id=:run_id", run_id=run_id)
        if not runs:
            raise CatalogueError("数据库中找不到清单对应的模型版本。请使用同一次训练的数据库和产物。")
        if runs[0]["stale"]:
            raise CatalogueError("当前演示模型已过期，请使用有效的模型和对应数据库。评分历史仍可查询。")
        return manifest, run_id, path

    def similar(self, movie_id, *, genre=None, exclude_genre=None, year_from=None, year_to=None, limit=10):
        _, run_id, _ = self._serving_run()
        allowed = self._matching_movies(genre, exclude_genre, year_from, year_to)
        rows = self._rows("SELECT neighbor_id,similarity,common_users FROM movie_similarities "
                          "WHERE run_id=:run_id AND movie_id=:movie_id ORDER BY similarity DESC,neighbor_id",
                          run_id=run_id, movie_id=movie_id)
        return [dict(self.movies[row["neighbor_id"]], similarity=row["similarity"], common_users=row["common_users"])
                for row in rows if row["neighbor_id"] in allowed][:limit]

    def _load_model(self, run_id, path):
        with self.model_lock:
            if self.model is None or self.model_key != (run_id, path):
                try:
                    from engine.models import ItemKNN
                    self.model = ItemKNN.load(path)
                    self.model_key = (run_id, path)
                except (OSError, ValueError, KeyError, TypeError, ImportError, EOFError, BadZipFile) as exc:
                    raise CatalogueError(f"无法加载 ItemKNN 演示模型（{type(exc).__name__}）。请检查清单路径、NPZ 和 NumPy 依赖。") from None
            return self.model

    def recommend(self, user_id, *, genre=None, exclude_genre=None, year_from=None, year_to=None, limit=10):
        try:
            import numpy as np
            from engine.ranking import rerank
        except ImportError:
            raise CatalogueError("推荐需要 NumPy，请安装 agent/requirements.txt") from None

        self.validate_profile(user_id)
        manifest, run_id, path = self._serving_run()
        model = self._load_model(run_id, path)
        if type(user_id) is int:
            user_index = user_id - 1
            if user_index >= model.ratings.shape[0] or not (model.ratings[user_index] > 0).any():
                raise CatalogueError("该用户在当前模型快照中没有足够的评分记录，无法给出个性化推荐。")
            seen = (model.ratings[user_index] > 0).copy()
            for row in self._ratings(user_id):
                if 1 <= row["movie_id"] <= len(seen):
                    seen[row["movie_id"] - 1] = True
            scores = model.predict_user(user_index)
            profile = model.profiles[user_index]
            explain = lambda movie_id: model.explain(user_index, movie_id - 1)
        else:
            taste = self._account_taste(user_id, model)
            seen, scores, profile = taste.seen, taste.scores, taste.profile
            explain = lambda movie_id: taste.explain(movie_id - 1)
        allowed_ids = self._matching_movies(genre, exclude_genre, year_from, year_to)
        allowed = np.array([i in allowed_ids for i in range(1, len(seen) + 1)], dtype=bool)
        rows = rerank(scores, seen, model.counts, model.bins, profile,
                      k=limit, beta=float(manifest.get("parameters", {}).get("beta", 0.0)), allowed=allowed)
        items = []
        for row in rows:
            movie_id = row["movie_id"]
            info = explain(movie_id)
            top = [dict(term, title=self.movies[term["movie_id"]]["title"])
                   for term in info["contributions"] if term["movie_id"] in self.movies][:3]
            content = [dict(term) for term in info.get("content_contributions", [])[:3]]
            items.append(dict(self.movies[movie_id], predicted_rating=info["display_rating"],
                              explanation={"baseline": info["baseline"], "fallback": info["fallback"],
                                           "top_contributions": top,
                                           "content_contributions": content}))
        return items

    def check_model(self):
        self._rows("SELECT user_id,movie_id,rating,timestamp FROM ratings LIMIT 1")
        _, run_id, path = self._serving_run()
        self._rows("SELECT neighbor_id FROM movie_similarities WHERE run_id=:run_id LIMIT 1", run_id=run_id)
        return self._load_model(run_id, path).ratings.shape
