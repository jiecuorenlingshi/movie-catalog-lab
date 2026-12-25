"""Account-aware HTTP adapter for the local / trusted-LAN cinema interface."""
from __future__ import annotations

import argparse
import copy
import hashlib
import ipaddress
import socket
import ssl
from collections import OrderedDict
from http.cookies import SimpleCookie, CookieError
import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
import secrets
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

os.environ.setdefault("OPENBLAS_NUM_THREADS", "4")

import numpy as np
import pandas as pd

from .data import ARTIFACTS, ROOT, load_dataset
from .models import ItemKNN
from .imports import FilmMatcher, STATUS_LABELS, parse_diary
from .personal import PersonalLibrary, PersonalTaste
from .ranking import BIN_NAMES, distribution, rerank
from .store import Store
from .watch import load_sources, watch_options
from .security import LocalHTTPServer, RequestBudget, strict_json, lan_addresses
from . import ease
from .auth import Accounts, ScopedStore, AuthError, COOKIE, SESSION_SECONDS
from .agent_proxy import proxy_agent

WEB = ROOT / "web"
GENRES = {"unknown": "未知", "Action": "动作", "Adventure": "冒险", "Animation": "动画", "Children's": "儿童",
          "Comedy": "喜剧", "Crime": "犯罪", "Documentary": "纪录片", "Drama": "剧情", "Fantasy": "奇幻",
          "Film-Noir": "黑色电影", "Horror": "恐怖", "Musical": "歌舞", "Mystery": "悬疑", "Romance": "爱情",
          "Sci-Fi": "科幻", "Thriller": "惊悚", "War": "战争", "Western": "西部"}
EXPORTS = {"comparison.csv", "validation_trials.csv", "ablation.csv", "sparsity.csv", "stability.csv",
           "structure_benchmark.csv", "database_benchmark.json", "paired_bootstrap.json", "explanation_audit.json",
           "locked_parameters.json", "data_snapshot.json", "test_results.json"}


def configured_manifest_path() -> Path:
    value = os.environ.get("AGENT_MANIFEST", "").strip()
    path = Path(value).expanduser() if value else ARTIFACTS / "latest.json"
    return (path if path.is_absolute() else ROOT / path).resolve()


def manifest_asset(manifest_path: Path, value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = manifest_path.parent.parent / path
    return path.resolve()


def records(frame):
    return json.loads(frame.to_json(orient="records", force_ascii=False))


def integer(value, name, low, high):
    if isinstance(value, bool) or not re.fullmatch(r"\d+", str(value)):
        raise ValueError(f"{name}必须是整数")
    number = int(value)
    if not low <= number <= high:
        raise ValueError(f"{name}超出范围")
    return number


class Cinema:
    def __init__(self, store=None):
        self.lock = threading.RLock()
        self._account_lock = self.lock
        self._last_reload_check = 0.0
        self.csrf_token = secrets.token_urlsafe(32)
        self.request_budget = RequestBudget()
        self.store = store or Store()
        self.library = PersonalLibrary(self.store.engine)
        self.personal_cache = None
        self.previews = {}
        self.account_contexts = OrderedDict()
        self.dataset = load_dataset()
        self.films = self.dataset.movies.set_index("movie_id").to_dict("index")
        lookup = self.dataset.genres.set_index("genre_id").name.to_dict()
        self.genres = {int(i): [GENRES.get(lookup[g], lookup[g]) for g in group.genre_id]
                       for i, group in self.dataset.movie_genres.groupby("movie_id")}
        self.art = {}
        self.film_details = {}
        self.watch_sources = load_sources(WEB / "assets" / "watch-sources.json")
        self.watch_signature = None
        self.asset_signature = None
        self.training = None
        self.training_log = None
        self.training_state = "idle"
        self.manifest_signature = None
        self.reload()

    def for_account(self, account_id):
        # Each context owns its library, previews, cached personal scores, and per-account lock.
        # Dataset arrays are shared read-only. Global lock only guards the LRU dict itself.
        with self.lock:
            if account_id not in self.account_contexts:
                context = copy.copy(self)
                context._account_lock = threading.RLock()
                context.store = ScopedStore(self.store, account_id)
                context.library = PersonalLibrary(self.store.engine, account_id)
                context.previews = {}
                context.personal_cache = None
                context.job_status = self.job_status
                context.start_training = self.start_training
                self.account_contexts[account_id] = context
                while len(self.account_contexts) > 64:
                    self.account_contexts.popitem(last=False)
            self.account_contexts.move_to_end(account_id)
            return self.account_contexts[account_id]

    def reload(self, force=False):
        now_mono = time.monotonic()
        if not force and self.manifest_signature is not None and now_mono - self._last_reload_check < 1.0:
            return
        with self.lock:
            now_mono = time.monotonic()
            if not force and self.manifest_signature is not None and now_mono - self._last_reload_check < 1.0:
                return
            self._last_reload_check = now_mono
            watch_file = WEB / "assets" / "watch-sources.json"
            watch_signature = watch_file.stat().st_mtime_ns if watch_file.exists() else None
            if watch_signature != self.watch_signature:
                self.watch_sources = load_sources(watch_file)
                self.watch_signature = watch_signature
            assets = WEB / "assets"
            asset_files = [assets / "posters.json", assets / "film-details.json"]
            asset_signature = tuple(path.stat().st_mtime_ns if path.exists() else None for path in asset_files)
            if asset_signature != self.asset_signature:
                self.art, self.film_details = (
                    json.loads(path.read_text(encoding="utf-8")) if stamp is not None else {}
                    for path, stamp in zip(asset_files, asset_signature)
                )
                self.asset_signature = asset_signature
            path = configured_manifest_path()
            signature = path.stat().st_mtime_ns
            if signature != self.manifest_signature:
                manifest = json.loads(path.read_text(encoding="utf-8"))
                model = ItemKNN.load(manifest_asset(path, manifest["model_path"]))
                self.ease = None
                if manifest.get("ranking_model"):
                    try:
                        self.ease = ease.load(self.store, manifest["ranking_model"], model.ratings,
                                              manifest["clean_data_sha256"])
                    except (OSError, ValueError, KeyError) as exc:
                        import logging
                        logging.warning("EASE 不可用，恢复原排序: %s", exc)
                self.manifest, self.model = manifest, model
                self.out = manifest_asset(path, manifest["output_dir"])
                self.manifest_signature = signature
                self.predictions.cache_clear()
                self.personal_cache = None

    @lru_cache(maxsize=96)
    def predictions(self, user_id):
        if user_id == 0:
            return self.personal().scores
        return self.model.predict_user(user_id - 1)

    def user(self, value):
        return integer(value, "用户编号", 0, self.model.ratings.shape[0])

    def personal(self):
        if self.personal_cache is None:
            films = {i: self.film(i) for i in self.films}
            self.personal_cache = PersonalTaste(self.model, self.library.records(), films, GENRES, self.genres)
        return self.personal_cache

    def invalidate_personal(self):
        self.personal_cache = None
        self.predictions.cache_clear()

    def explain(self, user, movie):
        return self.personal().explain(movie - 1) if user == 0 else self.model.explain(user - 1, movie - 1)

    def preview_import(self, body):
        with self.lock:
            return self._preview_import(body)

    def _preview_import(self, body):
        result = parse_diary(body.get("filename"), body.get("content"), body.get("scale", "5"))
        matcher = FilmMatcher([self.film(i) for i in self.films], self.library.records())
        for row in result["rows"]:
            movie, reason, suggestions = matcher.match(row)
            row.update(movie_id=movie, match=self.film(movie) if movie else None,
                       match_reason=reason, suggestions=suggestions)
        token = secrets.token_urlsafe(24)
        self.previews = {k: v for k, v in self.previews.items() if time.monotonic() - v[0] < 1800}
        while len(self.previews) >= 4:
            self.previews.pop(next(iter(self.previews)))
        self.previews[token] = (time.monotonic(), copy.deepcopy(result))
        return {**result, "token": token, "scale": body.get("scale", "5")}

    def commit_import(self, body):
        with self.lock:
            return self._commit_import(body)

    def _commit_import(self, body):
        token = body.get("token")
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32}", token):
            raise ValueError("预览已过期，请重新选择文件")
        choices = body.get("choices", {})
        if not isinstance(choices, dict):
            raise ValueError("影片匹配格式不正确")
        choices = {str(key): self.movie_id(value) if value is not None else None
                   for key, value in choices.items()}
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        choices_hash = hashlib.sha256(json.dumps(choices, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        result = self.library.receipt(token_hash, choices_hash)
        if result is not None:
            self.invalidate_personal()
            return {**result, "summary": self.personal().summary(), "user": 0}
        if token not in self.previews or time.monotonic() - self.previews[token][0] >= 1800:
            raise ValueError("预览已过期，请重新选择文件")
        rows = self.previews[token][1]["rows"]
        if not rows:
            raise ValueError("没有有效记录可导入，请先修正文件中的问题")
        if set(choices) - {str(r["row"]) for r in rows}:
            raise ValueError("匹配包含未知记录")
        incoming = []
        for row in rows:
            movie = choices.get(str(row["row"]), row["movie_id"])
            if movie is not None:
                movie = self.movie_id(movie)
            incoming.append({**row, "movie_id": movie, "clear_match": str(row["row"]) in choices and movie is None})
        result = self.library.commit_import(token_hash, choices_hash, incoming,
            lambda: token in self.previews and time.monotonic() - self.previews[token][0] < 1800)
        self.previews.pop(token, None)
        self.invalidate_personal()
        return {**result, "summary": self.personal().summary(), "user": 0}

    def personal_rating(self, movie, rating):
        film = self.film(movie)
        old = self.personal().current.get(movie)
        record = dict(old) if old else {"douban_id": None, "movie_id": movie, "title": film["title"],
                  "original_title": film["english_title"], "year": int(film["year"]) if film["year"] else None,
                  "genres": film["genres"]}
        record.update(rating=rating, status="watched", marked_at=time.strftime("%Y-%m-%d"), source="manual")
        self.library.merge([record])
        self.invalidate_personal()
        return {"saved": True, "stale": False, "rating": rating, "personal": True}

    def movie_id(self, value):
        return integer(value, "电影编号", 1, self.model.ratings.shape[1])

    def film(self, movie_id, user_id=None):
        row = self.films[movie_id]
        original = row["title"]
        match = re.search(r"\((\d{4})\)$", original)
        title = re.sub(r"\s*\(\d{4}\)$", "", original)
        title = re.sub(r"^(.*), (The|A|An)$", r"\2 \1", title)
        art = self.art.get(str(movie_id), {})
        details = self.film_details.get(str(movie_id), {})
        poster = f"/assets/{movie_id}.jpg" if art.get("image_url") else art.get("poster")
        if poster and not (WEB / poster.lstrip("/")).is_file():
            poster = None
        ambient = art.get("ambient")
        if ambient and not (WEB / ambient.lstrip("/")).is_file():
            ambient = None
        i = movie_id - 1
        count = int(self.model.counts[i])
        result = {"id": movie_id, "title": details.get("title_zh", art.get("title_zh", title)), "original_title": original,
                  "english_title": title, "year": match.group(1) if match else "", "genres": self.genres.get(movie_id, []),
                  "poster": poster, "poster_source": art.get("source_page") if poster else None,
                  "aliases": details.get("aliases", []),
                  "ambient": ambient, "ambient_tone": art.get("ambient_tone") if ambient else None,
                  "average": float(self.model.ratings[:, i].sum() / count) if count else None,
                  "rating_count": count, "popularity": BIN_NAMES[int(self.model.bins[i])]}
        if user_id is not None:
            result["prediction"] = float(np.clip(self.predictions(user_id)[i], 1, 5))
        result["watch"] = watch_options(result, self.watch_sources)
        return result

    def favorites(self):
        rows = self.store.favorites()
        return {"ids": [r["movie_id"] for r in rows],
                "items": [{**self.film(r["movie_id"]), "liked_at": r["updated_at"]} for r in rows]}

    def set_favorite(self, body):
        movie = self.movie_id(body.get("movie"))
        self.store.set_favorite(movie, body.get("liked"))
        return {"movie": movie, "liked": body["liked"], **self.favorites()}

    def job_status(self):
        if self.training is not None and self.training.poll() is not None:
            self.training_state = "completed" if self.training.returncode == 0 else "failed"
            self.training = None
            if self.training_log:
                self.training_log.close()
                self.training_log = None
            self.reload()
        return {"state": self.training_state}

    def bootstrap(self):
        personal = self.personal().summary()
        return {"csrf_token": self.csrf_token, "summary": self.store.summary(), "personal": personal, "features": ["spatial-explore", "favorites", "watch-links"],
                "favorite_ids": [r["movie_id"] for r in self.store.favorites()],
                "users": [{"id": 0, "ratings": personal["rated"], "label": "我的观影档案"}] + [{"id": i + 1, "ratings": int((r > 0).sum())}
                 for i, r in enumerate(self.model.ratings)], "genres": sorted(set(GENRES.values())),
                "default_mode": "ease" if self.ease is not None else "personal",
                "modes": (["ease"] if self.ease is not None else []) + ["personal","taste","penalty"],
                "default_beta": self.manifest["parameters"]["beta"],
                "default_gamma": self.manifest["parameters"]["gamma"],
                "version": self.manifest["study_id"], "stale": self.store.run_stale(self.manifest["serving_run_id"]),
                "training": self.job_status()}

    def ease_result(self, user, allowed=None):
        if user == 0:
            p = self.personal()
            ratings, seen = p.ratings, p.seen
        else:
            history = self.store.user_history(user)
            ratings = np.zeros(len(self.model.counts))
            ratings[history.movie_id.to_numpy(int)-1] = history.rating
            seen = ratings > 0
        return ease.rank(self.ease, self.model.counts, ratings, seen, allowed)

    def recommendations(self, params):
        user = self.user(params.get("user", "1"))
        mode = params.get("mode", "ease" if self.ease is not None and "beta" not in params else "personal")
        if mode not in {"personal", "taste", "penalty"} and not (mode == "ease" and self.ease is not None):
            raise ValueError("未知推荐方式")
        beta = float(params.get("beta", self.manifest["parameters"]["beta"]))
        if not np.isfinite(beta) or not 0 <= beta <= .5:
            raise ValueError("匹配力度须在 0 到 0.5 之间")
        k = integer(params.get("k", 20), "推荐数量", 1, 50)
        genre = params.get("genre", "")
        if genre and genre not in GENRES.values():
            raise ValueError("未知电影类型")
        allowed = np.array([genre in self.genres.get(i + 1, []) for i in range(self.model.ratings.shape[1])]) if genre else None
        if user == 0:
            personal = self.personal()
            history, seen, profile = personal.records, personal.seen, personal.profile
        else:
            history = self.store.user_history(user)
            seen = (self.model.ratings[user - 1] > 0).copy()
            seen[history.movie_id.to_numpy(int) - 1] = True
            profile = self.model.profiles[user - 1]
        ranking_model, fallback_reason = mode, None
        if mode == "ease":
            result = self.ease_result(user, allowed)
            order, scores, sources, fallback = result
            ranking_model = "Popularity" if fallback else "EASE"
            if fallback:
                fallback_reason = "还没有四星及以上评分" if not len(sources) else "当前候选没有正向关联"
            items = [dict(movie_id=int(i)+1, rank=j) for j,i in enumerate(order[:k],1)]
        else:
            items = rerank(self.predictions(user), seen, self.model.counts, self.model.bins, profile,
                           k=k, beta=beta if mode == "personal" else 0,
                           gamma=self.manifest["parameters"]["gamma"] if mode == "penalty" else 0, allowed=allowed)
        selected = []
        for item in items:
            film = self.film(item["movie_id"], user)
            why = self.explain(user, item["movie_id"])
            film.update(rank=item["rank"], neighbors=why["neighbor_count"], fallback=why["fallback"])
            if user == 0:
                film["content_count"] = why["content_count"]
            if mode == "ease":
                film.update(ranking_model=ranking_model, ranking_score=float(scores[item["movie_id"]-1]),
                            prediction_model="PersonalTaste" if user==0 else "Bias-ItemKNN",
                            fallback_reason=fallback_reason, version=self.manifest["ranking_model"]["run_id"])
            selected.append(film)
        return {"user": user, "items": selected, "profile": profile.tolist(),
                "distribution": distribution([i["id"] - 1 for i in selected], self.model.bins).tolist(),
                "history_count": len(history), "stale": user != 0 and self.store.run_stale(self.manifest["serving_run_id"]),
                "personal": self.personal().summary() if user == 0 else None,
                "ranking_model": ranking_model, "fallback_reason": fallback_reason,
                "mode": mode, "beta": beta, "gamma": self.manifest["parameters"]["gamma"]}

    def detail(self, movie_id, user, mode=None, genre=""):
        movie_id, user = self.movie_id(movie_id), self.user(user)
        film = self.film(movie_id, user)
        details = self.film_details.get(str(movie_id), {})
        if self.ease is not None and mode in (None,"ease"):
            allowed = np.array([genre in self.genres.get(i+1,[]) for i in range(len(self.ease))]) if genre else None
            why = ease.reason(self.ease, self.ease_result(user,allowed), movie_id-1)
            for term in why["contributions"]:
                term["title"] = self.film(term["movie_id"])["title"]
            film["rank_explanation"] = why
        film["synopsis"] = details.get("synopsis")
        film["synopsis_source"] = details.get("source_page") if film["synopsis"] else None
        film["tags"] = self.store.movie_tags(movie_id)
        for tag in film["tags"]:
            if tag["category"] == "genre":
                tag["label"] = GENRES.get(tag["label"], tag["label"])
        explanation = self.explain(user, movie_id)
        for term in explanation["contributions"]:
            term["title"] = self.film(term["movie_id"])["title"]
        if user == 0:
            current = self.personal().current.get(movie_id, {})
            return {"movie": film, "explanation": explanation, "own_rating": current.get("rating"),
                    "own_status": current.get("status"), "stale": False}
        history = self.store.user_history(user)
        current = history[history.movie_id == movie_id]
        return {"movie": film, "explanation": explanation,
                "own_rating": int(current.iloc[0].rating) if len(current) else None,
                "stale": self.store.run_stale(self.manifest["serving_run_id"])}

    def similar(self, movie_id, user, method="knn"):
        movie_id, user = self.movie_id(movie_id), self.user(user)
        if method == "ease" and self.ease is not None:
            rows = ease.related(self.store, self.manifest["ranking_model"]["run_id"], movie_id)
            return {"seed": self.film(movie_id,user), "method": method,
                    "items": [dict(self.film(i,user), weight=w) for i,w in rows]}
        if method != "knn":
            raise ValueError("关联方式不可用")
        frame = self.store.similar_movies(self.manifest["serving_run_id"], movie_id, limit=20)
        items = []
        for row in frame.itertuples():
            item = self.film(int(row.neighbor_id), user)
            item.update(similarity=float(row.similarity), common_users=int(row.common_users))
            items.append(item)
        return {"seed": self.film(movie_id, user), "items": items}

    def catalog(self, query, limit=60):
        def compact(value):
            return "".join(c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum())

        term = compact(query)
        matches = []
        for movie_id in self.films:
            movie = self.film(movie_id)
            rank = 0
            if term:
                titles = [movie["title"], movie["english_title"], movie["original_title"], *movie["aliases"]]
                names = {compact(title) for title in titles}
                if movie["year"]:
                    names.update(compact(f"{title} {movie['year']}") for title in titles)
                if term not in names:
                    if not any(term in name for name in names):
                        continue
                    rank = 1
            elif query.strip():
                continue
            matches.append((rank, -movie["rating_count"], movie_id, movie))
        movies = [movie for _, _, _, movie in sorted(matches)]
        return {"items": movies[:limit], "total": len(movies)}

    def history(self, user):
        user = self.user(user)
        items = []
        if user == 0:
            for row in self.personal().records:
                item = self.film(row["movie_id"], 0) if row["movie_id"] else {
                    "id": None, "title": row["title"], "original_title": row["original_title"],
                    "year": str(row["year"] or ""), "genres": row["genres"], "poster": None}
                item.update(record_id=row["record_id"], own_rating=row["rating"], status=row["status"],
                            status_label=STATUS_LABELS[row["status"]], marked_at=row["marked_at"],
                            douban_id=row["douban_id"], timestamp=row["marked_at"] or row["updated_at"],
                            imported_title=row["title"])
                items.append(item)
            return {"items": items, "user": 0, "personal": self.personal().summary()}
        for row in self.store.user_history(user).itertuples():
            item = self.film(int(row.movie_id), user)
            item.update(own_rating=int(row.rating), timestamp=int(row.timestamp))
            items.append(item)
        return {"items": items, "user": user}

    def experiments(self):
        files = {name: f"/api/export/{name}" for name in sorted(EXPORTS) if (self.out / name).exists()}
        return {"comparison": records(pd.read_csv(self.out / "comparison.csv")), "exports": files,
                "parameters": self.manifest["parameters"], "version": self.manifest["study_id"],
                "created_at": self.manifest["created_at"], "summary": self.store.summary(),
                "training": self.job_status(), "stale": self.store.run_stale(self.manifest["serving_run_id"]),
                "paired": json.loads((self.out / "paired_bootstrap.json").read_text(encoding="utf-8"))}

    def start_training(self):
        self.job_status()
        if self.training:
            return self.job_status()
        self.training_log = (ARTIFACTS / "web_training.log").open("ab")
        env = {**os.environ, "PYTHONUTF8": "1", "OPENBLAS_NUM_THREADS": "4"}
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            self.training = subprocess.Popen([sys.executable, "-m", "engine.cli", "run"], cwd=ROOT, env=env,
                                             stdout=self.training_log, stderr=subprocess.STDOUT, creationflags=flags)
        except OSError:
            self.training_log.close()
            self.training_log = None
            raise
        self.training_state = "running"
        return self.job_status()

    def analysis(self):
        tables = []
        results = json.loads((self.out / "test_results.json").read_text(encoding="utf-8"))
        groups = []
        for method in ["C", "D", "E"]:
            for group, values in results[method]["groups"].items():
                groups.append({"方法": method, "口味倾向": group, "用户数": values["users"],
                               "NDCG@10": values["ndcg@10"], "热度偏离": values["calibration_distance@10"]})
        tables.append({"title": "不同口味人群的效果", "rows": groups})
        for name, title in [("ablation.csv", "偏置校准与预测收缩的消融实验"), ("sparsity.csv", "评分保留比例实验"),
                            ("stability.csv", "移除约 5% 训练评分后的稳定性")]:
            if (self.out / name).exists():
                tables.append({"title": title, "rows": records(pd.read_csv(self.out / name))})
        review = self.out / "review_v2" / "summary.csv"
        if review.exists():
            cols = ["model","ndcg@10","recall@10","hr@10","jaccard","rbo","has_one","key_fell","random_fell"]
            tables.append({"title":"含 EASE 的留出测试 · 排序、稳定性与解释", "rows":records(pd.read_csv(review)[cols])})
        path = self.out / "structure_benchmark.csv"
        if path.exists():
            frame = pd.read_csv(path)
            columns = ["density", "build_ms", "memory_mib", "lookup_median_us", "user_scan_median_us", "common_cosine_median_us", "common_users_median_us", "update_median_us"]
            optional = ["common_movies_median_us", "user_cosine_median_us", "movie_top10_ms",
                        "user_top10_ms", "overwrite_median_us", "insert_median_us"]
            columns.extend(key for key in optional if key in frame)
            frame = frame.groupby(["case", "level", "structure"], as_index=False)[columns].median()
            tables.append({"title": f"评分关系存储实验（{frame.structure.nunique()} 种结构，各组中位数）", "rows": records(frame)})
        extras = {}
        for name in ["database_benchmark.json", "paired_bootstrap.json", "explanation_audit.json"]:
            if (self.out / name).exists():
                extras[name] = json.loads((self.out / name).read_text(encoding="utf-8"))
        return {"tables": tables, "extra": extras, "cleaning": self.dataset.report,
                "serving_run": self.manifest["serving_run_id"], "database": self.store.engine.dialect.name}


class CinemaHandler(BaseHTTPRequestHandler):
    server_version = "Cinema"
    sys_version = ""

    def version_string(self):
        # 不暴露 Python 版本，减少指纹信息。
        return self.server_version

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def payload(self, status, content, content_type="application/json; charset=utf-8"):
        if not isinstance(content, bytes):
            content = json.dumps(content, ensure_ascii=False, allow_nan=False,
                                 default=lambda x: x.item() if isinstance(x, np.generic) else str(x)).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        if getattr(self, "set_cookie", None):
            self.send_header("Set-Cookie", self.set_cookie)
        self.send_header("Cache-Control", "no-store" if content_type.startswith("application/json") else "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        try:
            self.end_headers()
            self.wfile.write(content)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_GET(self):
        if proxy_agent(self):
            return
        if not self.local_host():
            return self.payload(403, {"error": "请通过本机地址访问"})
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)
        if path.startswith("/api/") and not self.same_origin():
            return self.payload(403, {"error": "只接受本地页面访问"})
        params = {k: v[-1] for k, v in parse_qs(parsed.query).items()}
        app = self.server.cinema
        try:
            if path == "/api/health":
                return self.payload(200, b"movie-catalog-web", "text/plain; charset=utf-8")
            if path.startswith("/api/"):
                if getattr(self.server,"auth",None):
                    self.read_session()
                    if path == "/api/bootstrap":
                        return self.payload(200,self.account_bootstrap())
                    app = self.authorized_app(path,params)
                    if path == "/api/admin/accounts":
                        return self.payload(200,{"accounts":self.server.auth.list_accounts(),
                            "legacy":self.server.auth.legacy_status(),"local":self.is_local()})
                req_lock = getattr(app, "_account_lock", app.lock)
                with req_lock:
                    app.job_status()
                    app.reload()
                    if path == "/api/bootstrap":
                        result = app.bootstrap()
                        if getattr(self.server, "agent_port", None):
                            result["features"].append("agent")
                    elif path == "/api/recommendations":
                        result = app.recommendations(params)
                    elif path == "/api/movie":
                        result = app.detail(params.get("id", "1"), params.get("user", "1"), params.get("mode"), params.get("genre",""))
                    elif path == "/api/peers":
                        from .peers import lookup
                        result = lookup(app, params.get("user", "0"))
                    elif path == "/api/similar":
                        result = app.similar(params.get("id", "483"), params.get("user", "1"), params.get("method","knn"))
                    elif path == "/api/catalog":
                        result = app.catalog(params.get("q", ""), integer(params.get("limit", 60), "查询数量", 1, 1682))
                    elif path == "/api/history":
                        result = app.history(params.get("user", "1"))
                    elif path == "/api/favorites":
                        result = app.favorites()
                    elif path == "/api/experiments":
                        result = app.experiments()
                    elif path == "/api/analysis":
                        result = app.analysis()
                    elif path == "/api/training":
                        result = app.job_status()
                    elif path.startswith("/api/export/"):
                        name = path.rsplit("/", 1)[-1]
                        if name not in EXPORTS or not (app.out / name).is_file():
                            return self.payload(404, {"error": "没有这个实验文件"})
                        return self.payload(200, (app.out / name).read_bytes(),
                                            "text/csv; charset=utf-8" if name.endswith(".csv") else "application/json; charset=utf-8")
                    else:
                        return self.payload(404, {"error": "接口不存在"})
                return self.payload(200, result)
            relative = "index.html" if path == "/" else path.lstrip("/")
            target = (WEB / relative).resolve()
            if not target.is_relative_to(WEB.resolve()) or not target.is_file():
                return self.payload(404, {"error": "页面不存在"})
            kind = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            if target.suffix == ".js":
                kind = "application/javascript"
            content = target.read_bytes()
            if content.startswith(b"\x89PNG\r\n\x1a\n"):
                kind = "image/png"
            self.payload(200, content, kind + ("; charset=utf-8" if kind.startswith("text/") else ""))
        except AuthError as error:
            self.payload(error.status, {"error":str(error)})
        except (ValueError, KeyError) as error:
            self.payload(400, {"error": str(error)})
        except Exception:
            import traceback
            traceback.print_exc()
            self.payload(500, {"error": "读取数据失败，请查看演示日志后重试"})

    def do_POST(self):
        if proxy_agent(self):
            return
        if not self.local_host():
            return self.payload(403, {"error": "请通过本机地址访问"})
        if not self.same_origin():
            return self.payload(403, {"error": "只接受本地页面提交"})
        multi = getattr(self.server,"auth",None)
        if multi: self.read_session()
        if multi and not self.session:
            return self.payload(401,{"error":"登录状态已失效，请重新登录"})
        expected = self.session["csrf"] if multi and self.session else "" if multi else self.server.cinema.csrf_token
        tokens = self.headers.get_all("X-CSRF-Token", [])
        if not expected or len(tokens) != 1 or not tokens[0].isascii() or not secrets.compare_digest(tokens[0], expected):
            return self.payload(403, {"error": "页面校验已失效，请刷新页面后重试"})
        if len(self.headers.get_all("Content-Type", [])) != 1 or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            return self.payload(415, {"error": "请提交 JSON"})
        app = self.server.cinema
        try:
            if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) != 1:
                return self.payload(400, {"error": "请求长度格式不正确"})
            if self.path in {"/api/import/preview", "/api/retrain"}:
                quota = 12 if self.path.endswith("preview") else 3
                budget_key = (self.path, self.session.get("account_id")) if multi else self.path
                if not app.request_budget.allow(budget_key, quota, 60):
                    return self.payload(429, {"error": "操作较频繁，请稍后重试"})
            limit = 20 * 1024 * 1024 if self.path == "/api/import/preview" else 256 * 1024 if self.path == "/api/import/commit" else 8192
            size = integer(self.headers.get("Content-Length", 0), "提交大小", 0, limit)
            content = self.rfile.read(size)
            if len(content) != size:
                raise ValueError("提交内容不完整")
            body = strict_json(content or b"{}")
            if not isinstance(body, dict):
                raise ValueError("提交内容必须是对象")
            if multi and self.path.startswith("/api/auth/"):
                # Auth actions run scrypt (gated by _HASH_SLOTS) and only touch SQLite;
                # keep them outside app.lock so login/register bursts never stall browsing APIs.
                self.read_session()
                if not self.session or self.session["csrf"] != expected:
                    raise AuthError("登录状态已失效，请重新登录",401)
                return self.payload(200,self.auth_action(body))
            with app.lock:
                if multi:
                    # Recheck after waiting for the lock: logout/disable may have won.
                    self.read_session()
                    if not self.session or self.session["csrf"] != expected:
                        raise AuthError("登录状态已失效，请重新登录",401)
                    app = self.authorized_app(self.path,body)
                    if self.path == "/api/admin/active":
                        multi.set_active(self.session["account"],body.get("account_id"),body.get("active"))
                        return self.payload(200,{"saved":True})
                    if self.path == "/api/admin/claim":
                        multi.claim_legacy(self.session["account"],local=self.is_local())
                        self.server.cinema.for_account(self.session["account_id"]).invalidate_personal()
                        return self.payload(200,{"saved":True})
                app.job_status()
                app.reload()
                if self.path == "/api/rating":
                    user, movie = app.user(body.get("user")), app.movie_id(body.get("movie"))
                    if user == 0:
                        value = body.get("rating")
                        if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value) or not .5 <= value <= 5:
                            raise ValueError("个人评分须在 0.5 到 5 之间")
                        rating = float(value)
                        result = app.personal_rating(movie, rating)
                    else:
                        rating = integer(body.get("rating"), "评分", 1, 5)
                        if app.job_status()["state"] == "running":
                            return self.payload(409, {"error": "正在生成新模型，请完成后再修改评分"})
                        app.store.set_rating(user, movie, rating)
                        result = {"saved": True, "stale": True, "rating": rating}
                elif self.path == "/api/import/preview":
                    result = app.preview_import(body)
                elif self.path == "/api/favorite":
                    result = app.set_favorite(body)
                elif self.path == "/api/import/commit":
                    result = app.commit_import(body)
                elif self.path == "/api/personal/match":
                    record = body.get("record_id")
                    if not isinstance(record, str):
                        raise ValueError("观影记录编号不正确")
                    app.library.match(record, app.movie_id(body.get("movie")))
                    app.invalidate_personal()
                    result = {"saved": True, "summary": app.personal().summary()}
                elif self.path == "/api/personal/remove":
                    record = body.get("record_id")
                    if not isinstance(record, str):
                        raise ValueError("观影记录编号不正确")
                    app.library.remove(record)
                    app.invalidate_personal()
                    result = {"removed": True, "summary": app.personal().summary()}
                elif self.path == "/api/retrain":
                    result = app.start_training()
                else:
                    return self.payload(404, {"error": "接口不存在"})
            self.payload(200, result)
        except TimeoutError:
            self.payload(408, {"error": "提交超时，请重试"})
        except AuthError as error:
            extra = {"totp_required": True} if getattr(error, "totp_required", False) else {}
            self.payload(error.status, {"error":str(error), **extra})
        except (ValueError, KeyError) as error:
            self.payload(400, {"error": str(error)})
        except Exception:
            import traceback
            traceback.print_exc()
            self.payload(500, {"error": "操作未完成，请查看演示日志"})

    def external_scheme(self):
        if getattr(self.server,"behind_proxy",False):
            return self.headers.get("X-Forwarded-Proto","http").strip().lower()
        return "https" if getattr(self.server,"tls",False) else "http"

    def local_host(self):
        port = self.server.server_address[1]
        hosts = getattr(self.server,"allowed_hosts",{"127.0.0.1","localhost"})
        values = self.headers.get_all("Host", [])
        if len(values) != 1:
            return False
        header = values[0]
        if getattr(self.server,"behind_proxy",False):
            # 反代后面浏览器看到的是代理端口，只校验主机名，端口由代理决定。
            name = header.rsplit(":", 1)[0].strip("[]").lower()
            return name in {host.lower() for host in hosts}
        return header in {f"{host}:{port}" for host in hosts}

    def same_origin(self):
        origins = self.headers.get_all("Origin", [])
        sites = self.headers.get_all("Sec-Fetch-Site", [])
        if len(origins) > 1 or len(sites) > 1:
            return False
        if sites and sites[0] not in {"same-origin", "none"}:
            return False
        if not origins:
            return True
        if getattr(self.server,"behind_proxy",False):
            # 代理转发的协议与外部主机名要和浏览器 Origin 完全一致。
            scheme = self.headers.get("X-Forwarded-Proto", "http").strip().lower()
            forwarded = self.headers.get_all("X-Forwarded-Host", [])
            host = forwarded[-1] if forwarded else self.headers.get("Host", "")
            if scheme not in {"http", "https"} or len(forwarded) > 1:
                return False
            return origins[0] == f"{scheme}://{host}"
        scheme = "https" if getattr(self.server,"tls",False) else "http"
        return origins[0] == f'{scheme}://{self.headers.get("Host", "")}'

    def client_ip(self):
        if getattr(self.server,"behind_proxy",False):
            forwarded = self.headers.get_all("X-Forwarded-For", [])
            if len(forwarded) == 1:
                hops = [hop.strip() for hop in forwarded[0].split(",") if hop.strip()]
                if hops:
                    try:
                        return str(ipaddress.ip_address(hops[-1]))
                    except ValueError:
                        pass
        return self.client_address[0]

    def is_local(self):
        try:
            return ipaddress.ip_address(self.client_ip()).is_loopback
        except ValueError:
            return False

    def read_session(self):
        self.session = None
        self.session_token = None
        try:
            if len(self.headers.get_all("Cookie",[])) > 1: return
            cookie = SimpleCookie(self.headers.get("Cookie",""))
            if COOKIE in cookie:
                self.session_token = cookie[COOKIE].value
                self.session = self.server.auth.session(self.session_token)
        except CookieError: pass

    def issue_cookie(self, account_id=None):
        token,row = self.server.auth.issue(account_id,self.session_token)
        self.session_token = token
        self.session = self.server.auth.session(token)
        secure = "; Secure" if self.external_scheme() == "https" else ""
        self.set_cookie = f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_SECONDS if account_id else 1800}{secure}"

    def account_bootstrap(self):
        if not self.session:
            if not self.server.cinema.request_budget.allow(("anonymous",self.client_ip()),60,60):
                raise AuthError("访问较频繁，请稍后重试",429)
            self.issue_cookie()
        actor = self.session["account"]
        common = {"csrf_token":self.session["csrf"],"account":actor,
                  "setup_required":not self.server.auth.initialized(),"setup_allowed":self.is_local()}
        if actor is None: return common
        context = self.server.cinema.for_account(actor["account_id"])
        with context._account_lock:
            context.reload()
            result = context.bootstrap()
        if getattr(self.server, "agent_port", None):
            result["features"].append("agent")
        if actor["role"] != "admin":
            result["users"] = result["users"][:1]
            result["training"] = {"state":"idle"}
        result.update(common)
        result["features"].append("accounts")
        return result

    def authorized_app(self,path,params):
        if not self.session or not self.session["account"]:
            raise AuthError("请先登录",401)
        actor = self.session["account"]
        admin = path in {"/api/retrain","/api/training","/api/experiments","/api/analysis"} or path.startswith(("/api/admin/","/api/export/"))
        if admin and actor["role"] != "admin": raise AuthError("需要管理员权限")
        if params.get("user",0) not in (0,"0",None) and actor["role"] != "admin":
            raise AuthError("只能访问自己的观影档案")
        params.setdefault("user",0)
        return self.server.cinema.for_account(actor["account_id"])

    def auth_action(self,body):
        path = self.path
        manager = self.server.auth
        if path == "/api/auth/logout":
            manager.revoke(self.session_token)
            self.issue_cookie()
            return {"saved":True}
        if path == "/api/auth/2fa/start":
            if not self.session or not self.session["account"]:
                raise AuthError("请先登录",401)
            return manager.start_totp(self.session["account"])
        if path == "/api/auth/2fa/enable":
            if not self.session or not self.session["account"]:
                raise AuthError("请先登录",401)
            return manager.enable_totp(self.session["account"], body.get("code"), ip=self.client_ip())
        if path == "/api/auth/2fa/disable":
            if not self.session or not self.session["account"]:
                raise AuthError("请先登录",401)
            return manager.disable_totp(self.session["account"], body.get("password"), ip=self.client_ip())
        if path == "/api/auth/2fa/recovery":
            if not self.session or not self.session["account"]:
                raise AuthError("请先登录",401)
            return manager.regenerate_recovery(self.session["account"], body.get("password"), ip=self.client_ip())
        if path == "/api/auth/password":
            if not self.session or not self.session["account"]:
                raise AuthError("请先登录",401)
            manager.change_password(self.session["account"], body.get("old"), body.get("new"),
                                    ip=self.client_ip())
            self.set_cookie = f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict"
            return {"changed":True,"relogin":True}
        if path not in {"/api/auth/login","/api/auth/register","/api/auth/setup"}:
            raise AuthError("接口不存在",404)
        if self.session["account"]: raise AuthError("请先退出当前账号")
        budget = self.server.cinema.request_budget
        if not budget.allow(("auth",self.client_ip()),15,60):
            raise AuthError("尝试较频繁，请一分钟后再试",429)
        if path.endswith("login"):
            actor = manager.login(body.get("username"),body.get("password"),ip=self.client_ip(),
                                   code=body.get("code"))
        else:
            actor = manager.create(body.get("username"),body.get("password"),
                setup=path.endswith("setup"),local=self.is_local())
        self.issue_cookie(actor["account_id"])
        return {"account":actor,"csrf_token":self.session["csrf"]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8501)
    parser.add_argument("--lan", action="store_true", help="允许局域网访问（可信网络演示）")
    parser.add_argument("--proxy", action="store_true",
        help="运行在反向代理之后：信任 X-Forwarded-For/Proto/Host，只监听本机回环")
    parser.add_argument("--allowed-host", action="append", default=[], metavar="HOST",
        help="反代对外使用的主机名或 IP，可重复")
    parser.add_argument("--extra-bind", action="append", default=[], metavar="IP",
        help="反代模式下额外监听的受信任内网网卡 IP（例如本机 Tailscale IP），可重复")
    parser.add_argument("--trusted-proxy", action="append", default=[], metavar="IP",
        help="仅允许这些上游反代源 IP 连入 extra-bind（例如 VPS 的 Tailscale IP），可重复")
    parser.add_argument("--agent-port", type=int, default=0,
        help="影灯回环服务端口；0 表示不启用 /agent/ 转发")
    parser.add_argument("--cert", help="HTTPS PEM certificate")
    parser.add_argument("--key", help="HTTPS private key")
    args = parser.parse_args()
    if bool(args.cert) != bool(args.key): raise ValueError("HTTPS 需要同时提供证书和私钥")
    if args.proxy and args.lan:
        raise ValueError("--proxy 与 --lan 不能同时使用：对外端口由反向代理提供")
    if args.extra_bind and not args.proxy:
        raise ValueError("--extra-bind 仅用于 --proxy 反代模式")
    app = Cinema()
    auth_manager = Accounts(app.store)
    gateway_token = os.environ.get("MOVIE_AGENT_GATEWAY_TOKEN", "")
    agent_port = args.agent_port or None
    if agent_port and not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", gateway_token):
        raise ValueError("启用 /agent/ 时需要有效的 MOVIE_AGENT_GATEWAY_TOKEN")
    allowed_hosts = {"127.0.0.1","localhost"}
    if args.lan: allowed_hosts.update(lan_addresses())
    if args.proxy:
        # 反代后面浏览器用的是对外地址，这里同时放行本机局域网地址与显式声明的主机名。
        allowed_hosts.update(lan_addresses())
        allowed_hosts.update(host.strip().lower() for host in args.allowed_host if host.strip())

    def configure_server(bind_host, trusted=None):
        srv = LocalHTTPServer((bind_host, args.port), CinemaHandler)
        srv.cinema = app
        srv.auth = auth_manager
        srv.agent_port = agent_port
        srv.agent_gateway_token = gateway_token
        srv.allowed_hosts = allowed_hosts
        srv.behind_proxy = bool(args.proxy)
        srv.trusted_proxies = trusted
        srv.tls = bool(args.cert and args.key)
        if srv.tls:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(args.cert,args.key)
            srv.socket = context.wrap_socket(srv.socket,server_side=True)
        return srv

    server = configure_server("0.0.0.0" if args.lan else "127.0.0.1")
    trusted_set = {ip.strip() for ip in args.trusted_proxy if ip.strip()}
    if trusted_set:
        trusted_set.add("127.0.0.1")
    extra_servers = []
    extra_threads = []
    for bind_ip in dict.fromkeys(ip.strip() for ip in args.extra_bind if ip.strip()):
        if bind_ip in {"127.0.0.1", "0.0.0.0"}:
            continue
        extra = configure_server(bind_ip, trusted=trusted_set or None)
        t = threading.Thread(target=extra.serve_forever, kwargs={"poll_interval": .25}, daemon=True)
        t.start()
        extra_servers.append(extra)
        extra_threads.append(t)
        print(f"内网反代监听：http://{bind_ip}:{args.port}（受信任代理：{', '.join(sorted(trusted_set)) or '不限'}）", flush=True)
    scheme = "https" if server.tls else "http"
    for host in sorted(server.allowed_hosts): print(f"访问地址：{scheme}://{host}:{args.port}",flush=True)
    if server.behind_proxy:
        print(f"反代模式：Host 白名单 {' / '.join(sorted(server.allowed_hosts))}，对外端口由代理决定",flush=True)
    try:
        server.serve_forever(poll_interval=.25)
    except KeyboardInterrupt:
        pass
    finally:
        for extra in extra_servers:
            extra.shutdown()
            extra.server_close()
        for t in extra_threads:
            t.join(3)
        server.server_close()
        app.store.engine.dispose()


if __name__ == "__main__":
    main()
