"""One-click launcher: start the proxy + tunnel, wait until healthy, open the browser.

    python scripts/launch.py               # start if needed, then open the site
    python scripts/launch.py --no-browser  # start only
    python scripts/launch.py --status      # report state, change nothing
"""
import argparse
import os
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
LOCAL_URL = "https://127.0.0.1:9443"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _runtime_env():
    from scripts.start_proxy import runtime_environment
    return runtime_environment()


def public_url():
    env = _runtime_env()
    return (
        os.environ.get("MOVIE_PUBLIC_URL")
        or env.get("MOVIE_AGENT_PUBLIC_ORIGIN")
        or "https://jiecuoren.cn"
    )


PUBLIC_URL = public_url()


def port_open(port, host="127.0.0.1"):
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex((host, port)) == 0


def healthy(port=8501):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=2) as response:
            return response.status == 200 and response.read(64).strip() == b"movie-catalog-web"
    except OSError:
        return False


def public_ok(url=PUBLIC_URL):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=8) as response:
            return response.status == 200
    except OSError:
        return False


def spawn(*args):
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    return subprocess.Popen([str(PY), *args], cwd=ROOT,
                            creationflags=flags,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            close_fds=True)


def start_if_needed():
    started = []
    # 半死状态：nginx 还在监听但后端没起来（例如后端被手动杀掉）。
    # 这时 start_proxy 会因为端口被占用而退出，所以先清理再启动。
    if port_open(9443) and not healthy():
        print("检测到反代在跑但后端已停，先清理旧进程……")
        subprocess.run([str(PY), str(ROOT / "scripts" / "stop_stack.py")],
                       cwd=ROOT, capture_output=True)
        time.sleep(2)

    if not (port_open(9443) and healthy()):
        print("启动反向代理与后端……")
        spawn("scripts/start_proxy.py", "--no-browser")
        started.append("proxy")
    else:
        print("后端与反代已在运行")

    env = _runtime_env()
    if not env.get("MOVIE_EXTRA_BIND", "").strip() and not port_open(8443):
        print("启动 SSH 隧道守护……")
        spawn("scripts/start_tunnel.py")
        started.append("tunnel")
    return started


def wait_ready(seconds=60):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if healthy() and port_open(9443):
            return True
        time.sleep(1)
    return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args()

    if not PY.exists():
        raise SystemExit(f"虚拟环境缺失：{PY}\n先运行 安装依赖.cmd")

    if args.status:
        print(f"后端(8501): {'运行中' if healthy() else '未运行'}")
        print(f"反代(9443): {'监听中' if port_open(9443) else '未监听'}")
        print(f"公网入口  : {'可访问' if public_ok() else '不可访问'}")
        return

    start_if_needed()
    if not wait_ready():
        print("启动超时，请查看项目目录下的 artifacts/demo_server.log 与 nginx 日志")
        return
    url = PUBLIC_URL if public_ok() else LOCAL_URL
    print(f"就绪：{url}")
    if not args.no_browser:
        webbrowser.open(url)


if __name__ == "__main__":
    main()
