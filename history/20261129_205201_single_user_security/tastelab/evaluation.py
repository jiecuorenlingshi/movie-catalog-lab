"""Macro-user full-catalog evaluation with explicit warm-start accounting."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .ranking import candidate_pool, distance, distribution, rerank


def user_groups(reference):
    tendency = reference.profiles @ np.array([0.0, 0.5, 1.0])
    lo, hi = np.quantile(tendency, [1 / 3, 2 / 3])
    return np.where(tendency <= lo, "小众倾向", np.where(tendency <= hi, "中间倾向", "热门倾向"))


def evaluate(model, holdout, beta=0.0, gamma=0.0, scores=None, reference=None, seen=None):
    reference = reference or model
    scores = model.score_matrix() if scores is None else scores
    seen = reference.ratings > 0 if seen is None else seen
    eligible_counts = reference.counts
    groups = user_groups(reference)
    records, lists = [], {}
    excluded_no_positive = 0
    excluded_cold_users = 0
    excluded_positive_items = 0
    for user_id, group in holdout.groupby("user_id", sort=True):
        u = int(user_id) - 1
        if not (reference.ratings[u] > 0).any():
            excluded_cold_users += 1
            continue
        positives = set(group.loc[group.rating >= 4, "movie_id"].astype(int) - 1)
        eligible_positives = {i for i in positives if eligible_counts[i] > 0 and not seen[u, i]}
        excluded_positive_items += len(positives - eligible_positives)
        if not eligible_positives:
            excluded_no_positive += 1
            continue
        ranked = rerank(scores[u], seen[u], eligible_counts, model.bins, model.profiles[u], k=20, beta=beta, gamma=gamma)
        movies = [r["movie_id"] - 1 for r in ranked]
        lists[u] = movies
        row = {"user_id": u + 1, "group": str(groups[u]), "positives": len(eligible_positives), "returned": len(movies)}
        for k in [10, 20]:
            relevance = np.array([i in eligible_positives for i in movies[:k]], dtype=float)
            dcg = float((relevance / np.log2(np.arange(len(relevance)) + 2)).sum())
            ideal = float((1 / np.log2(np.arange(min(k, len(eligible_positives))) + 2)).sum())
            row[f"ndcg@{k}"] = dcg / ideal if ideal else 0.0
            row[f"recall@{k}"] = float(relevance.sum() / len(eligible_positives))
        row["calibration_distance@10"] = distance(model.profiles[u], distribution(movies[:10], model.bins))
        row["tail_share@10"] = float(np.mean(model.bins[movies[:10]] == 0)) if movies else 0.0
        records.append(row)
    frame = pd.DataFrame(records)
    numeric = ["ndcg@10", "ndcg@20", "recall@10", "recall@20", "calibration_distance@10", "tail_share@10"]
    summary = {key: float(frame[key].mean()) if len(frame) else 0.0 for key in numeric}
    unique = {i for movies in lists.values() for i in movies[:10]}
    summary.update({"catalog_coverage@10": len(unique) / max(1, int((eligible_counts > 0).sum())),
                    "evaluated_users": len(frame), "excluded_no_test_positive": excluded_no_positive,
                    "excluded_cold_users": excluded_cold_users, "excluded_cold_positive_items": excluded_positive_items,
                    "users_with_short_list": int((frame.returned < 20).sum()) if len(frame) else 0})
    rows = holdout.loc[holdout.movie_id.map(lambda i: eligible_counts[int(i) - 1] > 0)].copy()
    rows = rows.loc[rows.user_id.map(lambda u: (reference.ratings[int(u) - 1] > 0).any())]
    if len(rows):
        predictions = np.clip(scores[rows.user_id.to_numpy(int) - 1, rows.movie_id.to_numpy(int) - 1], 1, 5)
        error = predictions - rows.rating.to_numpy(float)
        summary["rmse"] = float(np.sqrt(np.mean(error ** 2)))
        summary["mae"] = float(np.mean(np.abs(error)))
        summary["rating_eval_rows"] = len(rows)
    else:
        summary.update({"rmse": None, "mae": None, "rating_eval_rows": 0})
    summary["groups"] = {}
    if len(frame):
        for name, group in frame.groupby("group"):
            summary["groups"][name] = {"users": len(group), **{key: float(group[key].mean()) for key in numeric}}
        ndcgs = [v["ndcg@10"] for v in summary["groups"].values()]
        summary["group_ndcg_gap"] = max(ndcgs) - min(ndcgs)
    else:
        summary["group_ndcg_gap"] = 0.0
    return summary, frame, lists


def paired_bootstrap(left, right, metric="ndcg@10", seed=42, repetitions=1000):
    paired = left[["user_id", metric]].merge(right[["user_id", metric]], on="user_id", suffixes=("_left", "_right"))
    if not len(paired):
        return {"users": 0, "mean_difference": None, "ci95": None}
    differences = (paired[f"{metric}_right"] - paired[f"{metric}_left"]).to_numpy()
    rng = np.random.default_rng(seed)
    means = [float(rng.choice(differences, len(differences), replace=True).mean()) for _ in range(repetitions)]
    return {"users": len(paired), "mean_difference": float(differences.mean()),
            "ci95": np.quantile(means, [0.025, 0.975]).tolist(), "repetitions": repetitions}
