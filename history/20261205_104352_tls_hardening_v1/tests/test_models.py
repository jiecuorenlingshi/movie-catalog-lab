import numpy as np
import pytest

from engine.models import BiasMF, Config, ItemKNN, popularity_profile
from engine.ranking import candidate_pool, distribution, rerank
from engine.structures import AdjacencyRatings, DenseRatings, common_cosine


@pytest.fixture
def small():
    return np.array([[5, 4, 1, 0, 0, 3], [4, 5, 1, 2, 0, 0], [1, 2, 5, 4, 3, 0],
                     [2, 1, 4, 5, 0, 3], [4, 3, 2, 0, 5, 1], [3, 4, 2, 1, 4, 5]], np.float32)


def test_structures_match_and_update_both_directions(small):
    rows = [(int(u), int(i), float(small[u, i])) for u, i in zip(*np.nonzero(small))]
    dense, adjacent = DenseRatings(rows, small.shape), AdjacencyRatings(rows, small.shape)
    for u in range(len(small)):
        assert dense.user_ratings(u) == adjacent.user_ratings(u)
        for i in range(small.shape[1]):
            assert dense.get(u, i) == adjacent.get(u, i)
    for i in range(small.shape[1]):
        for j in range(small.shape[1]):
            assert dense.common_users(i, j) == adjacent.common_users(i, j)
            assert common_cosine(dense, i, j) == pytest.approx(common_cosine(adjacent, i, j))
    dense.set(0, 4, 4)
    adjacent.set(0, 4, 4)
    assert dense.get(0, 4) == adjacent.get(0, 4) == 4
    assert adjacent.by_movie[4][0] == 4


def test_common_only_similarity_and_support(small):
    model = ItemKNN(Config(min_common=1, saved_neighbors=5)).fit(small)
    for i in range(small.shape[1]):
        for p, j in enumerate(model.neighbors[i]):
            if j < 0:
                continue
            common = (small[:, i] > 0) & (small[:, j] > 0)
            a, b = model.residual[common, i], model.residual[common, j]
            expected = float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))
            expected *= common.sum() / (common.sum() + model.config.shrinkage)
            assert model.support[i, j] == common.sum()
            assert model.similarities[i, p] == pytest.approx(expected, abs=1e-6)
            assert i != j


def test_explanations_reconstruct_actual_predictions_and_roundtrip(small, tmp_path):
    model = ItemKNN(Config(min_common=1)).fit(small)
    predictions = model.score_matrix()
    for u in range(len(small)):
        for i in range(small.shape[1]):
            explanation = model.explain(u, i)
            assert explanation["raw_prediction"] == pytest.approx(predictions[u, i], abs=2e-6)
            assert explanation["reconstruction_error"] < 2e-6
    path = tmp_path / "model.npz"
    model.save(path)
    restored = ItemKNN.load(path)
    np.testing.assert_allclose(predictions, restored.score_matrix(), atol=2e-6)


def test_zero_residual_is_observed_not_missing():
    ratings = np.full((4, 4), 3, np.float32)
    model = ItemKNN(Config(min_common=1)).fit(ratings)
    assert (model.support == 4).all()
    assert model.explain(0, 0)["fallback"]
    assert model.explain(0, 0)["raw_prediction"] == pytest.approx(3)


def test_reranking_excludes_seen_is_unique_and_does_not_change_prediction(small):
    model = ItemKNN(Config(min_common=1)).fit(small)
    scores = model.predict_user(0)
    expected = candidate_pool(scores, small[0] > 0, model.counts, 200)
    plain = rerank(scores, small[0] > 0, model.counts, model.bins, model.profiles[0], k=20)
    assert [r["movie_id"] - 1 for r in plain] == expected.tolist()
    calibrated = rerank(scores, small[0] > 0, model.counts, model.bins, model.profiles[0], k=20, beta=0.5)
    ids = [r["movie_id"] - 1 for r in calibrated]
    assert len(ids) == len(set(ids))
    assert all(small[0, i] == 0 for i in ids)
    assert all(r["raw_prediction"] == float(scores[r["movie_id"] - 1]) for r in calibrated)
    assert rerank(scores, np.ones(small.shape[1], bool), model.counts, model.bins, model.profiles[0]) == []


def test_profile_depends_on_training_only_and_has_safe_empty_fallback(small):
    counts, bins, profiles, info = popularity_profile(small)
    assert np.isfinite(profiles).all()
    np.testing.assert_allclose(profiles.sum(axis=1), 1)
    _, _, empty_profiles, _ = popularity_profile(np.zeros_like(small))
    np.testing.assert_allclose(empty_profiles.sum(axis=1), 1)
    for a in range(len(counts)):
        for b in range(len(counts)):
            if counts[a] == counts[b]:
                assert bins[a] == bins[b]


def test_mf_is_trained_and_finite(small):
    model = BiasMF(Config(mf_dimensions=4, mf_epochs=8)).fit(small)
    assert len(model.loss_history) == 8
    assert model.loss_history[-1]["train_rmse"] < model.loss_history[0]["train_rmse"]
    assert np.isfinite(model.score_matrix()).all()
