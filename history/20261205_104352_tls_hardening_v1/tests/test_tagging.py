import json

import pytest
from sqlalchemy import insert, select

from engine.store import GENRE_SOURCE, Store, genres, movie_genres, movies, tag_assignments, tag_items
from engine.tagging import import_tags, read_records


@pytest.fixture
def catalogue(tmp_path):
    url = f"sqlite:///{(tmp_path / 'catalog.sqlite').as_posix()}"
    original = Store(url)
    # Simulate a populated database created by the previous version.
    with original.engine.begin() as conn:
        conn.execute(insert(movies), [{"movie_id":1, "title":"Film A"}, {"movie_id":2, "title":"Film B"}])
        conn.execute(insert(genres), [{"genre_id":1, "name":"Mystery"}, {"genre_id":0, "name":"unknown"}])
        conn.execute(insert(movie_genres), [{"movie_id":1, "genre_id":1}, {"movie_id":2, "genre_id":0}])
    original.engine.dispose()
    store = Store(url)
    yield store
    store.engine.dispose()


def test_upgrade_preserves_unlabelled_entries_and_is_repeatable(catalogue):
    assert catalogue.movie_tags(1) == [dict(category="genre", label="Mystery", source=GENRE_SOURCE)]
    assert catalogue.movie_tags(2) == []
    another = Store(catalogue.url)
    with another.engine.connect() as conn:
        assert set(conn.scalars(select(tag_items.c.external_id))) == {"1","2"}
        assert list(conn.scalars(select(tag_assignments.c.label))) == ["Mystery"]
    another.engine.dispose()


def test_different_file_shapes_and_colliding_ids(catalogue, tmp_path):
    csv_file = tmp_path / "first.csv"
    csv_file.write_text("id,local,style\n001,1,黑白| 黑白 |unknown\n002,2,\n", encoding="utf-8-sig")
    options = {"id_field":"id","fields":{"style":"style"},"movie_field":"local"}
    result = import_tags(catalogue,"first",read_records(csv_file),**options)
    assert result == dict(source="first",items=2,tagged_items=1,distinct_tags=1,assignments=1)
    assert import_tags(catalogue,"first",read_records(csv_file),**options) == result
    file = tmp_path / "second.json"
    file.write_text(json.dumps([{"标识":"001","本地编号":2,"氛围":["平静","平静"]},
                                {"标识":"1","氛围":["来自另一部电影"]}]),encoding="utf-8")
    import_tags(catalogue,"second",read_records(file),"标识",{"mood":"氛围"},movie_field="本地编号")
    assert {t["label"] for t in catalogue.movie_tags(1)} == {"Mystery","黑白"}
    assert [t["label"] for t in catalogue.movie_tags(2)] == ["平静"]
    # Changed snapshot removes obsolete tags for this source only.
    import_tags(catalogue,"first",[{"id":"001","local":1,"style":"彩色"}],**options)
    assert {t["label"] for t in catalogue.movie_tags(1)} == {"Mystery","彩色"}
    assert [t["label"] for t in catalogue.movie_tags(2)] == ["平静"]
    with catalogue.engine.connect() as conn:
        assert set(conn.scalars(select(tag_items.c.external_id).where(tag_items.c.source=="first"))) == {"001"}
        assert conn.scalar(select(tag_items.c.movie_id).where(
            tag_items.c.source=="second",tag_items.c.external_id=="1")) is None


@pytest.mark.parametrize("bad", [
    [{"id":"a","local":99,"tag":"错配"}], [{"id":"a","local":1,"wrong":"错列"}],
    [{"id":"a","local":1,"tag":{} }], [],
    [{"id":"a","local":1,"tag":"好"}, {"id":"a","local":2,"tag":"坏"}],
])
def test_invalid_import_preserves_previous_snapshot(catalogue,bad):
    options = dict(id_field="id",fields={"theme":"tag"},movie_field="local")
    good = [{"id":"a","local":1,"tag":"保留"}]
    import_tags(catalogue,"demo",good,**options)
    before = catalogue.movie_tags(1)
    with pytest.raises(ValueError):
        import_tags(catalogue,"demo",bad,**options)
    with pytest.raises(ValueError):
        import_tags(catalogue,GENRE_SOURCE,good,**options)
    assert catalogue.movie_tags(1) == before
