# T2 电影相似推荐｜EASE 接入现有网站与数据库方案

确定日期 2026-12-11 · 实施前设计与现状核查

已确定用 EASE 负责首页个性化排序。下文标为“拟新增”“建议”的内容均待实施。本次核查没有替换网站模型、改数据库结构或发布服务。

## 1. 先确定各模块的职责

| 用户操作 | 当前实现 | 建议接入后 |
|---|---|---|
| 打开首页 | Bias-ItemKNN 算星级，再按个人热度偏好重排 | 有有效高分记录时用 EASE，按关联得分从高到低排列 |
| 首次使用或没有高分 | 个人档案有原有的偏好逻辑 | 按评分人数推荐，页面标明“热门推荐”，提供评分入口 |
| 查看详情 | 展示预测星级、评分人数、邻居贡献 | 分开显示“推荐理由”“我的评分”“总体均分”和可选的“预测星级” |
| 点开电影漫游 | 数据库按版本查询 ItemKNN 相似关系 | 默认保留相似电影，增加可切换的 EASE 关联电影视图 |
| 评分、改分、导入、纠正匹配 | 演示用户与个人档案走不同的存储路径 | 保存成功后重算该用户的 EASE 输入，更新排序及解释 |
| 查看实验室 | 读取旧版 A–F 比较和当前运行目录的实验表 | 增加新版离线实验视图，区分指标、训练范围和算法编号 |

**首版建议保留当前星级预测器。** 对 MovieLens 用户复用校准 ItemKNN，对个人档案复用 PersonalTaste。新方案可以暂时只显示我的评分和总体均分。若以后单独引入 Bias-MF，需要训练全量模型并解决新账号缺少用户向量的问题。当前离线测试权重只用于评估。

### 选择依据

冻结实验位于 [review_v2](../results/review_v2/)。在 920 名可评价用户的随机划分中，EASE 的 NDCG@10 为 0.3640，Recall@10 为 0.3078，HR@10 为 86.09%。5% 扰动下平均 Jaccard@10 为 0.7575。时间划分仅有 76 名可评价用户，EASE 与改进版 Bias-ItemKNN 的 NDCG@10 差值为 0.0126，配对 95% 区间为 −0.0468 至 0.0704。网站采用 EASE 的主要依据是本项目的排序结果及其逐片贡献能力。全量训练后的线上效果另行验证。

## 2. 当前代码定位与修改清单

| 文件或函数 | 计划改动 | 验收重点 |
|---|---|---|
| [scripts/review_additions.py](../scripts/review_additions.py) 的 Ease | 将训练、推理核心提取到拟新增的 engine/ease.py，离线脚本改为导入同一实现 | 同一输入产生相同分数、权重方向和排序 |
| [engine/models.py](../engine/models.py)、[engine/ranking.py](../engine/ranking.py) | 继续提供原星级模型和候选筛选函数，新增独立 EASE 排序分支 | 不把 EASE 分数裁到 1–5，也不重复叠加热门校准 |
| [engine/pipeline.py](../engine/pipeline.py) 的 run_pipeline | 在冻结离线测试之后，从受管评分快照训练全量 EASE，导出文件、登记新 run、写关联和推荐结果 | 原有 ItemKNN 文件、版本及相似关系仍可加载 |
| [engine/cli.py](../engine/cli.py)、[scripts/start_demo.py](../scripts/start_demo.py) | 检查首次启动、已有旧模型、重训三条路径，提供独立的 EASE 构建命令或并入完整训练 | 仅 prepare 不足以生成网站模型；启动检查应验证实际文件及版本 |
| [engine/store.py](../engine/store.py)、[sql/postgresql_schema.sql](../sql/postgresql_schema.sql) | 用 SQLAlchemy 定义新表和查询，保留旧表，补建表升级路径并重新导出 PostgreSQL DDL | SQLite 旧库可升级，按 run_id 隔离，重试无重复 |
| [engine/personal.py](../engine/personal.py) 的 PersonalLibrary、PersonalTaste | 复用已匹配的评分、已看掩码和去重规则，单独构建高分输入 | 标记“想看”、收藏、未匹配电影不会自动变成高分 |
| [engine/web.py](../engine/web.py) 的 Cinema | 修改 reload、for_account、recommendations、detail、similar、bootstrap、analysis、experiments 和缓存失效逻辑 | 首页、详情、相似电影、导入后刷新均取正确版本 |
| [web/index.html](../web/index.html)、[web/app.js](../web/app.js)、[web/cinema.js](../web/cinema.js) | 改推荐方式、卡片、详情解释、漫游入口和实验图表 | EASE 权重不标为星级、概率或余弦相似度 |
| [web/diary.js](../web/diary.js)、[web/accounts.js](../web/accounts.js) | 导入、删除、切换账号后刷新列表，防止较早请求覆盖新档案 | 两个账号使用相同档案编号 0 也不会互相读到缓存 |
| [tests/test_web.py](../tests/test_web.py)、[tests/test_cinema.py](../tests/test_cinema.py)、拟新增 tests/test_ease.py | 补充数值一致性、数据库、新旧服务入口、账号隔离、回滚测试 | 用数据库副本测试，不向原有评分写入测试数据 |

**现存启动阻塞**：本地缺少 engine/auth.py，engine/web.py 启动时仍会导入它。需先取得与当前接口兼容的账号模块，核对登录、两步验证、会话、权限和账号隔离。历史快照中的旧账号实现与当前接口不完全匹配。此前的 .venv/local_preview.py 是临时只读入口，拒绝 POST，不能承担正式写入演示。可先独立实施训练与数据库部分，正式联调需恢复完整启动链路。

## 3. 从离线验证到网站模型

### 3.1 输入数据与编号

1. 从 Store.read_ratings() 读取当前受管评分快照，记录数据摘要、评分条数、电影目录和构建时间。首次标准数据为 943 名用户、1,682 部电影、100,000 条评分。若数据有变，以实际快照为准。
2. 固化电影编号数组及反向索引。当前 MovieLens 目录的数组下标为 movie_id 减 1。加载时验证编号顺序、唯一性和维数，避免个别电影错位。用户编号 0 表示当前登录账号的个人档案，不能作为数组下标减 1。
3. 用 X[u,i] = 1(评分 ≥ 4) 构建高分矩阵。低分不提供正向输入，低分电影依然从待推荐目录排除。个人档案用于各自的推理，默认不并入公共模型训练。
4. 测试集使用原冻结划分，网站模型使用全量受管评分。正则系数取 [验证记录](../results/review_v2/locked.json) 中的 reg=300。文件中的 alpha 和 weight 属于 Bias-ItemKNN+。

### 3.2 训练和导出

按离线实现计算 G = XᵀX + 300I，P = G⁻¹，B[j,i] = −P[j,i] / P[i,i]，并将主对角线置零。B 的行 j 表示历史来源电影，列 i 表示目标电影。预测为 s = xB。

建议先沿用离线 float64 精度，1,682 × 1,682 个权重约占 21.6 MiB。验证 Top-K 一致性后再考虑 float32。保存完整带符号矩阵，不能只导出正向邻居。

每个训练版本导出 ease_serving.npz，包含 B、电影编号顺序、评分人数、高分人数、阈值、正则系数及格式版本。模型清单另存文件摘要、数据摘要、样本量、版本号。加载时禁用 pickle，检查维数、有限值、零对角线、编号及文件摘要。无需向浏览器发送完整矩阵。

### 3.3 发布和回滚

现有 artifacts/latest.json 中的 model_path 由 ItemKNN.load 读取，serving_run_id 被 similar() 用来查旧相似表。保留这两个字段，拟增加 ranking_model 对象，包含 kind、run_id、path、sha256、dataset_hash、threshold、regularization 和 schema_version。

1. 新训练写入独立目录，文件先写临时名，校验后原子改名。
2. 创建独立的 model_runs 记录，写入关联与演示推荐，完成行数、外键、排名和样例重算检查。导入失败回滚，同一版本重试应在事务内替换该版本结果。
3. 对照快照摘要确认训练期间公共评分未变化，再原子替换 latest.json。新版本可用前，旧版本继续服务。保留上一份清单。
4. Cinema.reload() 一次性验证并切换整个模型组合，清空相关档案缓存。新文件损坏时保留最后可用版本，首次启动遇到旧清单可继续使用原推荐模式，界面显示实际算法。
5. 回滚时切回旧清单并刷新缓存。历史模型、评分和个人档案予以保留。

## 4. 数据库如何接入

### 4.1 为什么要单独保存 EASE 关系

现有 movie_similarities 限定 0 < similarity ≤ 1，包含共同评分人数及邻居名次。EASE 可有负权重、方向性和不同数值范围。将两类关系分开，可以同时支持原来的“相似电影”和新的“关联电影”。

以下为拟议 DDL，供实现时对照 SQLAlchemy 元数据。此次未执行。

~~~sql
CREATE TABLE ease_relations (
    run_id          TEXT NOT NULL REFERENCES model_runs(run_id),
    source_movie_id INTEGER NOT NULL REFERENCES movies(movie_id),
    target_movie_id INTEGER NOT NULL REFERENCES movies(movie_id),
    weight          REAL NOT NULL CHECK (weight > 0),
    relation_rank   INTEGER NOT NULL CHECK (relation_rank BETWEEN 1 AND 50),
    PRIMARY KEY (run_id, source_movie_id, target_movie_id),
    UNIQUE (run_id, source_movie_id, relation_rank),
    CHECK (source_movie_id <> target_movie_id)
);
~~~

- 每个来源电影按 B[source,target] 降序、目标电影编号升序取最多 50 条正向关系。唯一约束已覆盖按版本、来源和排名查询。最多 84,100 条，实际数量由正向权重决定。
- 查询“喜欢这部电影还可以看什么”取矩阵的一行。解释“为什么推荐这部电影”取目标列与当前用户输入相乘。两种方向不能互换。负项和未进 Top50 的项仍需参与完整推理。
- 如果页面需要共同高分人数，另用 XᵀX 的非对角元素统计，字段标明“共同高分人数”。现有共同评分人数包含低分，含义不同。
- 当来源电影没有正向边时，可明确切换为原 KNN 相似电影，或显示未找到关联结果。

### 4.2 关联电影查询示例

~~~sql
SELECT m.movie_id, m.title, e.weight, e.relation_rank
FROM ease_relations AS e
JOIN movies AS m ON m.movie_id = e.target_movie_id
WHERE e.run_id = :run_id
  AND e.source_movie_id = :movie_id
ORDER BY e.relation_rank
LIMIT :limit;
~~~

建议在 Store 中增加 save_ease_relations 和 related_movies，参照现有 save_model_relations、similar_movies。计算端从零基下标转换为真实数据库 ID 后再入库。

### 4.3 推荐结果保存

对 MovieLens 演示用户复用 recommendation_results，以独立 EASE run_id 保存每个用户前 20 项，最多 18,860 条。selection_objective 存 EASE 排序分数；raw_prediction 可留空或存单独星级模型输出，解释 JSON 明确 score_kind、star_model、source_ids、关键贡献和剩余贡献合计。修改旧读取方对空值及旧字段的兼容处理。

现有 Store.save_recommendations 接受从 0 开始的演示用户下标，内部加 1。个人档案按当前账号实时计算，禁止将 user=0 当作公共演示用户写入。若需要持久化个人推荐，应设计带 account_id、档案版本和模型版本的独立缓存及删除策略。

## 5. 用户请求、评分和解释

### 5.1 首页请求

保留 GET /api/recommendations 的 user、genre、k，增加 mode=ease。由 bootstrap 返回默认模式及当前可用模式。旧 personal、taste、penalty 模式仍可显式使用。前端旧设置应检查版本，避免自动把个人热门校准叠加到 EASE 上。

1. 演示用户读 Store.user_history；个人用户读当前账号已匹配的档案及 PersonalTaste.seen。导入记录去重沿用现有匹配规则，按最近的有效评分取值。
2. 从历史中取 ≥4 星电影，累加对应的 B 行。新用户无有效正向输入，或所有可用候选均无有效信号时，回退到评分人数排序。返回实际采用的算法和回退原因。
3. 先排除已评分、个人已看和重复条目，排除训练目录无记录的电影，应用类型过滤，再按完整分数降序取 K 项，同分按电影编号升序。可复用 ranking.candidate_pool。候选不足按实返回，空结果不放宽用户筛选。
4. 返回 movie.id、title、poster、rank、ranking_model、ranking_score、可空的 prediction、prediction_model、fallback_reason 和版本。保留原有卡片需要的电影类型及观看入口。ranking_score 只用于排序，不能显示成“4.8星”或“喜欢概率”。

### 5.2 详情解释

GET /api/movie 与首页传递相同的用户、模式和模型版本。把星级解释与推荐理由拆成两个对象。对目标电影 i，历史 j 的贡献等于 x[j] × B[j,i]。展示最多 3 部正向贡献最高的已评分电影，附本人评分和贡献值。其余正负贡献合计随结果返回，用于核对总分。热门回退显示评分人数，没有正向依据时不编造原因。

现有 web/app.js 的 renderMovie 依赖 baseline、display_rating、similarity 和 common_users。为 EASE 另写渲染分支，避免将原始相似度模板用到关联权重。web/cinema.js 的轮播和漫游卡片要处理缺少预测星级的情况。

### 5.3 写入后的变化

| 操作 | 应触发的行为 |
|---|---|
| 从 3 星改到 5 星 | 新增该电影的权重行，过滤该电影，刷新推荐和解释 |
| 从 5 星改到 2 星 | 移去该行，该电影仍属于已评集合 |
| 从 4 星改到 5 星 | 正向输入不变，评分显示更新；推荐顺序可能不变 |
| 评分删除、导入、重新匹配 | 重新生成该档案的评分和已看掩码，丢弃过期请求 |
| 公共评分被管理员修改 | 当前用户实时重算，公共关联权重标记待更新；重训后再发布新版本 |

当前 predictions 使用缓存，for_account 会复制上下文。建议缓存键包含模型版本、账号作用域、用户编号和档案修订号。个人记录变化只失效自己的缓存，公共版本更新同步失效所有旧上下文。评分写入失败时保持旧列表并提示错误。账号权限沿用 authorized_app。

## 6. 实验室、测试和上线顺序

原实验中的 E 表示个人热门校准。新复评中的 G 表示 EASE，H 表示 Bias-ItemKNN+。用算法名称和实验版本映射展示，不能把旧 E 的成绩贴给 EASE。修改 Cinema.experiments、analysis 和前端实验表，读取 review_v2 的 summary.csv、stability.csv、temporal.csv、explanations.csv。更新导出白名单和对应文件映射，个人历史和逐用户数据不放到公共导出。分开显示原随机划分、时间复核和网站全量模型。旧 5% 实验与新多档扰动表的列结构不同。

建议按下列顺序验收：

1. **数值复现**。用同一冻结划分、阈值和 λ 重放已保存的逐用户结果，检查 Top10 指标、稳定并列排序、编号转换及对角线。全量演示模型另存。
2. **数据库**。在副本中升级，检查版本隔离、外键、同一来源排名唯一、最多 50 条、同分顺序和空结果。抽查《重庆森林》编号 1129 的数据库行与矩阵来源行一致。
3. **接口**。核对首页和详情的模型版本；贡献和与原始分数差值不超过 1e-5。覆盖冷启动、类型限制、全部已看、未知 ID、混合正负权重和改评分。
4. **页面**。验证中英文搜索、首页、详情、漫游、导入、切换档案和管理员实验室。重点检查预测星级、EASE 权重和实际个人评分各自的标签。
5. **权限和故障**。检查普通账号不能访问其他档案或触发重训。模拟模型文件损坏、入库中断和回滚，检查上一版本仍可查询。

## 7. 对照课程第一部分的核查结果

题目写的是“相似用户或电影检索”，完成相似电影检索即可。下表记录接入前状态，不能将拟议 EASE 功能计为已交付。

| 要求 | 当前证据 | 判定 |
|---|---|---|
| 两种及以上关系表示 | [structures.py](../engine/structures.py) 的 DenseRatings 保存评分矩阵和观察掩码，AdjacencyRatings 保存用户到电影、电影到用户两套哈希邻接表 | 已实现，供独立数据结构实验使用 |
| 关系查询 | 两种结构都有 get、user_ratings、common_users；观影档案和详情走 history、detail 和数据库查询 | 已实现，网页未提供任意两片共同评分用户清单 |
| 相似电影检索 | [web/cinema.js](../web/cinema.js) 漫游调用 /api/similar，Store.similar_movies 按版本查询；数据库有 134,522 条有向邻居记录，覆盖 1,473 个来源电影 | 满足二选一。并非每部电影都有可用邻居 |
| 评分更新 | 两种结构均有 set；详情评分表单提交 /api/rating；个人记录合并并失效缓存，演示用户写 ratings 并标记模型待重训 | 实现和隔离接口验证通过，正式账号版待联调 |
| 稀疏度与构建、查询、存储开销 | [benchmark.py](../engine/benchmark.py) 已提供 5 档密度、3 档用户规模、2 种结构、每组 3 次。当前运行目录缺少 structure_benchmark.csv | 缺结果与分析，需要补齐 |

**核验边界**。2026-12-11 在临时 SQLite 副本和本机隔离 HTTP 服务上核验，未加载缺失的账户模块。用户 1 返回 272 条历史记录。《重庆森林》返回 20 个相似条目。演示用户与个人档案分别提交 2 星再改为 4 星，详情回读一致，每个档案只保留一条对应记录。/api/analysis 当时只有分组和消融表。未验证线上登录或正式账号版页面写入。

### 还需要补的性能实验

- 固定 943 × 1,682 的形状，按 20%、40%、60%、80%、100% 保留评分。原始密度约 6.30%，对应密度约 1.26%、2.52%、3.78%、5.04%、6.30%；稀疏率等于 1 减密度。另做 200、500、943 用户的规模实验，分图说明。
- 在同一输入和查询序列下记录构建毫秒、单条查询、用户评分遍历、共同用户查询、余弦计算、更新的中位数和 P95，以及结构占用 MiB。矩阵按数组缓冲区计算，邻接表递归估算 Python 容器，不能描述为整个进程内存。
- 比较密度升高时两种表示的实际耗时与空间变化，给出有数据支持的适用场景。共同用户和余弦已测，现有堆测试只计预先算好分数后的选取时间。若要报告完整相似检索耗时，另计全目录相似度计算和 Top-K 选取。
- 后续可运行已有命令 python -m engine.cli benchmark。它写入 artifacts 根目录，而网站 Cinema.analysis 读取 self.out 所指的当前运行子目录。应将基于相同数据快照的结果和环境记录归档到正确版本，或调整读取入口；完整训练流程启用基准测试时也会将结果写到运行目录。实验室显示需管理员权限。
- 已完成的推荐稳定性实验测的是删减评分后推荐列表如何变化。数据结构实验测的是构建、查询和存储成本，两者应各自给出结果。课程没有要求在网站上切换两种底层结构。
