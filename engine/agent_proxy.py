"""Same-origin reverse proxy for the local MovieLens assistant.

The public browser only talks to the cinema server.  This adapter forwards
``/agent/`` to the assistant's loopback-only process, removes spoofable
gateway headers, and injects the authenticated cinema account id.
"""
from __future__ import annotations

import http.client
import re
from urllib.parse import urlsplit


HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "transfer-encoding", "upgrade",
}
MAX_BODY = 16_000


def _plain(handler, status, message):
    body = message.encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "text/plain; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.end_headers()
    if handler.command != "HEAD":
        handler.wfile.write(body)


def _request_body(handler):
    if handler.command not in {"POST", "PUT", "PATCH"}:
        return None
    if handler.headers.get("Transfer-Encoding"):
        raise ValueError("不接受分块请求体")
    lengths = handler.headers.get_all("Content-Length", [])
    if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,5}", lengths[0]):
        raise ValueError("请求长度格式不正确")
    size = int(lengths[0])
    if size > MAX_BODY:
        raise OverflowError("请求过长")
    body = handler.rfile.read(size)
    if len(body) != size:
        raise ValueError("请求内容不完整")
    return body


def _forward_headers(handler, actor):
    headers = {}
    for name, value in handler.headers.items():
        lowered = name.lower()
        if lowered in HOP_BY_HOP or lowered in {
            "x-agent-gateway", "x-agent-actor", "content-length",
        }:
            continue
        headers[name] = value
    headers["Host"] = handler.headers.get("Host", "")
    headers["X-Agent-Gateway"] = handler.server.agent_gateway_token
    headers["X-Agent-Actor"] = actor
    return headers


def _copy_response(handler, response):
    handler.send_response(response.status, response.reason)
    for name, value in response.getheaders():
        lowered = name.lower()
        if lowered in HOP_BY_HOP or lowered == "server":
            continue
        handler.send_header(name, value)
    handler.end_headers()
    if handler.command == "HEAD":
        return
    while True:
        chunk = response.read(16_384)
        if not chunk:
            break
        try:
            handler.wfile.write(chunk)
            handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            break


def proxy_agent(handler):
    """Handle an assistant path and return True, otherwise return False."""
    path = urlsplit(handler.path).path
    if not (path == "/agent" or path.startswith("/agent/")):
        return False
    if not handler.local_host():
        _plain(handler, 403, "请通过网站允许的地址访问。")
        return True
    if path == "/agent":
        handler.send_response(308)
        handler.send_header("Location", "/agent/")
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return True
    if not getattr(handler.server, "agent_port", None):
        _plain(handler, 503, "电影助手尚未启动。")
        return True
    if handler.command == "POST" and not handler.same_origin():
        _plain(handler, 403, "只接受当前网站页面提交。")
        return True

    actor = "local-demo"
    if getattr(handler.server, "auth", None):
        handler.read_session()
        account = handler.session.get("account") if handler.session else None
        if not account:
            _plain(handler, 401, "请先返回电影网站登录，再进入影灯。")
            return True
        actor = str(account["account_id"])

    try:
        body = _request_body(handler)
    except OverflowError as exc:
        _plain(handler, 413, str(exc))
        return True
    except ValueError as exc:
        _plain(handler, 400, str(exc))
        return True

    connection = http.client.HTTPConnection("127.0.0.1", handler.server.agent_port, timeout=660)
    try:
        headers = _forward_headers(handler, actor)
        if body is not None:
            headers["Content-Length"] = str(len(body))
        connection.request(handler.command, handler.path, body=body, headers=headers)
        _copy_response(handler, connection.getresponse())
    except (OSError, http.client.HTTPException):
        _plain(handler, 502, "电影助手暂时无法连接，请稍后重试。")
    finally:
        connection.close()
    return True
