"""Deterministic reranking; a ranking objective is never a predicted rating."""
from __future__ import annotations

import numpy as np

BIN_NAMES = ["长尾", "中等", "热门"]


def distance(p, q):
    return float(np.abs(np.asarray(p) - np.asarray(q)).sum() / 2)


def distribution(items, bins):
    if not len(items):
        return np.zeros(3)
    return np.bincount(bins[np.asarray(items, dtype=int)], minlength=3) / len(items)


def candidate_pool(scores, seen, counts, limit=None, allowed=None):
    valid = (~np.asarray(seen, dtype=bool)) & (counts > 0) & np.isfinite(scores)
    if allowed is not None:
        valid &= allowed
    indexes = np.flatnonzero(valid)
    indexes = indexes[np.argsort(-np.asarray(scores)[indexes], kind="stable")]
    return indexes if limit is None else indexes[:limit]


def rerank(scores, seen, counts, bins, profile, k=10, beta=0.0, gamma=0.0, pool_size=200, allowed=None):
    if k < 1 or not 0 <= beta <= 1 or gamma < 0:
        raise ValueError("推荐参数超出范围")
    pool = candidate_pool(scores, seen, counts, pool_size, allowed)
    if not len(pool):
        return []
    values = np.asarray(scores)[pool].astype(float)
    span = float(np.ptp(values))
    normalized = (values - values.min()) / span if span > 1e-12 else np.zeros(len(values))
    pop = np.log1p(counts[pool]) / max(float(np.log1p(counts.max())), 1e-12)
    selected, histogram, records = [], np.zeros(3), []
    available = np.ones(len(pool), dtype=bool)
    for step in range(min(k, len(pool))):
        outcomes = (histogram[None, :] + np.eye(3)[bins[pool]]) / (step + 1)
        mismatch = np.abs(outcomes - profile).sum(axis=1) / 2
        objective = (1 - beta) * normalized - beta * mismatch - gamma * pop
        objective[~available] = -np.inf
        chosen = int(np.argmax(objective))
        movie = int(pool[chosen])
        selected.append(movie)
        available[chosen] = False
        histogram[bins[movie]] += 1
        records.append({"movie_id": movie + 1, "rank": step + 1,
                        "raw_prediction": float(scores[movie]), "selection_objective": float(objective[chosen]),
                        "popularity_bin": BIN_NAMES[bins[movie]], "train_rating_count": int(counts[movie]),
                        "list_calibration_distance": float(mismatch[chosen])})
    return records
