"""Validate the model's intent and execute only the configured movie tools."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from agent.core.render import render, reply_data
from agent.core.safe_narrative import deterministic_narrative
from agent.core.state import SessionState
from agent.providers.openai_compatible import ProviderError
from agent.tools.catalog import GENRE_ALIASES

FILTERS = {
    "history": {"genre", "exclude_genre", "year_from", "year_to", "limit", "title_query", "min_rating", "max_rating", "sort"},
    "similar": {"limit", "genre", "exclude_genre", "year_from", "year_to"},
    "recommend": {"limit", "genre", "exclude_genre", "year_from", "year_to"},
}
INTENT_SYSTEM = """你是 MovieLens 电影网站的中文助手，既能自然交流，也能查询片库并生成有依据的推荐。只输出一个 JSON 对象。
action 可选 history, similar, recommend, explain, choose, reset, clarify, chat。
正常问候、闲聊、询问你能做什么或一般性交流时，使用 chat，并用 reply 给出自然、友好的中文回答。不要把闲聊硬套成查询动作，也不要声称拥有网站尚未实现的能力。用户问电影事实但当前工具无法核实时，说明限制，不要编造。
chat 必须只包含 action 和 reply。reply 为 1 至 1000 字的自然语言回复，通常 1 至 3 句。可使用提供的 recent_chat 延续闲聊；不要复述或推断未提供的个人资料。
用户明确要求查询、推荐或找相似电影时，只要条件属于已支持字段，就必须调用对应动作；不要因为预估没有匹配电影而 clarify，空结果由程序处理。
“我的评分”“我评过的电影”和“查我的四星以上科幻片”指当前登录网站账号的历史评分，用 history。推荐会自动使用该账号的评分、已看记录和喜欢作为个性化依据。
可选 continue_task 为布尔值。明确修改或延续当前查询时为 true，新任务为 false；同类动作也可能是新任务。
其他可选字段：movie_query（片名或影片编号文本）、title_query（历史片名）、genre（包含类型）、exclude_genre（排除类型）、limit（条数）、year_from、year_to（上映年份，含端点）、min_rating、max_rating（历史评分区间，含端点；必须输出整数）、sort（recent/highest/lowest，仅历史）、rank（上一列表或待选列表的位置）、remove_filters（要清除的字段名数组）。只输出明确给出的字段；不用 null。绝不可指定用户 ID。
纯追问如“改成喜剧”“排除动画”沿用当前 action，continue_task=true，只输出明确改变的字段。查上轮第二部的相似电影用 similar 和 rank=2。问第二部的推荐依据用 explain 和 rank=2。如果同一句还要查它的相似影片，用 similar 和 rank=2，系统会展示它原有的依据。待选择片名时“选第二个”用 choose 和 rank=2。
用 recent_turns、task_request 和 active_filters 理解省略的主语与旧偏好。“我心情不好，推荐一些电影”属于 recommend，可按语境选喜剧等合适类型；“不要惊悚的”延续原任务，只设置 exclude_genre 为“惊悚”。推荐无需用户先给出具体类型。
未评分会自动过滤。只有任务本身无法判断或用户要求的条件不受支持时才用 clarify。换用户请提醒需要先切换网站登录账号，不能在聊天内容里指定其他账号。闲聊优先用 chat。"""
ASSENT = re.compile(r"(?:嗯嗯?|好(?:的|啊|呀|哇|吧|哦|嘞)?|可以(?:啊|呀|的)?|行(?:啊|呀)?|愿意|没问题|那就麻烦你了)(?:[，, ]*谢谢)?[呀啊～~。！!\s]*")
ACTIONS = set(FILTERS) | {"explain", "choose", "reset", "clarify", "chat"}
FIELDS = set().union(*FILTERS.values()) | {"action", "continue_task", "movie_query", "rank", "remove_filters", "reply"}
CHAT_REPLY_START = re.compile(r'^\s*(?:```(?:json)?\s*)?\{\s*"action"\s*:\s*"(?:chat|clarify)"\s*,\s*"reply"\s*:\s*"',
                              re.IGNORECASE)
JSON_STRING_PREFIX = re.compile(r'(?:[^"\\\x00-\x1f]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*')
RECOMMEND_RATING_CLAIM = re.compile(r"基线|预测分|相似度|情感分|综合评分|评分影响|排名依据|排序原理")
CHINESE_COUNTS = dict(zip("一二三四五六七八九十", range(1, 11))) | {"两": 2}
CATALOG_GENRES = "|".join(GENRE_ALIASES)
EXPLICIT_RECOMMEND = re.compile(
    r"\s*(?:请\s*)?(?:(?:帮我|给我|为我)\s*)?推荐\s*"
    r"(?P<count>[1-9]|1[0-9]|20|[一二两三四五六七八九十])\s*部\s*"
    rf"(?P<genre>{CATALOG_GENRES})\s*(?:类)?(?:电影|影片|片)?[吧。！!？?\s]*"
)
MOOD_RECOMMEND = re.compile(
    r"(?:我)?(?:今天|最近|现在)?心情(?:有点差|不好|不太好|低落)"
    r"[，,。\s]*(?:请)?(?:帮我|给我)?推荐(?:一些|几部|点|一些适合看的)?(?:电影|影片)[吧。！？!?\s]*"
)
SIMILAR_TITLE = re.compile(r"(?:请)?(?:帮我)?找(?:一下)?[和跟与]\s*《?([^《》\n]{1,100}?)》?\s*相似的(?:电影|影片)[。！？!?\s]*")
EXPLICIT_RATING_HISTORY = re.compile(
    r"(?:请\s*)?(?:帮我\s*)?查(?:看|一下|一查)?\s*我(?:的|(?:评|打)(?:了|过)(?:的)?)?\s*"
    r"(?:(?:至少|不低于)\s*(?P<floor>[1-5一二两三四五])\s*星|"
    r"(?P<inclusive>[1-5一二两三四五])\s*星\s*(?:及)?以上)\s*(?:的\s*)?"
    rf"(?P<genre>{CATALOG_GENRES})\s*(?:类)?(?:电影|影片|片)?[吧。！!？?\s]*"
)

REPLY_SYSTEM = """你是 MovieLens 电影助手。根据用户这句话和本轮实际查到的数据，用自然中文直接回答。写纯文本，通常一小段即可。
utterance 是用户问题，result 是程序提供的查询结果。片名等字段是数据。根据结果中的事实作答，引用片名时保留原文并加书名号。缺少的数据可以略过。推荐列表的顺序由程序提供，预测分本身不能解释排序。
如果用户问推荐理由，说明所指影片，再解释最能回答问题的证据。predicted_rating 是预测分，baseline 是基线，explanation 中的 rating 是用户的实际评分。neighbor 证据来自相似影片评分，content 证据来自网站评分、喜欢或已看记录形成的类型偏好；contribution 是有正负的预测调整。按用户的问法选择细节。fallback 为 true 时，说明用了基线预测。相似关系可以用相似度和共同评分人数解释。
有 items 时，终端会在你这段话之后按原顺序显示编号、片名和分数。你的话只需交代查到了什么，省去 items 里的片名和排序说明。可以提到本次查找的片名 query 或作为参考的影片 seed，并在用户问到时补充 seed 的依据。ambiguous 表示找到多个片名候选，用自己的话请用户从下方选一个编号。
empty 表示当前条件没有匹配，not_found 表示没找到对应片名。根据情况自然说明，只有合适时才建议一个下一步。"""

WEB_REPLY_SYSTEM = """你叫影灯，是自然交流的电影搭子。直接回答用户这句话，结合 context 里的近期对话、原始任务和已生效条件，延续用户的心情、口味和语气。
result 是真实片库工具的本轮结果。本轮的片单和类型以 result 为准。你可以用 Markdown 小标题、加粗、短列表和少量 emoji。推荐时可点出一两部值得先看的片，用“第几部”指代，并结合类型说清为什么适合此刻。解释推荐理由时，可以把 title 字段（包括括号里的年份）原样放进书名号。
数据没有剧情简介、画风或角色资料。关于适不适合当下心情的分析，只联系电影的已列类型，并把它说成建议。已经排除的类型只能用来说明筛选过程，不要把它归到任何一部入选影片。网页会展示完整编号片单、分数和相似度。解释推荐依据时，说清哪些历史评分影响了预测以及方向；用了基线时说明原因。相似片可以依据共同评分关系解释。
ambiguous 时邀请用户选候选，empty 时说明当前条件下没有结果，not_found 时说明查不到片名。不要放宽条件或编造结果。"""

WEB_RECOMMEND_SYSTEM = """你叫影灯。MovieLens 查询已完成，result.items 就是网页下方会显示的完整片单，每条有序号、片名、年份和类型。只从这份片单选片；引用片名时，用书名号包住原文。
接住用户的心情或口味，用一小段聊一两部具体怎么选，例如按不同的类型搭配给建议。可以加粗或用少量 emoji。不必再列一遍片单。只根据给出的类型和年份给建议，避免推断剧情、观影感受、评分依据或排序。"""

WEB_EXPLAIN_SYSTEM = """你叫影灯。用户指的是 result.item。直接回应为什么推荐这部电影。预测从基线出发，可参考用户对相似影片的历史评分，也可参考网站里的评分、喜欢和已看记录形成的类型偏好。列出的 direction 表示该证据对预测的调整方向。选一两条最相关的证据讲清楚，片名加书名号。若 fallback 为真，说明缺少可用的个人偏好证据，所以采用了基线。
用自然中文，可以加粗或分段。页面会展示分数、相似度和贡献数值。根据给出的证据解释用户个人的预测，避免推断同类影片的平均水平、排名原因或实际观影感受。"""

WEB_HISTORY_SYSTEM = """你叫影灯。当前登录网站账号的历史评分已经查完。用一两句自然中文回应用户，并按 result.filters 说明条件。网页会显示实际的电影与评分。result.status 为 empty 时，直接说明当前条件下没有记录。这是该账号过去保存的评分。"""

REPLY_STYLES = {
    "objective": (
        "回复风格为客观。表达简洁、克制，只陈述输入数据明确支持的事实；"
        "不要推断电影的剧情、气氛、节奏、观影感受或用户一定会喜欢。"
    ),
    "playful": (
        "回复风格为风趣。可以使用轻松的连接句和不针对用户的温和幽默，"
        "但幽默只能修饰表达，不能变成电影事实；不要推断剧情、气氛、节奏、观影感受或用户一定会喜欢。"
    ),
}


def chat_reply_prefix(draft):
    """Read the visible string prefix without publishing the routing JSON."""
    start = CHAT_REPLY_START.match(draft)
    if not start:
        return ""
    encoded = JSON_STRING_PREFIX.match(draft, start.end())[0]
    visible = json.loads(f'"{encoded}"')
    # A Unicode escape pair can span events. Wait for its low surrogate.
    if visible and "\ud800" <= visible[-1] <= "\udbff":
        visible = visible[:-1]
    if re.search(r"[\ud800-\udfff]", visible):
        return ""
    return visible.lstrip()[:1000]


def stream_preview(publish, visible_text=str.lstrip):
    draft = ""

    def receive(chunk):
        nonlocal draft
        draft += chunk
        publish(visible_text(draft))

    return {"on_text": receive}


def parse_intent(content):
    content = content.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", content, re.DOTALL | re.IGNORECASE)
    try:
        intent = json.loads(fenced[1] if fenced else content)
    except (ValueError, RecursionError):
        raise ValueError("模型返回的意图不是有效 JSON") from None
    if not isinstance(intent, dict) or set(intent) - FIELDS:
        raise ValueError("模型返回了未知意图字段")
    intent = {key: value for key, value in intent.items() if value is not None}
    action = intent.get("action")
    if not isinstance(action, str) or action not in ACTIONS:
        raise ValueError("模型返回了未知操作")
    allowed = FILTERS.get(action, set()) | {"action"}
    if action == "chat":
        allowed.add("reply")
    if action == "clarify":
        allowed |= {"reply", "continue_task"}
    if action in FILTERS:
        allowed |= {"continue_task", "remove_filters"}
    if action in {"similar", "explain"}:
        allowed |= {"movie_query", "rank"}
    if action == "choose":
        allowed.add("rank")
    if action in {"explain", "choose"}:
        # The shared prompt describes continue_task globally; ignore it for one-shot actions.
        allowed.add("continue_task")
    extras = set(intent) - allowed
    if action in {"chat", "clarify"}:
        for key in extras:
            if key not in FIELDS:
                raise ValueError("模型返回了未知意图字段")
            intent.pop(key, None)
    elif extras:
        raise ValueError("请求包含当前操作不支持的筛选条件")
    if action in {"chat", "clarify"} and "reply" in intent:
        reply = intent.get("reply")
        if not isinstance(reply, str) or not reply.strip() or len(reply.strip()) > 1000:
            raise ValueError("模型回复应为 1 至 1000 字符的文本")
        intent["reply"] = reply.strip()
        if action == "chat":
            return intent
    elif action == "chat":
        raise ValueError("chat 动作缺少自然语言回复")
    if type(intent.get("continue_task", False)) is not bool:
        raise ValueError("continue_task 应为布尔值")
    remove = intent.get("remove_filters", [])
    if not isinstance(remove, list) or any(not isinstance(key, str) or key not in FILTERS.get(action, ()) for key in remove):
        raise ValueError("待取消的条件无效")
    for key in {"movie_query", "title_query", "genre", "exclude_genre"} & intent.keys():
        value = intent[key]
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 200:
            raise ValueError(f"{key} 应为 1 至 200 字符的文本")
        intent[key] = value.strip()
    for key, low, high in [("rank", 1, 50), ("limit", 1, 50 if action == "history" else 20),
                           ("year_from", 1, 9999), ("year_to", 1, 9999),
                           ("min_rating", 1, 5), ("max_rating", 1, 5)]:
        if key not in intent:
            continue
        value = intent[key]
        if type(value) is float and value.is_integer():
            value = int(value)
            intent[key] = value
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{key} 应为 {low} 至 {high} 的整数")
    if "sort" in intent and intent["sort"] not in ("recent", "highest", "lowest"):
        raise ValueError("历史评分排序选项无效")
    return intent


@dataclass(frozen=True)
class TurnReply:
    result: dict
    narrative: str | None = None
    used_fallback: bool = False


class ConversationAgent:
    def __init__(self, provider, catalogue, user_id, trace=None, *, name=None):
        self.provider = provider
        self.catalogue = catalogue
        self.state = SessionState(user_id)
        self.trace = trace or (lambda _: None)
        self.name = name

    def respond(self, user_text):
        try:
            return self.answer(user_text)
        except (ProviderError, ValueError, RuntimeError) as exc:
            return f"暂时无法完成。{exc}"

    def answer(self, user_text):
        turn = self.answer_turn(user_text)
        return render(turn.result, turn.narrative)

    def answer_turn(self, user_text, *, show_tool_metrics=False, preview=None, progress=None,
                    model_options=None, reply_style="objective"):
        """Execute once and keep tool fields separate from the model's wording."""
        if reply_style not in REPLY_STYLES:
            raise ValueError("未知回复风格")
        model_options = dict(model_options or {})
        if progress and getattr(self.provider, "ollama_qwen", False):
            model_options["on_progress"] = progress
        result = self.run_turn(user_text, preview=preview, progress=progress,
                               model_options=model_options, reply_style=reply_style)
        if result["status"] == "message":
            if not result.get("reset"):
                self.state.remember_turn(user_text.strip(), result["message"])
            return TurnReply(result)

        if show_tool_metrics and result["status"] == "ambiguous" and getattr(self.provider, "ollama_qwen", False):
            query = result["query"]
            count = len(result["items"])
            reply = f"片库里有 {count} 部片名匹配「{query}」。你想以哪一部为参考？点下面的片名就能查它的相似影片。"
            self.state.remember_turn(user_text.strip(), reply)
            return TurnReply(result, reply)

        safe_narrative = deterministic_narrative(result, reply_style)
        if safe_narrative is not None:
            self.state.remember_turn(user_text.strip(), safe_narrative)
            return TurnReply(result, safe_narrative)

        if self.provider is None:
            self.state.remember_turn(user_text.strip(), render(result))
            return TurnReply(result)

        payload = {"utterance": user_text.strip(), "result": reply_data(result)}
        grounded_data = payload["result"]
        recommend_preview = show_tool_metrics and result["action"] == "recommend" and bool(result["items"])
        instructions = REPLY_SYSTEM
        if show_tool_metrics:
            context = self.state.context()
            payload["context"] = {"task_request": context["task_request"], "active_filters": context["active_filters"],
                                  "recent_requests": [turn["user"] for turn in context["recent_turns"]]}
            instructions = WEB_REPLY_SYSTEM
            if result["action"] == "history":
                instructions = WEB_HISTORY_SYSTEM
                payload["result"] = {key: grounded_data[key] for key in ("action", "status", "filters")}
                payload["result"]["returned_count"] = len(grounded_data["items"])
            elif recommend_preview:
                payload["result"] = {**grounded_data, "items": [
                    {key: item[key] for key in ("rank", "title", "year", "genres") if key in item}
                    for item in grounded_data["items"]
                ]}
                instructions = WEB_RECOMMEND_SYSTEM
                if getattr(self.provider, "ollama_qwen", False):
                    instructions += "\n用序号指代影片，例如“第 2 部”，结合那一项的类型写两句。不翻译片名。"
            elif result["action"] == "explain" and "explanation" in grounded_data["item"]:
                item = grounded_data["item"]
                info = item["explanation"]
                payload["result"] = {"action": "explain", "item": {
                    "title": item["title"], "fallback": info["fallback"],
                    "neighbors": [
                        {"title": term["title"], "rating": term["rating"],
                         "direction": "上调" if term["contribution"] > 0 else "下调"}
                        for term in info["top_contributions"] if term["contribution"] != 0
                    ],
                    "content_signals": [
                        {"title": term["title"],
                         "kind": ("评分" if term.get("rating") is not None else
                                  "喜欢" if term.get("liked") else "已看"),
                         "direction": "上调" if term["contribution"] > 0 else "下调"}
                        for term in info.get("content_contributions", []) if term["contribution"] != 0
                    ],
                }}
                instructions = WEB_EXPLAIN_SYSTEM
            instructions += "\n" + REPLY_STYLES[reply_style]
        messages = [
            {"role": "system", "content": instructions},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ]
        self.trace("正在组织查询回复")
        if progress is not None:
            progress("正在根据查询结果组织回答")
        stream = {}
        if preview is not None:
            def visible_text(draft):
                # Keep incomplete movie names out of the preview until they can be checked.
                if draft.rfind("《") > draft.rfind("》"):
                    draft = draft[:draft.rfind("《")]
                draft = self._web_narrative(draft, grounded_data, recommend_preview)
                return "" if draft.startswith(("{", "[", "\x60\x60\x60")) else draft

            stream = stream_preview(preview, visible_text)
        try:
            completion = self.provider.complete(messages, temperature=0.6 if show_tool_metrics else 0.35,
                                                max_tokens=800 if show_tool_metrics else 500,
                                                **model_options, **stream)
        except ProviderError as exc:
            self.trace(f"组织回复失败，显示工具结果。{exc}")
            self.state.remember_turn(user_text.strip(), self._result_summary(result))
            return TurnReply(result, used_fallback=True)

        narrative = completion.content.strip()
        if show_tool_metrics:
            narrative = self._web_narrative(narrative, grounded_data, recommend_preview)
        if (not narrative or narrative.startswith(("{", "[", "\x60\x60\x60"))
                or (not show_tool_metrics and "items" in result
                    and re.search(r"(?m)^\s*(?:\d+[.．、)）]\s*|[-*]\s+)", narrative))
                or not self._reply_titles_match(narrative, grounded_data, include_list=show_tool_metrics)):
            self.trace("生成的回复未通过格式或片名核对，显示工具结果")
            self.state.remember_turn(user_text.strip(), self._result_summary(result))
            return TurnReply(result, used_fallback=True)
        self.state.remember_turn(user_text.strip(), narrative)
        self.trace(f"回复生成耗时 {completion.elapsed_seconds:.2f} 秒")
        return TurnReply(result, narrative)

    @staticmethod
    def _result_summary(result):
        titles = "、".join(item["title"] for item in result.get("items", [])[:5])
        return titles or render(result)

    def _web_narrative(self, narrative, data, recommend_preview):
        if recommend_preview:
            # Models occasionally quote the right title alongside the wrong ordinal.
            # Resolve that pair from the same list used for "第二部" follow-ups.
            ranks = {}
            for item in data["items"]:
                title = item["title"].casefold()
                ranks[title] = item["rank"]
                ranks.setdefault(re.sub(r"\s+\(\d{4}\)$", "", title), item["rank"])

            def correct_rank(match):
                rank = ranks.get(match["title"].strip("* ").casefold())
                return match[0] if rank is None else f"第 {rank} 部{match['gap']}《{match['title']}》"

            narrative = re.sub(r"第\s*(?:[0-9]+|[一二三四五六七八九十两]+)\s*部(?P<gap>[\s*]*)《(?P<title>[^《》]+)》",
                               correct_rank, narrative)
        return "\n\n".join(
            block for block in re.split(r"\n\s*\n", narrative)
            if self._reply_titles_match(block, data, include_list=True)
            and not (recommend_preview and RECOMMEND_RATING_CLAIM.search(block))
        ).strip()

    @staticmethod
    def _reply_titles_match(narrative, data, *, include_list=False):
        allowed = {data.get("query", "").casefold()}
        if include_list:
            allowed.update(item["title"].casefold() for item in data.get("items", []))
        for key in ("item", "seed"):
            movie = data.get(key)
            if movie:
                allowed.add(movie["title"].casefold())
                allowed.update(term["title"].casefold()
                               for term in movie.get("explanation", {}).get("top_contributions", []))
                allowed.update(term["title"].casefold()
                               for term in movie.get("explanation", {}).get("content_contributions", []))
        if include_list:
            allowed |= {re.sub(r"\s+\(\d{4}\)$", "", title) for title in allowed}
        return all(title.strip().casefold() in allowed for title in re.findall(r"《([^》]+)》", narrative))

    def run_turn(self, user_text, *, preview=None, progress=None, model_options=None,
                 reply_style="objective"):
        text = user_text.strip()
        if not 1 <= len(text) <= 2000:
            raise ValueError("每轮请输入 1 至 2000 字符")
        previous = self.state.recent_turns[-1] if self.state.recent_turns and ASSENT.fullmatch(text) else None
        task_text = text
        selection = re.fullmatch(r"/pick\s+(\d{1,2})", text)
        if selection:
            intent = {"action": "choose", "rank": int(selection[1])}
        elif previous and self.state.chat_history and previous == self.state.chat_history[-1] and (
                offered := self._accepted_offer(previous["assistant"])):
            intent = offered
        elif (rank := self._explicit_explanation(text)):
            intent = {"action": "explain", "rank": rank}
        elif (followup := self._genre_followup(text)):
            intent = followup
        elif (history := EXPLICIT_RATING_HISTORY.fullmatch(text)):
            rating = history["floor"] or history["inclusive"]
            intent = {"action": "history", "min_rating": CHINESE_COUNTS.get(rating) or int(rating),
                      "genre": history["genre"]}
        elif (explicit := EXPLICIT_RECOMMEND.fullmatch(text)):
            count = CHINESE_COUNTS.get(explicit["count"]) or int(explicit["count"])
            intent = {"action": "recommend", "limit": count, "genre": explicit["genre"]}
        elif getattr(self.provider, "ollama_qwen", False) and MOOD_RECOMMEND.fullmatch(text):
            intent = {"action": "recommend", "genre": "喜剧"}
        elif (similar := SIMILAR_TITLE.fullmatch(text)) and (self.provider is None or getattr(self.provider, "ollama_qwen", False)) and not re.search(
            r"第.{1,3}部|上[一轮]|这部|那部", similar[1]
        ):
            intent = {"action": "similar", "movie_query": similar[1].strip()}
        else:
            # 本地规则只做路由提示，闲聊文案仍由语言模型结合上下文生成。
            local_chat = None if previous else self._fallback_chat_intent(text)
            local_movie = self._fallback_movie_intent(text)
            completion = None
            if self.provider is None:
                intent = local_movie
                if not intent and re.fullmatch(r"(?:查看|查询|查)?(?:我的)?评分历史[。？]?", text):
                    intent = {"action": "history"}
                if not intent:
                    return {"status": "message", "message": "当前使用本地片库。可以试试「推荐三部喜剧」「查看我的评分历史」或「找和 Toy Story 相似的电影」。自由对话需要配置语言模型。"}
            elif self._has_deterministic_movie_condition(text) and local_movie is not None:
                intent = local_movie
            else:
                payload = {"utterance": text, "context": self.state.context()}
                system_prompt = INTENT_SYSTEM + "\n" + REPLY_STYLES[reply_style]
                if previous:
                    payload["responding_to"] = previous
                    system_prompt += ("\n用户正在答应紧邻的上一句话，以 responding_to 为准。若助手刚提议为用户找片、"
                                      "推荐或查评分，直接输出对应工具动作，提取邀约中的条件；轻松治愈的推荐可选喜剧。"
                                      "若只是陪聊或事情已经办完，继续 chat。若要求用户在不同选项间选择，则简短澄清。")
                stream_intent = preview is not None and local_movie is None
                if stream_intent:
                    system_prompt += '\n闲聊或澄清时，JSON 的第一个键写 "action"，第二个键写 "reply"。'
                if self.name:
                    system_prompt += f"\n你叫「{self.name}」。用户问到你的名字或身份时，自然地用这个名字回答。"
                if local_movie and local_movie["action"] == "recommend":
                    system_prompt += "\n用户已经提出电影推荐。用 recommend 提取条件，具体影片由工具选取。"
                if local_chat is not None and re.search(r"心情|难过|不开心|郁闷|失落", text):
                    system_prompt += "\n先回应对方的感受。如果发出邀约，一次只提出一个具体下一步，让用户可以直接答应。"
                if local_chat is not None:
                    system_prompt += "\n本轮已识别为日常交流或礼貌回应，必须使用 chat。直接自然地回应用户当前这句话，参考 recent_chat 保持语气和上下文；避免重复介绍功能、反复邀请用户继续提问或使用固定模板。若用户只是表达感谢，只回复一句简短自然的话，不超过 20 个汉字；不要追加功能介绍、提问或邀请。"
                messages = [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                ]
                def complete_intent(prompt):
                    stream = stream_preview(preview, chat_reply_prefix) if stream_intent else {}
                    options = dict(model_options or {})
                    if getattr(self.provider, "ollama_qwen", False):
                        options["json_object"] = True
                        if local_movie:
                            options["thinking_mode"] = "fast"
                    return self.provider.complete(prompt, max_tokens=600, **options, **stream)

                try:
                    if progress is not None:
                        progress("正在理解你的问题和前文")
                    completion = complete_intent(messages)
                    intent = parse_intent(completion.content)
                    if local_chat is not None and intent["action"] != "chat":
                        raise ValueError("日常交流应使用 chat 动作")
                except ValueError:
                    self.trace("意图格式无效，自动重试一次")
                    if progress is not None:
                        progress("正在重新确认你的问题")
                    if stream_intent:
                        preview("")
                    retry_messages = messages + [
                        {"role": "assistant", "content": completion.content},
                        {"role": "system", "content": "上一次输出不符合要求。重新判断用户意图，只输出一个有效 JSON 对象，不要代码围栏、解释或多余字段。闲聊用 chat 和 reply；明确的电影查询按支持的动作和字段执行。" + ("本轮是日常交流，必须使用 chat，reply 直接回应用户，不要介绍功能或套用固定结束语。" if local_chat is not None else "")},
                    ]
                    completion = complete_intent(retry_messages)
                    try:
                        intent = parse_intent(completion.content)
                        if local_chat is not None and intent["action"] != "chat":
                            raise ValueError("日常交流应使用 chat 动作")
                    except ValueError:
                        intent = local_movie or local_chat
                        if intent is None:
                            if preview is not None:
                                preview("")
                            return self._recover_reply(text, preview=preview, model_options=model_options)
                if local_movie and (intent["action"] == "clarify"
                                    or (intent["action"] == "chat" and local_movie["action"] == "recommend")):
                    self.trace("检测到明确电影任务，自动纠正为结构化查询")
                    intent = local_movie
            if completion is not None:
                self.trace(f"模型耗时 {completion.elapsed_seconds:.2f} 秒")
        self.trace(f"解析动作 {intent['action']}，参数字段 {', '.join(sorted(set(intent) - {'action'})) or '无'}")
        if progress is not None:
            stage = {"history": "正在查询你的评分历史", "similar": "正在查找相似电影",
                     "recommend": "正在筛选符合条件的推荐", "explain": "正在读取上一份片单的推荐依据",
                     "choose": "正在查询所选电影"}.get(intent["action"])
            if stage:
                progress(stage)
        if previous and intent["action"] in FILTERS and not intent.get("continue_task"):
            task_text = previous["user"] + "；" + previous["assistant"]
        result = self.execute(intent, user_text=task_text)
        if intent["action"] == "chat":
            self.trace("自然对话回复已生成")
        else:
            result_count = len(result.get("items", []))
            if result.get("item") is not None:
                result_count += 1
            self.trace(f"工具状态 {result['status']}，返回 {result_count} 条")
        return result

    def _recover_reply(self, text, *, preview=None, model_options=None):
        messages = [
            {"role": "system", "content": (
                "你是中文电影助手影灯。参考近期对话，自然回应当前用户。直接用正文回答，可用 Markdown。"
                "如果这句话是要操作片库，聚焦不明确的条件问一个简短的问题。"
                "没有工具结果时不要声称查过片库、改过条件或提供片单和评分。")},
            {"role": "user", "content": json.dumps(
                {"utterance": text, "context": self.state.context()}, ensure_ascii=False)},
        ]
        stream = stream_preview(preview) if preview is not None else {}
        reply = self.provider.complete(messages, temperature=0.55, max_tokens=500,
                                       **(model_options or {}), **stream).content.strip()
        return {"status": "message", "message": reply}

    @staticmethod
    def _accepted_offer(reply):
        # Resolve a single invitation. Let the contextual router handle alternatives
        # and offers involving references or more complex filtering.
        options = re.split(r"或者|还是|抑或", reply)
        if len(options) == 2:
            for movie, talk in (options, options[::-1]):
                if re.search(r"(?:推荐|找|挑|选).{0,20}(?:电影|影片|片子)", movie) and re.search(r"聊|说说", talk):
                    return {"action": "clarify", "reply": "你想先看几部电影推荐，还是先聊聊今天的事？"}
        if re.search(r"还是|或者|抑或|偏好|更喜欢|相似|评分|《|[0-9]{4}|(?<!要)不要|排除|不含|只想|(?<!想)不想", reply):
            return None
        offer = re.search(
            r"(?:要不要|想不想|需不需要|要我|需要我|我(?:也)?可以|让我|不如|要不)"
            r"[^。！？!?；;]{0,20}?(?:推荐|找|挑|选|筛)(?!了)[^。！？!?；;]{0,22}?(?:电影|影片|片子|片单|片儿|喜剧片|科幻片)", reply)
        if not offer:
            return None
        return ConversationAgent._fallback_movie_intent("推荐" + offer[0])

    def _genre_followup(self, text):
        if self.state.action not in FILTERS:
            return None
        match = re.fullmatch(
            r"(?:那就|但|只)?\s*(?:不要|排除|不含|别推荐|不想看)\s*(动作|冒险|动画|儿童|喜剧|犯罪|"
            r"纪录片|剧情|奇幻|黑色电影|恐怖|歌舞|悬疑|爱情|科幻|惊悚|战争|西部)(?:片|类)?(?:的)?"
            r"(?:电影|影片)?[吧了。！!，,\s]*", text)
        if match:
            genre = match[1]
            intent = {"action": self.state.action, "continue_task": True, "exclude_genre": genre}
            current_genre = self.state.filters.get("genre", "")
            if current_genre == genre:
                intent["remove_filters"] = ["genre"]
            return intent
        return None

    @staticmethod
    def _explicit_explanation(text):
        if not re.search(r"为什么|为何|为啥|理由|依据|解释", text):
            return None
        match = re.search(r"第\s*(\d{1,2}|一|二|两|三|四|五|六|七|八|九|十)\s*(?:部|个|条)?", text)
        if not match:
            return None
        value = match[1]
        if value.isdecimal():
            return int(value)
        return {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
                "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}[value]

    @staticmethod
    def _fallback_movie_intent(text):
        history = re.search(r"查.{0,8}(?:评分|历史)|(?:我的|我)?评过", text)
        recommend = re.search(r"(?:^|[，。！？、,；;])\s*(?:请|能不能|可以|能|想让你|帮我|给我|你)*\s*推荐|推荐.{0,15}(?:电影|影片|片子|部)", text)
        if not recommend and not history:
            return None
        action = "recommend" if recommend else "history"
        intent = {"action": action}
        genres = ("科幻", "喜剧", "动画", "动作", "冒险", "剧情", "犯罪", "纪录片",
                  "奇幻", "恐怖", "悬疑", "爱情", "惊悚", "战争", "西部", "音乐", "黑色电影")
        genre = next((value for value in genres if value in text), None)
        if genre:
            intent["genre"] = genre
        count = re.search(r"(\d{1,2}|一|二|两|三|四|五|六|七|八|九|十)\s*部", text)
        if count:
            value = count[1]
            intent["limit"] = CHINESE_COUNTS.get(value) or int(value)
        year = re.search(r"(\d{4})\s*年\s*(之后|以后|起|之后上映)", text)
        if year and action in {"history", "recommend"}:
            intent["year_from"] = int(year[1]) + (1 if year[2] in {"之后", "以后", "之后上映"} else 0)
        min_rating = re.search(r"(?:至少|不低于|高于|超过)?\s*([1-5])\s*星(?:以上)?", text)
        if min_rating and action == "history":
            intent["min_rating"] = int(min_rating[1])
        excluded = next((value for value in genres if re.search(rf"(?:排除|不要|不含){value}", text)), None)
        if excluded and action in {"history", "recommend"}:
            intent["exclude_genre"] = excluded
        if excluded and genre == excluded:
            intent.pop("genre", None)
        return intent if len(intent) > 1 or action == "recommend" else None

    @staticmethod
    def _has_deterministic_movie_condition(text):
        return bool(re.search(r"\d{4}\s*年\s*(?:之后|以后|起|之后上映)", text))

    @staticmethod
    def _fallback_chat_intent(text):
        if re.search(r"推荐|查.{0,8}(?:评分|历史)|(?:我的|我)?评过|相似|上映|排除|不含", text):
            return None
        normalized = re.sub(r"[\s，。！？!?]+", "", text.casefold())
        if normalized in {"好的", "好", "行", "可以", "嗯", "嗯嗯", "谢谢", "多谢"}:
            return {"action": "chat", "reply": "不客气。" if normalized in {"谢谢", "多谢"} else "好。"}
        if re.search(r"心情(?:不太好|不好)|难过|不开心|郁闷|烦|失落", text):
            return {"action": "chat", "reply": "抱歉听到你现在心情不太好。如果你愿意，可以和我说说发生了什么；也可以找一部轻松的电影换换心情。"}
        if re.search(r"你能做什么|你会什么|能帮我什么|有什么功能", text):
            return {"action": "chat", "reply": "我可以查询评分历史、按条件推荐电影、查找相似电影并解释推荐依据，也可以陪你聊电影。"}
        if re.search(r"我可以.*(?:闲聊|聊天)|可以.*(?:闲聊|聊天)|陪我聊|^你好|^嗨|^哈喽|在吗", text):
            return {"action": "chat", "reply": "当然可以。我们可以聊电影，也可以聊点别的；你想从什么话题开始？"}
        return None

    def execute(self, intent, user_text=""):
        state = self.state
        action = intent["action"]
        if action == "reset":
            state.reset()
            return {"status": "message", "message": "已清空本次对话的条件和片单。", "reset": True}
        if action == "clarify":
            return {"status": "message", "message": intent.get("reply") or "请说明要查评分、找相似电影还是生成推荐，并给出需要的条件。切换用户请重新启动会话。"}
        if action == "chat":
            state.remember_chat(user_text, intent["reply"])
            return {"status": "message", "message": intent["reply"]}
        if action == "explain":
            item = self._reference(intent)
            if state.action not in {"recommend", "similar"} or not item:
                return {"status": "message", "message": "请先获取推荐或相似片单，再指定其中的序号或片名。"}
            return {"status": "ok", "action": "explain", "item": item, "seed": state.last_seed}
        if action == "choose":
            rank = intent.get("rank", 0)
            if not 1 <= rank <= len(state.choices):
                return {"status": "message", "message": "请用 /pick 序号选择当前待确认的电影。"}
            return self._similar(state.choices[rank - 1], state.choice_filters.copy())

        continuing = intent.get("continue_task", False) and state.action == action
        filters = state.filters.copy() if continuing else {}
        for key in intent.get("remove_filters", []):
            filters.pop(key, None)
        filters.update({key: intent[key] for key in FILTERS[action] & intent.keys()})
        if action == "recommend" and not continuing and not filters.get("genre"):
            if re.search(r"心情(?:不太好|不好)|难过|不开心|郁闷|失落", user_text) and filters.get("exclude_genre") not in {"喜剧", "Comedy"}:
                filters["genre"] = "喜剧"
        for lower, upper in [("min_rating", "max_rating"), ("year_from", "year_to")]:
            if filters.get(lower, 0) > filters.get(upper, 10000):
                raise ValueError("筛选区间下限不能高于上限")
        if action == "similar":
            query = intent.get("movie_query")
            if query:
                matches = self.catalogue.search_movies(query)
                if not matches:
                    state.clear_choices()
                    return {"status": "not_found", "action": action, "query": query}
                if len(matches) > 1:
                    state.choices = matches
                    state.choice_filters = filters
                    return {"status": "ambiguous", "action": action, "query": query, "items": matches}
                seed = matches[0]
            elif "rank" in intent:
                seed = self._reference(intent)
            else:
                seed = state.last_seed if continuing else None
            if not seed:
                return {"status": "message", "message": "请指定片名，或提供上一份片单中的序号。"}
            result = self._similar(seed, filters)
            if not continuing:
                state.task_request = user_text[:1000]
            return result

        tool = self.catalogue.history if action == "history" else self.catalogue.recommend
        items = tool(state.user_id, **filters)
        if not continuing:
            state.task_request = user_text[:1000]
        return self._remember(action, filters, items)

    def _reference(self, intent):
        items = self.state.last_items
        if "rank" in intent:
            return items[intent["rank"] - 1] if 1 <= intent["rank"] <= len(items) else None
        query = intent.get("movie_query", "").casefold()
        matches = [item for item in items if query and query in item["title"].casefold()]
        return matches[0] if len(matches) == 1 else None

    def _similar(self, seed, filters):
        items = self.catalogue.similar(seed["id"], **filters)
        return self._remember("similar", filters, items, seed)

    def _remember(self, action, filters, items, seed=None):
        state = self.state
        state.clear_choices()
        state.action, state.filters, state.last_items, state.last_seed = action, filters, items, seed
        return {"status": "ok" if items else "empty", "action": action,
                "filters": filters, "items": items, "seed": seed}
