"""Import a trusted local catalogue's explicit tags, grouped by source and item."""
import csv
import json
from pathlib import Path
import unicodedata

from sqlalchemy import delete, insert, select, update

from .store import GENRE_SOURCE, chunks, ensure_tag_source, movies, tag_assignments, tag_items, tag_sources


def clean_text(value, field, limit):
    if not isinstance(value, str):
        raise ValueError(f"{field} 必须是文本")
    value = unicodedata.normalize("NFC", value.strip())
    if not value or len(value) > limit or any(ord(ch) < 32 for ch in value):
        raise ValueError(f"{field} 需要 1 到 {limit} 个有效字符")
    return value


def item_key(value):
    if type(value) is int:
        value = str(value)
    return clean_text(value, "数据集编号", 200)


def tag_values(value, separator):
    if value is None:
        return []
    if isinstance(value, str):
        value = value.split(separator)
    if not isinstance(value, list):
        raise ValueError("标签字段必须是文本或字符串数组")
    labels = []
    for label in value:
        if isinstance(label, str) and label.strip().casefold() in {"", "unknown", "(no genres listed)", "未知"}:
            continue
        labels.append(clean_text(label, "标签", 160))
    return labels


def read_records(path):
    path = Path(path)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        if path.suffix.lower() == ".csv":
            reader = csv.DictReader(stream)
            if len(reader.fieldnames or []) != len(set(reader.fieldnames or [])):
                raise ValueError("CSV 包含重复列名")
            yield from reader
        elif path.suffix.lower() == ".json":
            rows = json.load(stream)
            if not isinstance(rows, list):
                raise ValueError("JSON 顶层应为记录数组")
            yield from rows
        else:
            raise ValueError("标签文件需要是 CSV 或 JSON")


def import_tags(store, source, records, id_field, fields, *, movie_field=None, separator="|"):
    """Atomically replace one source snapshot; IDs have no cross-source meaning."""
    source = clean_text(source, "来源", 100)
    if source == GENRE_SOURCE:
        raise ValueError("内置类型来源不可由外部文件覆盖")
    if not fields or not separator:
        raise ValueError("请至少指定一个标签字段，并使用非空分隔符")
    fields = {clean_text(k, "类别", 64): v for k, v in fields.items()}
    items = {}
    labels = set()
    seen_columns = set()
    for number, row in enumerate(records, start=1):
        try:
            if not isinstance(row, dict) or None in row:
                raise ValueError("记录应为具有列名的对象")
            seen_columns.update(row)
            key = item_key(row.get(id_field))
            movie_id = None
            if movie_field and row.get(movie_field) not in (None, ""):
                raw = str(row[movie_field]).strip()
                if not raw.isascii() or not raw.isdecimal():
                    raise ValueError("本地电影编号需要是非负整数")
                movie_id = int(raw)
            previous = items.get(key)
            if previous is not None and movie_id is not None and previous != movie_id:
                raise ValueError("同一数据集编号映射到了不同电影")
            items[key] = previous if movie_id is None else movie_id
            for category, column in fields.items():
                for label in tag_values(row.get(column), separator):
                    labels.add((key, category, label))
        except ValueError as error:
            raise ValueError(f"第 {number} 条记录：{error}") from error
    if not items:
        raise ValueError("标签文件没有记录")
    required = {id_field, *fields.values()}
    if movie_field:
        required.add(movie_field)
    missing = required - seen_columns
    if missing:
        raise ValueError("文件缺少映射字段：" + "、".join(sorted(missing)))

    with store.engine.begin() as conn:
        # Acquire the source's write lock before replacing either table.
        if not ensure_tag_source(conn, source):
            conn.execute(update(tag_sources).where(tag_sources.c.source == source).values(source=source))
        mapped = {movie_id for movie_id in items.values() if movie_id is not None}
        if mapped:
            unknown = mapped - set(conn.scalars(select(movies.c.movie_id)))
            if unknown:
                raise ValueError(f"本地电影编号 {min(unknown)} 不存在")
        conn.execute(delete(tag_items).where(tag_items.c.source == source))
        item_rows = [dict(source=source, external_id=k, movie_id=v) for k, v in items.items()]
        for batch in chunks(item_rows):
            conn.execute(insert(tag_items), batch)
        tag_rows = [dict(source=source, external_id=k, category=c, label=v) for k, c, v in sorted(labels)]
        for batch in chunks(tag_rows):
            conn.execute(insert(tag_assignments), batch)
    return {"source":source, "items":len(items), "tagged_items":len({k for k, _, _ in labels}),
            "distinct_tags":len({(c, v) for _, c, v in labels}), "assignments":len(labels)}
