"""End-to-end import and new-user recommendations against an isolated database."""
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import numpy as np
import pytest

from engine.data import ARTIFACTS, load_dataset
from engine.store import Store
from engine.web import Cinema, CinemaHandler

pytestmark = pytest.mark.skipif(not (ARTIFACTS / "latest.json").exists(), reason="Prepared demo model required")


@pytest.fixture
def cinema(tmp_path):
    store = Store(f"sqlite:///{(tmp_path / 'personal.sqlite').as_posix()}")
    store.import_dataset(load_dataset())
    app = Cinema(store)
    yield app
    store.engine.dispose()


def imported(app, records, choices=None):
    p = app.preview_import({"filename": "diary.json", "content": json.dumps(records), "scale": "5"})
    return p, app.commit_import({"token": p["token"], "choices": choices or {}})


def test_import_is_personal_persistent_idempotent_and_excludes_unrated_watched(cinema):
    original = cinema.model.predict_user(0).copy()
    summary = cinema.store.summary()
    records = [{"title": "Toy Story", "year": 1995, "rating": 5, "douban_id": "1291575"},
               {"title": "Casablanca", "year": 1942, "rating": None},
               {"title": "Blade Runner", "year": 1982, "status": "wish"},
               {"title": "Unmatched Future Film", "year": 2026, "rating": 4}]
    preview = cinema.preview_import({"filename": "diary.json", "content": json.dumps(records)})
    assert cinema.library.records() == []  # Preview does not persist even valid records.
    assert [r["movie_id"] for r in preview["rows"]] == [1, 483, 89, None]
    result = cinema.commit_import({"token": preview["token"]})
    assert result["added"] == 4 and result["summary"]["unmatched"] == 1
    assert result["summary"]["usable_ratings"] == 1
    personal = cinema.personal()
    assert personal.seen[0] and personal.seen[482] and not personal.seen[88]
    assert personal.ratings[482] == 0  # Missing rating never becomes a negative rating.
    _, repeated = imported(cinema, records)
    assert repeated["unchanged"] == 4 and len(cinema.library.records()) == 4
    assert cinema.store.summary() == summary
    np.testing.assert_array_equal(original, cinema.model.predict_user(0))
    restored = Cinema(cinema.store)
    assert restored.personal().summary()["total"] == 4
    recommendations = restored.recommendations({"user": "0", "k": "20"})
    assert len(recommendations["items"]) == 20
    assert {1, 483}.isdisjoint(m["id"] for m in recommendations["items"])
    assert not recommendations["stale"]


def test_personal_rating_changes_predictions_immediately_and_explanations_reconstruct(cinema):
    imported(cinema, [{"title": "Star Wars", "year": 1977, "rating": 5},
                      {"title": "Alien", "year": 1979, "rating": 1},
                      {"title": "Toy Story", "year": 1995}])
    before = cinema.predictions(0).copy()
    cinema.personal_rating(50, 1)
    after = cinema.predictions(0)
    assert np.max(np.abs(after - before)) > .01
    assert cinema.detail(50, 0)["own_rating"] == 1
    assert cinema.store.user_history(1).iloc[0].movie_id != 0
    for movie in cinema.recommendations({"user": "0"})["items"]:
        detail = cinema.detail(movie["id"], 0)
        e = detail["explanation"]
        reconstructed = e["baseline"] + sum(c["contribution"] for c in e["contributions"]) + e["content_correction"]
        assert reconstructed == pytest.approx(e["raw_prediction"], abs=1e-7)
        assert detail["movie"]["prediction"] == pytest.approx(e["display_rating"])
        assert sum(t["contribution"] for t in e["content_contributions"]) + e["content_other"] == pytest.approx(e["content_correction"])


def test_watched_content_fallback_unknown_records_and_later_manual_match(cinema):
    empty = cinema.recommendations({"user": "0"})
    assert not empty["personal"]["has_evidence"]
    imported(cinema, [{"title": "New Film", "year": 2026, "rating": 5},
                      {"title": "Toy Story", "year": 1995, "rating": None}])
    assert cinema.personal().has_evidence
    assert cinema.personal().rated_count == 0
    assert np.any(cinema.personal().content_correction)
    unmatched = next(r for r in cinema.library.records() if r["movie_id"] is None)
    cinema.library.match(unmatched["record_id"], 50)
    cinema.invalidate_personal()
    assert cinema.personal().rated_count == 1 and cinema.personal().seen[49]
    cinema.library.remove(unmatched["record_id"])
    cinema.invalidate_personal()
    assert cinema.personal().rated_count == 0 and not cinema.personal().seen[49]


def test_older_export_cannot_overwrite_and_match_conflict_is_atomic(cinema):
    imported(cinema, [{"title": "Toy Story", "year": 1995, "rating": 5, "date": "2026-02-01", "douban_id": "12"}])
    _, older = imported(cinema, [{"title": "Toy Story", "year": 1995, "rating": 1, "date": "2026-01-01", "douban_id": "12"}])
    assert older["older"] == 1
    assert cinema.library.records()[0]["rating"] == 5
    preview = cinema.preview_import({"filename": "a.json", "content": json.dumps([
        {"title": "Casablanca", "year": 1942},
        {"title": "A different film", "douban_id": "13"}])})
    with pytest.raises(ValueError):
        cinema.commit_import({"token": preview["token"], "choices": {"2": 1}})
    assert len(cinema.library.records()) == 1  # Casablanca insert rolled back too.


def test_http_preview_commit_validation_and_manual_rating(cinema):
    server = ThreadingHTTPServer(("127.0.0.1", 0), CinemaHandler)
    server.cinema = cinema
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(path, body=None, origin=None):
        request = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                         headers={"Content-Type": "application/json", "Origin": origin or base,
                                                  "X-CSRF-Token": cinema.csrf_token})
        with opener.open(request, timeout=15) as response:
            return json.load(response)
    try:
        assert call('/api/bootstrap')["users"][0]["id"] == 0
        body = {"filename": "diary.csv", "content": "片名,年份,个人评分,状态\nToy Story,1995,5,看过\nCasablanca,1942,,看过"}
        with pytest.raises(urllib.error.HTTPError) as error:
            call('/api/import/preview', body, 'https://elsewhere.example')
        assert error.value.code == 403
        preview = call('/api/import/preview', body)
        assert len(preview["rows"]) == 2
        assert call('/api/import/commit', {"token": preview["token"]})["added"] == 2
        assert call('/api/import/commit', {"token": preview["token"]})["added"] == 2
        assert len(cinema.library.records()) == 2  # Lost-response retry is read-only.
        assert call('/api/rating', {"user": 0, "movie": 50, "rating": 4})["personal"]
        assert call('/api/movie?user=0&id=50')["own_rating"] == 4
        assert call('/api/rating', {"user": 0, "movie": 50, "rating": 4.5})["rating"] == 4.5
        for rating in [True, 0, 5.5]:
            with pytest.raises(urllib.error.HTTPError) as error:
                call('/api/rating', {"user": 0, "movie": 50, "rating": rating})
            assert error.value.code == 400
        assert len(call('/api/history?user=0')["items"]) == 3
        for bad in [{"filename": "diary.json", "content": "{"}, {"filename": "diary.csv", "content": 3}]:
            with pytest.raises(urllib.error.HTTPError) as error:
                call('/api/import/preview', bad)
            assert error.value.code == 400
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)
