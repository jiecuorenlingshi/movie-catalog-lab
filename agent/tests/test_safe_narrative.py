from pathlib import Path

from agent.core.safe_narrative import deterministic_narrative
import agent.web


def test_similar_narrative_uses_only_similarity_semantics():
    result = {
        "status": "ok",
        "action": "similar",
        "filters": {"year_from": 2000, "limit": 3},
        "seed": {"title": "Seed (1990)"},
        "items": [
            {"title": "A (2001)", "similarity": 0.4, "common_users": 20},
            {"title": "B (2002)", "similarity": 0.3, "common_users": 15},
        ],
    }
    text = deterministic_narrative(result)
    assert "已保存的影片相似度" in text
    assert "共同评分人数" in text
    assert "个人评分" in text and "排序原因" in text
    assert "更容易入口" not in text
    assert "放松" not in text
    assert "剧情片内里" not in text


def test_empty_narrative_keeps_filters_and_does_not_claim_limit_can_help():
    result = {
        "status": "empty",
        "action": "similar",
        "filters": {"year_from": 2000, "limit": 3},
        "seed": {"title": "Seed (1990)"},
        "items": [],
    }
    text = deterministic_narrative(result)
    assert "不早于 2000 年" in text
    assert "条件不变" in text
    assert "候选数为 0" in text
    assert "仅减少返回数量不会产生新的候选" in text


def test_browser_never_receives_or_renders_raw_reasoning_text():
    web_source = Path(agent.web.__file__).read_text(encoding="utf-8")
    chat_source = (Path(agent.web.__file__).parent / "static" / "chat.js").read_text(encoding="utf-8")
    assert '"on_thinking": self.send_thinking' not in web_source
    assert "preview.thinking(event.text)" not in chat_source
    assert "模型返回的思考文本" not in chat_source


def test_recommendation_styles_are_distinct_and_fact_bounded():
    result = {
        "status": "ok",
        "action": "recommend",
        "filters": {"genre": "科幻", "exclude_genre": "动画", "limit": 2},
        "items": [
            {"title": "A (1990)", "year": 1990, "genres": ["科幻", "战争"]},
            {"title": "B (1995)", "year": 1995, "genres": ["科幻"]},
        ],
    }
    objective = deterministic_narrative(result, "objective")
    playful = deterministic_narrative(result, "playful")
    assert "筛选条件：" in objective
    assert "我先不替你拍板" in playful
    assert all(
        phrase not in playful
        for phrase in ("筛选暗号", "数据必须站直", "片库翻了翻评分表")
    )
    for text in (objective, playful):
        assert "科幻" in text and "动画" in text
        assert "1990 年" in text and "1995 年" in text
        assert all(word not in text for word in ("冷峻", "奇诡", "轻松", "治愈"))


def test_unknown_reply_style_is_rejected():
    result = {"status": "empty", "action": "recommend", "filters": {}, "items": []}
    import pytest
    with pytest.raises(ValueError, match="回复风格"):
        deterministic_narrative(result, "invented")
