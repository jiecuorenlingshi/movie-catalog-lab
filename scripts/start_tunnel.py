"""Keep a reverse SSH tunnel from this machine to the VPS entry node.

The VPS runs Caddy on 443; the tunnel exposes this machine's backend on the VPS
loopback (127.0.0.1:8443) so nothing inbound has to be opened on Windows.

Usage:
    python scripts/start_tunnel.py            # foreground, auto-restarts
    python scripts/start_tunnel.py --check    # single connection test, exit code 0/1
"""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOST = os.environ.get("MOVIE_TUNNEL_HOST", "117.55.228.109")
REMOTE_PORT = os.environ.get("MOVIE_TUNNEL_REMOTE_PORT", "8443")
LOCAL_PORT = os.environ.get("MOVIE_TUNNEL_LOCAL_PORT", "8501")
KEY = Path(os.environ.get("MOVIE_TUNNEL_KEY", Path.home() / ".ssh" / "id_ed25519"))


def command():
    return [
        "ssh", "-i", str(KEY), "-o", "IdentitiesOnly=yes",
        "-o", "ExitOnForwardFailure=yes",
        "-o", "ServerAliveInterval=20", "-o", "ServerAliveCountMax=3",
        "-o", "StrictHostKeyChecking=accept-new",
        "-N", "-R", f"127.0.0.1:{REMOTE_PORT}:127.0.0.1:{LOCAL_PORT}",
        f"root@{HOST}",
    ]


def check():
    if not KEY.exists():
        print(f"缺少私钥：{KEY}")
        return False
    probe = ["ssh", "-i", str(KEY), "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
             "-o", "ConnectTimeout=10", f"root@{HOST}", "true"]
    try:
        result = subprocess.run(probe, timeout=25, capture_output=True)
        return result.returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        raise SystemExit(0 if check() else 1)

    print(f"隧道：本机 127.0.0.1:{LOCAL_PORT} -> {HOST}:127.0.0.1:{REMOTE_PORT}", flush=True)
    delay = 3
    while True:
        started = time.monotonic()
        try:
            process = subprocess.Popen(command())
            code = process.wait()
        except KeyboardInterrupt:
            print("已停止", flush=True)
            return
        except OSError as error:
            code, detail = 1, error
        else:
            detail = f"exit {code}"
        uptime = time.monotonic() - started
        delay = 3 if uptime > 60 else min(delay * 2, 60)
        print(f"隧道断开（{detail}，持续 {uptime:.0f}s），{delay}s 后重连", flush=True)
        time.sleep(delay)


if __name__ == "__main__":
    main()
