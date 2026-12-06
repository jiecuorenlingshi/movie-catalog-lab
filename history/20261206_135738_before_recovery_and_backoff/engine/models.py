"""Bias-adjusted ItemKNN and an explicitly trained Bias-MF comparator."""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np


@dataclass
class Config:
    calibrated: bool = True
    neighbors: int = 40
    saved_neighbors: int = 100
    shrinkage: float = 30.0
    min_common: int = 3
    bias_regularization: float = 10.0
    bias_iterations: int = 15
    correction_regularization: float = 1.0
    mf_dimensions: int = 32
    mf_epochs: int = 35
    mf_lr: float = 0.008
    mf_reg: float = 0.05
    seed: int = 42


def fit_bias(ratings, regularization=10.0, iterations=15):
    observed = ratings > 0
    count = int(observed.sum())
    mean = float(ratings.sum(dtype=np.float64) / count) if count else 3.0
    bu = np.zeros(ratings.shape[0], np.float32)
    bi = np.zeros(ratings.shape[1], np.float32)
    nu, ni = observed.sum(axis=1), observed.sum(axis=0)
    for _ in range(iterations):
        bu = ((ratings - (mean + bi)[None, :]) * observed).sum(axis=1) / (nu + regularization)
        bi = ((ratings - (mean + bu)[:, None]) * observed).sum(axis=0) / (ni + regularization)
    return mean, bu.astype(np.float32), bi.astype(np.float32)


def popularity_profile(ratings, smoothing=3.0):
    counts = (ratings > 0).sum(axis=0)
    positive = counts[counts > 0]
    q50, q80 = np.quantile(positive, [0.5, 0.8]) if len(positive) else (0, 0)
    # Equal observed popularity always receives the same bin.
    bins = np.where(counts > q80, 2, np.where(counts > q50, 1, 0)).astype(np.int8)
    likes = ratings >= 4
    bin_likes = np.column_stack([likes[:, bins == b].sum(axis=1) for b in range(3)]).astype(float)
    prior = bin_likes.sum(axis=0)
    prior = (prior + 1e-8) / (prior.sum() + 3e-8)
    profiles = (bin_likes + smoothing * prior) / (bin_likes.sum(axis=1, keepdims=True) + smoothing)
    return counts, bins, profiles, {"q50": float(q50), "q80": float(q80), "smoothing": smoothing, "prior": prior.tolist()}


class ItemKNN:
    kind = "itemknn"

    def __init__(self, config=None):
        self.config = config or Config()
        self._scores = None

    def fit(self, ratings):
        started = time.perf_counter()
        self.ratings = np.asarray(ratings, dtype=np.float32).copy()
        observed = self.ratings > 0
        self.mean, self.bu, self.bi = fit_bias(self.ratings, self.config.bias_regularization, self.config.bias_iterations)
        base = self.mean + self.bu[:, None] + self.bi[None, :]
        self.residual = np.where(observed, self.ratings - base if self.config.calibrated else self.ratings, 0).astype(np.float32)
        mask = observed.astype(np.float32)
        self.support = np.rint(mask.T @ mask).astype(np.int32)
        cross = self.residual.T @ self.residual
        squares = (self.residual ** 2).T @ mask
        denominator = np.sqrt(np.maximum(0, squares * squares.T))
        similarities = np.divide(cross, denominator, out=np.zeros_like(cross), where=denominator > 1e-12)
        similarities = np.clip(similarities, -1, 1)
        similarities *= self.support / (self.support + self.config.shrinkage)
        similarities[self.support < self.config.min_common] = 0
        np.fill_diagonal(similarities, 0)
        keep = min(self.config.saved_neighbors, max(0, ratings.shape[1] - 1))
        indexes = np.argsort(-similarities, axis=1, kind="stable")[:, :keep]
        self.similarities = np.take_along_axis(similarities, indexes, axis=1)
        self.neighbors = np.where(self.similarities > 0, indexes, -1).astype(np.int32)
        self.similarities = np.maximum(self.similarities, 0).astype(np.float32)
        self.counts, self.bins, self.profiles, self.pop_info = popularity_profile(self.ratings)
        self.fit_seconds = time.perf_counter() - started
        self._scores = None
        return self

    def _terms(self, user):
        safe = np.maximum(self.neighbors, 0)
        usable = (self.neighbors >= 0) & (self.ratings[user, safe] > 0)
        usable &= usable.cumsum(axis=1) <= self.config.neighbors
        weights = self.similarities * usable
        denominator = weights.sum(axis=1)
        return safe, usable, weights, denominator

    def predict_user(self, user):
        safe, _, weights, denominator = self._terms(user)
        numerator = (weights * self.residual[user, safe]).sum(axis=1)
        if self.config.calibrated:
            base = self.mean + self.bu[user] + self.bi
        else:
            # Shrunk film average for unsupported predictions in the raw model.
            base = (self.ratings.sum(axis=0) + 10 * self.mean) / (self.counts + 10)
        normalizer = denominator + (self.config.correction_regularization if self.config.calibrated else 0)
        correction = np.divide(numerator, normalizer, out=np.zeros_like(numerator), where=denominator > 0)
        if self.config.calibrated:
            return (base + correction).astype(np.float32)
        return np.where(denominator > 0, correction, base).astype(np.float32)

    def score_matrix(self):
        if self._scores is None:
            self._scores = np.stack([self.predict_user(u) for u in range(len(self.ratings))])
        return self._scores

    def explain(self, user, movie):
        neighbors = self.neighbors[movie]
        safe = np.maximum(neighbors, 0)
        usable = (neighbors >= 0) & (self.ratings[user, safe] > 0)
        usable &= usable.cumsum() <= self.config.neighbors
        weights = self.similarities[movie] * usable
        den = float(weights.sum())
        normalizer = den + (self.config.correction_regularization if self.config.calibrated else 0)
        if self.config.calibrated:
            base = float(self.mean + self.bu[user] + self.bi[movie])
        else:
            base = 0.0 if den > 0 else float((self.ratings[:, movie].sum() + 10 * self.mean) / (self.counts[movie] + 10))
        contributions = []
        if den > 0:
            for p in np.flatnonzero(usable):
                neighbor = int(safe[p])
                contributions.append({
                    "movie_id": neighbor + 1, "rating": float(self.ratings[user, neighbor]),
                    "similarity": float(weights[p]),
                    "common_users": int(self.support[movie, neighbor]),
                    "residual": float(self.residual[user, neighbor]),
                    "contribution": float(weights[p] * self.residual[user, neighbor] / normalizer),
                })
        contributions.sort(key=lambda x: -abs(x["contribution"]))
        numerator = float((weights * self.residual[user, safe]).sum())
        prediction = base + numerator / normalizer if den > 0 else base
        return {"baseline": base, "raw_prediction": prediction, "display_rating": float(np.clip(prediction, 1, 5)),
                "neighbor_count": len(contributions), "fallback": den == 0,
                "contributions": contributions,
                "reconstruction_error": abs(base + sum(x["contribution"] for x in contributions) - prediction)}

    def save(self, path):
        np.savez_compressed(path, config=json.dumps(asdict(self.config)), ratings=self.ratings,
                            mean=self.mean, bu=self.bu, bi=self.bi, neighbors=self.neighbors,
                            similarities=self.similarities, support=self.support, fit_seconds=self.fit_seconds)

    @classmethod
    def load(cls, path):
        with np.load(path, allow_pickle=False) as z:
            config = json.loads(str(z["config"]))
            config.setdefault("correction_regularization", 0.0)  # preserve pre-shrinkage saved artifacts
            model = cls(Config(**config))
            for key in ["ratings", "bu", "bi", "neighbors", "similarities", "support"]:
                setattr(model, key, z[key].copy())
            model.mean = float(z["mean"])
            model.fit_seconds = float(z["fit_seconds"])
        observed = model.ratings > 0
        base = model.mean + model.bu[:, None] + model.bi[None, :]
        model.residual = np.where(observed, model.ratings - base if model.config.calibrated else model.ratings, 0).astype(np.float32)
        model.counts, model.bins, model.profiles, model.pop_info = popularity_profile(model.ratings)
        return model


class BiasMF:
    kind = "biasmf"

    def __init__(self, config=None):
        self.config = config or Config()
        self._scores = None

    def fit(self, ratings):
        start = time.perf_counter()
        self.ratings = ratings.copy()
        self.mean, self.bu, self.bi = fit_bias(ratings, self.config.bias_regularization, self.config.bias_iterations)
        self.counts, self.bins, self.profiles, self.pop_info = popularity_profile(ratings)
        rng = np.random.default_rng(self.config.seed)
        dim = self.config.mf_dimensions
        self.p = rng.normal(0, 0.05, (ratings.shape[0], dim)).astype(np.float32)
        self.q = rng.normal(0, 0.05, (ratings.shape[1], dim)).astype(np.float32)
        users, movies = np.nonzero(ratings)
        targets = ratings[users, movies]
        self.loss_history = []
        for epoch in range(self.config.mf_epochs):
            order = rng.permutation(len(users))
            lr = self.config.mf_lr / (1 + epoch * 0.02)
            for offset in range(0, len(order), 256):
                batch = order[offset:offset + 256]
                u, i, target = users[batch], movies[batch], targets[batch]
                pu, qi = self.p[u].copy(), self.q[i].copy()
                error = target - (self.mean + self.bu[u] + self.bi[i] + (pu * qi).sum(axis=1))
                reg = self.config.mf_reg
                # Accumulation handles repeated user/item IDs within a batch.
                np.add.at(self.p, u, lr * (error[:, None] * qi - reg * pu))
                np.add.at(self.q, i, lr * (error[:, None] * pu - reg * qi))
                np.add.at(self.bu, u, lr * (error - reg * self.bu[u]))
                np.add.at(self.bi, i, lr * (error - reg * self.bi[i]))
            pred = self.mean + self.bu[users] + self.bi[movies] + (self.p[users] * self.q[movies]).sum(axis=1)
            rmse = float(np.sqrt(np.mean((targets - pred) ** 2)))
            if not np.isfinite(rmse):
                raise ValueError("矩阵分解训练出现非有限损失")
            self.loss_history.append({"epoch": epoch + 1, "train_rmse": rmse})
        self.fit_seconds = time.perf_counter() - start
        return self

    def score_matrix(self):
        if self._scores is None:
            self._scores = self.mean + self.bu[:, None] + self.bi[None, :] + self.p @ self.q.T
        return self._scores

    def predict_user(self, user):
        return self.score_matrix()[user]
