"""Persistent personal diary and immediate, explainable new-user recommendations."""
from __future__ import annotations

import uuid
import numpy as np
from sqlalchemy import delete, insert, select, update, true
from sqlalchemy.exc import IntegrityError

from .imports import title_key
from .store import import_receipts, now, personal_records, account_records, account_receipts

FIELDS = ("douban_id", "movie_id", "title", "original_title", "year", "genres", "status", "rating", "marked_at")


class PersonalLibrary:
    def __init__(self, engine, account_id=None):
        self.engine = engine
        self.account_id = account_id
        self.table = personal_records if account_id is None else account_records
        self.receipts = import_receipts if account_id is None else account_receipts

    def scope(self, table):
        return true() if self.account_id is None else table.c.account_id == self.account_id

    def records(self):
        with self.engine.connect() as conn:
            return [dict(r) for r in conn.execute(select(self.table).where(self.scope(self.table)).order_by(
                self.table.c.marked_at.desc(), self.table.c.updated_at.desc(),
                self.table.c.record_id)).mappings()]

    def merge(self, incoming):
        """One transaction; a repeated export is idempotent and older records cannot overwrite newer ones."""
        with self.engine.begin() as conn:
            return self._merge(conn, incoming)

    def receipt(self, token_hash, choices_hash):
        with self.engine.connect() as conn:
            row = conn.execute(select(self.receipts).where(self.scope(self.receipts)).where(
                self.receipts.c.token_hash == token_hash)).mappings().first()
        if row is None:
            return None
        if row["choices_hash"] != choices_hash:
            raise ValueError("这次导入已经完成，不能使用原预览修改匹配；请重新预览")
        return dict(row["result"])

    def commit_import(self, token_hash, choices_hash, incoming, still_valid):
        """Receipt uniqueness serializes competing commits, even across processes.

        Crash before COMMIT rolls back both receipt and records. Crash after
        COMMIT permits a read-only replay with the original choices. Preview
        expiry is rechecked AFTER acquiring the database write lock.
        """
        try:
            with self.engine.begin() as conn:
                conn.execute(insert(self.receipts), dict(**({"account_id":self.account_id} if self.account_id is not None else {}), token_hash=token_hash,
                    choices_hash=choices_hash, result={}, created_at=now()))
                if not still_valid():
                    raise ValueError("预览已过期，请重新选择文件")
                result = self._merge(conn, incoming)
                conn.execute(update(self.receipts).where(self.scope(self.receipts)).where(self.receipts.c.token_hash == token_hash)
                             .values(result=result))
            return result
        except IntegrityError:
            # Only a committed receipt is replayable. Other constraint errors
            # still fail and the transaction has already rolled back.
            result = self.receipt(token_hash, choices_hash)
            if result is None:
                raise
            return result

    def _merge(self, conn, incoming):
        counts = {"added": 0, "updated": 0, "unchanged": 0, "older": 0}
        existing = [dict(r) for r in conn.execute(select(self.table).where(self.scope(self.table))).mappings()]
        by_id = {r["douban_id"]: r for r in existing if r["douban_id"]}
        by_movie = {r["movie_id"]: r for r in existing if r["movie_id"]}
        by_title = {(title_key(r["title"]), r["year"]): r for r in existing}
        for record in incoming:
            values = {k: record.get(k) for k in FIELDS}
            old = by_id.get(record["douban_id"]) if record["douban_id"] else None
            if old is None:
                candidate = by_movie.get(record["movie_id"]) if record["movie_id"] else None
                if candidate and candidate["douban_id"] and record["douban_id"] and candidate["douban_id"] != record["douban_id"]:
                    raise ValueError(f'“{record["title"]}”与另一个豆瓣条目匹配到同一电影，请调整匹配后重试')
                old = candidate
            if old is None:
                candidate = by_title.get((title_key(record["title"]), record["year"]))
                if candidate and not (candidate["douban_id"] and record["douban_id"] and candidate["douban_id"] != record["douban_id"]):
                    old = candidate
            if old:
                if record["marked_at"] and old["marked_at"] and record["marked_at"] < old["marked_at"]:
                    counts["older"] += 1
                    continue
                # Missing source identifiers and metadata must not erase an earlier confirmed match.
                for field in ("douban_id", "movie_id", "original_title", "year", "genres", "marked_at"):
                    if field == "movie_id" and record.get("clear_match"):
                        continue
                    if not values[field]:
                        values[field] = old[field]
                conflict = by_movie.get(values["movie_id"]) if values["movie_id"] else None
                if conflict and conflict["record_id"] != old["record_id"]:
                    raise ValueError(f'“{record["title"]}”的匹配与已有观影记录重复，请重新选择')
                if all(values[k] == old[k] for k in FIELDS):
                    counts["unchanged"] += 1
                    continue
                values.update(source=record.get("source", "douban"), updated_at=now())
                conn.execute(update(self.table).where(self.scope(self.table)).where(self.table.c.record_id == old["record_id"]).values(**values))
                if old["movie_id"] != values["movie_id"]:
                    by_movie.pop(old["movie_id"], None)
                by_title.pop((title_key(old["title"]), old["year"]), None)
                old.update(values)
                current = old
                counts["updated"] += 1
            else:
                values.update(**({"account_id":self.account_id} if self.account_id is not None else {}), record_id=uuid.uuid4().hex, source=record.get("source", "douban"), updated_at=now())
                conn.execute(insert(self.table), values)
                current = values
                counts["added"] += 1
            if current["douban_id"]:
                by_id[current["douban_id"]] = current
            if current["movie_id"]:
                by_movie[current["movie_id"]] = current
            by_title[(title_key(current["title"]), current["year"])] = current
        return counts

    def match(self, record_id, movie_id):
        with self.engine.begin() as conn:
            old = conn.execute(select(self.table).where(self.scope(self.table)).where(self.table.c.record_id == record_id)).mappings().first()
            if old is None:
                raise ValueError("这条观影记录不存在")
            conflict = conn.scalar(select(self.table.c.record_id).where(self.scope(self.table)).where(
                (self.table.c.movie_id == movie_id) & (self.table.c.record_id != record_id)))
            if conflict:
                raise ValueError("这部电影已在你的档案中，请选择另一部影片")
            conn.execute(update(self.table).where(self.scope(self.table)).where(self.table.c.record_id == record_id).values(movie_id=movie_id, updated_at=now()))

    def remove(self, record_id):
        with self.engine.begin() as conn:
            result = conn.execute(delete(self.table).where(self.scope(self.table)).where(self.table.c.record_id == record_id))
            if not result.rowcount:
                raise ValueError("这条观影记录不存在")


class PersonalTaste:
    """Fold in a new user's explicit ratings without retraining/altering the shared ItemKNN.

    Genre evidence is a small signed correction. Unrated watched items carry weight .15,
    compared with up to 1 for explicit ratings. Wish-only records carry no evidence.
    """
    def __init__(self, model, records, films, genre_names, genre_aliases):
        self.model, self.records = model, records
        n = len(model.bi)
        self.ratings = np.zeros(n, dtype=float)
        self.seen = np.zeros(n, dtype=bool)
        self.current = {}
        genre_order = sorted(set(genre_names.values()))
        genre_index = {g: j for j, g in enumerate(genre_order)}
        features = np.array([[g in genre_aliases.get(i + 1, []) for g in genre_order] for i in range(n)], dtype=float)
        idf = np.log((n + 1) / (features.sum(axis=0) + 1)) + 1
        features *= idf
        features /= np.maximum(np.linalg.norm(features, axis=1, keepdims=True), 1e-12)
        self.features = features
        self.content_sources = []
        profile_weights = np.zeros(3)
        self.matched_count = 0
        self.rated_count = 0
        for record in records:
            movie, rating = record["movie_id"], record["rating"]
            active = record["status"] in {"watched", "watching"} or rating is not None
            if movie:
                i = movie - 1
                self.current[movie] = record
                self.matched_count += 1
                if rating is not None:
                    self.ratings[i] = rating
                    self.rated_count += 1
                if active:
                    self.seen[i] = True
                if rating is not None and rating >= 4:
                    profile_weights[model.bins[i]] += 1
                elif rating is None and record["status"] == "watched":
                    profile_weights[model.bins[i]] += .15
                vector = features[i]
            else:
                vector = np.zeros(len(genre_order))
                for genre in record["genres"]:
                    label = genre_names.get(genre, genre)
                    if label in genre_index:
                        vector[genre_index[label]] = idf[genre_index[label]]
                vector /= max(np.linalg.norm(vector), 1e-12)
            weight = (rating - 3) / 2 if rating is not None else .15 if record["status"] == "watched" else 0
            if weight and np.any(vector):
                self.content_sources.append((record, vector, weight))
        # Exclude all duplicate catalogue representations of a watched film.
        identities = {(title_key(films[i + 1]["english_title"]), films[i + 1]["year"])
                      for i in np.flatnonzero(self.seen)}
        for movie in films.values():
            if (title_key(movie["english_title"]), movie["year"]) in identities:
                self.seen[movie["id"] - 1] = True
        rated = self.ratings > 0
        self.user_bias = float((self.ratings[rated] - model.mean - model.bi[rated]).sum() /
                               (rated.sum() + model.config.bias_regularization))
        self.baseline = model.mean + self.user_bias + model.bi.astype(float)
        self.residual = np.where(rated, self.ratings - self.baseline, 0)
        safe = np.maximum(model.neighbors, 0)
        usable = (model.neighbors >= 0) & rated[safe]
        usable &= usable.cumsum(axis=1) <= model.config.neighbors
        self.weights = model.similarities * usable
        self.denominator = self.weights.sum(axis=1) + model.config.correction_regularization
        numerator = (self.weights * self.residual[safe]).sum(axis=1)
        self.knn_correction = np.divide(numerator, self.denominator, out=np.zeros(n), where=self.denominator > 0)
        self.content_denominator = 3 + sum(abs(w) for _, _, w in self.content_sources)
        profile = sum((vector * weight for _, vector, weight in self.content_sources), np.zeros(len(genre_order)))
        self.content_correction = .7 * (features @ profile) / self.content_denominator
        self.scores = self.baseline + self.knn_correction + self.content_correction
        prior = np.asarray(model.pop_info["prior"])
        self.profile = (profile_weights + 3 * prior) / (profile_weights.sum() + 3)
        self.has_evidence = bool(rated.any() or self.content_sources)
        if not self.has_evidence:
            self.note = "还没有能参与预测的评分或类型线索，暂时展示基础推荐。可在观影档案中匹配影片或补充评分。"
        elif not self.rated_count:
            self.note = "目前根据已看影片及文件中的类型线索推荐；补充评分后，可以更好地区分喜欢与不喜欢。"
        else:
            self.note = f"已使用 {self.rated_count} 部匹配影片的个人评分，并结合类型偏好生成推荐；已看与在看影片已排除。"

    def summary(self):
        return {"total": len(self.records), "matched": self.matched_count,
                "unmatched": len(self.records) - self.matched_count,
                "rated": sum(r["rating"] is not None for r in self.records),
                "usable_ratings": self.rated_count,
                "watched": sum(r["status"] == "watched" for r in self.records),
                "has_evidence": self.has_evidence, "note": self.note}

    def explain(self, movie):
        model = self.model
        den = float(self.denominator[movie])
        contributions = []
        for p in np.flatnonzero(self.weights[movie] > 0):
            neighbor = int(model.neighbors[movie, p])
            contributions.append({"movie_id": neighbor + 1, "rating": float(self.ratings[neighbor]),
                                  "similarity": float(self.weights[movie, p]),
                                  "common_users": int(model.support[movie, neighbor]),
                                  "residual": float(self.residual[neighbor]),
                                  "contribution": float(self.weights[movie, p] * self.residual[neighbor] / den)})
        contributions.sort(key=lambda t: -abs(t["contribution"]))
        content = []
        for record, vector, weight in self.content_sources:
            contribution = float(.7 * (self.features[movie] @ vector) * weight / self.content_denominator)
            if abs(contribution) > 1e-12:
                content.append({"title": record["title"], "rating": record["rating"],
                                "contribution": contribution, "status": record["status"]})
        content.sort(key=lambda t: -abs(t["contribution"]))
        base = float(self.baseline[movie])
        correction = float(self.content_correction[movie])
        prediction = float(self.scores[movie])
        return {"baseline": base, "raw_prediction": prediction, "display_rating": float(np.clip(prediction, 1, 5)),
                "neighbor_count": len(contributions), "fallback": not contributions,
                "contributions": contributions, "personal": True, "content_correction": correction,
                "content_contributions": content[:12], "content_other": sum(t["contribution"] for t in content[12:]),
                "content_count": len(content),
                "reconstruction_error": abs(base + sum(t["contribution"] for t in contributions) + correction - prediction)}
