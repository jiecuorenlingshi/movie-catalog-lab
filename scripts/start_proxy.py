"""Start the movie catalog, optional Yingdeng agent, and local nginx proxy.

Backend: engine.web --proxy on 127.0.0.1:8501 (loopback only, forwarded headers trusted)
Proxy:   nginx on 9443 (TLS), 8080 redirects to it; config copied from deploy/nginx/nginx.conf

Ctrl+C stops the backend, agent, and proxy; logs stay in nginx/logs and artifacts/.
"""
import argparse
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "deploy" / "nginx" / "nginx.conf"
HEALTH = "movie-catalog-web"
DEFAULT_NGINX = Path(os.environ.get("NGINX_HOME", r"<NGINX_HOME>"))
RUNTIME_ENV = ROOT / "deploy" / "yingdeng-runtime.env"
AGENT_LOG = ROOT / "artifacts" / "agent_server.log"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def runtime_environment(path=RUNTIME_ENV):
    """Load an untracked server-side env file; process variables take precedence."""
    values = {}
    try:
        lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        lines = ()
    for raw in lines:
        key, separator, value = raw.strip().partition("=")
        if not separator or key.startswith("#") or not re.fullmatch(r"[A-Z][A-Z0-9_]*", key):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]:
            value = value[1:-1]
        values[key] = value
    return {**values, **os.environ}


def public_hosts(env):
    # 对外入口（VPS 反代 / sslip 主机名）需要出现在后端 Host 白名单里。
    raw = env.get(
        "MOVIE_PUBLIC_HOSTS",
        "117.55.228.109,jiecuoren.cn,movie.jiecuoren.cn,117-55-228-109.sslip.io",
    )
    return [host.strip() for host in raw.split(",") if host.strip()]


def agent_origin(env):
    value = env.get("MOVIE_AGENT_PUBLIC_ORIGIN", "").strip()
    if not value:
        return ""
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or parsed.path not in {"", "/"}
            or value.endswith("/")):
        raise ValueError("MOVIE_AGENT_PUBLIC_ORIGIN 必须是无路径、末尾无斜线的 HTTPS 来源")
    return value


def port_busy(port):
    with socket.socket() as probe:
        probe.settimeout(.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def wait_health(port, seconds=45):
    deadline = time.monotonic() + seconds
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while time.monotonic() < deadline:
        try:
            with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=2) as response:
                if response.status == 200 and response.read(64).strip() == HEALTH.encode():
                    return True
        except OSError:
            pass
        time.sleep(.5)
    return False


def wait_port(process, port, seconds=30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return False
        if port_busy(port):
            return True
        time.sleep(.25)
    return False


def stop_process(process):
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(10)
    except subprocess.TimeoutExpired:
        process.kill()


def proxy_hosts(port):
    """Hosts the backend whitelists for the browser-facing name."""
    from engine.security import lan_addresses
    hosts = ["127.0.0.1", "localhost"]
    for address in lan_addresses():
        if address not in hosts:
            hosts.append(address)
    return hosts


def nginx_args(nginx, config, *rest):
    return [str(nginx / "nginx.exe"), "-p", str(nginx), "-c", str(config), *rest]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9443, help="HTTPS 监听端口")
    parser.add_argument("--backend-port", type=int, default=8501)
    parser.add_argument("--agent-port", type=int, default=8510)
    parser.add_argument("--nginx", default=str(DEFAULT_NGINX), help="nginx 安装目录，含 nginx.exe")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    env = runtime_environment()
    try:
        public_agent_origin = agent_origin(env)
    except ValueError as error:
        raise SystemExit(str(error)) from None

    ports = [(args.backend_port, "后端"), (args.port, "反代")]
    if public_agent_origin:
        ports.append((args.agent_port, "影灯"))
    for port, label in ports:
        if port_busy(port):
            raise SystemExit(f"{label}端口 {port} 已被占用：先停止旧实例（重复启动会出现多个 nginx，配置互相覆盖）。")
    nginx = Path(args.nginx)
    binary = nginx / "nginx.exe"
    if not binary.exists():
        raise SystemExit(f"没有找到 nginx：{binary}\n先安装 nginx 或设置 NGINX_HOME。")
    config = nginx / "conf" / "movie_catalog_lab.conf"
    shutil.copyfile(TEMPLATE, config)
    certificate = nginx / "conf" / "certs" / "movie.crt"
    if not certificate.exists():
        print("没有找到 TLS 证书，正在生成自签名证书……", flush=True)
        subprocess.run([sys.executable, str(ROOT / "deploy" / "nginx" / "make_cert.py"),
                        "--out", str(certificate.parent)], check=True)

    hosts = proxy_hosts(args.backend_port)
    backend_command = [sys.executable, "-m", "engine.web", "--proxy", "--port", str(args.backend_port)]
    for host in public_hosts(env):
        backend_command += ["--allowed-host", host]
    for bind_ip in (item.strip() for item in env.get("MOVIE_EXTRA_BIND", "").split(",") if item.strip()):
        backend_command += ["--extra-bind", bind_ip]
    for proxy_ip in (item.strip() for item in env.get("MOVIE_TRUSTED_PROXIES", "").split(",") if item.strip()):
        backend_command += ["--trusted-proxy", proxy_ip]
    agent = None
    gateway_token = ""
    process_env = {**env, "PYTHONUTF8": "1", "OPENBLAS_NUM_THREADS": "4"}
    if public_agent_origin:
        gateway_token = secrets.token_urlsafe(32)
        process_env["MOVIE_AGENT_GATEWAY_TOKEN"] = gateway_token
        agent_env = {**process_env, "AGENT_WEB_GATEWAY_TOKEN": gateway_token}
        AGENT_LOG.parent.mkdir(parents=True, exist_ok=True)
        with AGENT_LOG.open("ab") as agent_log:
            agent = subprocess.Popen(
                [
                    sys.executable, "-X", "utf8", "-B", "-m", "agent.web",
                    "--provider", "cloud", "--user-id", "1",
                    "--port", str(args.agent_port), "--prefix", "/agent",
                    "--origin", public_agent_origin,
                ],
                cwd=ROOT, env=agent_env, stdout=agent_log, stderr=subprocess.STDOUT,
            )
        if not wait_port(agent, args.agent_port):
            stop_process(agent)
            raise SystemExit("影灯启动失败，请查看 artifacts/agent_server.log。")
        backend_command += ["--agent-port", str(args.agent_port)]
        print(f"影灯已启动：127.0.0.1:{args.agent_port} → {public_agent_origin}/agent/", flush=True)
    else:
        print("未设置 MOVIE_AGENT_PUBLIC_ORIGIN；本次只启动原网站。", flush=True)

    try:
        backend = subprocess.Popen(backend_command, cwd=ROOT, env=process_env)
    except OSError:
        stop_process(agent)
        raise
    print(f"后端已启动：127.0.0.1:{args.backend_port}（仅本机回环，反代模式）", flush=True)
    try:
        if not wait_health(args.backend_port):
            raise SystemExit("后端健康检查未通过，请查看上面的输出。")
        check = subprocess.run(nginx_args(nginx, config, "-t"), capture_output=True, text=True)
        if check.returncode != 0:
            raise SystemExit(f"nginx 配置检查失败：\n{check.stderr or check.stdout}")
        subprocess.run(nginx_args(nginx, config), check=True, capture_output=True)
        print(f"反向代理已启动。本机地址：https://127.0.0.1:{args.port}", flush=True)
        for host in hosts:
            print(f"局域网地址：https://{host}:{args.port}", flush=True)
        print("8080 会 301 跳到 HTTPS；自签名证书首次访问需在浏览器里手动信任。", flush=True)
        if not args.no_browser:
            import webbrowser
            webbrowser.open(f"https://127.0.0.1:{args.port}")
        print("按 Ctrl+C 停止反向代理、后端与影灯。", flush=True)
        while backend.poll() is None and (agent is None or agent.poll() is None):
            time.sleep(.5)
        raise SystemExit("影灯已退出，请查看 artifacts/agent_server.log。" if agent and agent.poll() is not None
                         else "后端已退出。")
    except KeyboardInterrupt:
        print("\n正在停止……", flush=True)
    finally:
        subprocess.run(nginx_args(nginx, config, "-s", "stop"), capture_output=True)
        stop_process(backend)
        stop_process(agent)


if __name__ == "__main__":
    main()
