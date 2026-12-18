"""Parse user-supplied film diaries. No network access or account credentials."""
from __future__ import annotations

import csv
import io
import json
import math
import re
import unicodedata
from collections import defaultdict
from datetime import date
from .security import strict_json

MAX_BYTES = 5 * 1024 * 1024
MAX_RECORDS = 10000
STATUS = {"collect": "watched", "watched": "watched", "看过": "watched", "已看": "watched",
          "wish": "wish", "want": "wish", "watchlist": "wish", "想看": "wish",
          "do": "watching", "watching": "watching", "在看": "watching"}
STATUS_LABELS = {"watched": "看过", "wish": "想看", "watching": "在看"}


def key(value):
    return re.sub(r"[\s_\-（）()]+", "", str(value).casefold().lstrip("\ufeff"))


def fields(row):
    return {key(k): v for k, v in row.items()}


def pick(row, *names, default=None):
    for name in names:
        value = row.get(key(name))
        if value is not None and value != "":
            return value
    return default


def short(value, limit=300):
    if value is None:
        return ""
    if isinstance(value, (dict, list, bool)):
        raise ValueError("文本字段格式不正确")
    value = str(value).strip()
    if len(value) > limit:
        raise ValueError(f"字段过长（最多 {limit} 个字符）")
    return value


def title_key(value):
    value = unicodedata.normalize("NFKD", str(value)).casefold()
    value = re.sub(r"\s*[(（]\d{4}[)）]$", "", value.strip())
    value = re.sub(r"^(.*),\s*(the|an|a)$", r"\2 \1", value)
    value = re.sub(r"^(the|an|a)\s+", "", value)
    return "".join(c for c in value if c.isalnum())


def title_keys(*values):
    result = set()
    for value in values:
        if not value:
            continue
        value = re.sub(r"\s*[(（]\d{4}[)）]$", "", str(value).strip())
        candidates = [value, *re.split(r"\s*/\s*|\s+a\.k\.a\.\s+", value)]
        candidates += re.findall(r"[A-Za-z][A-Za-z0-9\s,.'’!?:&\-]+", value)
        for candidate in candidates:
            normalized = title_key(candidate)
            if normalized:
                result.add(normalized)
    return result


def _json_rows(value, inherited=None, depth=0):
    if depth > 6:
        raise ValueError("JSON 嵌套过深，请使用记录数组或模板格式")
    if isinstance(value, list):
        return [(r, inherited) for r in value]
    if not isinstance(value, dict):
        raise ValueError("JSON 应为电影记录数组，或含 records / items / movies / data 的对象")
    mapping = fields(value)
    for name in ("records", "items", "movies", "data", "collections", "观影记录", "电影"):
        if name in mapping:
            return _json_rows(mapping[name], inherited, depth + 1)
    grouped = []
    for name, subset in mapping.items():
        if name in STATUS:
            grouped.extend(_json_rows(subset, STATUS[name], depth + 1))
    if grouped:
        return grouped
    raise ValueError("没有找到电影记录数组；请参照页面上的 JSON 模板")


def _rating(row, scale):
    # Explicit star fields take precedence over an exporter's duplicated /10 score.
    raw = pick(row, "stars", "star", "星级", "个人星级", "我的星级", "rating5", "rating_5")
    divisor = 1
    if raw is None:
        raw = pick(row, "Rating10", "rating_10", "个人评分10分制", "个人评分满分10")
        divisor = 2
    if raw is None:
        raw = pick(row, "my_rating", "user_rating", "个人评分", "我的评分", "评分", "rating")
        divisor = 2 if scale == "10" else 1
        if isinstance(raw, dict):
            declared = raw.get("max")
            divisor = 2 if str(declared) == "10" else divisor
            raw = raw.get("value")  # Never read subject.rating.average (public aggregate).
    if raw is None or str(raw).strip().casefold() in {"", "0", "0.0", "null", "none", "nan", "未评分", "无", "—", "-"}:
        return None
    if isinstance(raw, bool):
        raise ValueError("个人评分不能是布尔值")
    value = str(raw).strip()
    if re.fullmatch(r"[★☆]+", value):
        score = value.count("★")
        divisor = 1
    elif re.fullmatch(r"[1-5](?:\.0)?\s*星", value):
        score = float(value.rstrip("星 "))
        divisor = 1
    else:
        try:
            score = float(value)
        except (ValueError, TypeError):
            raise ValueError("无法识别个人评分") from None
    score /= divisor
    if not math.isfinite(score) or not .5 <= score <= 5:
        raise ValueError("个人评分超出范围；十分制文件请选择“十分制”后重新预览")
    return score


def normalize(row, inherited, scale):
    if not isinstance(row, dict):
        raise ValueError("每条电影记录应为一个对象")
    top = fields(row)
    subject = pick(top, "subject", "movie", default={})
    subject = fields(subject) if isinstance(subject, dict) else {}
    title = short(pick(top, "title", "name", "电影名称", "电影", "片名", "名称",
                       default=pick(subject, "title", "name")))
    original = short(pick(top, "original_title", "originalTitle", "原名", "原名/别名", "英文名",
                          default=pick(subject, "original_title", "originalTitle")))
    if not title:
        title = original
    if not title:
        raise ValueError("缺少片名（title / 片名）")
    raw_year = pick(top, "year", "release_year", "年份", "上映年份", default=pick(subject, "year"))
    if raw_year is None:
        year_match = re.search(r"[(（]((?:18|19|20|21)\d{2})[)）]", title)
        if not year_match:
            year_match = re.search(r"\b((?:18|19|20|21)\d{2})(?:-\d{2})?", str(pick(top, "info", "影片信息", default="")))
        raw_year = year_match[1] if year_match else None
    year = None
    if raw_year is not None:
        if not re.fullmatch(r"(?:18|19|20|21)\d{2}", str(raw_year).strip()):
            raise ValueError("年份须为四位上映年份")
        year = int(raw_year)
    raw_id = pick(top, "douban_id", "subject_id", "subjectId", "豆瓣ID", "豆瓣条目ID", "条目ID", default=pick(subject, "id"))
    url = short(pick(top, "url", "douban_url", "豆瓣链接", "链接", default=pick(subject, "url", "alt")), 1000)
    link_id = re.search(r"(?:https?://)?movie\.douban\.com/subject/(\d+)(?:/|$|[?#])", url)
    if raw_id is None and link_id:
        raw_id = link_id[1]
    douban_id = short(raw_id, 20) or None
    if douban_id and not re.fullmatch(r"[1-9]\d{0,19}", douban_id):
        raise ValueError("豆瓣条目 ID 须为数字")
    if douban_id and link_id and douban_id != link_id[1]:
        raise ValueError("豆瓣条目 ID 与链接不一致")
    raw_status = short(pick(top, "status", "statusName", "状态", "观看状态", default=inherited or "watched")).casefold()
    status = STATUS.get(raw_status)
    if status is None:
        raise ValueError("状态须为看过 / 想看 / 在看，或 collect / wish / do")
    rating = _rating(top, scale)
    raw_date = short(pick(top, "marked_at", "markedAt", "标记日期", "日期", "WatchedDate", "date", "create_time"), 100)
    marked = ""
    if raw_date:
        match = re.match(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:$|[T\s])", raw_date)
        if not match:
            raise ValueError("标记日期须为 YYYY-MM-DD")
        try:
            marked = date(*map(int, match.groups())).isoformat()
        except ValueError:
            raise ValueError("标记日期不存在") from None
    raw_genres = pick(top, "genres", "genre", "类型", "电影类型", default=pick(subject, "genres", default=[]))
    if isinstance(raw_genres, str):
        raw_genres = re.split(r"[/,，、|]", raw_genres)
    if not isinstance(raw_genres, list) or len(raw_genres) > 30:
        raise ValueError("类型须为数组或用斜杠分隔的文本")
    genres = list(dict.fromkeys(short(g, 40) for g in raw_genres if g))
    return {"title": title, "original_title": original, "year": year, "douban_id": douban_id,
            "rating": rating, "status": status, "marked_at": marked, "genres": genres}


def parse_diary(filename, content, scale="5"):
    if not isinstance(filename, str) or not filename.casefold().endswith((".csv", ".json")):
        raise ValueError("请选择 .csv 或 .json 文件")
    if not isinstance(scale, str) or scale not in {"5", "10"}:
        raise ValueError("请选择五星制或十分制")
    if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_BYTES:
        raise ValueError("文件内容不能超过 5 MB")
    content = content.lstrip("\ufeff")
    if not content.strip():
        raise ValueError("文件是空的")
    try:
        if filename.casefold().endswith(".json"):
            raw = _json_rows(strict_json(content))
        else:
            try:
                dialect = csv.Sniffer().sniff(content[:16384], delimiters=",;\t")
            except csv.Error:
                dialect = csv.excel
            reader = csv.DictReader(io.StringIO(content, newline=""), dialect=dialect, strict=True)
            headers = reader.fieldnames or []
            if not headers or len(set(map(key, headers))) != len(headers):
                raise ValueError("CSV 表头为空或有重名列")
            raw = []
            for row in reader:
                if len(raw) >= MAX_RECORDS:
                    raise ValueError("一次最多导入 10000 条记录")
                raw.append((row, None))
    except json.JSONDecodeError as error:
        raise ValueError(f"JSON 格式错误，第 {error.lineno} 行：请检查逗号与引号") from None
    except (csv.Error, RecursionError):
        raise ValueError("文件结构无法读取，请使用页面模板整理后重试") from None
    if not raw:
        raise ValueError("文件里没有电影记录")
    if len(raw) > MAX_RECORDS:
        raise ValueError("一次最多导入 10000 条记录")
    valid, errors, duplicates = {}, [], 0
    for index, (row, inherited) in enumerate(raw, 1):
        try:
            if isinstance(row, dict) and None in row:
                raise ValueError("该行列数多于表头，请检查含逗号的片名是否用引号包裹")
            record = normalize(row, inherited, scale)
            identity = ("douban", record["douban_id"]) if record["douban_id"] else ("title", title_key(record["title"]), record["year"])
            previous = valid.get(identity)
            if previous:
                duplicates += 1
                if record["marked_at"] and previous["marked_at"] and record["marked_at"] < previous["marked_at"]:
                    continue
            valid[identity] = {**record, "row": index}
        except ValueError as error:
            errors.append({"row": index, "error": str(error)})
    return {"rows": list(valid.values()), "errors": errors, "duplicates": duplicates, "total": len(raw)}


class FilmMatcher:
    def __init__(self, films, saved=()):
        self.films = {m["id"]: m for m in films}
        self.index = defaultdict(set)
        for movie in films:
            for alias in title_keys(movie["title"], movie["english_title"], movie["original_title"], *movie.get("aliases", [])):
                self.index[alias].add(movie["id"])
        self.known = {r["douban_id"]: r["movie_id"] for r in saved if r["douban_id"] and r["movie_id"]}

    def match(self, record):
        if record["douban_id"] in self.known:
            return self.known[record["douban_id"]], "沿用已确认的豆瓣条目", []
        ids = set()
        for alias in title_keys(record["title"], record["original_title"]):
            ids.update(self.index.get(alias, ()))
        matching = [self.films[i] for i in ids if not record["year"] or str(record["year"]) == self.films[i]["year"]]
        # MovieLens contains duplicate entries of the same title and release year.
        identities = {(title_key(m["english_title"]), m["year"]) for m in matching}
        if len(identities) == 1:
            chosen = max(matching, key=lambda m: (m["rating_count"], -m["id"]))
            return chosen["id"], "片名与年份匹配" if record["year"] else "片名唯一匹配", []
        suggestions = sorted(matching or [self.films[i] for i in ids], key=lambda m: -m["rating_count"])[:6]
        return None, "存在同名影片，请确认" if matching else "当前片库未匹配", suggestions

    def equivalents(self, movie_id):
        movie = self.films[movie_id]
        return {i for i in self.index[title_key(movie["english_title"])]
                if self.films[i]["year"] == movie["year"]}
