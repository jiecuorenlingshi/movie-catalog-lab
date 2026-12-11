import json
import sqlite3
from contextlib import closing
from dataclasses import asdict

import pytest

from agent.tools.catalog import CatalogueError, ReadOnlyCatalogue


@pytest.fixture
def catalogue_files(tmp_path):
    database = tmp_path / "catalog.sqlite"
    with closing(sqlite3.connect(database)) as connection:
        connection.executescript("""
            CREATE TABLE users (user_id INTEGER PRIMARY KEY);
            CREATE TABLE movies (movie_id INTEGER PRIMARY KEY, title TEXT, release_date TEXT);
            CREATE TABLE genres (genre_id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE movie_genres (movie_id INTEGER, genre_id INTEGER);
            CREATE TABLE ratings (user_id INTEGER, movie_id INTEGER, rating INTEGER, timestamp INTEGER);
            CREATE TABLE model_runs (run_id TEXT PRIMARY KEY, stale BOOLEAN);
            CREATE TABLE movie_similarities (run_id TEXT, movie_id INTEGER, neighbor_id INTEGER,
                                             similarity REAL, common_users INTEGER);
            INSERT INTO users VALUES (1),(2),(4);
            INSERT INTO movies VALUES (1,'A Film (1994)','1994-01-01'),(2,'A Film (1998)','1998-01-01'),
                                      (3,'Animated Comedy (1999)','1999-01-01'),(4,'Comedy Film (1995)','1995-01-01');
            INSERT INTO genres VALUES (1,'Comedy'),(2,'Animation');
            INSERT INTO movie_genres VALUES (1,1),(2,1),(3,1),(3,2),(4,1);
            INSERT INTO ratings VALUES (1,1,5,1),(1,4,4,2),(2,2,4,3),(2,3,5,4);
            INSERT INTO model_runs VALUES ('fixture',0);
            INSERT INTO movie_similarities VALUES ('fixture',1,3,0.82,4),('fixture',1,2,0.7,6);
        """)
    manifest = tmp_path / "latest.json"
    model = tmp_path / "serving_model.npz"
    manifest.write_text(json.dumps({"serving_run_id": "fixture", "model_path": str(model),
                                    "parameters": {"beta": 0}}), encoding="utf-8")
    return f"sqlite:///{database.as_posix()}", manifest, model


def test_read_only_sqlite_history_similarity_and_filtering(catalogue_files):
    url, manifest, _ = catalogue_files
    catalogue = ReadOnlyCatalogue(url, manifest)
    try:
        assert [movie["id"] for movie in catalogue.search_movies("A Film")] == [1, 2]
        assert [movie["id"] for movie in catalogue.search_movies("A Film 1998")] == [2]
        catalogue.validate_user(4)
        assert catalogue.history(4) == []
        with pytest.raises(ValueError):
            catalogue.validate_user(3)
        result = catalogue.history(1, genre="喜剧", min_rating=4, sort="highest")
        assert [(item["id"], item["rating"]) for item in result] == [(1, 5), (4, 4)]
        assert [item["id"] for item in catalogue.history(2, exclude_genre="动画")] == [2]
        neighbors = catalogue.similar(1, exclude_genre="动画", limit=1)
        assert [(item["id"], item["similarity"], item["common_users"]) for item in neighbors] == [(2, .7, 6)]
        assert not catalogue.similar(1, year_from=2100)
        with pytest.raises(CatalogueError, match="只读查询失败"):
            catalogue._rows("DELETE FROM ratings")
        assert len(catalogue.history(1)) == 2
    finally:
        catalogue.close()


def test_recommend_reuses_saved_itemknn_and_excludes_current_ratings(catalogue_files):
    np = pytest.importorskip("numpy")
    from engine.models import Config

    url, manifest, model = catalogue_files
    matrix = np.array([[5, 0, 0, 0], [4, 5, 4, 3], [3, 4, 5, 4], [0, 0, 0, 0]], dtype=np.float32)
    # Build a tiny artifact in the serving format. The agent loads it with
    # the real ItemKNN implementation, just as it would for a completed run.
    np.savez_compressed(model, config=json.dumps(asdict(Config())), ratings=matrix,
                        mean=3.5, bu=np.zeros(4, np.float32), bi=np.zeros(4, np.float32),
                        neighbors=np.array([[1], [0], [0], [0]], np.int32),
                        similarities=np.full((4, 1), .5, np.float32),
                        support=np.full((4, 4), 2, np.int32), fit_seconds=0.0)
    catalogue = ReadOnlyCatalogue(url, manifest)
    try:
        assert catalogue.check_model() == (4, 4)
        result = catalogue.recommend(1, genre="喜剧", exclude_genre="动画")
        assert [item["id"] for item in result] == [2]
        assert 1 <= result[0]["predicted_rating"] <= 5
        assert "baseline" in result[0]["explanation"]
        with pytest.raises(CatalogueError, match="没有足够的评分"):
            catalogue.recommend(4)
    finally:
        catalogue.close()
