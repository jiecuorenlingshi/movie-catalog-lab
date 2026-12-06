"""Streamlit UI smoke test; does not submit edits or retrain."""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
os.environ.setdefault("OPENBLAS_NUM_THREADS", "4")

from streamlit.testing.v1 import AppTest

app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=45).run()
assert not app.exception, [e.message for e in app.exception]
tabs = [tab.label for tab in app.tabs]
assert tabs == ["为你推荐", "相似电影", "评分记录", "实验结果", "数据与版本"]
app.selectbox(key="user_id").select(10).run()
assert not app.exception, [e.message for e in app.exception]
app.radio(key="mode").set_value("仅口味匹配").run()
assert not app.exception, [e.message for e in app.exception]
app.radio(key="mode").set_value("统一热门惩罚").run()
assert not app.exception, [e.message for e in app.exception]
app.multiselect(key="genre_filter").set_value(["科幻"]).run()
assert not app.exception, [e.message for e in app.exception]
result = {"passed": True, "tabs": tabs, "checks": ["initial render", "user change", "plain mode", "uniform mode", "genre filter"],
          "database_edits_submitted": False}
(ROOT / "artifacts" / "ui_smoke_test.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(result, ensure_ascii=False), flush=True)
