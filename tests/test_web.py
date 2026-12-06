"""Exercise the actual JSON adapter against an isolated database and trained model."""
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import numpy as np
import pytest
from sqlalchemy import insert

from engine.data import ARTIFACTS, load_dataset
from engine.ranking import rerank
from engine.store import Store, data_splits, model_runs
from engine.web import Cinema, CinemaHandler

pytestmark = pytest.mark.skipif(not (ARTIFACTS / "latest.json").exists(), reason="Requires the prepared local demonstration model")


@pytest.fixture(scope="module")
def cinema(tmp_path_factory):
    store = Store(f"sqlite:///{(tmp_path_factory.mktemp('web') / 'ratings.sqlite').as_posix()}")
    store.import_dataset(load_dataset())
    app = Cinema(store)
    with store.engine.begin() as connection:
        connection.execute(insert(data_splits), {"split_id":"web-test", "data_sha256":"0" * 64})
        connection.execute(insert(model_runs), {"run_id":app.manifest["serving_run_id"], "split_id":"web-test",
                                               "algorithm":"test", "scope":"all-data-demo", "stale":False})
    yield app
    store.engine.dispose()


def test_json_recommendation_keeps_model_order_and_exact_explanations(cinema):
    result = cinema.recommendations({"user":"1", "beta":"0.3", "k":"20"})
    model = cinema.model
    expected = rerank(model.predict_user(0), model.ratings[0] > 0, model.counts, model.bins, model.profiles[0], k=20, beta=.3)
    assert [m["id"] for m in result["items"]] == [m["movie_id"] for m in expected]
    film = cinema.detail(result["items"][0]["id"], 1)
    explanation = film["explanation"]
    reconstructed = explanation["baseline"] + sum(t["contribution"] for t in explanation["contributions"])
    assert abs(reconstructed - explanation["raw_prediction"]) < 1e-5
    assert film["movie"]["prediction"] == pytest.approx(np.clip(explanation["raw_prediction"], 1, 5))
    assert all(m["id"] not in set(cinema.store.user_history(1).movie_id) for m in result["items"])


def test_json_filters_and_search_use_real_catalog(cinema):
    results = cinema.recommendations({"user":"10", "genre":"科幻", "mode":"taste", "k":"10"})
    assert results["items"] and all("科幻" in m["genres"] for m in results["items"])
    assert cinema.catalog("卡萨布兰卡")["items"][0]["id"] == 483
    assert cinema.catalog("no-such-movie-342943294")["total"] == 0
    for params in [{"user":"-1"}, {"user":"1", "beta":"nan"}, {"user":"1", "genre":"不存在"}]:
        with pytest.raises(ValueError):
            cinema.recommendations(params)


def test_http_rating_validation_staleness_and_static_boundaries(cinema):
    server = ThreadingHTTPServer(("127.0.0.1", 0), CinemaHandler)
    server.cinema = cinema
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(path, body=None, origin=None):
        headers = {"Content-Type":"application/json", "X-CSRF-Token":cinema.csrf_token}
        if origin:
            headers["Origin"] = origin
        request = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, headers=headers)
        with opener.open(request, timeout=15) as response:
            return response.status, response.read()

    try:
        assert call("/api/health")[1] == b"movie-catalog-web"
        assert b"<html" in call("/")[1]
        analysis = json.loads(call("/api/analysis")[1])
        assert analysis["tables"][0]["title"] == "不同口味人群的效果"
        assert analysis["tables"][0]["rows"]
        assert analysis["database"] == "sqlite"
        for path in ["/%2e%2e/README.md", "/api/export/README.md"]:
            with pytest.raises(urllib.error.HTTPError) as error:
                call(path)
            assert error.value.code == 404
        for rating in [0, 6, True, 3.5]:
            with pytest.raises(urllib.error.HTTPError) as error:
                call("/api/rating", {"user":1, "movie":483, "rating":rating})
            assert error.value.code == 400
        with pytest.raises(urllib.error.HTTPError) as error:
            call("/api/rating", {"user":1, "movie":483, "rating":5}, "https://unrelated.example")
        assert error.value.code == 403
        assert call("/api/rating", {"user":1, "movie":483, "rating":5}, base)[0] == 200
        detail = json.loads(call("/api/movie?id=483&user=1")[1])
        assert detail["own_rating"] == 5 and detail["stale"]
        assert {"category":"genre", "label":"剧情", "source":"catalog-genres"} in detail["movie"]["tags"]
        recommendations = json.loads(call("/api/recommendations?user=1")[1])
        assert 483 not in [m["id"] for m in recommendations["items"]]
        assert recommendations["stale"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
