# 反向代理与 TLS 部署（nginx on Windows）

日期：2026-12-05。适用入口：`启动反向代理版.cmd`。后端为 `engine.web --proxy`，只监听 `127.0.0.1:8501`；nginx 对外提供 `8443`（HTTPS），`8080` 只做 301 跳转。

## 1. 组件与端口

| 角色 | 地址 | 说明 |
| --- | --- | --- |
| nginx HTTPS | `0.0.0.0:9443` | 唯一对外入口，TLS 1.2/1.3（8443 被 Tailscale 占用，所以换 9443） |
| nginx HTTP | `0.0.0.0:8080` | 301 → `https://<host>:9443`，不提供明文页面 |
| 后端 | `127.0.0.1:8501` | `python -m engine.web --proxy --port 8501`，回环监听 |
| nginx | `<NGINX_HOME>`（`NGINX_HOME` 可覆盖） | 1.30.8 |
| 证书 | `<NGINX_HOME>\conf\certs\movie.crt` + `movie.key` | 自签名，1095 天，SAN 含本机名与局域网 IPv4 |

运行时配置是 `<NGINX_HOME>\conf\movie_catalog_lab.conf`，由启动脚本从 `deploy/nginx/nginx.conf` 复制；改配置改模板，不要手工改运行副本。

## 2. 启动、停止与证书

```
双击 启动反向代理版.cmd
```

脚本顺序：复制配置 → 缺证书就调用 `deploy/nginx/make_cert.py` 生成 → 启动后端 → 轮询 `/api/health` → `nginx -t` → 启动 nginx → 浏览器打开 `https://127.0.0.1:9443`。Ctrl+C 执行 `nginx -s stop` 并结束后端。

单独生成或轮换证书（需要可选依赖 `cryptography`，见 `requirements-dev.txt`）：

```
.venv\Scripts\python.exe deploy\nginx\make_cert.py --force
.venv\Scripts\python.exe deploy\nginx\make_cert.py --force --san <HOME_TAILSCALE_IP>
```

自签名证书浏览器会警告，手动信任一次即可；局域网其他设备用 `https://<本机IP>:9443`，证书 SAN 已包含自动探测到的 10/8、172.16/12、192.168/16 地址，其他网段（例如 Tailscale 的 100.x）要像上面那样补 `--san`。换成正式证书后把 `nginx.conf` 里的 `Strict-Transport-Security` 从 `max-age=0` 调到正常值。

## 3. 后端 `--proxy` 模式做了什么

| 检查 | 直连模式 | 反代模式 |
| --- | --- | --- |
| `Host` | 必须等于 `<白名单主机>:后端端口` | 只比对主机名，端口由代理决定 |
| `Origin` | 必须等于 `<协议>://<Host>` | 必须等于 `X-Forwarded-Proto://X-Forwarded-Host` |
| 客户端 IP | socket 对端 | `X-Forwarded-For` 最后一跳（nginx 用 `$remote_addr` 覆盖写入） |
| Cookie `Secure` | 仅当后端自己开 TLS | 当 `X-Forwarded-Proto: https`，即 TLS 在代理终止时也带上 |

`--proxy` 与 `--lan` 互斥；`--allowed-host` 可追加反代对外的域名。校验没有放松：非白名单 Host 拒绝、跨站 Origin 拒绝、伪造的 `X-Forwarded-*` 在非反代模式被完全忽略。

## 4. nginx 侧

- 两个端口各有一套 `default_server` 返回 444：陌生 Host 连页面都拿不到（域前置 / DNS 重绑定）。
- 转发头：`Host`、`X-Forwarded-Host`（含端口）、`X-Forwarded-Proto`、`X-Forwarded-For $remote_addr`、`X-Real-IP`、`X-Forwarded-Port`。
- TLS：`ssl_protocols TLSv1.2 TLSv1.3`，ECDHE + AEAD 套件，`ssl_session_cache shared:MovieSSL:10m`。
- `client_max_body_size 24m`（导入上限 5 MB，留转义余量）；`proxy_buffering off`、`proxy_read_timeout 600s`（训练接口长时间无输出）。
- `/api/` 单独 `limit_req 20r/s burst=40`；后端 `RequestBudget` 是第二层。
- `server_tokens off`。

## 5. 本轮一并做的账号加固

| 项 | 行为 |
| --- | --- |
| 登录退避 | 同一账号 15 分钟内失败 5 次 → 60 秒，8 次 → 5 分钟，12 次 → 15 分钟；返回 429。不存在的账号也计数，避免用它枚举。 |
| 并发哈希闸门 | scrypt 每次约 128 MB，最多 2 个并发，登录洪水最多占约 256 MB。 |
| 修改密码 | 账号面板「修改密码」→ `POST /api/auth/password`，校验旧密码，成功后吊销该账号全部会话并清 Cookie，必须重新登录。 |
| 恢复码 | 启用 2FA 时生成 10 个一次性恢复码（`XXXXX-XXXXX`），只展示一次、库内只存 SHA-256；登录时填在验证码框即可，用后立即失效。可凭当前密码在面板里重新生成（旧码整批作废）。 |
| 2FA 密钥加密 | TOTP 密钥用 Windows DPAPI 加密后存库（`dpapi:v1:` 前缀），脱离当前 Windows 用户配置无法解密——即使 `application.zip` 或 `database.sqlite` 被拷走也算不出验证码。旧库里的明文密钥读取后会自动重新加密。 |
| 退避持久化 | 失败计数改写进 `login_failures` 表（15 分钟窗口），重启进程不清零；顺带清理 24 小时前的旧记录。 |
| 两步验证（TOTP） | 账号面板「两步验证」→ `POST /api/auth/2fa/start` 生成密钥（otpauth:// 链接可直接导入验证器）→ 输入一次 6 位码调 `/api/auth/2fa/enable` 完成启用。登录时缺码或错码返回 401 且带 `totp_required`，前端自动展开验证码输入框。同一时间步不能重放（记录 `totp_step`）；关闭 2FA 需要当前密码。 |
| 空闲超时 | 会话 2 小时无请求即失效（绝对上限仍是 8 小时）；活跃时间最多每 30 秒刷一次库，避免每请求写盘。 |
| 审计表 | `auth_events` 记录 `login-ok` / `login-failed` / `password-changed` / `password-change-failed` / `totp-*`，含时间、账号、IP；不记录明文口令与验证码。 |
| 数据库迁移 | 启动时 `Store.ensure_columns()` 给旧库补 `totp_secret/totp_enabled/totp_step` 与 `account_sessions.idle`（`ALTER TABLE ADD COLUMN`，不重建表）。 |
| 响应头 | 新增 `X-Frame-Options: DENY`；`Server` 头不再暴露 Python 版本（直连 8501 时也只回 `Cinema`）。 |

## 6. 验证记录（2026-12-05）

| 检查 | 结果 |
| --- | --- |
| `nginx -t` | 通过 |
| `https://127.0.0.1:8443/` | 200，`<title>为你放映</title>` |
| `/api/bootstrap` 的 `Set-Cookie` | `HttpOnly; SameSite=Strict; Secure` |
| `http://127.0.0.1:8080/` | 301 → `https://127.0.0.1:8443/` |
| `Host: evil.example` 打 8443 | 连接被丢弃（444） |
| TLS 1.1 | 拒绝（握手失败），1.2 / 1.3 正常 |
| HTTPS 下改密流程 | 改密 200 → 旧会话 401 → 旧密码登录 401 → 新密码登录 200 |
| HTTPS 下两步验证 | 启用 200 → 不带码 401 且 `totp_required` → 错码 401 → 正确码 200 → 关闭（密码错误 403 / 正确 200）→ 登录不再要码 |
| 会话空闲超时 | 单元测试把 `idle` 拨到 2 小时前 → `session()` 失效；60 秒间隔仍有效且 `idle` 被刷新 |
| 恢复码 | 生成 10 个 → 登录用第 1 个成功 → 重放失败 → 第 2 个成功；库内只有哈希 |
| 2FA 密钥加密 | 库内 `totp_secret` 以 `dpapi:v1:` 开头，明文 base32 不出现；DPAPI 往返一致，篡改密文会报错 |
| 退避持久化 | 同一数据库换一个 `Accounts` 实例（模拟重启）后仍然 429 |
| 旧库迁移 | 真实库启动后 `accounts` 多出 3 列、`account_sessions` 多出 `idle`，管理员状态不变（仍为未初始化） |
| 反代 + 真实库 | 页面 200，匿名 bootstrap 200（`setup_required: true`），会话 Cookie 带 Secure |
| `pytest tests` | 113 passed（`test_hardening.py` 8 项 + `test_two_factor.py` 4 项 + `test_recovery.py` 6 项） |

## 7. 回退

停掉 nginx 与后端，双击 `启动演示.cmd` 或 `启动局域网多人版.cmd` 回到直连模式。两种模式共用 `data/catalog.sqlite`，结构变更只有新增的 `auth_events` 表，旧数据不受影响。改动前的完整快照在 `movie_catalog_lab_versions\20261205_102323_before_tls_hardening\`。

## 8. 开机自启（不需要管理员）

```
powershell -ExecutionPolicy Bypass -File deploy\install-autostart.ps1
powershell -ExecutionPolicy Bypass -File deploy\install-autostart.ps1 -Remove
```

脚本把 `deploy\autostart.cmd` 复制到当前用户的 Startup 目录（`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\movie_catalog_lab.cmd`），登录后自动运行 `scripts\start_proxy.py --no-browser`，即后端 + nginx 一起拉起。用计划任务需要管理员权限，这里刻意不用。

## 9. 公网入口（洛杉矶 VPS + Caddy + SSH 反向隧道 + 自有域名）

日期：2026-12-06。主入口：`https://jiecuoren.cn` 与 `https://movie.jiecuoren.cn`（自有域名，Let's Encrypt 自动签发）；备用入口：`https://117-55-228-109.sslip.io`（Caddy 同时保留，DNS 或证书出问题时可直接回退）。

链路：

```
浏览器 --TLS--> Caddy(VPS:443) --http--> 127.0.0.1:8443(VPS回环, 由 sshd 转发)
        --SSH隧道--> 家里 127.0.0.1:8501 (engine.web --proxy)
```

- **家里不开任何公网入站端口**：隧道由家里主动连出，Windows 防火墙不需要对公网放行。
- **域名**：`jiecuoren.cn` 在阿里云注册（实名已过），DNS 用阿里云自带解析，A 记录 `@ → 117.55.228.109`。
- **证书**：Caddy 自动 ACME（HTTP-01），2026-12-06 首次签发成功，到期前自动续期；`Strict-Transport-Security: max-age=31536000; includeSubDomains`。
- **Caddy 配置真身**：`deploy/caddy/Caddyfile`（三个站点块：根域、movie 子域、sslip 备用）；VPS 上是 `/etc/caddy/Caddyfile`，日志 `/var/lib/caddy/logs/movie.log`。
- **隧道**：`scripts/start_tunnel.py`（断线指数退避重连，`--check` 只验证 SSH 可达）；`deploy/autostart.cmd` 开机同时拉起 `start_proxy.py` 和它。
- **重复启动保护**：`start_proxy.py` 会先检查 8501/9443，已被占用就直接退出，避免多个 nginx 实例抢连接。
- **切换域名**：`python scripts/set_domain.py <域名>` 一次改三处（Caddyfile 站点名、nginx `server_name`、后端 `PUBLIC_HOSTS`），再分发 + 重启即可。

### 9.1 验收（2026-12-06，域名切换后）

| 检查 | 结果 |
| --- | --- |
| `https://jiecuoren.cn/` | 200，证书受信任（Let's Encrypt，`ssl_verify=0`） |
| `Strict-Transport-Security` | `max-age=31536000; includeSubDomains` |
| `Server` 头 | `Cinema`（不暴露 Python 版本） |
| `/api/bootstrap` | `setup_required: true`，**`setup_allowed: false`**——公网无法创建管理员 |
| 跨站写请求（`Origin: http://evil.example`） | 403 |
| 同源未登录写请求 | 401 |
| `https://movie.jiecuoren.cn/` | 200，证书受信任（Let's Encrypt 自动签发） |
| 备用入口 `117-55-228-109.sslip.io` | 200 |
| 局域网 `https://<LAN_IP>:9443` | 200；`8080` → 301 |
| VPS fail2ban | sshd jail 生效，已封禁爆破 IP |
| `pytest tests` | 113 passed |

### 9.2 已知边界

1. **SSH 仍允许密码登录**：靠 fail2ban 兜底，长期应改成仅密钥（需先确认 iPad/手机端的登录方式）。
2. **隧道是单点**：家里进程或网络断了公网立即 502；脚本会重连，但没有第二出口。
3. **延迟**：洛杉矶往返，首屏约 200–300 ms；换香港/新加坡节点会明显改善。
4. **子域名**：`movie.jiecuoren.cn` 已上线（阿里云 A 记录 + Caddy 站点块 + nginx `server_name` + 后端 `PUBLIC_HOSTS`），证书同样是 Let's Encrypt 自动签发。
5. **局域网访问**依赖一次性防火墙规则（`deploy/open-firewall.ps1`，管理员运行，规则 `movie_catalog_lab https/http`，profile=any）。
6. `default_server` 块必须保持 `server_name _`，否则域名会被精确匹配到「返回 444」的兜底块——`set_domain.py` 早期版本踩过这个坑，现已修正。
