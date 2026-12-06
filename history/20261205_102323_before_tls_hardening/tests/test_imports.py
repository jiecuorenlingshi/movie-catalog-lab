"""Input compatibility, honest matching, and loss-free diary normalization."""
import json

import pytest

from engine.imports import FilmMatcher, MAX_RECORDS, parse_diary


def parse(rows, scale="5"):
    return parse_diary("diary.json", json.dumps(rows, ensure_ascii=False), scale)


def test_csv_bom_multiline_quoting_and_zero_is_unrated():
    text = '\ufeff片名,原名,年份,个人评分,状态,标记日期,短评\r\n玩具总动员,Toy Story,1995,5,看过,2026-01-01,"a,b\nsecond line"\r\n"Film, The",,1990,0,想看,,\r\n'
    result = parse_diary("diary.CSV", text)
    assert not result["errors"]
    assert len(result["rows"]) == 2
    assert result["rows"][0]["rating"] == 5
    assert "comment" not in result["rows"][0]
    assert result["rows"][1]["rating"] is None
    assert result["rows"][1]["status"] == "wish"


def test_dou_archive_and_letterboxd_scores_do_not_mix_with_public_average():
    result = parse({"records": [{"title": "Toy Story", "subjectId": "1291575", "stars": 4,
                                 "rating": 8, "markedAt": "2026-01-01", "status": "collect"},
                                {"title": "Casablanca", "subject": {"rating": {"average": 9.2}}},
                                {"title": "Alien", "Rating10": 9}]})
    assert not result["errors"]
    assert [r["rating"] for r in result["rows"]] == [4, None, 4.5]
    assert result["rows"][0]["douban_id"] == "1291575"
    assert parse([{"title": "A", "rating": 4}], "10")["rows"][0]["rating"] == 2
    assert parse([{"title": "A", "rating": 8}])["errors"]


@pytest.mark.parametrize("value", [True, -1, 6, "broken"])
def test_invalid_ratings_are_reported_per_record(value):
    result = parse([{"title": "Bad", "rating": value}, {"title": "Good", "rating": 3}])
    assert len(result["errors"]) == 1 and result["errors"][0]["row"] == 1
    assert result["rows"][0]["title"] == "Good"


@pytest.mark.parametrize("content", ['[{"title":"A","rating":Infinity}]',
    '[{"title":"A","rating":NaN}]','[{"title":"A","title":"B"}]'])
def test_nonstandard_or_ambiguous_json_file_is_rejected(content):
    with pytest.raises(ValueError):
        parse_diary("diary.json", content)


def test_nested_grouped_exports_dedup_and_validation():
    result = parse({"data": {"collect": [{"subject": {"id": "12", "title": "A", "year": "1990"},
                                         "rating": {"value": 5}, "date": "2026-02-02"},
                                        {"title": "A", "douban_id": "12", "rating": 1, "date": "2026-01-01"}],
                             "wish": [{"title": "B"}], "do": [{"title": "C"}]}})
    assert result["duplicates"] == 1
    assert result["rows"][0]["rating"] == 5
    assert {r["status"] for r in result["rows"]} == {"watched", "wish", "watching"}
    bad = parse([{"title": "A", "date": "2026-02-30"}, {"title": "B", "status": "unknown"},
                 {"title": "C", "douban_id": "2", "url": "https://movie.douban.com/subject/3/"},
                 {"rating": 4}])
    assert len(bad["errors"]) == 4


@pytest.mark.parametrize("filename,content", [("a.txt", "x"), ("a.json", "["), ("a.csv", ""),
                                               ("a.json", '{"email":"x"}'), ("a.json", "[]")])
def test_invalid_files_fail_with_readable_error(filename, content):
    with pytest.raises(ValueError):
        parse_diary(filename, content)


def test_batch_limit_and_duplicate_headers():
    with pytest.raises(ValueError, match="10000"):
        parse([{"title": "A"}] * (MAX_RECORDS + 1))
    with pytest.raises(ValueError, match="重名"):
        parse_diary("a.csv", "title,title\nA,B")


def test_matching_never_guesses_remakes_or_conflicting_years():
    def film(i, title, year, original=None):
        return {"id": i, "title": title, "english_title": title, "original_title": original or title,
                "year": str(year), "rating_count": 10}
    films = [film(1, "Sabrina", 1954), film(2, "Sabrina", 1995),
             film(3, "肖申克的救赎", 1994, "Shawshank Redemption, The (1994)")]
    matcher = FilmMatcher(films)
    row = {"title": "Sabrina", "original_title": "", "year": None, "douban_id": None}
    assert matcher.match(row)[0] is None
    assert len(matcher.match(row)[2]) == 2
    assert matcher.match({**row, "year": 1954})[0] == 1
    assert matcher.match({**row, "year": 2000})[0] is None
    assert matcher.match({**row, "title": "The Shawshank Redemption", "year": 1994})[0] == 3
