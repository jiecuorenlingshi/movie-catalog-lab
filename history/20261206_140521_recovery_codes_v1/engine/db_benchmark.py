"""Profile a secondary movie index in isolated in-memory SQLite copies."""
import sqlite3
import time

import numpy as np


def database_benchmark(frame):
    rows = [tuple(int(x) for x in row) for row in frame[["user_id", "movie_id", "rating", "timestamp"]].itertuples(index=False, name=None)]
    rng = np.random.default_rng(42)
    queries = rng.choice(frame.movie_id.unique(), 300, replace=True).tolist()
    report = {"backend": "SQLite isolated in-memory copies", "rows": len(rows),
              "query": "SELECT user_id,rating FROM ratings WHERE movie_id=?",
              "note": "Both copies have PK(user_id,movie_id); only one has secondary index(movie_id,user_id). Includes fetching equal result sets. Not a PostgreSQL benchmark.",
              "results": []}
    expected = None
    for indexed in [False, True]:
        with sqlite3.connect(":memory:") as conn:
            conn.execute("CREATE TABLE ratings(user_id INTEGER,movie_id INTEGER,rating INTEGER,timestamp INTEGER,PRIMARY KEY(user_id,movie_id))")
            conn.executemany("INSERT INTO ratings VALUES (?,?,?,?)", rows)
            if indexed:
                conn.execute("CREATE INDEX idx_movie ON ratings(movie_id,user_id)")
            conn.commit()
            query = "SELECT user_id,rating FROM ratings WHERE movie_id=?"
            first = sorted(conn.execute(query, (int(queries[0]),)).fetchall())
            if expected is None:
                expected = first
            else:
                assert first == expected
            plan = [list(row) for row in conn.execute("EXPLAIN QUERY PLAN " + query, (int(queries[0]),)).fetchall()]
            timings = []
            for movie in queries:
                start = time.perf_counter_ns()
                conn.execute(query, (int(movie),)).fetchall()
                timings.append((time.perf_counter_ns() - start) / 1000)
            user = int(frame.user_id.max()) + 1
            maximum = int(frame.movie_id.max())
            additions = [(user + x // maximum, x % maximum + 1, 4, 1) for x in range(1000)]
            start = time.perf_counter()
            conn.executemany("INSERT INTO ratings VALUES (?,?,?,?)", additions)
            conn.commit()
            report["results"].append({"secondary_index": indexed, "query_median_us": float(np.median(timings)),
                                      "query_p95_us": float(np.percentile(timings, 95)), "insert_1000_ms": (time.perf_counter() - start) * 1000,
                                      "query_plan": plan})
    return report
