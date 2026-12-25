"""Request and connection defenses; account authentication lives in auth.py."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
import json
import socket
import ipaddress
import subprocess
import sys
import threading
import time


def lan_addresses():
    """Use adapter addresses on Windows; hostname DNS may point to a VPN."""
    candidates = set()
    try:
        candidates.update(r[4][0] for r in socket.getaddrinfo(socket.gethostname(),None,socket.AF_INET))
    except OSError: pass
    if sys.platform == "win32":
        try:
            result = subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",
                "Get-NetIPAddress -AddressFamily IPv4 -AddressState Preferred | Select-Object -ExpandProperty IPAddress | ConvertTo-Json -Compress"],
                capture_output=True,timeout=12,creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode == 0:
                values = json.loads(result.stdout.decode('utf-8-sig'))
                candidates.update([values] if isinstance(values,str) else values or [])
        except (OSError,ValueError,subprocess.TimeoutExpired): pass
    networks = [ipaddress.ip_network(n) for n in ["10.0.0.0/8","172.16.0.0/12","192.168.0.0/16"]]
    return sorted(address for address in candidates if any(ipaddress.ip_address(address) in n for n in networks))


def strict_json(content):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("JSON 包含重复字段")
            result[key] = value
        return result

    def constant(_):
        raise ValueError("JSON 不接受 NaN 或 Infinity")

    try:
        return json.loads(content, object_pairs_hook=pairs, parse_constant=constant)
    except (RecursionError, UnicodeError) as error:
        raise ValueError("JSON 编码或嵌套层级不正确") from error


class RequestBudget:
    """Per-process budget for expensive operations, not an internet DDoS defense."""
    def __init__(self, max_keys=4096):
        self.lock = threading.Lock()
        self.events = {}
        self.windows = {}
        self.max_keys = max_keys

    def _prune(self, current):
        stale = [k for k, q in self.events.items() if not q or q[-1] <= current - self.windows.get(k, 60)]
        for k in stale:
            self.events.pop(k, None)
            self.windows.pop(k, None)
        if len(self.events) >= self.max_keys:
            oldest = sorted(self.events, key=lambda k: self.events[k][-1])[: max(1, len(self.events) // 4)]
            for k in oldest:
                self.events.pop(k, None)
                self.windows.pop(k, None)

    def allow(self, key, limit, seconds):
        with self.lock:
            current = time.monotonic()
            if key not in self.events and len(self.events) >= self.max_keys:
                self._prune(current)
            self.windows[key] = max(self.windows.get(key, 0), seconds)
            events = self.events.setdefault(key, deque())
            while events and events[0] <= current - seconds:
                events.popleft()
            if len(events) >= limit:
                return False
            events.append(current)
            return True


class LocalHTTPServer(ThreadingHTTPServer):
    """Bound request threads with a pooled executor and optional trusted-proxy peer check."""
    max_connections = 128
    max_workers = 64
    request_queue_size = 128
    trusted_proxies = None

    def __init__(self, *args, **kwargs):
        self.slots = threading.BoundedSemaphore(self.max_connections)
        self._pool = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="cinema-http")
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        if self.trusted_proxies is not None and client_address[0] not in self.trusted_proxies:
            self.shutdown_request(request)
            return
        request.settimeout(5)
        if not self.slots.acquire(blocking=False):
            try:
                request.sendall(b"HTTP/1.0 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                # Let clients finish sending a small request before closing. On
                # Windows, closing with unread data can reset away the 503.
                request.shutdown(socket.SHUT_WR)
                request.settimeout(.05)
                try:
                    for _ in range(8):
                        if not request.recv(8192): break
                except (OSError, TimeoutError): pass
            finally:
                self.shutdown_request(request)
            return
        try:
            self._pool.submit(self.process_request_thread, request, client_address)
        except BaseException:
            self.slots.release()
            self.shutdown_request(request)
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def server_close(self):
        try:
            super().server_close()
        finally:
            self._pool.shutdown(wait=False)
