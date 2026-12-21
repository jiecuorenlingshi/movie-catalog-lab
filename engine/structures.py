"""Interchangeable stores for integer MovieLens ratings from 1 to 5."""
from __future__ import annotations

from array import array
from bisect import bisect_left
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

    def common_movies(self, u, v):
        return set(np.flatnonzero(self.observed[u] & self.observed[v]).tolist())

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

    def common_movies(self, u, v):
        return self.by_user[u].keys() & self.by_user[v].keys()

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
    """Same arithmetic and same support definition for all representations."""
    common = sorted(store.common_users(i, j))
    if not common:
        return 0.0
    a = np.array([store.get(u, i) for u in common], dtype=np.float64)
    b = np.array([store.get(u, j) for u in common], dtype=np.float64)
    denominator = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(a @ b / denominator) if denominator else 0.0


def top_k(items, k):
    return heapq.nlargest(k, items, key=lambda pair: (pair[1], -pair[0]))


class SortedRatings:
    """Parallel packed ID/value arrays per user, plus sorted users per movie."""
    def __init__(self, rows, shape):
        self.movies = [array("I") for _ in range(shape[0])]
        self.scores = [array("f") for _ in range(shape[0])]
        self.users = [array("I") for _ in range(shape[1])]
        for row in rows:
            self.set(*row)

    def get(self, u, i):
        ids = self.movies[u]
        pos = bisect_left(ids, i)
        if pos < len(ids) and ids[pos] == i:
            return self.scores[u][pos]
        return None

    def set(self, u, i, rating):
        ids = self.movies[u]
        pos = bisect_left(ids, i)
        if pos < len(ids) and ids[pos] == i:
            self.scores[u][pos] = rating
            return
        ids.insert(pos, i)
        self.scores[u].insert(pos, rating)
        users = self.users[i]
        users.insert(bisect_left(users, u), u)

    def user_ratings(self, u):
        return dict(zip(self.movies[u], self.scores[u]))

    @staticmethod
    def intersect(left, right):
        result = set()
        a = b = 0
        while a < len(left) and b < len(right):
            if left[a] < right[b]:
                a += 1
            elif left[a] > right[b]:
                b += 1
            else:
                result.add(left[a])
                a += 1
                b += 1
        return result

    def common_users(self, i, j):
        return self.intersect(self.users[i], self.users[j])

    def common_movies(self, u, v):
        return self.intersect(self.movies[u], self.movies[v])

    def memory_bytes(self):
        return deep_size((self.movies, self.scores, self.users))


def bit_indices(bits):
    while bits:
        lowest = bits & -bits
        yield lowest.bit_length() - 1
        bits ^= lowest


class BitmapRatings:
    """Three binary score planes per user and one reverse bitmap per movie."""
    def __init__(self, rows, shape):
        self.planes = [[0, 0, 0] for _ in range(shape[0])]
        self.users = [0] * shape[1]
        for row in rows:
            self.set(*row)

    def set(self, u, i, rating):
        value = int(rating)
        if not 1 <= value <= 5 or value != rating:
            raise ValueError("MovieLens ratings must be integers from 1 to 5")
        bit = 1 << i
        planes = self.planes[u]
        for k in range(3):
            if value & (1 << k):
                planes[k] |= bit
            else:
                planes[k] &= ~bit
        self.users[i] |= 1 << u

    def get(self, u, i):
        a, b, c = self.planes[u]
        value = ((a >> i) & 1) | (((b >> i) & 1) << 1) | (((c >> i) & 1) << 2)
        return float(value) if value else None

    def observed(self, u):
        a, b, c = self.planes[u]
        return a | b | c

    def user_ratings(self, u):
        return {i: self.get(u, i) for i in bit_indices(self.observed(u))}

    def common_users(self, i, j):
        return set(bit_indices(self.users[i] & self.users[j]))

    def common_movies(self, u, v):
        return set(bit_indices(self.observed(u) & self.observed(v)))

    def memory_bytes(self):
        return deep_size((self.planes, self.users))


STORES = (DenseRatings, AdjacencyRatings, SortedRatings, BitmapRatings)


def user_cosine(store, u, v):
    common = sorted(store.common_movies(u, v))
    if not common:
        return 0.0
    a = np.array([store.get(u, i) for i in common], dtype=np.float64)
    b = np.array([store.get(v, i) for i in common], dtype=np.float64)
    denominator = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(a @ b / denominator) if denominator else 0.0


def nearest(store, seed, size, similarity, k=10):
    """Scan all other IDs and keep positive matches, ties by ascending ID."""
    scores = ((other, similarity(store, seed, other)) for other in range(size) if other != seed)
    return top_k(((other, score) for other, score in scores if score > 0), k)
