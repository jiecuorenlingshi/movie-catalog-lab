"""MovieLens reference neighbors and live profile scoring."""
import json
from functools import lru_cache

import numpy as np
from sqlalchemy import delete, select

from .data import ARTIFACTS, ROOT
from .models import ItemKNN
from .store import Store, user_similarities
from .userknn import BiasUserKNN, UserConfig

CONFIG = UserConfig(similarity="residual", neighbors=80, min_common=10,
                    shrinkage=10, bias_regularization=30, correction=5)


@lru_cache(maxsize=1)
def reference(path, modified):
    return BiasUserKNN(CONFIG).fit(ItemKNN.load(path).ratings)


def publish(store, manifest):
    run = manifest["serving_run_id"]
    path = ROOT / manifest["model_path"]
    model = reference(path, path.stat().st_mtime_ns)
    table = user_similarities
    with store.engine.begin() as conn:
        conn.execute(delete(table).where(table.c.run_id == run))
        for user in range(len(model.ratings)):
            rows = [dict(run_id=run, user_id=user+1, neighbor_id=int(v)+1, rank=k,
                         similarity=float(model.weights[user,v]), common_movies=int(model.support[user,v]))
                    for k,v in enumerate(model.neighbors(user),1)]
            if rows:
                conn.execute(table.insert(), rows)


def match(model, ratings, exclude):
    rated = ratings > 0
    # Recover the global mean plus movie biases from the fitted baseline.
    base = model.movie_base
    offset = (ratings[rated]-base[rated]).sum() / (rated.sum()+CONFIG.bias_regularization)
    base = base + offset
    residual = ratings[rated]-base[rated]
    others = model.residual[:,rated]
    common = model.mask[:,rated]
    counts = common.sum(axis=1)
    norm = np.sqrt((others**2).sum(axis=1) * (common @ (residual**2)))
    sims = np.divide(others @ residual, norm, out=np.zeros_like(counts), where=norm>1e-10)
    sims *= counts / (counts+CONFIG.shrinkage)
    sims[counts < CONFIG.min_common] = 0
    if exclude:
        sims[exclude-1] = 0
    order = np.argsort(-sims,kind="stable")
    ids = order[sims[order]>0][:CONFIG.neighbors]
    return base, ids, sims[ids]


def lookup(app, user):
    user = app.user(user)
    path = ROOT / app.manifest["model_path"]
    model = reference(path, path.stat().st_mtime_ns)
    if user:
        history = app.store.user_history(user)
        ratings = np.zeros(model.ratings.shape[1])
        ratings[history.movie_id.to_numpy(int)-1] = history.rating
        seen = ratings > 0
    else:
        personal = app.personal()
        ratings, seen = personal.ratings, personal.seen
    rated = ratings > 0
    result = dict(rated=int(rated.sum()), minimum=CONFIG.min_common, peers=[], items=[],
                  algorithm="Bias-UserKNN", total=0)
    if rated.sum() < CONFIG.min_common:
        return result
    rows = []
    if user and np.array_equal(model.ratings[user-1], ratings):
        t = user_similarities.c
        with app.store.engine.connect() as conn:
            rows = conn.execute(select(t.neighbor_id,t.similarity).where(
                t.run_id==app.manifest["serving_run_id"], t.user_id==user).order_by(t.rank)).all()
    if rows:
        ids = np.array([i-1 for i,_ in rows])
        weights = np.array([w for _,w in rows])
        base = model.base[user-1]
    else:
        base, ids, weights = match(model,ratings,user)
    result["total"] = len(ids)
    if not len(ids):
        return result
    for v,w in zip(ids[:8],weights):
        common = np.flatnonzero(rated & (model.ratings[v]>0))
        examples = sorted(common, key=lambda i: (-ratings[i], -model.ratings[v,i], i))[:5]
        result["peers"].append(dict(id=int(v)+1, similarity=float(w), common=len(common),
            examples=[dict(id=int(i)+1,title=app.film(int(i)+1)["title"],mine=float(ratings[i]),
                           theirs=float(model.ratings[v,i])) for i in examples]))
    mass = weights @ model.mask[ids]
    terms = weights[:,None]*model.residual[ids] / (mass+CONFIG.correction)
    scores = base + terms.sum(axis=0)
    valid = (~seen) & (~rated) & (mass>0)
    order = np.argsort(-scores,kind="stable")
    for i in order[valid[order]][:20]:
        film = app.film(int(i)+1)
        support = model.ratings[ids,i]
        best = int(terms[:,i].argmax())
        film.update(prediction=float(np.clip(scores[i],1,5)), raters=int((support>0).sum()),
                    likes=int((support>=4).sum()), baseline=float(base[i]), adjustment=float(scores[i]-base[i]),
                    source=int(ids[best])+1 if terms[best,i]>0 else None,
                    contribution=float(max(0,terms[best,i])))
        result["items"].append(film)
    return result


if __name__ == "__main__":
    publish(Store(),json.loads((ARTIFACTS/"latest.json").read_text(encoding="utf8")))
