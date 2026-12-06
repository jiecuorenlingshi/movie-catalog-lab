from types import SimpleNamespace

import numpy as np
import pandas as pd

from engine.db_benchmark import database_benchmark
from engine.evaluation import evaluate, paired_bootstrap


def test_full_catalog_metric_excludes_seen_and_cold_items():
    # Highest scores deliberately belong to seen or cold films; neither can be returned.
    matrix = np.array([[5, 0, 0, 0], [0, 5, 4, 0]], np.float32)
    scores = np.array([[100, 4, 3, 1000], [4, 100, 100, 1000]], np.float32)
    model = SimpleNamespace(ratings=matrix, counts=np.array([1, 1, 1, 0]), bins=np.array([0, 1, 2, 0]),
                            profiles=np.array([[0.2, 0.3, 0.5], [0.5, 0.3, 0.2]]), score_matrix=lambda: scores)
    holdout = pd.DataFrame([{"user_id": 1, "movie_id": 2, "rating": 5},
                            {"user_id": 1, "movie_id": 4, "rating": 5},
                            {"user_id": 2, "movie_id": 1, "rating": 4}])
    summary, per_user, lists = evaluate(model, holdout)
    assert lists == {0: [1, 2], 1: [0]}
    assert summary["ndcg@10"] == 1
    assert summary["recall@10"] == 1
    assert summary["excluded_cold_positive_items"] == 1
    assert summary["evaluated_users"] == 2
    interval = paired_bootstrap(per_user, per_user)
    assert interval["ci95"] == [0, 0]


def test_database_benchmark_really_compares_scan_and_secondary_index():
    frame = pd.DataFrame([{"user_id": u, "movie_id": i, "rating": 4, "timestamp": 1}
                          for u in range(1, 11) for i in range(1, 21)])
    result = database_benchmark(frame)
    assert result["rows"] == 200
    assert "SCAN" in str(result["results"][0]["query_plan"])
    assert "idx_movie" in str(result["results"][1]["query_plan"])
