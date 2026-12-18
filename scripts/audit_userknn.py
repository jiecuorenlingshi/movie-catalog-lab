"""Fixed-neighborhood ablation and comparison against the archived six methods."""
import numpy as np
import pandas as pd

from engine.evaluation import paired_bootstrap
from scripts.review_explanations import rank
from scripts.review_userknn import OUT, RUN, NAMES, Evaluation, partition, factory


def remove(model, user, neighbor):
    weight = model.weights[user, neighbor]
    numerator = model.numerator[user] - weight * model.residual[neighbor]
    mass = model.mass[user] - weight * model.mask[neighbor]
    return model.base[user] + np.divide(numerator, mass + model.config.correction,
                                         out=np.zeros_like(mass), where=mass>1e-12)


def audit(ev, code, model, scores):
    for user, items in zip(ev.users, ev.rank(scores)):
        neighbors = model.neighbors(user)
        cache = {}
        for pos, movie in enumerate(items[:10],1):
            base, ids, terms = model.explain(user, movie)
            score = scores[user,movie]
            row = dict(model=NAMES[code], user_id=user+1, movie_id=movie+1, rank=pos,
                       error=abs(base+terms.sum()-score), score=score, neighbors=len(neighbors),
                       raters=len(ids), has_one=int(any(terms>0)), has_three=int(sum(terms>0)>=3))
            if row["has_one"] and len(ids)>1:
                key = ids[terms.argmax()]
                rng = np.random.default_rng([42,int(user),int(movie)])
                control = rng.choice(ids[ids!=key])
                for label, neighbor in [("key",key), ("random",control)]:
                    if neighbor not in cache:
                        cache[neighbor] = remove(model,user,neighbor)
                    changed = cache[neighbor]
                    drop = rank(changed,ev.candidates[user],movie)-pos
                    row[label+"_id"] = neighbor+1
                    row[label+"_score_drop"] = score-changed[movie]
                    row[label+"_rank_drop"] = drop
                    row[label+"_fell"] = int(drop>0)
            yield row


def main():
    ev = Evaluation(partition())
    rows = pd.DataFrame(row for code,model,scores,*_ in factory(ev.matrix)
                        for row in audit(ev,code,model,scores))
    assert rows.error.max()<1e-5
    rows["single"] = rows.raters.eq(1)
    rows["fallback"] = rows.raters.eq(0)
    rows["pass_rate"] = rows.error.le(1e-5)
    rows.to_csv(OUT/"explanation_rows.csv",index=False)
    grouped = rows.groupby("model")
    summary = grouped[["neighbors","single","fallback","pass_rate","has_one","has_three",
                       "key_fell","random_fell","key_rank_drop","random_rank_drop",
                       "key_score_drop","random_score_drop"]].mean()
    summary["pairs"] = grouped.key_id.count()
    summary["recommendations"] = grouped.size()
    summary["max_error"] = grouped.error.max()
    summary.to_csv(OUT/"explanations.csv")
    rounds = pd.read_csv(OUT/"rounds.csv")
    stability = rounds[rounds.removed==.05].groupby("model")[["jaccard","rbo","delta_ndcg"]]
    new = pd.read_csv(OUT/"accuracy.csv").set_index("model").join(summary).join(
        stability.mean()).join(stability.std().add_suffix("_sd"))
    old = pd.read_csv(RUN/"review_v2/summary.csv",index_col="model")
    combined = pd.concat([old,new])
    assert combined.users.eq(len(ev.users)).all() and combined.fit_rows.eq(len(ev.fit)).all()
    combined.to_csv(OUT/"comparison.csv")
    comparisons = []
    for folder in ("", "time"):
        target = pd.read_csv(OUT/folder/"users_V.csv")
        for code in "ABCFGHU":
            archive = "original" if code in "ABCF" else "added"
            path = OUT if code == "U" else RUN/"review_v2"/archive
            other = pd.read_csv(path/folder/f"users_{code}.csv")
            fields = ["user_id","positives"]
            assert target[fields].equals(other[fields])
            result = paired_bootstrap(other, target, repetitions=5000)
            comparisons.append(dict(split=folder or "random", comparator=NAMES[code],
                difference=result["mean_difference"], low95=result["ci95"][0], high95=result["ci95"][1]))
    pd.DataFrame(comparisons).to_csv(OUT/"paired.csv",index=False)
    print(combined[["ndcg@10","recall@10","jaccard","rbo"]])


if __name__ == "__main__":
    main()
