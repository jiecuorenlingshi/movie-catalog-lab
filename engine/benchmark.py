"""Identical data, query sequences and return semantics for all stores."""
from __future__ import annotations

import gc
import platform
import time

import numpy as np
import pandas as pd

from .data import ARTIFACTS, write_json
from .structures import STORES, common_cosine, nearest, top_k, user_cosine


def timed_queries(function, queries):
    latencies = []
    for query in queries:
        start = time.perf_counter_ns()
        function(*query)
        latencies.append((time.perf_counter_ns() - start) / 1000)
    return float(np.median(latencies)), float(np.percentile(latencies, 95))


def run_benchmarks(dataset, repeats=3):
    rng = np.random.default_rng(2026)
    peer_rng = np.random.default_rng(1218)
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
        peer_pairs = peer_rng.integers(shape[0], size=(150, 2)).tolist()
        # Label each write against the evolving relation, including duplicate requests.
        expected = {(u, i): r for u, i, r in rows}
        existing = []
        for u, i, r in update_queries:
            existing.append((u, i) in expected)
            expected[u, i] = r
        reference = None
        rankings = {}
        for repeat in range(repeats):
            for structure in STORES[repeat:] + STORES[:repeat]:
                gc.collect()
                start = time.perf_counter()
                store = structure(rows, shape)
                build_ms = (time.perf_counter() - start) * 1000
                memory = store.memory_bytes()
                checks = ([store.get(*p) for p in pairs],
                          [store.user_ratings(u) for u, in user_queries],
                          [store.common_users(*p) for p in common_queries],
                          [common_cosine(store, *p) for p in cosine_queries],
                          [store.common_movies(*p) for p in peer_pairs],
                          [user_cosine(store, *p) for p in peer_pairs[:40]])
                if reference is None:
                    reference = checks
                elif checks != reference:
                    raise AssertionError(f"Query mismatch for {structure.__name__}")
                store.get(*pairs[0])  # warm-up
                result = {"case": case_type, "level": level, "structure": structure.__name__, "repeat": repeat,
                          "users": shape[0], "movies": shape[1], "ratings": len(rows),
                          "density": len(rows) / (shape[0] * shape[1]), "build_ms": build_ms, "memory_mib": memory / 1048576}
                for operation, function, queries in [
                    ("lookup", store.get, pairs), ("user_scan", store.user_ratings, user_queries),
                    ("common_users", store.common_users, common_queries),
                    ("common_cosine", lambda i, j: common_cosine(store, i, j), cosine_queries),
                    ("common_movies", store.common_movies, peer_pairs),
                    ("user_cosine", lambda u, v: user_cosine(store, u, v), peer_pairs[:40])]:
                    median, p95 = timed_queries(function, queries)
                    result[f"{operation}_median_us"] = median
                    result[f"{operation}_p95_us"] = p95
                for label, size, similarity in [("movie", shape[1], common_cosine),
                                                ("user", shape[0], user_cosine)]:
                    times = []
                    for seed in (0, size // 2, size - 1):
                        started = time.perf_counter_ns()
                        hits = nearest(store, seed, size, similarity)
                        times.append((time.perf_counter_ns() - started) / 1e6)
                        if rankings.setdefault((label, seed), hits) != hits:
                            raise AssertionError("Top-10 mismatch")
                    result[f"{label}_top10_ms"] = float(np.median(times))
                writes = []
                for query in update_queries:
                    started = time.perf_counter_ns()
                    store.set(*query)
                    writes.append((time.perf_counter_ns() - started) / 1000)
                for op, mask in [("update", np.ones(len(writes), bool)),
                                 ("overwrite", np.array(existing)), ("insert", ~np.array(existing))]:
                    values = np.asarray(writes)[mask]
                    result[f"{op}_median_us"] = float(np.median(values)) if len(values) else np.nan
                    result[f"{op}_p95_us"] = float(np.percentile(values, 95)) if len(values) else np.nan
                for u, i, _ in update_queries:
                    if store.get(u, i) != expected[u, i]:
                        raise AssertionError("Incorrect rating after update")
                # Same heap implementation, separate from relation storage timings.
                values = [(i, common_cosine(store, 0, i)) for i in range(min(50, shape[1])) if i != 0]
                start = time.perf_counter_ns()
                top_k(values, 10)
                result["heap_top10_us"] = (time.perf_counter_ns() - start) / 1000
                records.append(result)
                del store
    result = pd.DataFrame(records)
    result.to_csv(ARTIFACTS / "structure_benchmark.csv", index=False, encoding="utf-8-sig")
    summary = result.drop(columns="repeat").groupby(["case", "level", "structure"]).median()
    summary.to_csv(ARTIFACTS / "structure_summary.csv", encoding="utf-8-sig")
    write_json(ARTIFACTS / "benchmark_environment.json", {"python": platform.python_version(), "platform": platform.platform(),
                "numpy": np.__version__, "repeats": repeats, "timing": "per-operation perf_counter_ns, microseconds; includes equal materialized-return overhead",
                "memory": "Dense: owned ndarray buffers; other stores: recursively counted containers and array buffers, shared objects once. Not process RSS.",
                "model_retraining_included_in_update": False})
    return result
