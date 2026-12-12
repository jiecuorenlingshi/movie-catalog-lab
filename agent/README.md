# 影灯 · MovieLens 电影助手

## 当前交付状态

本分支已经完成并验证以下核心功能：

- 读取 MovieLens 100K 电影、评分数据和 ItemKNN 发布模型，支持评分历史、条件推荐、相似电影和推荐依据查询。
- 支持多轮对话中的条件继承、序号引用、歧义选择和无结果处理。
- 网页版通过原站 `/agent/` 入口接入登录会话，并根据当前网站账号自己的评分、喜欢和已看记录生成个性化推荐。
- DeepSeek 兼容接口已经完成真实 API 连通和多轮对话测试；API Key 只由服务端环境变量或 `agent/.env` 读取，不应提交到 Git。
- 自动化测试已覆盖智能体对话、数据库工具、模型接口、网页会话和网站账号隔离。

仓库还保留 Terra、Agnes 和 Qwen/Ollama 的配置入口及模拟接口测试，但本次交付**没有对这些模型进行真实 API 或 GPU 实机验收**。它们属于可选扩展，不能视为本次已经验证的成果。本次交付也不包含公网部署；合并后由部署人员配置服务端 API 和运行环境。

## 网页版快速开始

浏览器打开 HTML 页面，CSS 控制样式，JavaScript 把消息发到同一个地址上的 API。原站的 `engine.web` 提供首页、静态资源和 `/api/`，页面通过 `/api/bootstrap` 和 `/api/auth/…` 建立和使用站点登录会话。通过原站 `/agent/` 入口访问时，认证网关会把当前账号标识安全传给影灯；推荐、评分历史和解释会读取该账号自己的评分、已看记录与喜欢。直接单独启动 `agent.web` 时仍可使用 `--user-id` 选择 MovieLens 演示用户，默认是 **MovieLens 演示用户 #1**。

网页助手由 `agent.web` 单独提供页面和 API。它沿用终端对话逻辑，读取现有电影数据库和 ItemKNN 发布产物，并由服务端调用模型。历史查询每轮读当前已提交评分。电影目录和类型在进程启动时读取，相似关系和预测分对应发布的模型版本。原工程将发布模型标为过期后，历史查询仍可用，推荐和相似查询需等原工程发布有效版本。追问上轮片单时使用该会话保存的原始结果。

从工程根目录运行。已有配置时保留现有 `agent/.env`。

```powershell
py -3.12 -m venv .venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
& ".\.venv\Scripts\Activate.ps1"
python -m pip install -r agent/requirements.txt
if (-not (Test-Path agent/.env)) { Copy-Item agent/.env.example agent/.env }
```

在服务端填写 `agent/.env`，配置更新后重启网页服务。

| 网页显示名 | 服务端配置 | 本次交付的验证状态 |
| --- | --- | --- |
| deepseek flash | 填写 `AGENT_DEEPSEEK_API_BASE`、`AGENT_DEEPSEEK_API_KEY` 和 `AGENT_DEEPSEEK_MODEL`，使用兼容 Chat Completions 的 HTTPS 接口。 | 已完成真实 API 连通和多轮对话测试。 |
| gpt6.1terra | 使用 `AGENT_CLOUD_API_BASE`、`AGENT_CLOUD_API_KEY` 和 `AGENT_CLOUD_MODEL`，填写供应商提供的实际接口和模型 ID。 | 仅保留配置入口和模拟测试，未由本次交付进行真实接口验收。 |
| agnes3.0flash | 使用 `AGENT_AGNES_API_BASE`、`AGENT_AGNES_API_KEY` 和 `AGENT_AGNES_MODEL`。 | 仅保留配置入口和模拟测试，未由本次交付进行真实接口验收。 |
| Qwen3.5 4B、9B | 使用 `AGENT_QWEN_API_BASE` 和 `AGENT_QWEN_API_KEY`；代码预设模型名为 `qwen3.5:4b` 和 `qwen3.5:9b`。 | 已有菜单、适配器和模拟测试；未下载模型，未启动真实 Ollama 服务，也未进行 GPU 实测。 |

从页头菜单选择已经配置的模型。Qwen3.5 的菜单可继续选择 4B 或 9B，但只有部署人员提供并验证真实服务后才可使用。下一条消息或候选选择会使用所选模型，并沿用本会话的条件、片单和近期对话。刷新恢复最近一次成功回复所用的模型。缺少配置的选项会显示为灰色。浏览器使用固定的选项 ID，模型接口地址、密钥及供应商模型 ID 只由服务端读取。

输入框上方的玻璃滑块默认选中 Fast，点击档位、拖动或用方向键都能切换。不同供应商是否接受思考强度参数取决于实际接口；部署时必须按供应商文档核对。Qwen 相关参数目前只经过代码和模拟接口测试，不能据此认定真实模型的速度、显存占用或稳定性。

发送后可点同一位置的「中断」，服务端关闭本轮模型连接并放弃本轮尚未提交的对话变更。网页只展示安全的处理阶段提示，不展示或保存供应商返回的原始隐藏思考文本。`--debug` 只用于服务端排错，并且不得记录或分享 API Key、Authorization 请求头等凭据。

```powershell
python -X utf8 -B -m agent.cli --check-data --user-id 1
python -X utf8 -B -m agent.cli --provider cloud --check-api
python -X utf8 -B -m agent.web --provider cloud --user-id 1
```

打开 [http://127.0.0.1:8510/](http://127.0.0.1:8510/)。Windows 也可用 `agent\scripts\启动网页助手.cmd --provider cloud --user-id 1`。需要换端口时加 `--port`，用终端打印的地址访问。`--debug` 在服务端显示动作、字段名、耗时及错误诊断。按 `Ctrl+C` 停止。使用 `local` 时把命令中的 `cloud` 换成 `local`。

在输入框发送问题。中文输入法组字时回车用于选字，完成后用 Enter 发送，用 Shift+Enter 换行。页面可点击待选片名，或输入“选第二个”。片单行的编号可用于追问。“重新开始”清除本会话的记录、条件和片单。刷新可恢复当前进程内最近 20 轮，同一浏览器配置的标签页共享会话，独立浏览器配置与无痕会话各自保存对话。闲置 30 分钟或重启服务后，页面会新建会话。

点击左上角「影灯」可预览并切换四款头像，选择保存在当前浏览器。发送消息后，聊天区会立即显示这条消息和「正在回复」动效。系统开启减少动态效果时显示静态提示。

网页主题沿用原站 `web/styles.css` 的炭灰、橄榄灰和深绿灰。页头、输入区和模型菜单在 Chromium 桌面浏览器使用边缘折射，配合随指针移动的高光。触屏和其他浏览器使用磨砂效果，系统开启减少动态效果时停用高光跟随、背景光流和菜单动画。动效和样式随页面同源提供，配色集中在 `agent/static/chat.css`。[Liquid Glass Components](https://github.com/jcm-developer/liquid-glass-components/tree/344ff65d2302b4282f1981aadd78e494a59bee92) · [MIT 许可](LIQUID-GLASS-LICENSE.txt)

模型服务请求失败时，原输入保留在输入框，可点击“重试”。“我心情不好，推荐一些电影”之后可以接一句“不要惊悚的”，影灯会沿用推荐任务并重新筛选。回复可以使用 Markdown 小标题、列表、强调和 emoji，片单与编号由工具提供。追问「第一部电影的推荐理由」时，影灯会说明相关评分如何影响预测。模型讲解失败时，网页用保存的邻居贡献或基线解释，并继续显示完整数值。模型服务会接收当前输入、近期对话与本轮所需的数据，可能包含片名和评分。

原站入口、代理示例、账号联调、撤回步骤和浏览器验收命令见 [网站组合并说明](网站组合并说明.md)。

## 终端版

在终端中用中文查评分历史、找相似电影、按条件生成推荐、追问推荐依据，也可以进行日常交流。每次会话绑定一个 MovieLens 历史用户编号。智能体只读访问原工程的评分数据库和 ItemKNN 演示模型，网站账号和个人观影档案暂不参与。

云端和本地后端共用一套对话逻辑。普通交流由语言模型直接起草回复。电影任务先解析动作和条件，再查询数据库或调用 ItemKNN。语言模型根据本轮返回的数据解释推荐依据、介绍结果或询问用户要选择哪部电影。终端直接按工具结果显示编号、片名和分数，让“第二部”和 `/pick 2` 对应同一份片单。回复生成失败时，终端会直接显示工具结果。

使用云端后端时，模型会收到当前输入、必要的会话状态以及用于组织回复的本轮查询结果，其中可能包含片名、评分和推荐依据。最近最多 4 轮普通闲聊会作为对话上下文发送，记录保存在当前进程内，`/reset` 会清空。

## 1. 安装依赖

从项目根目录（`agent/` 的上一级）运行下列命令。以下示例使用本项目实际验证过的 Python 3.12 虚拟环境。

```powershell
py -3.12 -m venv .venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
& ".\.venv\Scripts\Activate.ps1"
python -m pip install -r agent/requirements.txt
python -B -m agent.cli --help
```

`-B` 关闭 Python 字节码缓存，以免从 `engine/` 读取模型代码时在那里生成缓存。`agent/requirements.txt` 包含查询和推荐所需的依赖，以及运行本模块测试所需的 pytest。

## 2. 调试顺序

### 第一步，检查原工程的数据库和模型

```powershell
python -B -m agent.cli --check-data --user-id 1
```

默认读取 `data/catalog.sqlite` 和 `artifacts/latest.json`。清单需指向同一份数据库对应的 `serving_run_id` 和 `.npz` 模型。若使用其他位置，在 `agent/.env` 填写 `CATALOG_DATABASE_URL` 和 `AGENT_MANIFEST`。例如 SQLite 用 `sqlite:///D:/course-data/catalog.sqlite`，清单可用绝对路径。清单中的相对 `model_path` 以原项目根目录为基准，和原工程保持一致。

如果检查只打印“数据库可读”随后报清单或模型错误，可以在配置好语言模型后先调试历史查询。相似电影依赖清单和数据库中的相似关系。个性化推荐还需要清单指向的 NPZ。源码包通常缺少这些运行产物，可从组员处取得同一版本配套的文件，或按原项目 README 准备数据并生成模型。智能体的检查和对话都会以只读模式运行。

### 第二步，填写模型配置并单独检查 API

```powershell
if (-not (Test-Path agent/.env)) { Copy-Item agent/.env.example agent/.env }
```

打开 `agent/.env`，按所选后端填写配置。

- `cloud` 使用 `AGENT_CLOUD_API_BASE`、`AGENT_CLOUD_MODEL` 和 `AGENT_CLOUD_API_KEY`。
- `local` 需要先启动推理服务，再填写 `AGENT_LOCAL_API_BASE` 和 `AGENT_LOCAL_MODEL`。服务需要鉴权时填写 `AGENT_LOCAL_API_KEY`。

适配器使用 OpenAI-compatible Chat Completions 协议。`API_BASE` 可填写服务商给出的 API 根地址，程序会追加 `/chat/completions`。若填写的是完整接口地址，则直接使用。云端地址使用 HTTPS，本机回环地址支持 HTTP。同名终端环境变量优先于 `.env`。切换后端时使用 `--provider`，也可以配置 `AGENT_PROVIDER`。

```powershell
python -B -m agent.cli --provider cloud --check-api
python -B -m agent.cli --provider local --check-api
```

按你配置的后端执行其中一条。此模式只发送一条固定探针，报告是否收到文本和耗时。HTTP 401 优先检查密钥，404 检查 API 路径和模型名称，429 检查额度或请求频率。遇到超时可核对服务是否启动，或用 `AGENT_REQUEST_TIMEOUT` 调整超时秒数。服务只提供原生协议时，需要依据其文档在 `providers/` 增加适配。

### 第三步，调试单轮和多轮对话

```powershell
python -B -m agent.cli --provider cloud --user-id 1 --debug --ask '查我评了至少四星的科幻电影，最多五部'
python -B -m agent.cli --provider cloud --user-id 1 --debug
```

本地调试时把 `cloud` 换成 `local`。Windows 上也可以使用 `agent\scripts\启动智能体.cmd --provider local --user-id 1 --debug`，该脚本使用 `pyclass`。省略用户编号时，CLI 会在启动时询问。若需切换用户，重新启动会话。

在同一次会话中按顺序输入下面几句。影片类型和数量也可根据用户的实际记录调整。

```text
推荐五部未评分的科幻片。
改成喜剧，排除动画，数量不变。
第二部为什么推荐？
找和刚才第二部相似的电影，给三部。
把上映年份限制在 2100 年之后，其他条件不变。
```

另可单独试 `找和 Toy Story 相似的电影`。片名存在多个匹配时，用 `/pick 2` 选择第二个候选。`/reset` 清除条件与引用片单，`/help` 显示示例，`/exit` 结束。MovieLens 的“未评分”仅表示缺少该用户的评分记录。

### 断点放在哪里

| 要检查什么 | 文件和入口 |
| --- | --- |
| 请求是否发送、响应结构和错误码 | `providers/openai_compatible.py` 的 `complete` |
| 模型输出的动作和字段是否有效 | `core/conversation.py` 的 `parse_intent` |
| 条件如何继承、引用是否指向正确位置 | `core/conversation.py` 的 `execute` 和 `_reference` |
| 数据库查到了哪些记录、筛选和推荐是否正确 | `tools/catalog.py` 的 `history`、`similar` 和 `recommend` |
| 终端显示的数值和依据来自哪一条工具结果 | `core/render.py` 的 `render` 和 `evidence` |

`--debug` 在终端显示模型耗时、动作、字段名和结果数量。断点中可以查看原始 JSON，请勿分享凭据或 Authorization 请求头。

## 3. 测试与验收

```powershell
python -B -m pytest agent/tests -q -p no:cacheprovider
python -B -m agent.scripts.acceptance --provider cloud --user-id 1
python -B -m agent.scripts.acceptance --provider local --user-id 1
```

第一条命令是本次交付实际执行的自动化测试，最终通过 67 项，覆盖只读 SQLite 查询、ItemKNN 产物加载、网站账号个性化与隔离、条件继承和删除、歧义选择、序号追问、无结果及 API 响应解析。后两条 `acceptance` 命令是可选的真实后端复测入口；只有实际运行并保存结果后，才能声明对应云端或本地模型通过验收。默认用户为 `1`，换用户时需确保其数据能返回至少两部符合条件的喜剧，否则后续的“第二部”用例无法通过。

## 4. 未执行的可选本地模型基准

本次交付没有进行 Qwen/Ollama 的真实 GPU 测试，也没有产生可用于选型的本地模型实机结果。后续如需验证，可在启动相应模型服务后，对每个候选以相同设置运行以下命令。参数里的数字是**额外填充字符数**。报告也会保留服务返回的实际输入 token 数（若可用），方便判断服务是否限制了输入。

```powershell
python -B -m agent.scripts.benchmark_local --provider local --repeats 3 --context-chars 0 4000 8000 16000 --setup-note '记录量化、模型上下文配置和 offload 情况'
python -B -m agent.scripts.benchmark_local --provider cloud --repeats 1 --context-chars 0
```

报告保存在 `agent/results/`。看中文意图字段匹配率、首个可见文本延迟、端到端输出 tokens/s 和显存采样峰值。输出 tokens/s 计算包含网络和预填充时间，适合比较整体响应。可见文本延迟包含模型隐藏推理（如果有）。用 `--no-stream` 运行缺少流式接口的服务时，首个可见文本延迟留空。接口缺少 token 计数时，吞吐指标相应留空。显存数据来自 `nvidia-smi` 的整卡采样，offload 和 OOM 再对照模型服务日志。

基准覆盖意图和结构化参数匹配。完整对话另跑 `acceptance`。选择默认本地模型时，同时看多轮通过情况、真实输入 token 数、延迟和显存稳定性。当前尚无实机结果或指定的默认模型。
