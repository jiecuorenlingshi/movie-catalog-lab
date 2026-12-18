"""Run with python -m scripts.review_userknn."""
import json
import time
from dataclasses import asdict, replace
from itertools import product

import pandas as pd

from engine.userknn import UserConfig, UserKNN, BiasUserKNN
from scripts.review_models import Evaluation, NAMES, RUN, partition, run_group

OUT = RUN / "userknn"
MODELS = {"U": UserKNN, "V": BiasUserKNN}
NAMES = dict(NAMES, U="UserKNN", V="Bias-UserKNN")


def grid(config):
    for k, minimum, shrink in product([10,20,40,80,120], [3,5,10,20], [0,5,10,30,50,100]):
        yield replace(config, neighbors=k, min_common=minimum, shrinkage=shrink)


def tune():
    valid = Evaluation(partition(), validation=True)
    trials = []

    def search(code, stage, configs):
        trained = {}
        scores = []
        for config in configs:
            key = (config.similarity, config.bias_regularization)
            if key not in trained:
                trained[key] = MODELS[code](config).fit(valid.matrix)
            model = trained[key].select(config)
            top = valid.rank(model.score_matrix())
            stats = valid.metrics(top)
            ndcg = stats["ndcg@10"].mean()
            scores.append((ndcg, config))
            trials.append(dict(model=NAMES[code], stage=stage, **asdict(config), ndcg=ndcg,
                               recall=stats["recall@10"].mean()))
        pd.DataFrame(trials).to_csv(OUT / "validation.csv", index=False)
        best = max(scores, key=lambda item:item[0])
        print(stage, best, flush=True)
        return best[1]

    method = search("U","similarity",[UserConfig(similarity=s) for s in ("cosine","pearson")])
    plain = search("U","neighbors",grid(method))
    bias = search("V","regularization",[
        replace(plain, similarity="residual", bias_regularization=b, correction=a)
        for b,a in product([5,10,20,30],[0,.5,1,2,5])])
    final = search("V","bias_neighbors",grid(bias))
    (OUT / "locked.json").write_text(json.dumps(dict(U=asdict(plain),V=asdict(final)),indent=2))


def factory(matrix):
    locked = json.loads((OUT / "locked.json").read_text())
    for code, constructor in MODELS.items():
        start = time.perf_counter()
        model = constructor(UserConfig(**locked[code])).fit(matrix)
        fitted = time.perf_counter()
        scores = model.score_matrix()
        yield code, model, scores, scores, fitted-start, time.perf_counter()-fitted


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    tune()
    from scripts import review_models
    review_models.NAMES = NAMES
    run_group(OUT, factory)
