import numpy as np
import pandas as pd
import pytest
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError

from engine.data import Dataset, dataset_directory, split_ratings


def test_external_movielens_directory_is_configurable(tmp_path, monkeypatch):
    external = tmp_path / "runtime-data" / "ml-100k"
    monkeypatch.setenv("MOVIELENS_DATA_DIR", str(external))
    assert dataset_directory() == external
from engine.models import ItemKNN, Config
from engine.pipeline import select_calibration
from engine.store import Store, model_runs, ratings, split_ratings as snapshot_table


@pytest.fixture
def dataset():
    frame = pd.DataFrame([{"user_id": u, "movie_id": i, "rating": 1 + (u + i) % 5, "timestamp": i + u * 100}
                          for u in range(1, 4) for i in range(1, 21)])
    return Dataset(frame, pd.DataFrame([{"user_id": u, "age": 20, "gender": "X", "occupation": "student"} for u in range(1, 4)]),
                   pd.DataFrame([{"movie_id": i, "title": f"电影{i}", "release_date": "", "imdb_url": ""} for i in range(1, 21)]),
                   pd.DataFrame([{"genre_id": 0, "name": "Drama"}]),
                   pd.DataFrame([{"movie_id": i, "genre_id": 0} for i in range(1, 21)]), {})


def test_split_is_disjoint_complete_and_reproducible(dataset):
    a, b = split_ratings(dataset.ratings), split_ratings(dataset.ratings)
    pd.testing.assert_frame_equal(a, b)
    assert len(a) == len(dataset.ratings)
    assert not a.duplicated(["user_id", "movie_id"]).any()
    assert a.subset.value_counts().to_dict() == {"train": 42, "valid": 9, "test": 9}


def test_database_constraints_snapshot_and_staleness(dataset, tmp_path):
    store = Store(f"sqlite:///{(tmp_path / 'test.sqlite').as_posix()}")
    assert store.import_dataset(dataset)
    assert not store.import_dataset(dataset)
    split = split_ratings(dataset.ratings)
    store.freeze_split("s1", "a" * 64, 42, split)
    store.save_run("r1", "s1", "test", {}, {})
    before = store.read_ratings()
    store.set_rating(1, 1, 5)
    assert store.run_stale("r1")
    assert store.user_history(1).set_index("movie_id").loc[1, "rating"] == 5
    with store.engine.connect() as conn:
        saved = conn.scalar(select(snapshot_table.c.rating).where((snapshot_table.c.user_id == 1) & (snapshot_table.c.movie_id == 1)))
    assert saved == int(dataset.ratings.loc[(dataset.ratings.user_id == 1) & (dataset.ratings.movie_id == 1), "rating"].iloc[0])
    with pytest.raises(ValueError):
        store.set_rating(1, 1, 4.5)
    with pytest.raises(ValueError):
        store.set_rating(999, 1, 4)
    with pytest.raises(IntegrityError):
        with store.engine.begin() as conn:
            conn.execute(insert(ratings), {"user_id": 999, "movie_id": 1, "rating": 4, "timestamp": 1})
    store.export_postgres_ddl(tmp_path / "schema.sql")
    assert "FOREIGN KEY" in (tmp_path / "schema.sql").read_text()


def test_selection_uses_validation_accuracy_constraint():
    candidates = [
        {"weight": 0.0, "metrics": {"ndcg@10": 0.1, "calibration_distance@10": 0.4}},
        {"weight": 0.2, "metrics": {"ndcg@10": 0.098, "calibration_distance@10": 0.2}},
        {"weight": 0.5, "metrics": {"ndcg@10": 0.08, "calibration_distance@10": 0.01}},
    ]
    assert select_calibration(candidates, 0.1)["weight"] == 0.2
