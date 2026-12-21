"""User neighborhoods over co-rated movies. Internal indices are zero-based."""
from dataclasses import dataclass
import numpy as np

from .models import fit_bias


@dataclass(frozen=True)
class UserConfig:
    similarity: str = "pearson"
    neighbors: int = 40
    min_common: int = 5
    shrinkage: float = 10
    bias_regularization: float = 20
    correction: float = 0


class UserKNN:
    def __init__(self, config=UserConfig()):
        self.config = config

    def fit(self, ratings):
        self.ratings = np.asarray(ratings, dtype=float)
        self.mask = (self.ratings > 0).astype(float)
        self.support = self.mask @ self.mask.T
        self.base = self.baseline()
        self.residual = (self.ratings - self.base) * self.mask
        self.raw = self.similarities()
        np.fill_diagonal(self.raw, 0)
        return self.select(self.config)

    def baseline(self):
        counts = self.mask.sum(1)
        mean = self.ratings.sum() / max(1, counts.sum())
        means = np.divide(self.ratings.sum(1), counts, out=np.full_like(counts, mean), where=counts>0)
        return np.broadcast_to(means[:, None], self.ratings.shape)

    def similarities(self):
        method = self.config.similarity
        if method not in ("cosine", "pearson", "residual"):
            raise ValueError(method)
        values = self.residual if method == "residual" else self.ratings
        cross = values @ values.T
        squares = (values ** 2) @ self.mask.T
        if method == "pearson":
            sums = values @ self.mask.T
            counts = np.maximum(self.support, 1)
            cross -= sums * sums.T / counts
            squares -= sums ** 2 / counts
        squares = np.maximum(squares, 0)
        norm = np.sqrt(squares * squares.T)
        return np.divide(cross, norm, out=np.zeros_like(cross), where=norm>1e-10).clip(-1,1)

    def select(self, config):
        if config.similarity != self.config.similarity or config.bias_regularization != self.config.bias_regularization:
            raise ValueError("Refit after changing similarity or bias regularization")
        if config.neighbors < 1 or config.min_common < 1 or min(config.shrinkage, config.correction)<0:
            raise ValueError("Invalid neighborhood settings")
        self.config = config
        weights = self.raw * self.support / np.maximum(1, self.support + config.shrinkage)
        weights[(self.support < config.min_common) | (weights < 0)] = 0
        self.order = np.argsort(-weights, axis=1, kind="stable")[:, :config.neighbors]
        self.weights = np.zeros_like(weights)
        np.put_along_axis(self.weights, self.order, np.take_along_axis(weights, self.order, 1), 1)
        return self

    def neighbors(self, user):
        ids = self.order[user]
        return ids[self.weights[user, ids] > 0]

    def score_matrix(self):
        self.numerator = self.weights @ self.residual
        self.mass = self.weights @ self.mask
        return self.base + np.divide(self.numerator, self.mass + self.config.correction,
                                     out=np.zeros_like(self.mass), where=self.mass>0)

    def explain(self, user, movie):
        ids = self.neighbors(user)
        ids = ids[self.mask[ids, movie]>0]
        weights = self.weights[user, ids]
        terms = weights * self.residual[ids, movie] / (weights.sum() + self.config.correction)
        return self.base[user, movie], ids, terms


class BiasUserKNN(UserKNN):
    def __init__(self, config=UserConfig(similarity="residual", correction=1)):
        if config.similarity != "residual":
            raise ValueError("BiasUserKNN uses residual cosine")
        super().__init__(config)

    def baseline(self):
        mean, users, movies = fit_bias(self.ratings, self.config.bias_regularization, 15)
        self.movie_base = mean + movies.astype(float)
        return mean + users.astype(float)[:, None] + movies.astype(float)
