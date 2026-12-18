"""Evaluate the four locked models against the original offline split."""
import json
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from engine.data import ARTIFACTS, ROOT, retain_training, to_matrix
from engine.evaluation import evaluate
from engine.models import BiasMF, Config, ItemKNN

NAMES = {"A": "Popularity", "B": "ItemKNN", "C": "Bias-ItemKNN", "F": "Bias-MF"}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def audit(code, model, scores, lists):
    for user, items in lists.items():
        for rank, movie in enumerate(items[:10], 1):
            score = float(scores[user, movie])
            terms = []
            if code == "A":
                base = float(np.count_nonzero(model.ratings[:, movie]))
                kind = "rating_count"
            elif code == "F":
                base = float(model.mean) + float(model.bu[user]) + float(model.bi[movie])
                terms = (model.p[user].astype(float) * model.q[movie].astype(float)).tolist()
                kind = "latent_factors"
            else:
                explanation = model.explain(user, movie)
                base = explanation["baseline"]
                terms = [entry["contribution"] for entry in explanation["contributions"]]
                kind = "rated_neighbors"
            values = sorted(map(abs, terms), reverse=True)
            total = sum(values)
            row = dict(model=NAMES[code], user_id=user+1, movie_id=int(movie)+1, rank=rank,
                       score=score, base=base, component_type=kind, term_count=len(terms),
                       reconstruction_error=abs(base+sum(terms)-score),
                       top3_share=sum(values[:3])/total if total else None)
            if code in ("B", "C"):
                row["neighbor_evidence"] = int(total > 0)
                row["top_movie_ids"] = ",".join(str(t["movie_id"]) for t in explanation["contributions"][:3])
            yield row


def main():
    start = time.perf_counter()
    run = ROOT / read_json(ARTIFACTS / "latest.json")["output_dir"]
    out = run / "four_model_audit"
    out.mkdir(exist_ok=True)
    locked = read_json(run / "locked_parameters.json")
    split = pd.read_csv(run / "split_snapshot.csv")
    fit = split[split.subset != "test"]
    test = split[split.subset == "test"]
    reference = ItemKNN.load(run / "itemknn_test_model.npz")
    shape = reference.ratings.shape
    assert np.array_equal(to_matrix(fit, shape), reference.ratings)
    config = Config(**locked["itemknn"])
    original = {}
    stability, explanations, user_rows = [], [], []
    for repetition in range(4):
        seed = config.seed + 99 + repetition
        frame = fit if not repetition else retain_training(fit, .95, seed)
        matrix = to_matrix(frame, shape)
        calibrated = reference if not repetition else ItemKNN(config).fit(matrix)
        raw = ItemKNN(replace(config, calibrated=False)).fit(matrix)
        mf = BiasMF(Config(**locked["mf"])).fit(matrix)
        if not repetition:
            with np.load(run / "biasmf_test_model.npz") as saved:
                for field in ("p", "q", "bu", "bi"):
                    np.testing.assert_allclose(getattr(mf, field), saved[field], atol=1e-5)
        for code, model in zip(NAMES, [calibrated, raw, calibrated, mf]):
            scores = (np.broadcast_to(model.counts.astype(float), shape)
                      if code == "A" else model.score_matrix())
            metrics, users, lists = evaluate(model, test, scores=scores, reference=reference)
            assert len(lists) == 920 and all(len(items) >= 10 for items in lists.values())
            if not repetition:
                prior = pd.read_csv(run / f"per_user_{code}.csv")
                for field in ("user_id", "positives", "ndcg@10", "recall@10"):
                    np.testing.assert_allclose(users[field], prior[field], atol=1e-7)
                original[code] = lists
                explanations.extend(audit(code, model, scores, lists))
            else:
                assert lists.keys() == original[code].keys()
                overlaps = []
                for user, items in lists.items():
                    before, after = set(original[code][user][:10]), set(items[:10])
                    common = len(before & after)
                    overlaps.append(common)
                    user_rows.append(dict(model=NAMES[code], repetition=repetition, user_id=user+1,
                                          common=common, jaccard=common/len(before | after)))
                overlaps = np.array(overlaps)
                stability.append(dict(model=NAMES[code], repetition=repetition, seed=seed,
                                      retained=len(frame), users=len(lists), common=overlaps.mean(),
                                      jaccard=np.mean(overlaps/(20-overlaps))))
            print(repetition, NAMES[code], round(time.perf_counter()-start, 2), flush=True)
    detail = pd.DataFrame(explanations)
    assert len(detail) == 36800
    detail["passed"] = detail.reconstruction_error <= 1e-5
    summary = detail.groupby("model", sort=False).agg(
        recommendations=("rank","size"), passed=("passed","sum"),
        max_error=("reconstruction_error","max"), neighbor_coverage=("neighbor_evidence","mean"),
        mean_terms=("term_count","mean"), top3_share=("top3_share","mean"))
    rounds = pd.DataFrame(stability)
    stats = rounds.groupby("model", sort=False).agg(
        mean_jaccard=("jaccard","mean"), sd_jaccard=("jaccard","std"), mean_common=("common","mean"))
    for name, data in [("explanations",detail), ("stability_users",pd.DataFrame(user_rows)),
                       ("stability_rounds",rounds), ("summary",stats.join(summary).reset_index())]:
        data.to_csv(out / (name+".csv"), index=False, encoding="utf-8-sig")
    print(stats.join(summary).to_string(), rounds.to_string(), sep="\n")
    print("seconds",time.perf_counter()-start)


if __name__ == "__main__":
    main()
