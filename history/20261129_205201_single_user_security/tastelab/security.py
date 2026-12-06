"""Local-browser defenses; these are not multi-user authentication."""
from collections import deque
from http.server import ThreadingHTTPServer
import json
import threading
import time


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
    def __init__(self):
        self.lock = threading.Lock()
        self.events = {}

    def allow(self, key, limit, seconds):
        with self.lock:
            current = time.monotonic()
            events = self.events.setdefault(key, deque())
            while events and events[0] <= current - seconds:
                events.popleft()
            if len(events) >= limit:
                return False
            events.append(current)
            return True


class LocalHTTPServer(ThreadingHTTPServer):
    """Bound request threads, including clients that send bodies very slowly."""
    max_connections = 24

    def __init__(self, *args, **kwargs):
        self.slots = threading.BoundedSemaphore(self.max_connections)
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        request.settimeout(5)
        if not self.slots.acquire(blocking=False):
            try:
                request.sendall(b"HTTP/1.0 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()
