"""Top-10 score reconstruction and paired inference-time evidence removal."""
import json
from itertools import chain

import numpy as np
import pandas as pd

from scripts.review_models import Evaluation, NAMES, originals, partition
from scripts.review_additions import ROOT, additions, blend, popularity


def remove_neighbor(model, user, removed, affected, scores, pop, weight):
    result = scores.copy()
    indices = affected[removed]
    if not len(indices):
        return result
    neighbors = model.neighbors[indices]
    safe = np.maximum(neighbors, 0)
    valid = (neighbors >= 0) & (neighbors != removed) & (model.ratings[user, safe] > 0)
    valid &= valid.cumsum(axis=1) <= model.config.neighbors
    weights = model.similarities[indices] * valid
    denominator = weights.sum(axis=1)
    numerator = (weights * model.residual[user, safe]).sum(axis=1)
    if model.config.calibrated:
        base = model.mean + model.bu[user] + model.bi[indices]
        stars = (base + numerator / (denominator + model.config.correction_regularization)).astype(np.float32)
    else:
        fallback = (model.ratings[:, indices].sum(axis=0) + 10*model.mean) / (model.counts[indices]+10)
        stars = np.divide(numerator, denominator, out=fallback.astype(np.float32), where=denominator > 0)
    result[indices] = stars if weight is None else blend(stars, pop[indices], weight)
    return result


def rank(scores, valid, movie):
    tied_before = valid[:movie] & (scores[:movie] == scores[movie])
    return 1 + int((valid & (scores > scores[movie])).sum()) + int(tied_before.sum())


def audit(evaluation, code, model, scores):
    top = evaluation.rank(scores)
    pop = popularity(evaluation.matrix)
    weight = json.loads((ROOT / "locked.json").read_text())["weight"] if code == "H" else None
    if code in ("B","C","H"):
        affected = [np.flatnonzero((model.neighbors == i).any(axis=1)) for i in range(scores.shape[1])]
    for user, items in zip(evaluation.users, top):
        history = np.flatnonzero(evaluation.matrix[user] > 0)
        cache = {}
        for position, movie in enumerate(items[:10], 1):
            score = float(scores[user, movie])
            row = dict(model=NAMES[code], user_id=user+1, movie_id=movie+1, rank=position, score=score)
            if code == "A":
                reconstructed = np.count_nonzero(evaluation.matrix[:,movie])
            elif code == "F":
                reconstructed = (float(model.mean) + float(model.bu[user]) + float(model.bi[movie])
                                 + model.p[user].astype(float) @ model.q[movie].astype(float))
            else:
                if code == "G":
                    sources = np.flatnonzero(model.x[user])
                    contributions = model.weights[sources,movie]
                    base = 0.
                else:
                    exp = model.explain(user, movie)
                    sources = np.array([t["movie_id"]-1 for t in exp["contributions"]], dtype=int)
                    contributions = np.array([t["contribution"] for t in exp["contributions"]])
                    base = exp["baseline"]
                    if weight is not None:
                        base = (1-weight)*base/5 + weight*pop[movie]
                        contributions *= (1-weight)/5
                reconstructed = base + contributions.sum()
                count = int((contributions > 0).sum())
                absolute = np.abs(contributions)
                row.update(positive=count, has_one=int(count>=1), has_three=int(count>=3),
                           top3_abs=np.sort(absolute)[-3:].sum()/absolute.sum() if absolute.sum() else None)
                if count and len(history)>1:
                    key = int(sources[np.argmax(contributions)])
                    rng = np.random.default_rng([42, int(user), int(movie)])
                    control = int(rng.choice(history[history != key]))
                    for label, removed in [("key",key), ("random",control)]:
                        if removed not in cache:
                            if code == "G":
                                cache[removed] = scores[user] - model.x[user,removed]*model.weights[removed]
                            else:
                                cache[removed] = remove_neighbor(model,user,removed,affected,scores[user],pop,weight)
                        updated = cache[removed]
                        drop = rank(updated,evaluation.candidates[user],movie)-position
                        row[label+"_id"] = removed+1
                        row[label+"_score_drop"] = score-updated[movie]
                        row[label+"_rank_drop"] = drop
                        row[label+"_fell"] = int(drop>0)
            row["error"] = abs(reconstructed-score)
            yield row


def main():
    evaluation = Evaluation(partition())
    tables = []
    for code, model, scores, *_ in chain(originals(evaluation.matrix), additions(evaluation.matrix)):
        rows = pd.DataFrame(audit(evaluation, code, model, scores))
        print(code, len(rows), rows.error.max(), flush=True)
        tables.append(rows)
    detail = pd.concat(tables,ignore_index=True)
    detail["pass_rate"] = (detail.error<=1e-5).astype(float)
    detail.to_csv(ROOT/"explanation_rows.csv",index=False)
    grouped = detail.groupby("model",sort=False)
    fields = ["pass_rate","has_one","has_three","top3_abs","key_score_drop","random_score_drop",
              "key_rank_drop","random_rank_drop","key_fell","random_fell"]
    summary = grouped[fields].mean()
    summary["max_error"] = grouped.error.max()
    summary["pairs"] = grouped.key_id.count()
    summary["recommendations"] = grouped.size()
    summary.to_csv(ROOT/"explanations.csv")
    print(summary.to_string())


if __name__ == "__main__":
    main()
