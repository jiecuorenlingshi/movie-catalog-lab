"""Loopback HTTP service for the MovieLens chat page."""
from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import secrets
import sys
from collections import deque
from copy import deepcopy
from dataclasses import dataclass, field, replace
from hashlib import sha256
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import BoundedSemaphore, Lock
from time import monotonic
from urllib.parse import urlsplit

from agent.config import AGENT_DIR, PROVIDERS, Settings, local_env
from agent.core.conversation import ConversationAgent
from agent.core.render import recommendation_summary, render
from agent.providers.cancellation import TurnCancelled, TurnControl
from agent.providers.openai_compatible import OpenAICompatibleProvider, ProviderError
from agent.tools.catalog import CatalogueError, ReadOnlyCatalogue

HOST = "127.0.0.1"
IDLE_SECONDS = 1800
MAX_SESSIONS = 128
MAX_TURNS = 20
STATIC_FILES = {
    "/": ("index.html", "text/html"),
    "/chat.css": ("chat.css", "text/css"),
    "/glass-surface.css": ("glass-surface.css", "text/css"),
    "/liquid-glass.js": ("liquid-glass.js", "text/javascript"),
    "/chat.js": ("chat.js", "text/javascript"),
    "/avatars/projectionist.png": ("avatars/projectionist.png", "image/png"),
    "/avatars/film-cat.png": ("avatars/film-cat.png", "image/png"),
    "/avatars/clapper.png": ("avatars/clapper.png", "image/png"),
    "/avatars/space-viewer.png": ("avatars/space-viewer.png", "image/png"),
}
MOVIE_FIELDS = (
    "id", "title", "year", "genres", "rating", "predicted_rating", "similarity", "common_users",
)
MODEL_LABELS = {
    "offline": "本地片库（无大模型）",
    "terra": "gpt6.1terra",
    "deepseek": "deepseek flash",
    "qwen_cloud": "千问（云端）",
    "agnes": "agnes3.0flash",
    "qwen_4b": "Qwen3.5 4B",
    "qwen_9b": "Qwen3.5 9B（推荐）",
}
THINKING_MODE_LABELS = {"fast": "Fast", "medium": "Medium", "high": "High", "thinking": "深度思考"}
REPLY_STYLE_LABELS = {"objective": "客观", "playful": "风趣"}
THINKING_UNAVAILABLE = {
    "terra": "当前 Terra 网关未确认支持可调的思考强度。",
    "qwen_cloud": "当前千问云端配置未确认支持可调的思考强度。",
    "agnes": "当前 Agnes Flash 接口未确认支持可调的思考强度。",
}


class RequestError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code


def public_movie(item):
    movie = {key: item[key] for key in MOVIE_FIELDS if key in item}
    if "explanation" in item:
        info = item["explanation"]
        movie["explanation"] = {
            "baseline": info["baseline"], "fallback": info["fallback"],
            "top_contributions": [
                {key: term[key] for key in ("title", "rating", "similarity", "common_users", "contribution")}
                for term in info["top_contributions"]
            ],
        }
    return movie


def web_reply(turn):
    result = turn.result
    reply = {key: result[key] for key in ("status", "action", "filters") if key in result}
    narrative = turn.narrative
    reply["notice"] = "暂时无法生成讲解，已显示查询结果。" if turn.used_fallback else ""
    reply["text"] = narrative or ""
    if result.get("action") == "explain" and result.get("item"):
        item = result["item"]
        info = item.get("explanation")
        if info:
            terms = info["top_contributions"]
            if info["fallback"] or not terms:
                grounded = narrative and "基线" in narrative
            else:
                grounded = narrative and any(f"《{term['title']}》".casefold() in narrative.casefold() for term in terms)
            if not grounded:
                reply["text"] = recommendation_summary(item)
        elif not narrative:
            seed = result["seed"]
            reply["text"] = (f"我把《{item['title']}》列在《{seed['title']}》的相似片单里，"
                             "因为模型从两部电影的共同评分记录中找到了关联。下方的相似度反映了这种关联的强弱。")
        reply["notice"] = ""
    if not narrative and result.get("action") == "recommend" and result.get("items"):
        filters = result.get("filters", {})
        genre, excluded = filters.get("genre"), filters.get("exclude_genre")
        preference = f"这次先从{genre}片里挑。" if genre else ""
        if excluded:
            preference += f"我把{excluded}片排除掉了。"
        reply["text"] = preference + "下面这些是我根据你的评分记录挑出的未评分影片。"
        for rank, movie in enumerate(result["items"], 1):
            other_genres = [tag for tag in movie.get("genres", []) if tag != genre]
            if genre and other_genres:
                reply["text"] += f"如果想看带{other_genres[0]}元素的{genre}片，可以从第 {rank} 部开始。"
                break
        reply["notice"] = ""
    if result["status"] in {"message", "empty", "not_found"}:
        reply["text"] = render(result, narrative)
    if result["status"] == "ambiguous":
        reply["text"] = narrative or "找到多部符合片名的电影，请选一部。"
    if "items" in result:
        reply["items"] = [public_movie(item) for item in result["items"]]
    for key in ("seed", "item"):
        if result.get(key):
            reply[key] = public_movie(result[key])
    return reply


@dataclass(frozen=True)
class WebConfig:
    origin: str
    prefix: str = ""
    gateway_token: str = field(default="", repr=False)

    def __post_init__(self):
        if self.prefix and not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)+", self.prefix):
            raise ValueError("路径前缀应类似 /agent，末尾不加斜线。")
        url = urlsplit(self.origin)
        if (url.scheme not in {"http", "https"} or not url.hostname
                or not re.fullmatch(r"[a-z0-9.-]+(?::[0-9]+)?", url.netloc)
                or self.origin != f"{url.scheme}://{url.netloc}"
                or url.port in {0, 80 if url.scheme == "http" else 443}):
            raise ValueError("来源应为协议、主机名及必要的非默认端口，例如 https://movie.example.org。")
        if url.hostname not in {HOST, "localhost"} and (url.scheme != "https" or not self.gateway_token):
            raise ValueError("非回环来源需要 HTTPS 和受信任网关凭据。")
        if self.gateway_token and not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", self.gateway_token):
            raise ValueError("网关凭据需要 32 至 128 个 URL 安全字符。")

    @property
    def authority(self):
        return urlsplit(self.origin).netloc

    @property
    def cookie_path(self):
        return self.prefix + "/"

    @property
    def cookie_name(self):
        scope = sha256(f"{self.origin}{self.cookie_path}".encode("ascii")).hexdigest()[:16]
        return f"movielens_agent_{scope}"


@dataclass
class BrowserSession:
    agent: ConversationAgent
    actor: str
    model: str
    identity: str
    touched: float = field(default_factory=monotonic)
    lock: Lock = field(default_factory=Lock)
    revision: int = 0
    last_request: dict | None = None
    history: list = field(default_factory=list)
    budget: deque = field(default_factory=deque)

    control_lock: Lock = field(default_factory=Lock)
    active: tuple | None = None
    cancelled_ids: deque = field(default_factory=lambda: deque(maxlen=64))

    def cancel(self, payload):
        key = (payload["revision"], payload["id"])
        with self.control_lock:
            if self.active and self.active[0] == key:
                return self.active[1].cancel()
            if key[0] == self.revision and key not in self.cancelled_ids:
                self.cancelled_ids.append(key)
            return key in self.cancelled_ids

    def snapshot(self):
        profile = self.agent.state.user_id
        return {"user_id": profile if type(profile) is int else None,
                "identity": self.identity, "revision": self.revision,
                "model": self.model, "turns": self.history.copy()}

    def update(self, payload, providers, *, preview=None, on_thinking=None, progress=None):
        if payload == self.last_request:
            return self.snapshot()
        if payload["revision"] != self.revision:
            raise RequestError(409, "stale", "对话已更新，请同步后再试。")
        operation = payload["op"]
        if operation == "reset":
            self.agent.state.reset()
            self.history.clear()
        else:
            model = payload.get("model", self.model)
            if model not in providers:
                raise RequestError(422, "unconfigured", "这个模型尚未配置，请切换模型后再发送。")
            provider = providers[model]
            modes = getattr(provider, "thinking_modes", ())
            mode = payload.get("thinking_mode")
            if mode is not None and mode not in modes:
                raise RequestError(422, "thinking_mode", "当前模型不支持所选的思考选项，请重新选择。")
            now = monotonic()
            while self.budget and now - self.budget[0] >= 60:
                self.budget.popleft()
            if len(self.budget) >= 20:
                raise RequestError(429, "rate", "本会话发送过快，请稍后重试。")
            self.budget.append(now)
            rank = payload.get("rank")
            if operation == "pick":
                if not self.history:
                    raise RequestError(409, "stale", "当前没有待选电影，请重新查找。")
                previous = self.history[-1]["reply"]
                if previous["status"] != "ambiguous" or rank > len(previous["items"]):
                    raise RequestError(409, "stale", "候选已更新，请重新选择。")
            message = payload["message"] if operation == "chat" else f"/pick {rank}"
            saved_state = deepcopy(self.agent.state)
            previous_provider = self.agent.provider
            self.agent.provider = provider
            model_options = {}
            if modes:
                model_options["thinking_mode"] = mode or "fast"
            if on_thinking is not None:
                model_options["on_thinking"] = on_thinking
            try:
                control = TurnControl(self.agent.trace)
                key = (payload["revision"], payload["id"])
                with self.control_lock:
                    if key in self.cancelled_ids:
                        raise TurnCancelled()
                    self.active = (key, control)
                with control.scope():
                    reply = web_reply(self.agent.answer_turn(message, show_tool_metrics=True, preview=preview,
                                                             progress=progress, model_options=model_options,
                                                             reply_style=payload.get("reply_style", "objective")))
                    control.commit()
            except Exception:
                self.agent.state = saved_state
                self.agent.provider = previous_provider
                raise
            finally:
                with self.control_lock:
                    if self.active and self.active[1].cancelled:
                        self.cancelled_ids.append(key)
                    if not control.finished:
                        self.active = None
            self.model = model
            if operation == "pick":
                message = f"选择第 {rank} 部 · {previous['items'][rank - 1]['title']}"
            self.history.append({"input": message, "reply": reply})
            del self.history[:-MAX_TURNS]
        self.revision += 1
        with self.control_lock:
            self.active = None
        self.last_request = payload
        return self.snapshot()


class ChatServer(ThreadingHTTPServer):
    def __init__(self, port, config, providers, catalogue, user_id, *, default_model="terra", debug=False):
        self.config = config
        self.providers = providers
        self.default_model = default_model
        self.models = []
        for key, label in MODEL_LABELS.items():
            if key == "offline" and key not in providers:
                continue
            modes = getattr(providers.get(key), "thinking_modes", ())
            reason = THINKING_UNAVAILABLE.get(key, "当前接口未确认支持可调的思考强度。")
            if key not in providers:
                reason = "当前模型尚未配置。"
            if "thinking" in modes:
                reason = "使用深度思考时，若迟迟没有正文，将自动切到 Fast 完成回答。"
            self.models.append({"id": key, "label": label, "available": key in providers,
                                "thinking_modes": [{"id": mode, "label": THINKING_MODE_LABELS[mode]} for mode in modes],
                                "thinking_note": reason if "medium" not in modes else ""})
        self.catalogue = catalogue
        self.user_id = user_id
        self.debug = debug
        self.files = {
            route: ((AGENT_DIR / "static" / filename).read_bytes(), content_type)
            for route, (filename, content_type) in STATIC_FILES.items()
        }
        self.sessions = {}
        self.sessions_lock = Lock()
        self.active_turns = BoundedSemaphore(4)
        super().__init__((HOST, port), ChatHandler)

    def session(self, token, actor, *, create, cancelling=False):
        with self.sessions_lock:
            now = monotonic()
            expired = [key for key, entry in self.sessions.items()
                       if now - entry.touched > IDLE_SECONDS and not entry.lock.locked()]
            for key in expired:
                del self.sessions[key]
            entry = self.sessions.get(token)
            if entry is None or entry.actor != actor:
                if not create:
                    raise RequestError(409, "expired", "对话已结束，请重新连接后发送。")
                if len(self.sessions) >= MAX_SESSIONS:
                    raise RequestError(503, "capacity", "当前会话已满，请稍后重试。")
                token = secrets.token_urlsafe(32)
                profile = actor or self.user_id
                if hasattr(self.catalogue, "validate_profile"):
                    self.catalogue.validate_profile(profile)
                if hasattr(self.catalogue, "profile_identity"):
                    identity = self.catalogue.profile_identity(profile)["label"]
                else:
                    identity = (f"MovieLens 演示用户 #{profile}" if type(profile) is int
                                else f"网站账号 {profile}")
                agent = ConversationAgent(self.providers.get(self.default_model), self.catalogue, profile,
                                          trace=self.trace, name="影灯")
                entry = BrowserSession(agent, actor, self.default_model, identity)
                self.sessions[token] = entry
                new_token = token
            else:
                new_token = None
            if cancelling:
                return entry, None
            if not entry.lock.acquire(blocking=False):
                raise RequestError(409, "busy", "此对话还有一条请求正在处理，请稍后重试。")
            entry.touched = now
            return entry, new_token

    def trace(self, message):
        if self.debug:
            print(f"[agent web] {message}", file=sys.stderr, flush=True)

    def handle_error(self, request, client_address):
        # urllib exceptions and request headers can contain private configuration.
        print(f"[agent web] 请求异常（{sys.exc_info()[0].__name__}）", file=sys.stderr, flush=True)


class ChatHandler(BaseHTTPRequestHandler):
    server_version = "MovieLens-Agent"
    sys_version = ""
    timeout = 15
    streaming = False
    stream_disconnected = False
    draft = ""
    thinking_chars = 0

    def log_message(self, format, *args):
        pass

    def do_GET(self):
        self.dispatch()

    def do_POST(self):
        self.dispatch()

    def dispatch(self):
        try:
            actor = self.authorize()
            config = self.server.config
            path = self.path.partition("?")[0]
            if self.command == "GET" and config.prefix and path == config.prefix:
                return self.send_payload(308, b"", "text/plain", location=config.cookie_path)
            if not path.startswith(config.cookie_path):
                raise RequestError(404, "missing", "找不到页面。")
            route = path[len(config.prefix):]
            if self.command == "GET" and route in self.server.files:
                body, content_type = self.server.files[route]
                return self.send_payload(200, body, content_type)
            if (self.command, route) not in {("GET", "/api/session"), ("POST", "/api/turn"), ("POST", "/api/cancel")}:
                raise RequestError(404, "missing", "找不到此接口。")
            self.handle_session(actor, cancelling=route == "/api/cancel")
        except TurnCancelled:
            self.send_error_reply(409, "cancelled", "本轮已中断。")
        except RequestError as exc:
            self.send_error_reply(exc.status, exc.code, str(exc))
        except ProviderError as exc:
            self.server.trace(str(exc))
            self.send_error_reply(502, "model", "模型服务暂时无法回复，可能是超时或配额问题。请稍后重试。")
        except CatalogueError as exc:
            self.server.trace(str(exc))
            self.send_error_reply(503, "data", "电影数据或模型版本暂不可用。请稍后重试。")
        except ValueError as exc:
            self.server.trace(str(exc))
            self.send_error_reply(422, "input", "暂时无法应用本轮条件，请检查输入后再发送。")
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            self.server.trace(type(exc).__name__)
            self.send_error_reply(500, "server", "服务暂时无法完成请求，请稍后重试。")

    def authorize(self):
        config = self.server.config
        if self.headers.get_all("Host") != [config.authority]:
            raise RequestError(403, "host", "访问主机与服务配置不一致。")
        if self.command == "POST" and self.headers.get_all("Origin") != [config.origin]:
            raise RequestError(403, "origin", "请在电影助手页面内发送请求。")
        if not config.gateway_token:
            return ""
        proof = self.headers.get("X-Agent-Gateway", "").encode("latin-1")
        actor = self.headers.get("X-Agent-Actor", "")
        if (not hmac.compare_digest(proof, config.gateway_token.encode("ascii"))
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", actor)):
            raise RequestError(403, "gateway", "当前请求未经站点授权。")
        return actor

    def handle_session(self, actor, *, cancelling=False):
        is_read = self.command == "GET"
        payload = None if is_read else self.read_turn(cancelling=cancelling)
        token = None
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", ""))
            name = self.server.config.cookie_name
            if name in cookie:
                token = cookie[name].value
        except CookieError:
            pass
        entry, new_token = self.server.session(token, actor, create=is_read, cancelling=cancelling)
        if cancelling:
            return self.send_json(200, {"accepted": entry.cancel(payload)})
        try:
            if is_read:
                snapshot = entry.snapshot()
            elif payload["op"] == "reset":
                snapshot = entry.update(payload, self.server.providers)
            else:
                if not self.server.active_turns.acquire(blocking=False):
                    raise RequestError(503, "capacity", "助手正在处理其他请求，请稍后重试。")
                try:
                    callbacks = {}
                    if self.headers.get("Accept") == "text/event-stream":
                        callbacks = {"preview": self.send_preview,
                                     "progress": lambda text: self.send_event("progress", text=text)}
                    snapshot = entry.update(payload, self.server.providers, **callbacks)
                finally:
                    self.server.active_turns.release()
        finally:
            entry.touched = monotonic()
            entry.lock.release()
        data = {**snapshot, "models": self.server.models}
        if self.streaming:
            self.send_event("done", snapshot=data)
        else:
            self.send_json(200, data, token=new_token)

    def read_turn(self, *, cancelling=False):
        if self.headers.get_content_type() != "application/json" or self.headers.get("Transfer-Encoding"):
            raise RequestError(415, "input", "请提交 JSON 请求。")
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,5}", lengths[0]) or int(lengths[0]) > 16000:
            raise RequestError(413, "input", "请求过长。")
        try:
            payload = json.loads(self.rfile.read(int(lengths[0])).decode("utf-8"))
        except (ValueError, RecursionError, TimeoutError):
            raise RequestError(400, "input", "无法读取请求。") from None
        if not isinstance(payload, dict):
            raise RequestError(400, "input", "请提交 JSON 对象。")
        revision, request_id = payload.get("revision"), payload.get("id")
        if (type(revision) is not int or revision < 0 or not isinstance(request_id, str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", request_id)):
            raise RequestError(400, "input", "对话版本或请求编号无效。")
        if cancelling:
            if set(payload) != {"revision", "id"}:
                raise RequestError(400, "input", "中断请求格式无效。")
            return payload
        common = {"revision", "id", "op"}
        operation = payload.get("op")
        if operation in ("chat", "pick") and "model" in payload:
            if not isinstance(payload["model"], str) or payload["model"] not in MODEL_LABELS:
                raise RequestError(400, "input", "模型选项无效。")
            common.add("model")
        if operation in ("chat", "pick") and "thinking_mode" in payload:
            mode = payload["thinking_mode"]
            if not isinstance(mode, str) or mode not in THINKING_MODE_LABELS:
                raise RequestError(400, "input", "思考选项无效。")
            common.add("thinking_mode")
        if operation in ("chat", "pick") and "reply_style" in payload:
            style = payload["reply_style"]
            if not isinstance(style, str) or style not in REPLY_STYLE_LABELS:
                raise RequestError(400, "reply_style", "回复风格选项无效。")
            common.add("reply_style")
        if operation == "chat" and set(payload) == common | {"message"}:
            message = payload["message"]
            if isinstance(message, str) and 1 <= len(message.strip()) <= 2000:
                try:
                    payload["message"] = message.strip()
                    payload["message"].encode("utf-8")
                    return payload
                except UnicodeError:
                    pass
        if operation == "pick" and set(payload) == common | {"rank"}:
            rank = payload["rank"]
            if type(rank) is int and 1 <= rank <= 99:
                return payload
        if operation == "reset" and set(payload) == common:
            return payload
        raise RequestError(400, "input", "请输入 1 至 2000 字符，或使用页面提供的操作。")

    def send_json(self, status, data, **headers):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_payload(status, body, "application/json", **headers)

    def send_preview(self, draft):
        if draft == self.draft or self.stream_disconnected:
            return
        if draft.startswith(self.draft):
            self.send_event("delta", text=draft[len(self.draft):])
        else:
            self.send_event("replace", text=draft)
        self.draft = draft

    def send_thinking(self, text):
        # Bound document growth over a turn with multiple provider requests.
        text = text[:max(0, 32000 - self.thinking_chars)]
        if text:
            self.thinking_chars += len(text)
            self.send_event("thinking", text=text)

    def send_error_reply(self, status, code, message):
        data = {"code": code, "error": message}
        if self.streaming:
            self.send_event("error", **data)
        else:
            self.send_json(status, data)

    def send_event(self, kind, **data):
        if self.stream_disconnected:
            return
        event = json.dumps({"type": kind, **data}, ensure_ascii=False).encode("utf-8")
        try:
            if not self.streaming:
                self.streaming = True
                self.send_payload(200, None, "text/event-stream")
            self.wfile.write(b"data: " + event + b"\n\n")
            self.wfile.flush()
        except OSError:
            # Finish the turn so retrying the same request can recover its snapshot.
            self.stream_disconnected = True

    def send_payload(self, status, body, content_type, *, token=None, location=None):
        self.send_response(status)
        if not content_type.startswith("image/"):
            content_type += "; charset=utf-8"
        self.send_header("Content-Type", content_type)
        if body is None:
            # Close-delimited HTTP/1.0 stream. The final event distinguishes success from interruption.
            self.close_connection = True
            self.send_header("Connection", "close")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Cache-Control", "no-store, no-transform")
        else:
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
                         "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        if token:
            config = self.server.config
            secure = "; Secure" if config.origin.startswith("https://") else ""
            self.send_header("Set-Cookie",
                             f"{config.cookie_name}={token}; Path={config.cookie_path}; HttpOnly; SameSite=Strict{secure}")
        if location:
            self.send_header("Location", location)
        self.end_headers()
        if body is not None:
            self.wfile.write(body)


def main(argv=None):
    parser = argparse.ArgumentParser(description="在回环地址启动 MovieLens 网页助手")
    parser.add_argument("--provider", choices=PROVIDERS)
    parser.add_argument("--user-id", type=int, default=1, help="固定的 MovieLens 演示用户")
    parser.add_argument("--port", type=int, default=8510, help="本地监听端口")
    parser.add_argument("--prefix", default="", help="保留在请求中的可选路径前缀，例如 /agent")
    parser.add_argument("--origin", help="浏览器实际使用的来源，默认是回环地址和监听端口")
    parser.add_argument("--debug", action="store_true", help="输出动作、字段名、耗时和错误类型")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("--port 需要介于 1 和 65535")
    catalogue = None
    try:
        settings = Settings.from_env(args.provider)
        token = os.environ.get("AGENT_WEB_GATEWAY_TOKEN", local_env().get("AGENT_WEB_GATEWAY_TOKEN", "")).strip()
        config = WebConfig(args.origin or f"http://{HOST}:{args.port}", args.prefix, token)
        default_model = {"cloud": "deepseek", "local": "qwen_9b"}[settings.provider]
        model_settings = {
            "terra": Settings.from_env("cloud"),
            "deepseek": Settings.from_env("cloud", endpoint="DEEPSEEK"),
            "qwen_cloud": Settings.from_env("cloud", endpoint="QWEN_CLOUD"),
            "agnes": Settings.from_env("cloud", endpoint="AGNES"),
        }
        qwen_settings = Settings.from_env("local", endpoint="QWEN")
        if qwen_settings.api_base and qwen_settings.api_key:
            for model, name in (("qwen_4b", "qwen3.5:4b"),
                                ("qwen_9b", "qwen3.5:9b")):
                model_settings[model] = replace(qwen_settings, model=name)
        providers = {}
        for model, configured in model_settings.items():
            if not any((configured.api_base, configured.api_key, configured.model)):
                continue
            try:
                providers[model] = OpenAICompatibleProvider(
                    configured,
                    ollama_qwen=model in {"qwen_4b", "qwen_9b"},
                    qwen_cloud=model == "qwen_cloud",
                )
            except ValueError:
                print(f"{MODEL_LABELS[model]} 的服务端配置未完成或无效。", file=sys.stderr)
        if not providers:
            providers["offline"] = None
        if default_model not in providers:
            default_model = next(iter(providers))
        catalogue = ReadOnlyCatalogue(settings.database_url, settings.manifest_path)
        catalogue.validate_user(args.user_id)
        with ChatServer(args.port, config, providers, catalogue, args.user_id,
                        default_model=default_model, debug=args.debug) as server:
            print(f"影灯 · MovieLens 演示用户 #{args.user_id}", flush=True)
            print(f"访问 {config.origin}{config.cookie_path}，按 Ctrl+C 停止。", flush=True)
            server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\n网页服务已停止。")
    except (ValueError, OSError, CatalogueError) as exc:
        print(f"无法启动网页服务。{exc}", file=sys.stderr)
        return 2
    finally:
        if catalogue is not None:
            catalogue.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
