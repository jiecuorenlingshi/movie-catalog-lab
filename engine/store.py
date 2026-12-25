"""One relational schema, executable with SQLite or PostgreSQL+psycopg."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import (JSON, Boolean, CheckConstraint, Column, Float, ForeignKey, ForeignKeyConstraint,
                        Index, Integer, MetaData, String, Table, UniqueConstraint,
                        cast, create_engine, delete, event, func, insert, literal, select, update)
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects import sqlite
from sqlalchemy.schema import CreateIndex, CreateTable

from .data import DATA

metadata = MetaData()
users = Table("users", metadata, Column("user_id", Integer, primary_key=True),
              Column("age", Integer), Column("gender", String(8)), Column("occupation", String(80)))
movies = Table("movies", metadata, Column("movie_id", Integer, primary_key=True),
               Column("title", String(300), nullable=False), Column("release_date", String(10)), Column("imdb_url", String(500)))
genres = Table("genres", metadata, Column("genre_id", Integer, primary_key=True), Column("name", String(40), unique=True, nullable=False))
movie_genres = Table("movie_genres", metadata,
                     Column("movie_id", ForeignKey("movies.movie_id"), primary_key=True),
                     Column("genre_id", ForeignKey("genres.genre_id"), primary_key=True))
ratings = Table("ratings", metadata,
                Column("user_id", ForeignKey("users.user_id"), primary_key=True),
                Column("movie_id", ForeignKey("movies.movie_id"), primary_key=True),
                Column("rating", Integer, nullable=False), Column("timestamp", Integer, nullable=False),
                CheckConstraint("rating BETWEEN 1 AND 5", name="rating_range"))
Index("idx_ratings_movie", ratings.c.movie_id, ratings.c.user_id)
Index("idx_ratings_user_time", ratings.c.user_id, ratings.c.timestamp.desc())

# A dataset owns its item IDs. A link to the shared movie catalogue is optional.
GENRE_SOURCE = "catalog-genres"
tag_sources = Table("tag_sources", metadata, Column("source", String(100), primary_key=True))
tag_items = Table("tag_items", metadata,
    Column("source", ForeignKey("tag_sources.source"), primary_key=True),
    Column("external_id", String(200), primary_key=True),
    Column("movie_id", ForeignKey("movies.movie_id"), nullable=True))
Index("idx_tag_items_movie", tag_items.c.movie_id)
tag_assignments = Table("tag_assignments", metadata,
    Column("source", String(100), primary_key=True),
    Column("external_id", String(200), primary_key=True),
    Column("category", String(64), primary_key=True),
    Column("label", String(160), primary_key=True),
    ForeignKeyConstraint(["source", "external_id"], ["tag_items.source", "tag_items.external_id"], ondelete="CASCADE"))
Index("idx_tag_reverse_lookup", tag_assignments.c.source, tag_assignments.c.category, tag_assignments.c.label)
data_splits = Table("data_splits", metadata, Column("split_id", String(100), primary_key=True),
                    Column("data_sha256", String(64), nullable=False), Column("seed", Integer),
                    Column("protocol", String(200)), Column("created_at", String(40)))
split_ratings = Table("split_ratings", metadata,
                      Column("split_id", ForeignKey("data_splits.split_id"), primary_key=True),
                      Column("user_id", ForeignKey("users.user_id"), primary_key=True),
                      Column("movie_id", ForeignKey("movies.movie_id"), primary_key=True),
                      Column("rating", Integer, nullable=False), Column("timestamp", Integer, nullable=False),
                      Column("subset", String(8), nullable=False),
                      CheckConstraint("rating BETWEEN 1 AND 5"), CheckConstraint("subset IN ('train','valid','test')"))
Index("idx_split_subset", split_ratings.c.split_id, split_ratings.c.subset)
model_runs = Table("model_runs", metadata, Column("run_id", String(100), primary_key=True),
                   Column("split_id", ForeignKey("data_splits.split_id"), nullable=False),
                   Column("algorithm", String(80), nullable=False), Column("scope", String(30), nullable=False),
                   Column("config", JSON), Column("metrics", JSON), Column("artifact_path", String(600)),
                   Column("fit_seconds", Float), Column("created_at", String(40)),
                   Column("stale", Boolean, nullable=False, default=False))
user_profiles = Table("user_profiles", metadata,
                      Column("run_id", ForeignKey("model_runs.run_id"), primary_key=True),
                      Column("user_id", ForeignKey("users.user_id"), primary_key=True),
                      Column("bias", Float), Column("rating_count", Integer), Column("like_count", Integer),
                      Column("popularity_profile", JSON))
movie_stats = Table("movie_stats", metadata,
                    Column("run_id", ForeignKey("model_runs.run_id"), primary_key=True),
                    Column("movie_id", ForeignKey("movies.movie_id"), primary_key=True),
                    Column("bias", Float), Column("rating_count", Integer), Column("average_rating", Float),
                    Column("popularity_bin", Integer), CheckConstraint("popularity_bin BETWEEN 0 AND 2"))
movie_similarities = Table("movie_similarities", metadata,
                           Column("run_id", ForeignKey("model_runs.run_id"), primary_key=True),
                           Column("movie_id", ForeignKey("movies.movie_id"), primary_key=True),
                           Column("neighbor_id", ForeignKey("movies.movie_id"), primary_key=True),
                           Column("similarity", Float, nullable=False), Column("common_users", Integer, nullable=False),
                           Column("neighbor_rank", Integer, nullable=False),
                           CheckConstraint("movie_id <> neighbor_id"), CheckConstraint("similarity > 0 AND similarity <= 1"),
                           UniqueConstraint("run_id", "movie_id", "neighbor_rank"))
Index("idx_similarity_lookup", movie_similarities.c.run_id, movie_similarities.c.movie_id,
      movie_similarities.c.similarity.desc(), movie_similarities.c.neighbor_id)
user_similarities = Table("user_similarities", metadata,
    Column("run_id", ForeignKey("model_runs.run_id"), primary_key=True),
    Column("user_id", ForeignKey("users.user_id"), primary_key=True),
    Column("neighbor_id", ForeignKey("users.user_id"), primary_key=True),
    Column("similarity", Float, nullable=False), Column("common_movies", Integer, nullable=False),
    Column("rank", Integer, nullable=False),
    UniqueConstraint("run_id", "user_id", "rank"),
    CheckConstraint("user_id <> neighbor_id AND similarity > 0 AND similarity <= 1 AND common_movies >= 10 AND rank BETWEEN 1 AND 80"))

ease_relations = Table("ease_relations", metadata,
    Column("run_id", ForeignKey("model_runs.run_id"), primary_key=True),
    Column("source_movie_id", ForeignKey("movies.movie_id"), primary_key=True),
    Column("target_movie_id", ForeignKey("movies.movie_id"), primary_key=True),
    Column("rank", Integer, nullable=False), Column("weight", Float, nullable=False),
    UniqueConstraint("run_id", "source_movie_id", "rank"),
    CheckConstraint("source_movie_id <> target_movie_id AND weight > 0 AND rank BETWEEN 1 AND 50"))

recommendation_results = Table("recommendation_results", metadata,
                               Column("run_id", ForeignKey("model_runs.run_id"), primary_key=True),
                               Column("user_id", ForeignKey("users.user_id"), primary_key=True),
                               Column("rank", Integer, primary_key=True),
                               Column("movie_id", ForeignKey("movies.movie_id"), nullable=False),
                               Column("raw_prediction", Float), Column("selection_objective", Float),
                               Column("explanation", JSON), UniqueConstraint("run_id", "user_id", "movie_id"))

# A local personal diary is deliberately separate from the frozen research ratings.
personal_records = Table("personal_records", metadata,
                         Column("record_id", String(40), primary_key=True),
                         Column("douban_id", String(20), unique=True),
                         Column("movie_id", ForeignKey("movies.movie_id")),
                         Column("title", String(300), nullable=False),
                         Column("original_title", String(300), nullable=False, default=""),
                         Column("year", Integer), Column("genres", JSON, nullable=False),
                         Column("status", String(12), nullable=False), Column("rating", Float),
                         Column("marked_at", String(10), nullable=False, default=""),
                         Column("source", String(20), nullable=False),
                         Column("updated_at", String(40), nullable=False),
                         CheckConstraint("rating IS NULL OR (rating >= 0.5 AND rating <= 5)"),
                         CheckConstraint("status IN ('watched', 'wish', 'watching')"))
Index("idx_personal_movie", personal_records.c.movie_id)

# Only hashes and counters are stored here, never the raw file or bearer token.
# Inserting this unique receipt and merging diary rows share ONE transaction.
import_receipts = Table("import_receipts", metadata,
                        Column("token_hash", String(64), primary_key=True),
                        Column("choices_hash", String(64), nullable=False),
                        Column("result", JSON, nullable=False),
                        Column("created_at", String(40), nullable=False))

# Likes are a local collection, not a rating or a watched signal.
favorite_movies = Table("favorite_movies", metadata,
                        Column("movie_id", ForeignKey("movies.movie_id"), primary_key=True),
                        Column("liked", Boolean, nullable=False),
                        Column("updated_at", String(40), nullable=False))
Index("idx_favorite_recent", favorite_movies.c.liked, favorite_movies.c.updated_at.desc())

# New account tables deliberately leave all single-user tables intact.
accounts = Table("accounts", metadata,
    Column("account_id", String(32), primary_key=True),
    Column("username", String(32), nullable=False, unique=True),
    Column("password_hash", String(240), nullable=False),
    Column("role", String(12), nullable=False), Column("active", Boolean, nullable=False, default=True),
    Column("created_at", String(40), nullable=False), CheckConstraint("role IN ('admin','member')"),
    Column("totp_secret", String(300)), Column("totp_enabled", Boolean, default=False),
    Column("totp_step", Integer))
sessions = Table("account_sessions", metadata,
    Column("token_hash", String(64), primary_key=True),
    Column("account_id", ForeignKey("accounts.account_id")),
    Column("csrf", String(64), nullable=False), Column("expires", Float, nullable=False),
    Column("idle", Float))
settings = Table("application_settings", metadata,
    Column("name", String(50), primary_key=True), Column("value", String(300), nullable=False))
auth_events = Table("auth_events", metadata,
    Column("event_id", Integer, primary_key=True),
    Column("ts", Float, nullable=False), Column("kind", String(40), nullable=False),
    Column("username", String(64)), Column("ip", String(45)), Column("detail", String(200)))
recovery_codes = Table("recovery_codes", metadata,
    Column("code_id", Integer, primary_key=True),
    Column("account_id", ForeignKey("accounts.account_id"), nullable=False),
    Column("code_hash", String(64), nullable=False, unique=True),
    Column("created_at", Float, nullable=False), Column("used_at", Float))
Index("idx_recovery_owner", recovery_codes.c.account_id)
login_failures = Table("login_failures", metadata,
    Column("failure_id", Integer, primary_key=True),
    Column("username", String(64), nullable=False),
    Column("ip", String(45), nullable=False, default=""),
    Column("ts", Float, nullable=False))
Index("idx_login_failures_name", login_failures.c.username, login_failures.c.ts)
Index("idx_login_failures_name_ip", login_failures.c.username, login_failures.c.ip, login_failures.c.ts)
account_records = Table("account_records", metadata,
    Column("record_id", String(40), primary_key=True),
    Column("account_id", ForeignKey("accounts.account_id"), nullable=False),
    Column("douban_id", String(20)), Column("movie_id", ForeignKey("movies.movie_id")),
    Column("title", String(300), nullable=False), Column("original_title", String(300), nullable=False, default=""),
    Column("year", Integer), Column("genres", JSON, nullable=False), Column("status", String(12), nullable=False),
    Column("rating", Float), Column("marked_at", String(10), nullable=False, default=""),
    Column("source", String(20), nullable=False), Column("updated_at", String(40), nullable=False),
    UniqueConstraint("account_id", "douban_id"),
    CheckConstraint("rating IS NULL OR (rating >= 0.5 AND rating <= 5)"),
    CheckConstraint("status IN ('watched','wish','watching')"))
Index("idx_account_records_owner", account_records.c.account_id, account_records.c.movie_id)
account_favorites = Table("account_favorites", metadata,
    Column("account_id", ForeignKey("accounts.account_id"), primary_key=True),
    Column("movie_id", ForeignKey("movies.movie_id"), primary_key=True),
    Column("liked", Boolean, nullable=False), Column("updated_at", String(40), nullable=False))
account_receipts = Table("account_import_receipts", metadata,
    Column("token_hash", String(64), primary_key=True),
    Column("account_id", ForeignKey("accounts.account_id"), nullable=False),
    Column("choices_hash", String(64), nullable=False), Column("result", JSON, nullable=False),
    Column("created_at", String(40), nullable=False))


def now():
    return datetime.now(timezone.utc).isoformat()


def chunks(records, size=3000):
    for offset in range(0, len(records), size):
        yield records[offset:offset + size]


def ensure_tag_source(conn, source):
    dialect = sqlite if conn.dialect.name == "sqlite" else postgresql
    statement = dialect.insert(tag_sources).values(source=source).on_conflict_do_nothing()
    return conn.execute(statement).rowcount == 1


def backfill_genre_tags(conn):
    # Both an existing database and a fresh dataset import use this migration.
    if conn.scalar(select(tag_sources.c.source).where(tag_sources.c.source == GENRE_SOURCE)):
        return
    if conn.scalar(select(movies.c.movie_id).limit(1)) is None or not ensure_tag_source(conn, GENRE_SOURCE):
        return
    conn.execute(insert(tag_items).from_select(["source", "external_id", "movie_id"],
        select(literal(GENRE_SOURCE), cast(movies.c.movie_id, String), movies.c.movie_id)))
    conn.execute(insert(tag_assignments).from_select(["source", "external_id", "category", "label"],
        select(literal(GENRE_SOURCE), cast(movie_genres.c.movie_id, String), literal("genre"), genres.c.name)
        .select_from(movie_genres.join(genres)).where(func.lower(genres.c.name) != "unknown")))


class Store:
    def __init__(self, url=None):
        DATA.mkdir(parents=True, exist_ok=True)
        self.url = url or os.getenv("CATALOG_DATABASE_URL") or f"sqlite:///{(DATA / 'catalog.sqlite').as_posix()}"
        if self.url.startswith("postgresql://"):
            self.url = self.url.replace("postgresql://", "postgresql+psycopg://", 1)
        self.engine = create_engine(self.url, connect_args={"timeout": 30} if self.url.startswith("sqlite:") else {})
        if self.engine.dialect.name == "sqlite":
            @event.listens_for(self.engine, "connect")
            def configure(connection, _):
                connection.execute("PRAGMA foreign_keys=ON")
                connection.execute("PRAGMA journal_mode=WAL")
        metadata.create_all(self.engine)
        self.ensure_columns()
        with self.engine.begin() as conn:
            backfill_genre_tags(conn)

    def ensure_columns(self):
        """Older databases predate the 2FA and idle-session columns; add them in place."""
        from sqlalchemy import inspect, text
        inspector = inspect(self.engine)
        boolean = "BOOLEAN DEFAULT FALSE" if self.engine.dialect.name != "sqlite" else "BOOLEAN DEFAULT 0"
        wanted = {"accounts": [("totp_secret", "VARCHAR(64)"), ("totp_enabled", boolean), ("totp_step", "INTEGER")],
                  "account_sessions": [("idle", "FLOAT")],
                  "login_failures": [("ip", "VARCHAR(45) NOT NULL DEFAULT ''")]}
        with self.engine.begin() as conn:
            for table, columns in wanted.items():
                existing = {column["name"] for column in inspector.get_columns(table)}
                for name, ddl in columns:
                    if name not in existing:
                        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))

    def import_dataset(self, dataset):
        with self.engine.begin() as conn:
            if conn.scalar(select(func.count()).select_from(ratings)):
                return False
            for table, frame in [(users, dataset.users[["user_id", "age", "gender", "occupation"]]),
                                 (movies, dataset.movies), (genres, dataset.genres),
                                 (movie_genres, dataset.movie_genres), (ratings, dataset.ratings)]:
                records = frame.to_dict("records")
                for batch in chunks(records):
                    conn.execute(insert(table), batch)
            backfill_genre_tags(conn)
        return True

    def movie_tags(self, movie_id):
        query = (select(tag_assignments.c.category, tag_assignments.c.label, tag_assignments.c.source)
                 .select_from(tag_items.join(tag_assignments)).where(tag_items.c.movie_id == movie_id)
                 .distinct().order_by(tag_assignments.c.category, tag_assignments.c.label, tag_assignments.c.source))
        with self.engine.connect() as conn:
            return [dict(row) for row in conn.execute(query).mappings()]

    def read_ratings(self):
        with self.engine.connect() as conn:
            return pd.read_sql(select(ratings).order_by(ratings.c.timestamp, ratings.c.user_id, ratings.c.movie_id), conn)

    def favorites(self):
        with self.engine.connect() as conn:
            return [dict(row) for row in conn.execute(select(favorite_movies).where(
                favorite_movies.c.liked.is_(True)).order_by(
                favorite_movies.c.updated_at.desc(), favorite_movies.c.movie_id)).mappings()]

    def set_favorite(self, movie_id, liked):
        if type(liked) is not bool:
            raise ValueError("喜欢状态必须为 true 或 false")
        with self.engine.begin() as conn:
            old = conn.execute(select(favorite_movies.c.liked).where(
                favorite_movies.c.movie_id == movie_id)).first()
            if old is None:
                conn.execute(insert(favorite_movies), {"movie_id": movie_id, "liked": liked, "updated_at": now()})
            elif old.liked != liked:
                conn.execute(update(favorite_movies).where(favorite_movies.c.movie_id == movie_id).values(
                    liked=liked, updated_at=now()))

    def freeze_split(self, split_id, digest, seed, frame):
        with self.engine.begin() as conn:
            if conn.scalar(select(data_splits.c.split_id).where(data_splits.c.split_id == split_id)):
                return
            conn.execute(insert(data_splits), {"split_id": split_id, "data_sha256": digest, "seed": seed,
                                              "protocol": "per-user random 70/15/15; static warm-start full-catalog evaluation", "created_at": now()})
            records = frame.assign(split_id=split_id).to_dict("records")
            for batch in chunks(records):
                conn.execute(insert(split_ratings), batch)

    def save_run(self, run_id, split_id, algorithm, config, metrics, scope="train", fit_seconds=0, artifact_path=""):
        with self.engine.begin() as conn:
            conn.execute(insert(model_runs), {"run_id": run_id, "split_id": split_id, "algorithm": algorithm,
                                             "scope": scope, "config": config, "metrics": metrics,
                                             "artifact_path": str(artifact_path), "fit_seconds": float(fit_seconds),
                                             "created_at": now(), "stale": False})

    def save_model_relations(self, run_id, model):
        user_records = [{"run_id": run_id, "user_id": u + 1, "bias": float(model.bu[u]),
                         "rating_count": int((model.ratings[u] > 0).sum()), "like_count": int((model.ratings[u] >= 4).sum()),
                         "popularity_profile": model.profiles[u].tolist()} for u in range(model.ratings.shape[0])]
        movie_records = [{"run_id": run_id, "movie_id": i + 1, "bias": float(model.bi[i]),
                          "rating_count": int(model.counts[i]), "average_rating": float(model.ratings[:, i].sum() / model.counts[i]) if model.counts[i] else None,
                          "popularity_bin": int(model.bins[i])} for i in range(model.ratings.shape[1])]
        similarity_records = []
        for i in range(len(model.neighbors)):
            for p, j in enumerate(model.neighbors[i]):
                if j >= 0:
                    similarity_records.append({"run_id": run_id, "movie_id": i + 1, "neighbor_id": int(j) + 1,
                                               "similarity": float(model.similarities[i, p]), "common_users": int(model.support[i, j]), "neighbor_rank": p + 1})
        with self.engine.begin() as conn:
            for table, records in [(user_profiles, user_records), (movie_stats, movie_records), (movie_similarities, similarity_records)]:
                for batch in chunks(records):
                    conn.execute(insert(table), batch)

    def save_recommendations(self, run_id, user, records):
        rows = [{"run_id": run_id, "user_id": user + 1, "rank": r["rank"], "movie_id": r["movie_id"],
                 "raw_prediction": r["raw_prediction"], "selection_objective": r["selection_objective"],
                 "explanation": {k: v for k, v in r.items() if k not in ["rank", "movie_id", "raw_prediction", "selection_objective"]}} for r in records]
        if rows:
            with self.engine.begin() as conn:
                conn.execute(insert(recommendation_results), rows)

    def user_history(self, user_id):
        query = select(ratings.c.movie_id, movies.c.title, ratings.c.rating, ratings.c.timestamp).join(movies).where(ratings.c.user_id == user_id).order_by(ratings.c.timestamp.desc())
        with self.engine.connect() as conn:
            return pd.read_sql(query, conn)

    def set_rating(self, user_id, movie_id, rating):
        if isinstance(rating, bool) or not isinstance(rating, (int, np.integer)) or not 1 <= rating <= 5:
            raise ValueError("评分必须是 1—5 的整数")
        with self.engine.begin() as conn:
            if not conn.scalar(select(users.c.user_id).where(users.c.user_id == user_id)):
                raise ValueError("用户不存在")
            if not conn.scalar(select(movies.c.movie_id).where(movies.c.movie_id == movie_id)):
                raise ValueError("电影不存在")
            condition = (ratings.c.user_id == user_id) & (ratings.c.movie_id == movie_id)
            exists = conn.scalar(select(ratings.c.rating).where(condition))
            values = {"rating": int(rating), "timestamp": int(time.time())}
            if exists is None:
                conn.execute(insert(ratings), {"user_id": int(user_id), "movie_id": int(movie_id), **values})
            else:
                conn.execute(update(ratings).where(condition).values(**values))
            conn.execute(update(model_runs).values(stale=True))

    def run_stale(self, run_id):
        with self.engine.connect() as conn:
            return bool(conn.scalar(select(model_runs.c.stale).where(model_runs.c.run_id == run_id)))

    def summary(self):
        with self.engine.connect() as conn:
            return {name: int(conn.scalar(select(func.count()).select_from(metadata.tables[name]))) for name in ["users", "movies", "ratings", "movie_similarities", "model_runs"]}

    def similar_movies(self, run_id, movie_id, limit=20):
        table = movie_similarities
        query = select(table.c.neighbor_id, movies.c.title, table.c.similarity, table.c.common_users).join(movies, movies.c.movie_id == table.c.neighbor_id).where((table.c.run_id == run_id) & (table.c.movie_id == movie_id)).order_by(table.c.similarity.desc(), table.c.neighbor_id).limit(limit)
        with self.engine.connect() as conn:
            return pd.read_sql(query, conn)

    def export_postgres_ddl(self, path):
        dialect = postgresql.dialect()
        lines = ["-- Generated from the executable SQLAlchemy schema. No user data or credentials.\n"]
        for table in metadata.sorted_tables:
            lines.append(str(CreateTable(table).compile(dialect=dialect)) + ";\n")
            lines.extend(str(CreateIndex(index).compile(dialect=dialect)) + ";\n" for index in sorted(table.indexes, key=lambda i: i.name))
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines), encoding="utf-8")
