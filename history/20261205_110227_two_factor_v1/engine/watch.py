"""Curated title pages, with explicitly labelled search fallbacks for the rest."""
import json
from pathlib import Path
from urllib.parse import quote, urlsplit

HOSTS = {"www.bilibili.com", "www.iqiyi.com", "v.qq.com", "v.youku.com", "www.iq.com", "www.le.com"}


def load_sources(path: Path):
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    for key, entries in data.items():
        if not key.isdigit() or not isinstance(entries, list):
            raise ValueError("观看入口清单格式错误")
        for entry in entries:
            url = urlsplit(entry["url"])
            if url.scheme != "https" or url.hostname not in HOSTS or url.username or url.password:
                raise ValueError("观看入口必须是已支持平台的 HTTPS 页面")
    return data


def watch_options(movie, sources):
    direct = [{**entry, "kind": "title"} for entry in sources.get(str(movie["id"]), [])]
    query = quote(f'{movie["title"]} {movie["year"]}'.strip(), safe="")
    return {"direct": direct, "search": [
        {"platform": "哔哩哔哩", "kind": "search", "url": f"https://search.bilibili.com/all?keyword={query}"},
        {"platform": "腾讯视频", "kind": "search", "url": f"https://v.qq.com/x/search/?q={query}"},
        {"platform": "爱奇艺", "kind": "search", "url": f"https://so.iqiyi.com/so/q_{query}"}],
        "note": "播放权限、会员与地区限制以平台页面为准。" if direct else "尚未收录已核对的影片观看页，可按片名和年份在平台查找。"}
