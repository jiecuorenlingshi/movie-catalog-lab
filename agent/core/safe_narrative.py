"""Build deterministic, evidence-bounded web explanations from tool results."""
from __future__ import annotations


def _title(movie):
    return f"《{movie['title']}》" if movie and movie.get("title") else "该影片"


def _filter_phrases(filters):
    phrases = []
    if filters.get("genre"):
        phrases.append(f"包含类型“{filters['genre']}”")
    if filters.get("exclude_genre"):
        phrases.append(f"排除类型“{filters['exclude_genre']}”")
    if filters.get("year_from") is not None:
        phrases.append(f"上映年份不早于 {filters['year_from']} 年")
    if filters.get("year_to") is not None:
        phrases.append(f"上映年份不晚于 {filters['year_to']} 年")
    if filters.get("min_rating") is not None:
        phrases.append(f"评分不低于 {filters['min_rating']} 星")
    if filters.get("max_rating") is not None:
        phrases.append(f"评分不高于 {filters['max_rating']} 星")
    if filters.get("title_query"):
        phrases.append(f"片名包含“{filters['title_query']}”")
    return phrases


def _empty_text(result, style):
    action = result.get("action")
    seed = result.get("seed")
    base = {
        "history": "当前评分历史中没有符合条件的记录。",
        "recommend": "当前条件下没有可推荐的未评分电影。",
        "similar": f"没有找到符合当前条件、且与{_title(seed)}存在已保存相似关系的电影。",
    }.get(action, "当前条件下没有匹配结果。")

    phrases = _filter_phrases(result.get("filters", {}))
    if phrases:
        base += " 本轮已保持这些条件不变：" + "；".join(phrases) + "。"
    if style == "playful":
        base += " 这次候选数是 0，减少返回数量也不会产生新的候选。"
    else:
        base += " 当前候选数为 0；仅减少返回数量不会产生新的候选。"
    return base


def _similar_text(result, style):
    seed = result.get("seed")
    items = result.get("items", [])
    count = len(items)
    if style == "playful":
        text = (
            f"找到了 {count} 部与{_title(seed)}相似的电影。"
            "结果按已保存的影片相似度排序，共同评分人数表示有多少评分记录支持这条相似关系。"
            "你可以先看类型，再结合相似度选择。"
        )
    else:
        text = (
            f"找到 {count} 部与{_title(seed)}相似并符合当前筛选条件的电影。"
            "结果按已保存的影片相似度排序，共同评分人数表示支持该相似关系的评分记录数量。"
            "个人评分会用于个性化预测，但不是这份相似片单的排序原因。"
        )
    phrases = _filter_phrases(result.get("filters", {}))
    if phrases:
        text += " 本轮条件：" + "；".join(phrases) + "。"
    return text


def _recommend_text(result, style):
    items = result.get("items", [])
    filters = result.get("filters", {})
    count = len(items)
    phrases = _filter_phrases(filters)
    condition = "；".join(phrases) if phrases else "当前条件"
    details = []
    for rank, item in enumerate(items[:3], 1):
        genres = " / ".join(item.get("genres", [])) or "未标注类型"
        year = f"{item['year']} 年" if item.get("year") else "年份未标注"
        details.append(f"第 {rank} 部：{year}，{genres}")
    joined = "；".join(details)
    if style == "playful":
        return (
            f"给你找到了 {count} 部符合条件的未评分电影。筛选条件是：{condition}。"
            f"{joined}。它们的类型搭配不太一样，我先不替你拍板，预测分和推荐依据都列在下面。"
        )
    return (
        f"找到 {count} 部未评分电影，均符合当前条件。筛选条件：{condition}。"
        f"{joined}。预测分和推荐依据见下方。"
    )


def deterministic_narrative(result, style="objective"):
    """Return safe prose for result types that do not need free-form model writing."""
    if style not in {"objective", "playful"}:
        raise ValueError("未知回复风格")
    if result.get("status") == "empty":
        return _empty_text(result, style)
    if result.get("status") == "ok" and result.get("action") == "similar":
        return _similar_text(result, style)
    if result.get("status") == "ok" and result.get("action") == "recommend":
        return _recommend_text(result, style)
    return None
