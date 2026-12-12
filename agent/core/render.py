"""Render all catalogue claims and numeric evidence directly from tool results."""
from __future__ import annotations


def reply_data(result):
    """Select the current result fields needed to write a reply."""
    def movie(item, *, include_explanation=False):
        fields = ("title", "year", "genres", "rating", "predicted_rating", "similarity", "common_users")
        data = {key: item[key] for key in fields if key in item}
        if include_explanation and "explanation" in item:
            info = item["explanation"]
            data["explanation"] = {
                "baseline": info["baseline"],
                "fallback": info["fallback"],
                "top_contributions": [
                    {key: term[key] for key in ("title", "rating", "similarity", "common_users", "contribution")}
                    for term in info["top_contributions"]
                ],
                "content_contributions": [
                    {key: term[key] for key in ("title", "rating", "liked", "status", "contribution")
                     if key in term}
                    for term in info.get("content_contributions", [])
                ],
            }
        return data

    data = {key: result[key] for key in ("status", "action", "filters", "query") if key in result}
    if "items" in result:
        data["items"] = [
            {"rank": rank, **movie(item)} for rank, item in enumerate(result["items"], 1)
        ]
    if "item" in result:
        data["item"] = movie(result["item"], include_explanation=True)
    if result.get("seed") is not None:
        data["seed"] = movie(result["seed"], include_explanation=True)
    return data


def evidence(item):
    info = item["explanation"]
    lines = [f"《{item['title']}》的模型预测为 {item['predicted_rating']:.2f}/5，基线为 {info['baseline']:.3f}。"]
    if info["fallback"]:
        lines.append("当前缺少可用的评分邻居，模型使用基线预测。")
    for term in info["top_contributions"][:3]:
        lines.append(f"- 《{term['title']}》的训练快照评分 {term['rating']:g} 星，"
                     f"相似度 {term['similarity']:.3f}，共同评分 {term['common_users']} 人，"
                     f"对预测的贡献 {term['contribution']:+.3f}。")
    for term in info.get("content_contributions", [])[:3]:
        signal = (f"个人评分 {term['rating']:g} 星" if term.get("rating") is not None
                  else "已喜欢" if term.get("liked") else "已看记录")
        lines.append(f"- 《{term['title']}》的{signal}通过类型偏好贡献 {term['contribution']:+.3f}。")
    return lines


def recommendation_summary(item):
    """Explain a saved prediction when model wording is unavailable."""
    title = f"《{item['title']}》"
    info = item["explanation"]
    if info["fallback"]:
        return f"{title}的预测目前采用基线。你的评分记录里缺少可用于这部电影的相似影片，个性化依据还比较有限。"
    terms = info["top_contributions"]
    content = info.get("content_contributions", [])
    if not terms and content:
        signal = content[0]
        source = (f"你给《{signal['title']}》的评分" if signal.get("rating") is not None
                  else f"你喜欢《{signal['title']}》" if signal.get("liked")
                  else f"你的《{signal['title']}》观影记录")
        return f"我推荐{title}时参考了网站里的个人偏好。{source}对它的类型偏好预测产生了影响。"
    positive = next((term for term in terms if term["contribution"] > 0), None)
    negative = next((term for term in terms if term["contribution"] < 0), None)
    if positive:
        summary = f"我把{title}列入片单时，参考了你给相似影片的评分。其中，《{positive['title']}》的评分把这部片的预测分往上推了一些。"
        if negative:
            summary = (f"我推荐{title}时参考了你给相似影片的评分。"
                       f"《{positive['title']}》的评分拉高了预测分，《{negative['title']}》的评分则拉低了预测分。")
        return summary
    if negative:
        return (f"模型给{title}的预测从基线出发，也参考了你给相似影片的评分。"
                f"其中，《{negative['title']}》的评分压低了预测，评估这部片时可以留意这一点。")
    return f"{title}的预测结合了基线和你的相似影片评分。已列出的评分对这部片的预测调整很小。"


def render(result, narrative=None):
    status = result["status"]
    if status == "message":
        return result["message"]
    if status == "not_found":
        return narrative or f"片库中找不到《{result['query']}》。请尝试英文原名、上映年份或电影 ID。"
    if status == "ambiguous":
        intro = narrative or "找到多部候选。请输入 /pick 序号，或用自然语言说明选择哪一部。"
        rows = "\n".join(f"{rank}. {item['title']}（ID {item['id']}）"
                         for rank, item in enumerate(result["items"], 1))
        return (intro + "\n\n" if narrative else intro + "\n") + rows
    action = result["action"]
    seed = result.get("seed")
    lines = []
    if not narrative and seed and "explanation" in seed and action == "similar":
        lines.extend(evidence(seed))
    if action == "explain":
        if narrative:
            return narrative
        item = result["item"]
        if "explanation" in item:
            return "\n".join(evidence(item))
        return (f"《{item['title']}》与《{seed['title']}》的模型相似度为 {item['similarity']:.3f}，"
                f"有 {item['common_users']} 位共同评分用户，来自已保存的电影相似关系。")
    if status == "empty":
        if narrative:
            return narrative
        empty = {"history": "当前评分历史没有符合条件的记录。",
                 "similar": f"《{seed['title'] if seed else ''}》没有符合条件的已存储相似关系。",
                 "recommend": "当前条件下没有可推荐的未评分电影。"}
        lines.append(empty[action] + " 可以调整类型、年份或评分条件后再查。")
        return "\n".join(lines)
    heading = {"history": "评分历史",
               "similar": f"与《{seed['title'] if seed else ''}》相似的电影",
               "recommend": "个性化推荐（仅列该用户未评分的影片）"}[action]
    lines.append(narrative + "\n" if narrative else heading)
    for rank, item in enumerate(result["items"], 1):
        line = f"{rank}. {item['title']}（ID {item['id']}）"
        if action == "history":
            line += f" · {item['rating']:g} 星"
        elif action == "similar":
            line += f" · 相似度 {item['similarity']:.3f} · 共同评分 {item['common_users']} 人"
        else:
            line += f" · 预测 {item['predicted_rating']:.2f}/5"
            info = item["explanation"]
            if info["fallback"]:
                line += " · 基线预测"
            elif not narrative and info["top_contributions"]:
                term = info["top_contributions"][0]
                line += f" · 《{term['title']}》的邻居贡献 {term['contribution']:+.3f}"
        if item.get("genres"):
            line += " · " + " / ".join(item["genres"])
        lines.append(line)
    if action == "recommend" and not narrative:
        lines.append("可追问‘第二部为什么推荐？’。")
    if result["filters"].get("limit", 0) > len(result["items"]):
        lines.append("符合条件的结果少于所请求的数量。")
    return "\n".join(lines)
