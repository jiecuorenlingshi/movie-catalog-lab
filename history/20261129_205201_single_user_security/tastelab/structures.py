"""Two interchangeable stores; zero rating always means unobserved."""
from __future__ import annotations

import heapq
import sys
import numpy as np


class DenseRatings:
    def __init__(self, rows, shape):
        self.values = np.zeros(shape, dtype=np.float32)
        self.observed = np.zeros(shape, dtype=bool)
        for u, i, r in rows:
            self.set(u, i, r)

    def get(self, u, i):
        return float(self.values[u, i]) if self.observed[u, i] else None

    def set(self, u, i, rating):
        self.values[u, i] = rating
        self.observed[u, i] = True

    def user_ratings(self, u):
        return {int(i): float(self.values[u, i]) for i in np.flatnonzero(self.observed[u])}

    def common_users(self, i, j):
        return set(np.flatnonzero(self.observed[:, i] & self.observed[:, j]).tolist())

    def memory_bytes(self):
        return self.values.nbytes + self.observed.nbytes


class AdjacencyRatings:
    def __init__(self, rows, shape):
        self.by_user = [{} for _ in range(shape[0])]
        self.by_movie = [{} for _ in range(shape[1])]
        for u, i, r in rows:
            self.set(u, i, r)

    def get(self, u, i):
        return self.by_user[u].get(i)

    def set(self, u, i, rating):
        rating = float(rating)
        self.by_user[u][i] = rating
        self.by_movie[i][u] = rating

    def user_ratings(self, u):
        # Same materialized return semantics as DenseRatings, not a cheap view.
        return dict(self.by_user[u])

    def common_users(self, i, j):
        first, second = self.by_movie[i], self.by_movie[j]
        if len(first) > len(second):
            first, second = second, first
        return {u for u in first if u in second}

    def memory_bytes(self):
        return deep_size((self.by_user, self.by_movie))


def deep_size(value, visited=None):
    """Include dict/list/key/value objects, count shared references only once."""
    visited = set() if visited is None else visited
    if id(value) in visited:
        return 0
    visited.add(id(value))
    total = sys.getsizeof(value)
    if isinstance(value, dict):
        total += sum(deep_size(k, visited) + deep_size(v, visited) for k, v in value.items())
    elif isinstance(value, (tuple, list, set)):
        total += sum(deep_size(x, visited) for x in value)
    return total


def common_cosine(store, i, j):
    """Same arithmetic and same support definition for either representation."""
    common = sorted(store.common_users(i, j))
    if not common:
        return 0.0
    a = np.array([store.get(u, i) for u in common], dtype=np.float64)
    b = np.array([store.get(u, j) for u in common], dtype=np.float64)
    denominator = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(a @ b / denominator) if denominator else 0.0


def top_k(items, k):
    return heapq.nlargest(k, items, key=lambda pair: (pair[1], -pair[0]))
