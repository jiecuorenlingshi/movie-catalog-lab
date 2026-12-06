"""Start the movie catalog backend behind the local nginx reverse proxy.

Backend: engine.web --proxy on 127.0.0.1:8501 (loopback only, forwarded headers trusted)
Proxy:   nginx on 9443 (TLS), 8080 redirects to it; config copied from deploy/nginx/nginx.conf

Ctrl+C stops both; logs stay in <nginx>/logs/.
"""
import argparse
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "deploy" / "nginx" / "nginx.conf"
HEALTH = "movie-catalog-web"
DEFAULT_NGINX = Path(os.environ.get("NGINX_HOME", r"<NGINX_HOME>"))
# 对外入口（VPS 反代 / sslip 主机名）需要出现在后端 Host 白名单里
PUBLIC_HOSTS = [h.strip() for h in os.environ.get(
    "MOVIE_PUBLIC_HOSTS", "<ENTRY_IP>,<ENTRY_HOST>").split(",") if h.strip()]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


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
    parser.add_argument("--nginx", default=str(DEFAULT_NGINX), help="nginx 安装目录，含 nginx.exe")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    for port, label in ((args.backend_port, "后端"), (args.port, "反代")):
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
    for host in PUBLIC_HOSTS:
        backend_command += ["--allowed-host", host]
    backend = subprocess.Popen(backend_command, cwd=ROOT, env={**os.environ, "PYTHONUTF8": "1"})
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
        print("按 Ctrl+C 停止反向代理与后端。", flush=True)
        while backend.poll() is None:
            time.sleep(.5)
        raise SystemExit("后端已退出。")
    except KeyboardInterrupt:
        print("\n正在停止……", flush=True)
    finally:
        subprocess.run(nginx_args(nginx, config, "-s", "stop"), capture_output=True)
        if backend.poll() is None:
            backend.terminate()
            try:
                backend.wait(10)
            except subprocess.TimeoutExpired:
                backend.kill()


if __name__ == "__main__":
    main()
