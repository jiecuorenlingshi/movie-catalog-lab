"""Identical data, query sequences and return semantics for both stores."""
from __future__ import annotations

import gc
import platform
import time

import numpy as np
import pandas as pd

from .data import ARTIFACTS, write_json
from .structures import AdjacencyRatings, DenseRatings, common_cosine, top_k


def timed_queries(function, queries):
    latencies = []
    for query in queries:
        start = time.perf_counter_ns()
        function(*query)
        latencies.append((time.perf_counter_ns() - start) / 1000)
    return float(np.median(latencies)), float(np.percentile(latencies, 95))


def run_benchmarks(dataset, repeats=3):
    rng = np.random.default_rng(2026)
    records = []
    n_users, n_movies = dataset.shape
    cases = []
    for fraction in [0.2, 0.4, 0.6, 0.8, 1.0]:
        frame = dataset.ratings.sample(frac=fraction, random_state=42)
        cases.append(("density", fraction, frame, (n_users, n_movies)))
    for number in [200, 500, n_users]:
        frame = dataset.ratings.loc[dataset.ratings.user_id <= number]
        cases.append(("scale", float(number), frame, (number, n_movies)))
    for case_type, level, frame, shape in cases:
        rows = [(int(u) - 1, int(i) - 1, float(r)) for u, i, r in frame[["user_id", "movie_id", "rating"]].itertuples(index=False, name=None)]
        pairs = list(zip(rng.integers(shape[0], size=2000).tolist(), rng.integers(shape[1], size=2000).tolist()))
        user_queries = [(int(u),) for u in rng.integers(shape[0], size=150)]
        common_queries = list(zip(rng.integers(shape[1], size=150).tolist(), rng.integers(shape[1], size=150).tolist()))
        cosine_queries = common_queries[:40]
        update_queries = [(u, i, int(rng.integers(1, 6))) for u, i in pairs[:500]]
        # Include successful lookups and existing-record updates, not only misses.
        pairs[:500] = [(u, i) for u, i, _ in rows[:500]]
        update_queries[:250] = [(u, i, 4) for u, i, _ in rows[:250]]
        reference = None
        for structure in [DenseRatings, AdjacencyRatings]:
            for repeat in range(repeats):
                gc.collect()
                start = time.perf_counter()
                store = structure(rows, shape)
                build_ms = (time.perf_counter() - start) * 1000
                memory = store.memory_bytes()
                lookup_values = [store.get(*p) for p in pairs[:30]]
                cosine_values = [common_cosine(store, *p) for p in cosine_queries[:10]]
                if reference is None:
                    reference = (lookup_values, cosine_values)
                else:
                    assert lookup_values == reference[0]
                    assert np.allclose(cosine_values, reference[1], atol=1e-12)
                store.get(*pairs[0])  # warm-up
                result = {"case": case_type, "level": level, "structure": structure.__name__, "repeat": repeat,
                          "users": shape[0], "movies": shape[1], "ratings": len(rows),
                          "density": len(rows) / (shape[0] * shape[1]), "build_ms": build_ms, "memory_mib": memory / 1048576}
                for operation, function, queries in [
                    ("lookup", store.get, pairs), ("user_scan", store.user_ratings, user_queries),
                    ("common_users", store.common_users, common_queries),
                    ("common_cosine", lambda i, j: common_cosine(store, i, j), cosine_queries),
                    ("update", store.set, update_queries)]:
                    median, p95 = timed_queries(function, queries)
                    result[f"{operation}_median_us"] = median
                    result[f"{operation}_p95_us"] = p95
                # Same heap implementation, separate from relation storage timings.
                values = [(i, common_cosine(store, 0, i)) for i in range(min(50, shape[1])) if i != 0]
                start = time.perf_counter_ns()
                top_k(values, 10)
                result["heap_top10_us"] = (time.perf_counter_ns() - start) / 1000
                records.append(result)
                del store
    result = pd.DataFrame(records)
    result.to_csv(ARTIFACTS / "structure_benchmark.csv", index=False, encoding="utf-8-sig")
    write_json(ARTIFACTS / "benchmark_environment.json", {"python": platform.python_version(), "platform": platform.platform(),
                "numpy": np.__version__, "repeats": repeats, "timing": "per-operation perf_counter_ns, microseconds; includes equal materialized-return overhead",
                "memory": "Dense: owned ndarray buffers; adjacency: recursively counted Python containers, shared objects once. Not process RSS.",
                "model_retraining_included_in_update": False})
    return result
