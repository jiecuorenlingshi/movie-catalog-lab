"""Frozen-split recommendation evaluation. Run with python -m scripts.review_models."""
import json
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from engine.data import ROOT, ARTIFACTS, retain_training, to_matrix
from engine.models import BiasMF, Config, ItemKNN

RUN = ROOT / json.loads((ARTIFACTS / "latest.json").read_text(encoding="utf-8"))["output_dir"]
LOCK = json.loads((RUN / "locked_parameters.json").read_text(encoding="utf-8"))
BASE = Config(**LOCK["itemknn"])
MF = Config(**LOCK["mf"])
NAMES = {"A": "Popularity", "B": "ItemKNN", "C": "Bias-ItemKNN", "F": "Bias-MF",
         "G": "EASE", "H": "Bias-ItemKNN+"}


def partition(chronological=False):
    split = pd.read_csv(RUN / "split_snapshot.csv")
    if chronological:
        first, second = split.timestamp.quantile([.7, .85])
        split["subset"] = np.select([split.timestamp < first, split.timestamp < second],
                                    ["train", "valid"], default="test")
    return split


class Evaluation:
    def __init__(self, split, validation=False):
        shape = (int(split.user_id.max()), int(split.movie_id.max()))
        self.fit = split[split.subset == "train"] if validation else split[split.subset != "test"]
        target = split[split.subset == ("valid" if validation else "test")]
        self.matrix = to_matrix(self.fit, shape)
        truth = to_matrix(target, shape)
        self.warm = (self.matrix > 0).any(axis=0)
        self.candidates = (self.matrix == 0) & self.warm
        self.relevant = (truth >= 4) & self.candidates
        warm_users = (self.matrix > 0).any(axis=1)
        self.users = np.flatnonzero(warm_users & self.relevant.any(axis=1))
        self.ratings = np.where((truth > 0) & warm_users[:, None] & self.warm)
        self.targets = truth[self.ratings]
        self.positives = self.relevant[self.users].sum(axis=1)
        self.discount = 1 / np.log2(np.arange(2, 22))
        self.heldout = len(target)

    def rank(self, scores):
        # With no reranking penalty the legacy reranker preserves stable score order.
        masked = np.where(self.candidates[self.users], scores[self.users], -np.inf)
        assert np.isfinite(masked).sum(axis=1).min() >= 20
        return np.argsort(-masked, axis=1, kind="stable")[:, :20]

    def metrics(self, top):
        hits = self.relevant[self.users[:, None], top]
        data = {"user_id": self.users + 1, "positives": self.positives}
        for k in (10, 20):
            count = hits[:, :k].sum(axis=1)
            ideal = self.discount.cumsum()[np.minimum(k, self.positives)-1]
            data[f"ndcg@{k}"] = (hits[:, :k] * self.discount[:k]).sum(axis=1) / ideal
            data[f"recall@{k}"] = count / self.positives
            data[f"precision@{k}"] = count / k
            data[f"hr@{k}"] = (count > 0).astype(float)
        return pd.DataFrame(data)


def compare(before, after, p=.9):
    matches = before[:, :10, None] == after[:, None, :10]
    overlap = np.diagonal(matches.cumsum(1).cumsum(2), axis1=1, axis2=2)
    agreement = overlap / np.arange(1, 11)
    rbo = (1-p) * (agreement * p**np.arange(10)).sum(axis=1) + p**10 * agreement[:, -1]
    return overlap[:, -1] / (20-overlap[:, -1]), rbo


def originals(matrix, seed=42):
    for code in ("A", "B", "C", "F"):
        start = time.perf_counter()
        if code == "A":
            model = None
            counts = np.count_nonzero(matrix, axis=0)
        elif code == "F":
            model = BiasMF(replace(MF, seed=seed)).fit(matrix)
        else:
            model = ItemKNN(replace(BASE, calibrated=code == "C")).fit(matrix)
        fitted = time.perf_counter()
        scores = np.broadcast_to(counts, matrix.shape) if code == "A" else model.score_matrix()
        yield code, model, scores, None if code == "A" else scores, fitted-start, time.perf_counter()-fitted


def baseline(evaluation, factory, out, verify=False):
    results = {}
    summary = []
    for code, model, scores, stars, fit_time, score_time in factory(evaluation.matrix):
        top = evaluation.rank(scores)
        rows = evaluation.metrics(top)
        if verify:
            prior = pd.read_csv(RUN / f"per_user_{code}.csv")
            for field in ("user_id", "positives", "ndcg@10", "recall@10"):
                np.testing.assert_allclose(rows[field], prior[field], atol=1e-7)
        stats = rows.drop(columns=["user_id", "positives"]).mean().to_dict()
        stats.update(model=NAMES[code], users=len(rows), fit_rows=len(evaluation.fit),
                     holdout=evaluation.heldout, warm_movies=int(evaluation.warm.sum()),
                     coverage=len(np.unique(top[:, :10]))/evaluation.warm.sum(),
                     fit_seconds=fit_time, score_seconds=score_time)
        if stars is not None:
            errors = np.clip(stars[evaluation.ratings], 1, 5) - evaluation.targets
            stats.update(rmse=np.sqrt(np.mean(errors**2)), mae=np.abs(errors).mean(),
                         rating_rows=len(errors))
        summary.append(stats)
        rows.to_csv(out / f"users_{code}.csv", index=False)
        results[code] = (top, stats["ndcg@10"])
        print(code, round(stats["ndcg@10"], 6), flush=True)
    pd.DataFrame(summary).to_csv(out / "accuracy.csv", index=False)
    return results


def stability(evaluation, factory, original, out, include_mf=False):
    rows = []
    def record(code, scores, seed, retained, fraction):
        top = evaluation.rank(scores)
        prior, ndcg = original[code]
        jac, rbo = compare(prior, top)
        rows.append(dict(model=NAMES[code], removed=fraction, seed=seed, retained=retained,
                         users=len(top), jaccard=jac.mean(), rbo=rbo.mean(),
                         delta_ndcg=evaluation.metrics(top)["ndcg@10"].mean()-ndcg))
    for fraction in (.01, .05, .10, .20):
        for seed in range(142, 147):
            frame = retain_training(evaluation.fit, 1-fraction, seed)
            matrix = to_matrix(frame, evaluation.matrix.shape)
            for code, _, scores, *_ in factory(matrix):
                record(code, scores, seed, len(frame), fraction)
            pd.DataFrame(rows).to_csv(out / "rounds.csv", index=False)
            print(f"removed={fraction} seed={seed}", flush=True)
    if include_mf:
        for seed in range(43,48):
            mf = BiasMF(replace(MF, seed=seed)).fit(evaluation.matrix)
            record("F", mf.score_matrix(), seed, len(evaluation.fit), 0)
    frame = pd.DataFrame(rows)
    frame.to_csv(out / "rounds.csv", index=False)
    frame.groupby(["model", "removed"])[["jaccard","rbo","delta_ndcg"]].agg(["mean","std"]).to_csv(out / "stability.csv")


def run_group(root, factory, original=False):
    root.mkdir(parents=True, exist_ok=True)
    evaluation = Evaluation(partition())
    results = baseline(evaluation, factory, root, verify=original)
    time_dir = root / "time"
    time_dir.mkdir(exist_ok=True)
    baseline(Evaluation(partition(True)), factory, time_dir)
    stability(evaluation, factory, results, root, original)


if __name__ == "__main__":
    run_group(RUN / "review_v2" / "original", originals, True)
