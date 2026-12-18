import numpy as np
from engine.ease import Ease, rank, reason


def test_signed_contributions_and_genre_filter():
    w = np.array([[0, 0, .6, .8], [0, 0, -.2, .1], [0]*4, [0]*4])
    ratings = np.array([4, 5, 0, 0])
    result = rank(w, np.ones(4), ratings, ratings>0, np.array([True, True, True, False]))
    assert result[0].tolist() == [2]
    why = reason(w, result, 2)
    assert np.isclose(why["ranking_score"], .4)
    assert np.isclose(why["remainder"], -.2)
    assert why["contributions"] == [dict(movie_id=1, weight=.6)]


def test_low_ratings_fallback_and_tie_break():
    r = np.array([3, 0, 0, 0])
    result = rank(np.zeros((4,4)), np.array([10,4,4,0]), r, r>0)
    assert result[0].tolist() == [1,2]
    assert reason(np.zeros((4,4)), result, 1)["algorithm"] == "Popularity"


def test_training_and_online_scores_match():
    ratings = np.array([[4,0,2],[5,4,0],[0,5,5]])
    model = Ease(ratings, 300)
    assert not model.weights.diagonal().any()
    for r, scores in zip(ratings, model.score_matrix()):
        result = rank(model.weights, (ratings>0).sum(0), r, r>0)
        assert np.allclose(result[1], scores)
