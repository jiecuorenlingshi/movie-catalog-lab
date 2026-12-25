"""Stop the proxy stack started by launch.py (backend, nginx, tunnel)."""
import socket
import subprocess
import sys

PORTS = (8080, 9443, 8501, 8510)
ALLOWED_IMAGES = {"python.exe", "pythonw.exe", "nginx.exe"}


def image_name(pid):
    try:
        output = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                                capture_output=True, text=True, timeout=10).stdout.strip()
        if output.startswith('"'):
            return output.split('"', 2)[1].lower()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return ""


def listeners(port):
    """Return PIDs listening on a local TCP port (Windows, netstat based)."""
    try:
        output = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True,
                                text=True, timeout=15).stdout
    except (OSError, subprocess.TimeoutExpired):
        return set()
    pids = set()
    for line in output.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(f":{port}") and parts[3].upper() == "LISTENING":
            pids.add(parts[4])
    return pids


def kill(pids):
    for pid in pids:
        subprocess.run(["taskkill", "/PID", pid, "/F"], capture_output=True)


def tunnel_pids():
    """SSH processes carrying the 8443 reverse forward."""
    try:
        output = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='ssh.exe'\" | "
             "Where-Object { $_.CommandLine -match '8443' } | "
             "Select-Object -ExpandProperty ProcessId"],
            capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return set()
    return {line.strip() for line in output.splitlines() if line.strip().isdigit()}


def main():
    stopped = 0
    for port in PORTS:
        pids = {pid for pid in listeners(port) if image_name(pid) in ALLOWED_IMAGES}
        if pids:
            kill(pids)
            stopped += len(pids)
            print(f"停止端口 {port} 上的进程：{', '.join(sorted(pids))}")
    # nginx 可能还有未绑定端口的 worker
    result = subprocess.run(["tasklist", "/FI", "IMAGENAME eq nginx.exe", "/NH"],
                            capture_output=True, text=True)
    if "nginx.exe" in result.stdout:
        subprocess.run(["taskkill", "/IM", "nginx.exe", "/F"], capture_output=True)
        print("已停止 nginx 进程")
        stopped += 1
    # 反向隧道：只杀命令行里带 8443 转发的 ssh，避免误伤其它 ssh 会话
    ssh_pids = tunnel_pids()
    if ssh_pids:
        kill(ssh_pids)
        stopped += len(ssh_pids)
        print(f"已关闭 SSH 隧道：{', '.join(sorted(ssh_pids))}")
    print("已停止" if stopped else "没有发现运行中的服务")


if __name__ == "__main__":
    main()
