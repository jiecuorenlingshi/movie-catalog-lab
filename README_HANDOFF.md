# T2 电影相似推荐｜小组交接

项目使用 MovieLens 100K 的 943 位用户、1,682 部电影和 10 万条评分。先用四种结构比较评分关系操作，再用数据库保存用户和电影邻居。网页提供电影漫游、相似用户、个人推荐和改分后的推荐解释。

## 1. 获取和协作

合并前，在小组仓库的本地副本中执行以下命令。把最后一行的分支名称改成自己的任务名。合并后直接从最新 main 开分支即可。

```powershell
git fetch https://github.com/zhe293/movie-catalog-lab.git t2-team-handoff
git switch -c feature/my-task FETCH_HEAD
```

ZIP 解压后可直接阅读和运行。需要协同提交时使用 Git 副本，按功能提交到自己的分支并向小组仓库 main 发起 PR。修改前先检查 git status。不要提交本地账号库、恢复码、原始评分、个人导入记录、密钥、日志、虚拟环境或海报缓存。

## 2. 从空目录启动

在项目根目录用 PowerShell 运行。交接验证环境为 Windows 11、Python 3.13。每个组员用自己的本地 SQLite 库。首次训练前确认环境变量 CATALOG_DATABASE_URL 没有指向共享库。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m engine.cli run
.\.venv\Scripts\python.exe -m engine.web --port 8501
```

打开 [本机网站](http://127.0.0.1:8501/)，首次在本机设置管理员。训练完成后再次启动只需最后一条命令。已有旧实验目录的成员请先备份数据库和 artifacts，在独立副本生成新版模型。

首次运行会下载 [GroupLens 官方数据](https://files.grouplens.org/datasets/movielens/ml-100k.zip)。若网络或证书校验失败，可将官方压缩包放在 data/ml-100k.zip，随后重新运行训练命令。交接实测包 SHA-256 为 `50D2A982C66986937BEB9FFB3AA76EFE955BF3D5C6B761F4E3A7CD717C6A3229`。请遵守 [数据使用条件](https://files.grouplens.org/datasets/movielens/ml-100k-README.txt)。

中文译名、简介与来源信息在 web/assets。可选运行 `.\.venv\Scripts\python.exe scripts/cache_posters.py` 缓存可用海报，下载缺失时页面显示文字封面。

## 3. 从哪里改

| 工作 | 入口 | 验收 |
|---|---|---|
| 评分关系 | [四种结构](engine/structures.py)、[计时](engine/benchmark.py) | 矩阵、双向哈希表、双向有序数组和位图的查询、更新与两类 Top-10 一致。位图适用 1～5 整数评分 |
| 数据库 | [表定义](engine/store.py)、[建表 SQL](sql/postgresql_schema.sql)、[训练发布](engine/pipeline.py) | 核对当前版本的三张关系表，避免多次训练累计计数 |
| 电影相似 | [Bias-ItemKNN](engine/models.py)、[漫游](web/cinema.js) | 选 ID 50，查看 ID 172 和共同评分人数。movie_similarities 有 134,522 行 |
| 首页推荐 | [EASE](engine/ease.py)、[接口](engine/web.py)、[页面](web/app.js) | 4 星及以上作为正反馈，λ=300。无正向信号回退热门。ease_relations 保存 72,350 条正向关系，排序使用完整有符号权重。星级单独预测 |
| 相似用户 | [UserKNN 与偏置版](engine/userknn.py)、[在线匹配](engine/peers.py)、[页面](web/peers.js) | user_similarities 有 71,883 行。注册用户匹配匿名参考用户，至少共同评分 10 部且正相似，最多取 80 人，页面展示前 8 人 |
| 账号与评分 | [登录](engine/auth.py)、[观影档案](engine/personal.py) | 用独立账号检查评分、收藏和登录隔离。个人改分实时更新输入，模型训练快照独立保存 |

## 4. 实验和报告

[报告指南](docs/T2项目介绍与实验报告写作指南.md) · [性能图表](docs/评分关系性能实验.md) · [96 行计时](results/structure_benchmark.csv) · [八模型对照](results/userknn/comparison.csv) · [262 组用户模型调参](results/userknn/validation.csv) · [配对检验](results/userknn/paired.csv)

results 是交接时保存的汇总快照。新训练在 artifacts 下生成独立目录，由 latest.json 指向当前版本。结构实验每组重复三次，机器不同耗时会变化。单独运行 benchmark 只刷新 artifacts 根目录，完整训练会把结果写入实验室读取的版本目录。

先完成第 2 节训练。需要重新生成八模型完整评估时，按以下顺序执行，期间保持同一训练版本。

```powershell
.\.venv\Scripts\python.exe -m scripts.evaluate_four
.\.venv\Scripts\python.exe -m scripts.review_all
.\.venv\Scripts\python.exe -m scripts.review_userknn
.\.venv\Scripts\python.exe -m scripts.audit_userknn
```

首步生成四模型复核参照，第二步生成六模型结果，第三步训练并评价两个用户模型，最后生成 userknn/comparison.csv 和配对检验。随机划分以 69,572 条训练、14,577 条验证、15,851 条测试，锁定参数后合并训练与验证，920 位用户参与排序评价。EASE 的 NDCG@10 为 0.3640，Bias-UserKNN 为 0.0997。网站演示模型使用全量数据。稳定性主表采用 5% 评分扰动，解释移除实验统计名次下降。智能体路线留空。

## 5. 修改后验证

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests
.\.venv\Scripts\python.exe -m pip install playwright
.\.venv\Scripts\python.exe scripts/check_ease_login.py
```

浏览器测试使用本机 Edge 和临时账号库。手动验收时可先给《星球大战》打 3 星再改为 5 星，检查首页切换和推荐依据。再给多部热门片评分，在相似用户页对比共同影片与邻居贡献。管理员可在实验室展开详细实验，检查四种结构的 32 行汇总。
