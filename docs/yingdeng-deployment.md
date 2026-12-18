# 影灯公网部署交接清单

本文面向负责运行原电影网站的部署者。代码合并后，普通访问者只需要打开公开网址并登录；Python、推荐模型和 API Key 均只配置在服务器端。

## 1. 合并范围

必须合并完整的 `feature/yingdeng-agent` 分支，不能只复制 `agent/`。账号联动与同源代理还涉及 `engine/`、`web/`、`scripts/` 和 `tests/`。

## 2. 不进入 GitHub 的运行资源

在部署机准备以下内容：

- 可写的 `catalog.sqlite` 运行副本；
- MovieLens 100K 原始数据目录，包含 `u.data`；
- `latest.json` 及其引用的模型 `.npz` 和实验产物；
- 至少一个有效的千问或 DeepSeek API Key。

不要把数据库、模型产物、`.env`、API Key、证书私钥或虚拟环境提交到 GitHub。

## 3. 服务器配置

从项目根目录执行：

```powershell
Copy-Item -LiteralPath ".\deploy\yingdeng-runtime.env.example" `
    -Destination ".\deploy\yingdeng-runtime.env"
```

只在部署机编辑 `deploy/yingdeng-runtime.env`：

1. 将 `MOVIE_AGENT_PUBLIC_ORIGIN` 改为浏览器实际使用的唯一 HTTPS 来源，例如 `https://movie.jiecuoren.cn`；不要添加末尾斜线或 `/agent`。
2. 将 `MOVIE_PUBLIC_HOSTS` 改为允许访问的域名列表。
3. 填写数据库、MovieLens 数据和模型清单的绝对路径。
4. 至少填写一组千问或 DeepSeek API 配置。

该真实配置文件已被根目录 `.gitignore` 排除。部署者还应限制文件读取权限，只允许运行网站的 Windows 账号访问。

## 4. 启动

先安装依赖，然后启动反向代理版：

```powershell
& ".\.venv\Scripts\python.exe" -m pip install -r requirements-lock.txt
& ".\.venv\Scripts\python.exe" -m pip install -r agent\requirements.txt
& ".\.venv\Scripts\python.exe" scripts\start_proxy.py --no-browser
```

配置了 `MOVIE_AGENT_PUBLIC_ORIGIN` 后，`start_proxy.py` 会：

1. 生成只存在于本次进程内的随机网关凭据；
2. 在回环地址启动影灯；
3. 启动原网站并挂载 `/agent/`；
4. 启动 nginx；
5. 停止时同时关闭网站和影灯。

现有 `deploy/autostart.cmd` 仍可用于登录后自动启动，真实密钥由未跟踪的运行配置文件读取。

## 5. 公网链路

```text
访问者浏览器
  → HTTPS 公网域名
  → VPS Caddy / SSH 反向隧道
  → engine.web（验证网站登录账号）
  → /agent/ 同源代理（注入账号 ID）
  → 回环地址上的影灯
  → MovieLens 数据库、推荐模型、千问或 DeepSeek API
```

访问者看不到 API Key，也不需要安装任何模型。不同网站账号的评分、喜欢和已看记录分别用于各自的推荐。

## 6. 部署后验收

必须使用外部网络和一个普通测试账号完成：

1. 打开 `MOVIE_AGENT_PUBLIC_ORIGIN` 对应的网站并登录；
2. 点击顶部“影灯”，确认 `/agent/` 正常打开；
3. 询问“推荐三部未评分的科幻电影”；
4. 修改条件并追问第二部推荐依据；
5. 在网站新增一条评分或喜欢记录，重新开始会话，确认个人记录可以被读取；
6. 换另一个账号，确认不会看到前一个账号的记录；
7. 未登录直接访问 `/agent/` 应返回登录要求；
8. 检查 `artifacts/agent_server.log` 中没有密钥或持续错误。

只有上述公网验收完成后，才能表述为“任何访问公开网址并登录的用户都可以使用影灯”。源码上传或 Pull Request 本身不等同于部署完成。

## 7. 常见问题

- `/agent/` 返回 503：影灯未启动，检查 `MOVIE_AGENT_PUBLIC_ORIGIN` 和 `artifacts/agent_server.log`。
- 页面提示模型未配置：检查对应 API Base、模型 ID 和 Key 是否在部署机运行配置中。
- HTTP 401：先登录原电影网站；影灯不接受浏览器自行伪造账号。
- HTTP 403 origin：浏览器地址必须与 `MOVIE_AGENT_PUBLIC_ORIGIN` 完全一致。
- API HTTP 429：检查云模型余额、项目消费上限和限速。
