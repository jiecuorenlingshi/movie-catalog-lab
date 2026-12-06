"""Local research demonstration. Run: python -m streamlit run app.py"""
from __future__ import annotations

import os
os.environ.setdefault("OPENBLAS_NUM_THREADS", "4")

import json
from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st

from engine.data import ARTIFACTS, ROOT, load_dataset
from engine.models import ItemKNN
from engine.ranking import BIN_NAMES, distance, distribution, rerank
from engine.store import Store

st.set_page_config(page_title="电影口味实验室", page_icon="🎞️", layout="wide", initial_sidebar_state="expanded")
st.markdown("""<style>
.block-container {max-width:1260px;padding-top:1.5rem;padding-bottom:3rem;}
h1 {font-weight:750!important;letter-spacing:-.045em!important;}
[data-testid="stMetric"] {padding:.8rem 1rem;border:1px solid #dedbd2;border-radius:12px;background:#fffdf9;}
[data-testid="stMetricValue"] {font-size:1.7rem!important;}
[data-testid="stSidebar"] {border-right:1px solid #ddd8cb;}
[data-testid="stSidebar"] .block-container {padding-top:2rem;}
[data-testid="stTabs"] {margin-top:1.2rem;}
div[data-testid="stVerticalBlockBorderWrapper"] {background:#fffdf9;}
</style>""", unsafe_allow_html=True)

GENRE_ZH = {"unknown": "未知", "Action": "动作", "Adventure": "冒险", "Animation": "动画", "Children's": "儿童",
            "Comedy": "喜剧", "Crime": "犯罪", "Documentary": "纪录片", "Drama": "剧情", "Fantasy": "奇幻",
            "Film-Noir": "黑色电影", "Horror": "恐怖", "Musical": "歌舞", "Mystery": "悬疑", "Romance": "爱情",
            "Sci-Fi": "科幻", "Thriller": "惊悚", "War": "战争", "Western": "西部"}


@st.cache_resource
def resources(model_path, database_url):
    return ItemKNN.load(ROOT / model_path), load_dataset(), Store(database_url)


latest_path = ARTIFACTS / "latest.json"
st.sidebar.markdown("## 电影口味实验室")
st.sidebar.caption("电影口味匹配研究初版 · T2")
if not latest_path.exists():
    st.title("先准备一次真实数据实验")
    st.info("尚未发现训练结果。请运行项目内的“训练与实验.cmd”，完成后刷新。")
    st.code("python -m engine.cli run")
    st.stop()

manifest = json.loads(latest_path.read_text(encoding="utf-8"))
model, data, store = resources(manifest["model_path"], os.getenv("CATALOG_DATABASE_URL"))
out = ROOT / manifest["output_dir"]
titles = data.movies.set_index("movie_id").title.to_dict()
genre_lookup = data.genres.set_index("genre_id").name.to_dict()
movie_genre_names = {int(i): [GENRE_ZH.get(genre_lookup[g], genre_lookup[g]) for g in group.genre_id] for i, group in data.movie_genres.groupby("movie_id")}

user_id = st.sidebar.selectbox("选择评分用户", list(range(1, model.ratings.shape[0] + 1)),
                              format_func=lambda u: f"用户 {u:03d} · {int((model.ratings[u-1] > 0).sum())} 条历史评分", key="user_id")
u = user_id - 1
st.sidebar.markdown("**你的热门偏好**")
for label, fraction in zip(BIN_NAMES, model.profiles[u]):
    st.sidebar.progress(float(fraction), text=f"{label} {fraction:.0%}")
st.sidebar.caption("根据该模型中你评为 4—5 星的电影估计，少量记录采用平滑。")
st.sidebar.divider()
st.sidebar.caption("MovieLens 100K · 历史电影数据\n\n模型学习的是评分记录中的偏好，不代表客观质量或真实观看概率。")

st.caption("T2 / MOVIE TASTE LAB")
st.title("找到和你合拍的下一部电影")
st.write("用真实评分理解口味，在热门与小众之间找到适合你的选择。")
counts = store.summary()
cols = st.columns(4)
for column, label, value in zip(cols, ["评分用户", "电影", "真实评分", "评分关系密度"],
                              [f"{counts['users']:,}", f"{counts['movies']:,}", f"{counts['ratings']:,}", f"{counts['ratings']/(counts['users']*counts['movies']):.2%}"]):
    column.metric(label, value)
if store.run_stale(manifest["serving_run_id"]):
    st.warning("评分已经变化，当前显示的仍是旧模型。新评分电影会从候选中排除；请到“数据与版本”重新训练以更新口味和预测。")

recommend_tab, similar_tab, history_tab, experiment_tab, version_tab = st.tabs(["为你推荐", "相似电影", "评分记录", "实验结果", "数据与版本"])

with recommend_tab:
    controls = st.columns([2, 1])
    mode = controls[0].radio("推荐方式", ["个人热门校准", "仅口味匹配", "统一热门惩罚"], horizontal=True, key="mode")
    k = controls[1].selectbox("推荐数量", [6, 10, 20], index=1, key="recommend_k")
    if mode == "个人热门校准":
        beta = st.slider("热门偏好匹配力度", 0.0, 0.5, float(manifest["parameters"]["beta"]), 0.05, key="beta_demo")
        gamma = 0.0
    else:
        beta = 0.0
        gamma = float(manifest["parameters"]["gamma"]) if mode == "统一热门惩罚" else 0.0
    with st.expander("按类型筛选"):
        filters = st.multiselect("希望包含的类型（选择多个时，符合任一类型即可）", sorted(set(GENRE_ZH.values())), key="genre_filter")
    allowed = None
    if filters:
        allowed = np.array([bool(set(movie_genre_names.get(i + 1, [])) & set(filters)) for i in range(data.shape[1])])
    history = store.user_history(user_id)
    seen = model.ratings[u] > 0
    seen = seen.copy()
    seen[history.movie_id.to_numpy(int) - 1] = True
    predictions = model.predict_user(u)
    recommended = rerank(predictions, seen, model.counts, model.bins, model.profiles[u], k=k, beta=beta, gamma=gamma, allowed=allowed)
    if not recommended:
        st.info("当前条件下没有未评分候选。可以减少类型限制，或查看其他用户。系统不会自动放宽你的条件。")
    else:
        st.caption("列表排除了你已经评分的电影。个人预测仍为五星制估计；调整顺序不会修改电影原分或个人预测。")
        columns = st.columns(2, gap="large")
        for number, item in enumerate(recommended):
            movie = item["movie_id"]
            i = movie - 1
            explanation = model.explain(u, i)
            with columns[number % 2]:
                with st.container(border=True):
                    st.caption(f"{number + 1:02d}  /  {item['popularity_bin']} · {' / '.join(movie_genre_names.get(movie, []))}")
                    st.markdown(f"#### {titles.get(movie, str(movie))}")
                    average = float(model.ratings[:, i].sum() / max(1, model.counts[i]))
                    st.markdown(f"**个人预测 {explanation['display_rating']:.2f} / 5**　 ·　总体均分 {average:.2f}")
                    st.caption(f"{int(model.counts[i])} 位评分用户 · {explanation['neighbor_count']} 部历史电影参与预测")
                    with st.expander("为什么推荐给我"):
                        if explanation["fallback"]:
                            st.write("相似评分依据不足，本次使用用户与电影的偏置估计。")
                        else:
                            rows = []
                            for term in explanation["contributions"]:
                                rows.append({"历史电影": titles[term["movie_id"]], "你的评分": term["rating"],
                                             "相似度": round(term["similarity"], 4), "共同评分人数": term["common_users"],
                                             "预测贡献": round(term["contribution"], 4)})
                            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
                        st.caption(f"偏置基准 {explanation['baseline']:.4f} + 历史贡献 = 原始预测 {explanation['raw_prediction']:.4f}。共同评分人数是证据量，不是概率。")
        st.markdown("**这次的热门与小众分布**")
        selected = [r["movie_id"] - 1 for r in recommended]
        chart = pd.DataFrame({"你历史喜欢的电影": model.profiles[u], "本次推荐": distribution(selected, model.bins)}, index=BIN_NAMES)
        st.bar_chart(chart, height=230, stack=False)
        st.caption("本页采用全量历史评分训练的独立演示模型。严格保留测试集的算法结果在“实验结果”中查看。")

with similar_tab:
    st.markdown("**从一部电影出发，查看相似关系及其依据。**")
    movie_id = st.selectbox("选择电影", list(titles), format_func=lambda i: f"{i} · {titles[i]}", key="similar_movie")
    neighbors = store.similar_movies(manifest["serving_run_id"], movie_id)
    if neighbors.empty:
        st.info("共同评分证据不足，没有满足阈值的相似电影。")
    else:
        st.dataframe(neighbors.rename(columns={"neighbor_id": "电影编号", "title": "相似电影", "similarity": "相似度", "common_users": "共同评分人数"}), hide_index=True, width="stretch")
    st.caption("相似度使用评分偏置校准和共同评分人数收缩；只展示正相似关系。")

with history_tab:
    st.markdown(f"**用户 {user_id:03d} 的当前评分记录**")
    st.dataframe(history.rename(columns={"movie_id": "电影编号", "title": "电影", "rating": "评分", "timestamp": "评分时间戳"}), hide_index=True, width="stretch", height=350)
    with st.form("rating_form"):
        st.write("新增或修改一条评分")
        update_movie = st.selectbox("评分电影", list(titles), format_func=lambda i: f"{i} · {titles[i]}", key="update_movie")
        new_rating = st.select_slider("你的评分", options=[1, 2, 3, 4, 5], value=4)
        submitted = st.form_submit_button("保存评分", type="primary")
    if submitted:
        store.set_rating(user_id, update_movie, new_rating)
        st.session_state["saved_rating"] = True
        st.rerun()
    if st.session_state.pop("saved_rating", False):
        st.success("已保存。旧模型已标记过期，已冻结的实验数据保持不变。")

with experiment_tab:
    st.markdown("**同一批用户、同一划分、完整候选范围下的六组对比**")
    st.caption("初版采用一个随机种子和有限参数搜索。以下均为真实计算结果，不是预设的效果展示。")
    results = json.loads((out / "test_results.json").read_text(encoding="utf-8"))
    compare = pd.read_csv(out / "comparison.csv")
    c_value, e_value = results["C"], results["E"]
    stats = st.columns(3)
    stats[0].metric("个人热门校准 NDCG@10", f"{e_value['ndcg@10']:.4f}", f"{e_value['ndcg@10']-c_value['ndcg@10']:+.4f} 相对校准前")
    stats[1].metric("热门偏好校准差异", f"{e_value['calibration_distance@10']:.4f}", f"{e_value['calibration_distance@10']-c_value['calibration_distance@10']:+.4f}", delta_color="inverse")
    stats[2].metric("参与评价用户", str(e_value["evaluated_users"]))
    selected_columns = ["method", "name", "ndcg@10", "recall@10", "calibration_distance@10", "catalog_coverage@10", "tail_share@10", "rmse"]
    st.dataframe(compare[selected_columns], hide_index=True, width="stretch")
    metric = st.selectbox("图表指标", ["ndcg@10", "recall@10", "calibration_distance@10", "catalog_coverage@10", "tail_share@10"], key="metric")
    st.bar_chart(compare.set_index("name")[[metric]], height=270)
    st.caption("校准差异越低越接近历史偏好；冷门占比和覆盖率用于描述分布，不能单独证明推荐更好。C、D、E 使用相同预测评分，因此评分 RMSE 相同。")
    st.markdown("**不同口味人群的效果**")
    groups = []
    for code in ["C", "D", "E"]:
        for name, values in results[code]["groups"].items():
            groups.append({"方法": code, "口味倾向": name, "用户数": values["users"], "NDCG@10": values["ndcg@10"], "校准差异": values["calibration_distance@10"]})
    st.dataframe(pd.DataFrame(groups), hide_index=True, width="stretch")
    with st.expander("稀疏性、稳定性与数据结构实验"):
        if (out / "ablation.csv").exists():
            st.write("区分评分偏置校准与弱证据预测收缩的作用")
            st.dataframe(pd.read_csv(out / "ablation.csv"), hide_index=True, width="stretch")
        for filename, label in [("sparsity.csv", "评分保留比例实验"), ("stability.csv", "移除约 5% 训练评分后的 Top10 稳定性")]:
            if (out / filename).exists():
                st.write(label)
                st.dataframe(pd.read_csv(out / filename), hide_index=True, width="stretch")
        if (out / "structure_benchmark.csv").exists():
            benchmark = pd.read_csv(out / "structure_benchmark.csv")
            st.write("相同数据下的两种存储结构")
            aggregate = benchmark.groupby(["case", "level", "structure"], as_index=False)[["density", "build_ms", "memory_mib", "lookup_median_us", "common_users_median_us", "update_median_us"]].median()
            st.dataframe(aggregate, hide_index=True, width="stretch")
            st.caption("内存为结构本身的估算占用，不是整个进程；更新耗时不包含模型重训。")
        if (out / "database_benchmark.json").exists():
            st.write("独立 SQLite 副本上的电影评分查询索引对比")
            st.json(json.loads((out / "database_benchmark.json").read_text(encoding="utf-8")))
    with st.expander("参数选择、置信区间与评价边界"):
        st.json(manifest["parameters"])
        st.json(json.loads((out / "paired_bootstrap.json").read_text(encoding="utf-8")))
        st.json(json.loads((out / "explanation_audit.json").read_text(encoding="utf-8")))
        st.write("使用已观察评分做静态离线评价。未评分内容不是已确认负例；本实验无法证明已消除评分自选择偏差。")
    st.download_button("下载算法对比结果 CSV", (out / "comparison.csv").read_bytes(), file_name="电影推荐初版对比.csv", mime="text/csv")

with version_tab:
    st.markdown("**数据和模型版本**")
    st.write(f"当前数据库：{store.engine.dialect.name}；数据清洗后原始记录：{data.report['clean_rows']:,} 条。")
    st.caption("PostgreSQL 连接通过环境变量配置，建表脚本位于 sql/postgresql_schema.sql。当前初版已实际验证 SQLite；未连接外部 PostgreSQL 服务。")
    st.json({"演示模型": manifest["serving_run_id"], "实验编号": manifest["study_id"], "模型已过期": store.run_stale(manifest["serving_run_id"]), "结果目录": manifest["output_dir"]})
    st.write("重新训练会从当前数据库生成新快照，保留旧实验，并重新运行初版参数搜索、测试和稳健性实验。")
    if st.button("重新训练并生成新版本", key="retrain"):
        from engine.pipeline import run_pipeline
        with st.status("正在运行完整初版流程……", expanded=True) as status:
            run_pipeline(progress=st.write)
            status.update(label="新版本已生成", state="complete")
        st.cache_resource.clear()
        st.rerun()
    with st.expander("清洗记录"):
        st.json(data.report)
    st.caption("数据来源：GroupLens MovieLens 100K。仅供课程研究；原始数据不随源码重新分发。")
