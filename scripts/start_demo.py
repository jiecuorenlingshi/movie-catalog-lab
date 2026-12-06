"""Windows-friendly launcher: no onboarding prompt, wait for health, then open."""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "artifacts" / "demo_server.json"
LOG = ROOT / "artifacts" / "demo_server.log"


def source_version():
    """A running Python process keeps its old imports even as static files change."""
    digest = hashlib.sha256()
    for path in sorted((ROOT / "engine").glob("*.py")):
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


def healthy(port):
    # Never send local health checks through an externally configured proxy.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=1) as response:
            return response.status == 200 and response.read(32).strip() == b"movie-catalog-web"
    except (OSError, urllib.error.URLError):
        return False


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
        if state.get("project") != str(ROOT):
            return None
        if state.get("lan",False) != lan: return None
        if state.get("source_version") != source_version():
            # Open a current server on a free port; never terminate an existing session.
            return None
        port = state.get("port")
        if type(port) is int and 8501 <= port <= 8510 and process_alive(state.get("pid")) and healthy(port):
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


def open_page(port, disabled=False):
    url = f"http://127.0.0.1:{port}"
    print(f"演示地址：{url}", flush=True)
    if not disabled and not webbrowser.open(url, new=2):
        print("浏览器未能自动打开，请复制上面的地址到浏览器。", flush=True)


def stop_owned_process(process):
    if process.poll() is not None:
        return
    if sys.platform == "win32":
        # The Windows venv redirector can have a child: stop this owned tree only.
        subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-browser", action="store_true", help="只启动，不自动打开浏览器")
    parser.add_argument("--check", action="store_true", help="验证新服务能启动后关闭，不影响已有服务")
    parser.add_argument("--lan", action="store_true", help="允许可信局域网内的其他设备访问")
    args = parser.parse_args()
    if not (ROOT / "artifacts" / "latest.json").exists():
        print("尚未找到训练结果，请先双击“训练与实验.cmd”。", flush=True)
        return 1
    already = None if args.check else existing_server(args.lan)
    if already:
        print("演示已经运行，直接打开现有页面。", flush=True)
        open_page(already["port"], args.no_browser)
        return 0
    process = None
    STATE.parent.mkdir(parents=True, exist_ok=True)
    try:
        port = available_port(args.lan)
        env = os.environ.copy()
        env.update(PYTHONUTF8="1", OPENBLAS_NUM_THREADS="4")
        (ROOT / ".tmp").mkdir(exist_ok=True)
        env["TEMP"] = env["TMP"] = str(ROOT / ".tmp")
        print("正在启动电影推荐，请稍候……", flush=True)
        with LOG.open("ab") as log:
            process = subprocess.Popen([
                sys.executable, "-m", "engine.web", "--port", str(port),
            ] + (["--lan"] if args.lan else []), cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError("演示服务启动失败，详细信息请查看 artifacts/demo_server.log。")
                if healthy(port):
                    break
                time.sleep(0.3)
            else:
                raise RuntimeError("启动等待超时，详细信息请查看 artifacts/demo_server.log。")
            STATE.write_text(json.dumps({"project": str(ROOT), "port": port, "pid": process.pid,
                                        "source_version": source_version(),"lan":args.lan}, ensure_ascii=False), encoding="utf-8")
            open_page(port, args.no_browser or args.check)
            if args.lan:
                sys.path.insert(0,str(ROOT))
                from engine.security import lan_addresses
                addresses=lan_addresses()
                for address in addresses: print(f"同一局域网访问：http://{address}:{port}",flush=True)
                if not addresses: print("未找到局域网 IPv4 地址，请连接 Wi-Fi 或网线后重新启动。",flush=True)
                print("HTTP 演示仅用于可信局域网，请使用不与其他网站重复的演示密码。首次创建管理员请使用上面的 127.0.0.1 地址。",flush=True)
            if args.check:
                print("启动检查通过，测试服务将自动关闭。", flush=True)
                return 0
            print("演示运行中，请保留此窗口。按 Ctrl+C 可以关闭服务。", flush=True)
            return process.wait()
    except KeyboardInterrupt:
        print("\n正在关闭演示。", flush=True)
        return 0
    except (OSError, RuntimeError) as error:
        print(str(error), flush=True)
        return 1
    finally:
        if process is not None:
            stop_owned_process(process)
            try:
                state = json.loads(STATE.read_text(encoding="utf-8"))
                if state.get("pid") == process.pid:
                    STATE.unlink()
            except (OSError, ValueError):
                pass


if __name__ == "__main__":
    raise SystemExit(main())
