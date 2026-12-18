"""Shared EASE training, signed scoring and versioned publication."""
import hashlib
import json
import time
import uuid
from datetime import datetime, timezone

import numpy as np
from sqlalchemy import select

from .data import ARTIFACTS, ROOT, write_json
from .store import Store, ease_relations, model_runs, recommendation_results


class Ease:
    def __init__(self, ratings, regularization):
        self.x = (ratings >= 4).astype(float)
        gram = self.x.T @ self.x
        gram.flat[::len(gram)+1] += regularization
        precision = np.linalg.inv(gram)
        self.weights = -precision / np.diag(precision)
        np.fill_diagonal(self.weights, 0)

    def score_matrix(self):
        return self.x @ self.weights


def rank(weights, counts, ratings, seen, allowed=None):
    sources = np.flatnonzero(ratings >= 4)
    valid = (~seen) & (counts > 0)
    if allowed is not None:
        valid &= allowed
    scores = weights[sources].sum(axis=0)
    fallback = not np.any(scores[valid] > 0)
    if fallback:
        scores = counts.astype(float)
    order = np.argsort(-scores, kind="stable")
    return order[valid[order]], scores, sources, fallback


def reason(weights, result, i):
    _, scores, sources, fallback = result
    terms = []
    if not fallback:
        values = weights[sources, i]
        for j in np.argsort(-values, kind="stable")[:3]:
            if values[j] > 0:
                terms.append(dict(movie_id=int(sources[j])+1, weight=float(values[j])))
    return dict(algorithm="Popularity" if fallback else "EASE", ranking_score=float(scores[i]),
                contributions=terms, remainder=None if fallback else
                float(scores[i])-sum(t["weight"] for t in terms))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(store, manifest):
    data = store.read_ratings().astype("int64")
    sha = hashlib.sha256(data.to_csv(index=False, lineterminator="\n").encode()).hexdigest()
    if sha != manifest["clean_data_sha256"]:
        raise ValueError("评分快照不同，请重新运行完整训练")
    with store.engine.connect() as conn:
        base = conn.execute(select(model_runs).where(
            model_runs.c.run_id == manifest["serving_run_id"])).one()
        if base.stale or base.config["data_sha256"] != sha:
            raise ValueError("基础模型已过期")
    from .models import ItemKNN
    matrix = ItemKNN.load(ROOT / manifest["model_path"]).ratings
    if np.count_nonzero(matrix) != len(data) or not np.array_equal(
            matrix[data.user_id.values-1, data.movie_id.values-1], data.rating.values):
        raise ValueError("电影或用户编号不一致")
    start = time.perf_counter()
    model = Ease(matrix, 300)
    elapsed = time.perf_counter()-start
    w = model.weights
    counts = np.count_nonzero(matrix, axis=0)
    run = manifest["study_id"] + "_ease_" + uuid.uuid4().hex[:12]
    path = ROOT / manifest["output_dir"] / (run + ".npz")
    np.savez_compressed(path, weights=w, counts=counts, movie_ids=np.arange(1,len(w)+1),
                        positive_counts=model.x.sum(axis=0), dataset_hash=sha)
    info = dict(kind="EASE", run_id=run, path=str(path.relative_to(ROOT)), sha256=digest(path),
                dataset_hash=sha, threshold=4, regularization=300, schema_version=1)
    with store.engine.begin() as conn:
        conn.execute(model_runs.insert(), dict(run_id=run, split_id=base.split_id, algorithm="EASE",
            config=info, scope="all-data-demo", artifact_path=info["path"], fit_seconds=elapsed,
            created_at=datetime.now(timezone.utc).isoformat()))
        batch = []
        for i, row in enumerate(w):
            targets = np.argsort(-row, kind="stable")[:50]
            batch.extend(dict(run_id=run, source_movie_id=i+1, target_movie_id=int(j)+1,
                              rank=k, weight=float(row[j]))
                         for k,j in enumerate(targets,1) if row[j]>0)
            if len(batch)>=5000 or i==len(w)-1:
                if batch:
                    conn.execute(ease_relations.insert(), batch)
                batch = []
        for u, ratings in enumerate(matrix,1):
            result = rank(w, counts, ratings, ratings>0)
            for k,i in enumerate(result[0][:20],1):
                batch.append(dict(run_id=run, user_id=u, rank=k, movie_id=int(i)+1,
                    selection_objective=float(result[1][i]), explanation=reason(w,result,i)))
        if batch:
            conn.execute(recommendation_results.insert(), batch)
    load(store, info, matrix, sha)
    return info


def load(store, info, matrix, sha):
    path = ROOT / info["path"]
    with store.engine.connect() as conn:
        config = conn.scalar(select(model_runs.c.config).where(model_runs.c.run_id==info["run_id"]))
    if config != info or digest(path)!=info["sha256"] or info["dataset_hash"]!=sha:
        raise ValueError("EASE 版本不匹配")
    n = matrix.shape[1]
    with np.load(path, allow_pickle=False) as data:
        w = data["weights"]
        if (w.shape!=(n,n) or not np.isfinite(w).all() or w.diagonal().any()
                or not np.array_equal(data["movie_ids"],np.arange(1,n+1))
                or not np.array_equal(data["counts"],np.count_nonzero(matrix,axis=0))
                or str(data["dataset_hash"])!=sha):
            raise ValueError("EASE 文件校验失败")
        return w


def related(store, run, movie):
    t = ease_relations.c
    with store.engine.connect() as conn:
        return conn.execute(select(t.target_movie_id,t.weight).where(
            t.run_id==run,t.source_movie_id==movie).order_by(t.rank).limit(20)).all()


if __name__ == "__main__":
    latest = ARTIFACTS / "latest.json"
    manifest = json.loads(latest.read_text(encoding="utf8"))
    manifest["ranking_model"] = build(Store(), manifest)
    for dest in [ROOT / manifest["output_dir"] / "manifest.json", latest]:
        tmp = dest.with_suffix(".ease.tmp")
        write_json(tmp, manifest)
        tmp.replace(dest)
    print(manifest["ranking_model"])
