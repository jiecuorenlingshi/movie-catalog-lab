import pytest
from engine.structures import STORES, DenseRatings, common_cosine, nearest, user_cosine


@pytest.mark.parametrize("kind", STORES)
def test_bidirectional_updates_and_rankings(kind):
    rows = [(0,99,1),(1,99,5),(2,0,2),(0,65,4),(1,65,3),(0,99,5)]
    expected = DenseRatings(rows, (4,100))
    actual = kind(iter(rows), (4,100))
    for rating in [5, 2, 4, 1, 3]:
        for store in (expected, actual):
            store.set(0,99,rating)
            store.set(2,65,rating)
        for u in range(4):
            assert actual.user_ratings(u) == expected.user_ratings(u)
            for v in range(4):
                assert actual.common_movies(u,v) == expected.common_movies(u,v)
            assert nearest(actual,u,4,user_cosine) == nearest(expected,u,4,user_cosine)
        for i in (0,1,65,99):
            assert actual.common_users(i,65) == expected.common_users(i,65)
            assert nearest(actual,i,100,common_cosine) == nearest(expected,i,100,common_cosine)
        assert actual.get(3,99) is None
        assert actual.memory_bytes() > 0
