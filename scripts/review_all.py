"""Run all phases with python -m scripts.review_all, or validate saved outputs with --summary."""
import argparse

import numpy as np
import pandas as pd

from engine.evaluation import paired_bootstrap
from scripts import review_explanations
from scripts.review_additions import ROOT, additions, tune
from scripts.review_models import NAMES, RUN, originals, run_group


def combine(filename):
    return pd.concat([pd.read_csv(ROOT / path / filename) for path in ("original", "added")],
                     ignore_index=True)


def summarize():
    accuracy = combine("accuracy.csv")
    temporal = combine("time/accuracy.csv")
    rounds = combine("rounds.csv")
    assert len(rounds) == 125
    for _, block in rounds[rounds.removed > 0].groupby(["removed", "seed"]):
        assert block.retained.nunique() == 1 and len(block) == 6
    assert rounds.groupby(["model", "removed"]).size().eq(5).all()
    assert rounds[["jaccard","rbo"]].apply(lambda s:s.between(0,1)).all().all()
    detail = pd.read_csv(ROOT / "explanation_rows.csv")
    assert detail.groupby(["model","user_id"]).size().eq(10).all()
    assert len(detail) == 55200 and detail.error.max() <= 1e-5
    assert (detail.dropna(subset=["key_id"]).key_id != detail.dropna(subset=["key_id"]).random_id).all()
    intervals = []
    for subdir in ("", "time"):
        users = {}
        for code in NAMES:
            folder = "original" if code in "ABCF" else "added"
            users[code] = pd.read_csv(ROOT / folder / subdir / f"users_{code}.csv")
            assert users[code][["user_id","positives"]].equals(users["A"][["user_id","positives"]])
        for left, right in [("C","H"),("A","H"),("H","G"),("A","G")]:
            paired = paired_bootstrap(users[left], users[right], repetitions=5000)
            intervals.append(dict(split=subdir or "random", contrast=f"{NAMES[right]} minus {NAMES[left]}",
                                  users=paired["users"], difference=paired["mean_difference"],
                                  lower=paired["ci95"][0], upper=paired["ci95"][1]))
    pd.DataFrame(intervals).to_csv(ROOT/"paired_ndcg.csv",index=False)
    stability = rounds.groupby(["model","removed"]).agg(
        jaccard=("jaccard","mean"), jaccard_sd=("jaccard","std"),
        rbo=("rbo","mean"), rbo_sd=("rbo","std"),
        delta_ndcg=("delta_ndcg","mean"), delta_sd=("delta_ndcg","std")).reset_index()
    prior = pd.read_csv(RUN/"four_model_audit/stability_rounds.csv")
    check = rounds[rounds.removed==.05].merge(prior,on=["model","seed"],suffixes=("_new","_old"))
    assert len(check) == 12
    np.testing.assert_allclose(check.jaccard_new,check.jaccard_old,atol=1e-7)
    stability.to_csv(ROOT/"stability.csv",index=False)
    temporal.to_csv(ROOT/"temporal.csv",index=False)
    combined = accuracy.merge(stability[stability.removed==.05],on="model",validate="one_to_one")
    combined = combined.merge(pd.read_csv(ROOT/"explanations.csv"),on="model",validate="one_to_one")
    assert len(combined) == 6
    combined.to_csv(ROOT/"summary.csv",index=False)
    print(combined[["model","ndcg@10","recall@10","hr@10","jaccard","rbo","has_one","has_three",
                    "key_rank_drop","random_rank_drop","key_fell","random_fell"]].round(5).to_string(index=False))
    print(pd.DataFrame(intervals).round(5).to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", action="store_true")
    if not parser.parse_args().summary:
        run_group(ROOT / "original", originals, True)
        tune()
        run_group(ROOT / "added", additions)
        review_explanations.main()
    summarize()
