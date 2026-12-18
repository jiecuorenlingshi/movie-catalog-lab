"""Start the cinema site and the assistant behind one same-origin address."""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "artifacts" / "demo_server.json"
LOG = ROOT / "artifacts" / "demo_server.log"
AGENT_LOG = ROOT / "artifacts" / "agent_server.log"


def configured_manifest():
    value = os.environ.get("AGENT_MANIFEST", "").strip()
    path = Path(value).expanduser() if value else ROOT / "artifacts" / "latest.json"
    return path if path.is_absolute() else ROOT / path


def source_version():
    """A running Python process keeps its old imports and static files."""
    digest = hashlib.sha256()
    groups = (
        sorted((ROOT / "engine").glob("*.py"))
        + sorted((ROOT / "agent").rglob("*.py"))
        + sorted((ROOT / "agent" / "static").glob("*.*"))
        + sorted((ROOT / "web").glob("*.*"))
    )
    for path in groups:
        if path.is_file():
            digest.update(str(path.relative_to(ROOT)).encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


def healthy(port):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=1) as response:
            return response.status == 200 and response.read(32).strip() == b"movie-catalog-web"
    except (OSError, urllib.error.URLError):
        return False


def port_open(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def process_alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    if sys.platform == "win32":
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def existing_server(lan=False):
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
        if state.get("project") != str(ROOT) or state.get("lan", False) != lan:
            return None
        if state.get("source_version") != source_version():
            return None
        port = state.get("port")
        if type(port) is not int or not process_alive(state.get("pid")) or not healthy(port):
            return None
        if lan:
            return state
        agent_port = state.get("agent_port")
        if (type(agent_port) is int and process_alive(state.get("agent_pid"))
                and port_open(agent_port)):
            return state
    except (OSError, ValueError, TypeError):
        pass
    return None


def available_port(lan=False):
    for port in range(8501, 8511):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("0.0.0.0" if lan else "127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError("8501—8510 端口均已占用，请先关闭其他演示窗口后重试。")


def available_agent_port():
    for port in range(8511, 8531):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError("8511—8530 端口均已占用，无法启动影灯。")


def open_page(port, disabled=False):
    url = f"http://127.0.0.1:{port}"
    print(f"演示地址：{url}", flush=True)
    if not disabled and not webbrowser.open(url, new=2):
        print("浏览器未能自动打开，请复制上面的地址到浏览器。", flush=True)


def stop_owned_process(process):
    if process is None or process.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    else:
        process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()


def wait_for_port(process, port, label, timeout, log_name):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"{label}启动失败，请查看 {log_name}。")
        if port_open(port):
            return
        time.sleep(0.2)
    raise RuntimeError(f"{label}启动等待超时，请查看 {log_name}。")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-browser", action="store_true", help="只启动，不自动打开浏览器")
    parser.add_argument("--check", action="store_true", help="验证两个服务能启动后关闭")
    parser.add_argument("--lan", action="store_true", help="运行原网站的可信局域网多人版")
    args = parser.parse_args()

    manifest = configured_manifest()
    if not manifest.exists():
        print(f"尚未找到训练结果：{manifest}。请配置 AGENT_MANIFEST 或先运行训练。", flush=True)
        return 1

    already = None if args.check else existing_server(False)
    if already:
        print("整合演示已经运行，直接打开现有页面。", flush=True)
        open_page(already["port"], args.no_browser)
        return 0

    process = None
    agent_process = None
    STATE.parent.mkdir(parents=True, exist_ok=True)
    try:
        port = available_port(args.lan)
        agent_port = None if args.lan else available_agent_port()
        env = os.environ.copy()
        env.update(PYTHONUTF8="1", OPENBLAS_NUM_THREADS="4")
        (ROOT / ".tmp").mkdir(exist_ok=True)
        env["TEMP"] = env["TMP"] = str(ROOT / ".tmp")

        print("正在启动电影推荐，请稍候……" if args.lan else "正在启动原网站与影灯，请稍候……", flush=True)
        if not args.lan:
            gateway_token = secrets.token_urlsafe(32)
            env["MOVIE_AGENT_GATEWAY_TOKEN"] = gateway_token
            env["AGENT_WEB_GATEWAY_TOKEN"] = gateway_token
            with AGENT_LOG.open("ab") as agent_log:
                agent_process = subprocess.Popen(
                    [
                        sys.executable, "-X", "utf8", "-B", "-m", "agent.web",
                        "--provider", "cloud", "--user-id", "1",
                        "--port", str(agent_port), "--prefix", "/agent",
                        "--origin", f"http://127.0.0.1:{port}",
                    ],
                    cwd=ROOT, env=env, stdout=agent_log, stderr=subprocess.STDOUT,
                )
            wait_for_port(agent_process, agent_port, "影灯", 20, "artifacts/agent_server.log")

        with LOG.open("ab") as log:
            engine_command = [sys.executable, "-m", "engine.web", "--port", str(port)]
            if args.lan:
                engine_command.append("--lan")
            else:
                engine_command.extend(["--agent-port", str(agent_port)])
            process = subprocess.Popen(
                engine_command,
                cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
            )

        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("原网站启动失败，请查看 artifacts/demo_server.log。")
            if healthy(port):
                break
            time.sleep(0.3)
        else:
            raise RuntimeError("原网站启动等待超时，请查看 artifacts/demo_server.log。")

        STATE.write_text(
            json.dumps(
                {
                    "project": str(ROOT), "port": port, "pid": process.pid,
                    "agent_port": agent_port,
                    "agent_pid": agent_process.pid if agent_process else None,
                    "source_version": source_version(), "lan": args.lan,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        open_page(port, args.no_browser or args.check)
        if args.lan:
            sys.path.insert(0, str(ROOT))
            from engine.security import lan_addresses
            for address in lan_addresses():
                print(f"同一局域网访问：http://{address}:{port}", flush=True)
            print("局域网版暂不挂载影灯；公网接入前仍需 HTTPS 认证网关。", flush=True)
        else:
            print(f"影灯入口：http://127.0.0.1:{port}/agent/", flush=True)
        if args.check:
            print("整合启动检查通过，两个测试服务将自动关闭。", flush=True)
            return 0
        print("演示运行中，请保留此窗口。按 Ctrl+C 可以关闭服务。", flush=True)
        return process.wait()
    except KeyboardInterrupt:
        print("\n正在关闭原网站与影灯。", flush=True)
        return 0
    except (OSError, RuntimeError) as error:
        print(str(error), flush=True)
        return 1
    finally:
        stop_owned_process(process)
        stop_owned_process(agent_process)
        try:
            state = json.loads(STATE.read_text(encoding="utf-8"))
            if process is None or state.get("pid") == process.pid:
                STATE.unlink()
        except (OSError, ValueError, AttributeError):
            pass


if __name__ == "__main__":
    raise SystemExit(main())
