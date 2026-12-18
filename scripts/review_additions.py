"""Validation-only tuning and evaluation of EASE and popularity-blended Bias-ItemKNN."""
import json
import time
from dataclasses import replace

import numpy as np
import pandas as pd

from scripts.review_models import BASE, RUN, Evaluation, partition, run_group

ROOT = RUN / "review_v2"


from engine.ease import Ease


def popularity(matrix):
    counts = np.log1p(np.count_nonzero(matrix, axis=0))
    return counts / counts.max()


def blend(stars, pop, weight):
    return (1-weight) * stars.astype(float) / 5 + weight * pop


def tune():
    from engine.models import ItemKNN
    valid = Evaluation(partition(), validation=True)
    matrix = valid.matrix
    trials = []

    def check(code, scores, **params):
        metrics = valid.metrics(valid.rank(scores))
        trials.append(dict(code=code, **params, ndcg=metrics["ndcg@10"].mean(),
                           recall=metrics["recall@10"].mean()))

    for reg in [10,30,100,300,1000]:
        check("G", Ease(matrix, reg).score_matrix(), reg=reg)
    pop = popularity(matrix)
    for alpha in [.5,1,2,5,10]:
        knn = ItemKNN(replace(BASE, correction_regularization=alpha)).fit(matrix)
        stars = knn.score_matrix()
        for weight in [0,.1,.2,.3,.4,.5]:
            check("H", blend(stars, pop, weight), alpha=alpha, weight=weight)
        print("validation alpha", alpha, flush=True)
    ROOT.mkdir(exist_ok=True)
    pd.DataFrame(trials).to_csv(ROOT / "validation.csv", index=False)
    ease = max((t for t in trials if t["code"]=="G"), key=lambda t:t["ndcg"])
    hybrid = max((t for t in trials if t["code"]=="H"), key=lambda t:t["ndcg"])
    params = dict(reg=ease["reg"], alpha=hybrid["alpha"], weight=hybrid["weight"])
    (ROOT / "locked.json").write_text(json.dumps(params, indent=2), encoding="utf-8")
    print("locked", params, flush=True)


def additions(matrix):
    from engine.models import ItemKNN
    params = json.loads((ROOT / "locked.json").read_text(encoding="utf-8"))
    start = time.perf_counter()
    ease = Ease(matrix, params["reg"])
    fitted = time.perf_counter()
    scores = ease.score_matrix()
    yield "G", ease, scores, None, fitted-start, time.perf_counter()-fitted
    start = time.perf_counter()
    knn = ItemKNN(replace(BASE, correction_regularization=params["alpha"])).fit(matrix)
    pop = popularity(matrix)
    fitted = time.perf_counter()
    stars = knn.score_matrix()
    scores = blend(stars, pop, params["weight"])
    yield "H", knn, scores, stars, fitted-start, time.perf_counter()-fitted


if __name__ == "__main__":
    tune()
    run_group(ROOT / "added", additions)
