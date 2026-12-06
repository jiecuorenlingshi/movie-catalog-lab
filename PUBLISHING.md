# 发布说明

这个仓库是程序的**源码发布版**，不是运行时的完整备份。这里说明放进来什么、拿掉什么、为什么。

## 1. 包含

| 路径 | 说明 |
| --- | --- |
| `engine/` `web/` `tests/` `scripts/` `sql/` `formal/` | 程序源码、页面、测试、建表脚本、TLA+ 模型 |
| `deploy/` | nginx / Caddy 配置、证书生成脚本、开机自启、防火墙脚本 |
| `docs/` | 多人版说明、安全验证记录、反向代理与公网入口 |
| `history/` | 10 个历史版本的源码快照（见第 4 节） |
| `README.md` `requirements*.txt` `LICENSE` | 说明、依赖、许可 |

## 2. 刻意不包含

| 内容 | 原因 |
| --- | --- |
| `data/catalog.sqlite`（约 108 MB） | 包含个人观影记录、账号、口令哈希、TOTP 密钥。一次公开就永久公开，无法撤回 |
| `data/ml-100k/`（约 5 MB） | MovieLens 100K 属 GroupLens 的数据，遵循其使用条件；程序首次训练会自动下载 |
| `artifacts/`（约 17 MB） | 训练产物、实验输出、截图、日志，属于本机运行结果 |
| `web/assets/*.jpg`（约 14 MB 海报） | 电影海报版权归各自权利人，不适合随代码再分发；缺失时页面自动使用文字封面 |
| `.venv/` | 本机虚拟环境，属可重建产物 |
| 证书与私钥（`*.crt` `*.key` `*.pem`） | 敏感凭据 |
| 版本归档里的 `application.zip` / `database.sqlite` | 同上，含个人数据 |

## 3. 净化规则

导出时对文本文件做了占位符替换，避免泄露运行环境：

| 原文 | 替换为 |
| --- | --- |
| 公网入口 IP | `<ENTRY_IP>` |
| 入口主机名 | `<ENTRY_HOST>` |
| 内网 / Tailscale IP | `<HOME_TAILSCALE_IP>`、`<LAN_IP>` |
| 本机绝对路径 | `<USER_HOME>`、`<PROJECT_ROOT>` |
| 临时密码等凭据 | `<REDACTED>` |

另外剔除了 `__pycache__`、`.pytest_cache`、`.tmp` 与各类日志。

## 4. 历史版本是怎么来的

`history/` 下每个目录对应一次版本快照，来源是当时的 `previous_source.zip`（源码包），并按上面的规则处理：

1. 只保留文本源码（`.py` `.js` `.css` `.html` `.md` `.json` `.cmd` `.tla` `.cfg` `.sql`）；
2. 去掉数据库、实验产物、海报图片、压缩包与日志；
3. 应用第 3 节的占位符替换；
4. 保留当时的目录结构，因此早期版本里仍能看到 `tastelab/`、`映合` 等旧命名——这是历史原貌，没有改写。

需要重新生成时：

```bash
python scripts/export_history.py --out <目标目录>
```

## 5. 数据与图像版权

- **MovieLens 100K**：由 GroupLens Research（University of Minnesota）发布，使用时请遵守其 [README 中的使用条件](https://files.grouplens.org/datasets/movielens/ml-100k-README.txt)。
- **电影海报**：来自 Wikipedia / Wikimedia 等公开来源，版权归各自权利人；本仓库不再分发，仅运行时可选择性缓存。
- **代码**：MIT，见 `LICENSE`。

## 6. 重新生成发布副本

如果将来源码有变动，用同目录下的导出脚本重做一份：

```bash
python scripts/export_public_repo.py --out <目标目录>
```

脚本会按同样的白名单复制文件、执行净化，并跳过第 2 节列出的内容。
