import json

import pytest

from agent.core.conversation import ConversationAgent, parse_intent
from agent.providers.openai_compatible import Completion, ProviderError


class ProviderDouble:
    def __init__(self, *intents):
        self.intents = iter(intents)
        self.requests = []

    def complete(self, messages, **_):
        self.requests.append(messages)
        output = next(self.intents)
        if isinstance(output, Exception):
            raise output
        content = output if isinstance(output, str) else json.dumps(output)
        return Completion(content, None, None, 0.1)


class CatalogueDouble:
    def __init__(self):
        self.calls = []

    def history(self, user_id, **filters):
        self.calls.append(("history", user_id, filters))
        return [{"id": 1, "title": "History title", "rating": 4}]

    def recommend(self, user_id, **filters):
        self.calls.append(("recommend", user_id, filters))
        if filters.get("year_from", 0) > 2000:
            return []
        return [{"id": number, "title": title, "predicted_rating": 4.2,
                 "explanation": {"baseline": 3.7, "fallback": True, "top_contributions": []}}
                for number, title in [(1, "First film"), (2, "Second film")]]

    def search_movies(self, _query):
        return [{"id": 6, "title": "Title (1990)"}, {"id": 7, "title": "Title (1998)"}]

    def similar(self, movie_id, **filters):
        self.calls.append(("similar", movie_id, filters))
        return [{"id": 3, "title": "Related title", "similarity": 0.42, "common_users": 12}]


def test_inherit_only_explicit_followup_and_reset_between_tasks():
    provider = ProviderDouble(
        {"action": "recommend", "genre": "科幻", "limit": 5},
        {"action": "recommend", "continue_task": True, "genre": "喜剧", "exclude_genre": "动画"},
        {"action": "recommend", "continue_task": True, "remove_filters": ["exclude_genre"]},
        {"action": "history", "min_rating": 4},
    )
    catalogue = CatalogueDouble()
    agent = ConversationAgent(provider, catalogue, 12)
    for question in ("推荐科幻", "改喜剧，排除动画", "允许动画", "查历史"):
        agent.run_turn(question)
    assert catalogue.calls == [
        ("recommend", 12, {"genre": "科幻", "limit": 5}),
        ("recommend", 12, {"genre": "喜剧", "limit": 5, "exclude_genre": "动画"}),
        ("recommend", 12, {"genre": "喜剧", "limit": 5}),
        ("history", 12, {"min_rating": 4}),
    ]
    shared = json.loads(provider.requests[1][-1]["content"])
    assert "First film" not in json.dumps(shared) and "user_id" not in shared["context"]


def test_explanation_and_similarity_resolve_same_position():
    provider = ProviderDouble(
        {"action": "recommend"},
        "《Second film》排在第二，模型用基线作出了这个预测。",
        {"action": "similar", "rank": 2},
        "这几部和《Second film》在评分上比较接近。",
    )
    catalogue = CatalogueDouble()
    agent = ConversationAgent(provider, catalogue, 1)
    agent.run_turn("推荐")
    assert "Second film" in agent.respond("为什么推荐第二部")
    response = agent.respond("第二部的相似电影")
    assert "Second film" in response and "0.420" in response and "12 人" in response
    assert catalogue.calls[-1] == ("similar", 2, {})


def test_local_explanation_reference_sends_evidence_to_model():
    wording = "《Second film》的预测是 4.20 分。模型缺少可用的邻居评分，因此用了基线预测。"
    provider = ProviderDouble({"action": "recommend"}, wording)
    catalogue = CatalogueDouble()
    agent = ConversationAgent(provider, catalogue, 1)
    agent.run_turn("推荐")
    response = agent.respond("第二部为什么推荐？")
    assert response == wording
    assert len(provider.requests) == 2
    payload = json.loads(provider.requests[1][-1]["content"])
    assert payload["utterance"] == "第二部为什么推荐？"
    assert payload["result"]["item"] == {
        "title": "Second film",
        "predicted_rating": 4.2,
            "explanation": {"baseline": 3.7, "fallback": True, "top_contributions": [],
                            "content_contributions": []},
    }
    assert catalogue.calls == [("recommend", 1, {})]


def test_integer_valued_float_rating_is_normalized():
    intent = parse_intent(json.dumps({"action": "history", "min_rating": 4.0}))
    assert intent["min_rating"] == 4
    assert type(intent["min_rating"]) is int


def test_explain_ignores_redundant_continue_task_flag():
    intent = parse_intent(json.dumps({"action": "explain", "rank": 2, "continue_task": True}))
    assert intent["action"] == "explain"
    assert intent["rank"] == 2


def test_chat_is_a_natural_reply_and_preserves_task_state():
    provider = ProviderDouble(
        {"action": "recommend"},
        {"action": "chat", "reply": "当然可以，我们也可以聊聊电影。"},
        {"action": "chat", "reply": "我还记得刚才的聊天。"},
    )
    catalogue = CatalogueDouble()
    agent = ConversationAgent(provider, catalogue, 1)
    agent.run_turn("推荐")
    previous_items = list(agent.state.last_items)
    assert "当然可以" in agent.respond("你怎么看人们对电影的不同理解？")
    assert agent.state.action == "recommend"
    assert agent.state.last_items == previous_items
    payload = json.loads(provider.requests[1][-1]["content"])
    assert payload["context"]["recent_chat"] == []
    assert "我还记得" in agent.respond("你还记得刚才的聊天吗")
    next_payload = json.loads(provider.requests[2][-1]["content"])
    assert next_payload["context"]["recent_chat"][0]["user"] == "你怎么看人们对电影的不同理解？"


def test_chat_requires_reply_text():
    with pytest.raises(ValueError):
        parse_intent(json.dumps({"action": "chat", "reply": ""}))


def test_ambiguity_requires_confirmed_selection():
    catalogue = CatalogueDouble()
    wording = "我找到了两个版本。你想以哪一部为参考？选个编号就行。"
    provider = ProviderDouble(
        {"action": "similar", "movie_query": "Title", "limit": 1},
        wording,
        ProviderError("服务不可用"),
    )
    agent = ConversationAgent(provider, catalogue, 1)
    response = agent.respond("找相似影片")
    assert response.splitlines() == [
        wording, "", "1. Title (1990)（ID 6）", "2. Title (1998)（ID 7）",
    ]
    payload = json.loads(provider.requests[1][-1]["content"])
    assert payload["result"]["items"] == [
        {"rank": 1, "title": "Title (1990)"}, {"rank": 2, "title": "Title (1998)"},
    ]
    assert not catalogue.calls
    assert "Related title" in agent.respond("/pick 2")
    assert catalogue.calls == [("similar", 7, {"limit": 1})]


def test_invented_title_in_recommendation_intro_keeps_verified_list():
    provider = ProviderDouble({"action": "recommend"}, "给你推荐《片库没有的电影》。")
    agent = ConversationAgent(provider, CatalogueDouble(), 1)
    response = agent.respond("推荐")
    assert "片库没有的电影" not in response
    assert "1. First film（ID 1）" in response
    assert "2. Second film（ID 2）" in response


def test_web_recommendation_uses_grounded_style_and_applies_short_exclusion():
    first = "### 🎬 换个心情\n- 可以从 **《First film》** 开始。"
    second = "### 🌿 今晚看点轻松的\n1. 先试试《First film》。"
    provider = ProviderDouble({"action": "recommend"}, first, second + "\n\n系统采用了情感基线。")
    catalogue = CatalogueDouble()
    agent = ConversationAgent(provider, catalogue, 1)

    initial = agent.answer_turn("我心情不好，推荐一些电影", show_tool_metrics=True)
    followup = agent.answer_turn("不要惊悚的", show_tool_metrics=True)

    assert "包含类型“喜剧”" in initial.narrative
    assert "排除类型“惊悚”" in followup.narrative
    assert "轻松" not in initial.narrative and "轻松" not in followup.narrative
    assert catalogue.calls == [
        ("recommend", 1, {"genre": "喜剧"}),
        ("recommend", 1, {"genre": "喜剧", "exclude_genre": "惊悚"}),
    ]
    assert len(provider.requests) == 1
    assert agent.state.task_request == "我心情不好，推荐一些电影"
    assert agent.state.recent_turns[0]["assistant"] == initial.narrative


def test_explicit_recommendation_uses_deterministic_grounded_summary():
    catalogue = CatalogueDouble()
    films = [{"id": i, "title": f"Film {i}", "year": 1990 + i, "genres": ["科幻"]} for i in range(1, 6)]
    def recommend(user_id, **filters):
        catalogue.calls.append((user_id, filters))
        return films
    catalogue.recommend = recommend
    provider = ProviderDouble("想从九十年代的科幻片入手，可以先试《Film 5》。")
    agent = ConversationAgent(provider, catalogue, 1)

    turn = agent.answer_turn("推荐5部科幻电影", show_tool_metrics=True)

    assert catalogue.calls == [(1, {"genre": "科幻", "limit": 5})]
    assert not provider.requests
    assert "找到 5 部未评分电影" in turn.narrative
    assert "1991 年" in turn.narrative and "科幻" in turn.narrative


def test_invalid_routing_can_recover_with_a_contextual_reply():
    provider = ProviderDouble("invalid", "still invalid", "你说的是上一份片单里的哪一部？")
    agent = ConversationAgent(provider, CatalogueDouble(), 1)
    reply = agent.answer_turn("那一部呢？", show_tool_metrics=True)
    assert reply.result["message"] == "你说的是上一份片单里的哪一部？"
    assert len(agent.state.recent_turns) == 1


def test_qwen_recommendation_is_grounded_and_title_selection_still_works():
    provider = ProviderDouble("想从喜剧看起，可以试试第 8 部《Second film》。")
    provider.ollama_qwen = True
    agent = ConversationAgent(provider, CatalogueDouble(), 1)
    reply = agent.answer_turn("我心情不好，推荐一些电影", show_tool_metrics=True)
    assert "第 2 部" in reply.narrative and "第 8 部" not in reply.narrative
    choice = agent.answer_turn("找和 Star Trek 相似的电影", show_tool_metrics=True)
    assert choice.result["status"] == "ambiguous" and "2 部" in choice.narrative
    assert not provider.requests


@pytest.mark.parametrize("question", ["查我的 4 星以上科幻片", "查一下我的4星以上科幻片", "帮我查看我评过的至少四星科幻片"])
def test_explicit_rating_history_does_not_depend_on_model_routing(question):
    catalogue = CatalogueDouble()
    provider = ProviderDouble("这是你打过四星及以上的科幻片。")
    agent = ConversationAgent(provider, catalogue, 1)

    turn = agent.answer_turn(question, show_tool_metrics=True)

    assert catalogue.calls == [("history", 1, {"min_rating": 4, "genre": "科幻"})]
    assert turn.result["items"][0]["rating"] == 4
    assert len(provider.requests) == 1
    assert "历史评分已经查完" in provider.requests[0][0]["content"]


def test_empty_does_not_relax_conditions_or_leave_old_refs():
    catalogue = CatalogueDouble()
    agent = ConversationAgent(ProviderDouble({"action": "recommend"},
                                            {"action": "recommend", "continue_task": True, "year_from": 2101},
                                            ProviderError("服务不可用")), catalogue, 1)
    agent.run_turn("推荐")
    assert "没有可推荐" in agent.respond("2100 年之后")
    assert catalogue.calls[-1] == ("recommend", 1, {"year_from": 2101})
    assert len(catalogue.calls) == 2
    assert "请先获取" in agent.respond("第一部为什么推荐")


def test_year_after_is_exclusive_and_does_not_require_model():
    catalogue = CatalogueDouble()
    agent = ConversationAgent(ProviderDouble(), catalogue, 1)
    result = agent.run_turn("推荐5部上映于2100年之后的科幻电影")
    assert result["status"] == "empty"
    assert catalogue.calls == [("recommend", 1, {"genre": "科幻", "limit": 5, "year_from": 2101})]


@pytest.mark.parametrize("question", [
    "我可以和你闲聊吗", "你能做什么？", "我心情不太好", "好的", "谢谢",
])
def test_common_chat_reply_is_generated_by_model(question):
    provider = ProviderDouble({"action": "chat", "reply": "这轮是模型结合你的话生成的自然回复。"})
    agent = ConversationAgent(provider, CatalogueDouble(), 1)
    response = agent.respond(question)
    assert "暂时无法完成" not in response
    assert "这轮是模型结合你的话生成的自然回复" in response
    assert len(provider.requests) == 1
    system_prompt = provider.requests[0][0]["content"]
    assert "避免重复介绍功能" in system_prompt
    if question == "谢谢":
        assert "不超过 20 个汉字" in system_prompt


def test_thanks_uses_a_brief_model_reply_instead_of_a_fixed_invitation():
    provider = ProviderDouble({"action": "chat", "reply": "不客气，能帮上忙就好。"})
    agent = ConversationAgent(provider, CatalogueDouble(), 1)
    assert agent.respond("谢谢") == "不客气，能帮上忙就好。"
    assert len(provider.requests) == 1


def test_malformed_model_json_is_retried_once():
    class MalformedThenValidProvider:
        def __init__(self):
            self.requests = []

        def complete(self, messages, **_):
            self.requests.append(messages)
            content = "not json" if len(self.requests) == 1 else json.dumps({
                "action": "chat", "reply": "我们可以聊电影，也可以聊别的话题。"
            }, ensure_ascii=False)
            return Completion(content, None, None, 0.1)

    provider = MalformedThenValidProvider()
    agent = ConversationAgent(provider, CatalogueDouble(), 1)
    assert "可以聊电影" in agent.respond("你怎么看人生中的遗憾？")
    assert len(provider.requests) == 2


@pytest.mark.parametrize("payload", [
    {"action": "history", "user_id": 2}, {"action": "history", "limit": True},
    {"action": "recommend", "min_rating": 4}, {"action": "explain", "rank": 1.5},
    {"action": ["history"]}, {"action": "history", "sort": "title"},
])
def test_invalid_intent_is_rejected(payload):
    with pytest.raises(ValueError):
        parse_intent(json.dumps(payload))


def test_provider_failure_keeps_existing_filters():
    class Unavailable:
        def complete(self, *args, **kwargs):
            raise ProviderError("服务不可用")

    catalogue = CatalogueDouble()
    agent = ConversationAgent(Unavailable(), catalogue, 3)
    agent.state.filters = {"limit": 3}
    assert "服务不可用" in agent.respond("推荐")
    assert not catalogue.calls and agent.state.filters == {"limit": 3}


def test_accepting_movie_offer_runs_tool_and_preserves_original_request():
    offer = "要不要我帮你找几部轻松温暖的电影，陪你缓一缓？"
    mood = "我现在心情不太好"
    model = ProviderDouble({"action": "chat", "reply": offer}, "这两部都可以试试。", "已排除惊悚。", "第二部采用基线预测。")
    catalogue = CatalogueDouble()
    agent = ConversationAgent(model, catalogue, 1)
    agent.answer_turn(mood)
    accepted = agent.answer_turn("好的", show_tool_metrics=True)
    assert accepted.result["items"] and accepted.result["action"] == "recommend"
    assert mood in agent.state.task_request and offer in agent.state.task_request
    agent.answer_turn("不要惊悚的", show_tool_metrics=True)
    explanation = agent.answer_turn("第二部为什么推荐？", show_tool_metrics=True)
    assert catalogue.calls == [("recommend", 1, {"genre": "喜剧"}),
                               ("recommend", 1, {"genre": "喜剧", "exclude_genre": "惊悚"})]
    assert explanation.result["item"]["id"] == 2


def test_accepting_conversation_offer_can_continue_chat():
    offer = "愿意说说今天发生了什么吗？"
    model = ProviderDouble({"action": "chat", "reply": offer}, {"action": "chat", "reply": "我听着呢。"})
    catalogue = CatalogueDouble()
    agent = ConversationAgent(model, catalogue, 1)
    agent.answer_turn("我现在心情不太好")
    assert agent.answer_turn("好呀").result["message"] == "我听着呢。"
    assert not catalogue.calls


def test_assent_to_two_offered_choices_asks_which_one():
    model = ProviderDouble({"action": "chat", "reply": "我可以推荐几部电影，或者我们随便聊聊？"})
    catalogue = CatalogueDouble()
    agent = ConversationAgent(model, catalogue, 1)
    agent.answer_turn("我现在心情不太好")
    result = agent.answer_turn("好的").result
    assert "电影推荐，还是先聊聊" in result["message"] and not catalogue.calls


def test_offline_catalogue_without_cloud_keys():
    bot = ConversationAgent(None, CatalogueDouble(), 1)
    assert bot.answer_turn("推荐两部电影").result["action"] == "recommend"
    assert bot.answer_turn("查看我的评分历史").result["items"][0]["rating"] == 4
    assert "本地片库" in bot.answer_turn("你好").result["message"]
