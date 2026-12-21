import http.client
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event, Thread
from types import SimpleNamespace
from uuid import uuid4

from agent.providers.openai_compatible import ProviderError
from agent.web import ChatServer, WebConfig


class Model:
    def __init__(self):
        self.calls = 0
        self.profiles = []
        self.entered = Event()
        self.release = Event()
        self.messages = None

    def complete(self, messages, **kwargs):
        self.calls += 1
        self.messages = messages
        text = json.loads(messages[1]["content"])["utterance"]
        if "根据用户" in messages[0]["content"] or text == "模型报错":
            raise ProviderError("PRIVATE")
        if text == "慢请求":
            self.entered.set()
            assert self.release.wait(5)
        if "评分" in text:
            content = '{"action":"history","limit":1}'
        else:
            content = '{"action":"chat","reply":"<img src=x onerror=alert(1)>"}'
        return SimpleNamespace(content=content, elapsed_seconds=0)


@contextmanager
def service(*, origin="http://localhost:8511", gateway="", providers=None):
    if providers is None:
        providers = {"deepseek": Model()}
    model = next(iter(providers.values()), None)
    def history(profile, **filters):
        if model is not None:
            model.profiles.append(profile)
        return [{"title": "Test Movie", "id": 5, "rating": 4, "private": "PRIVATE"}]
    db = SimpleNamespace(
        history=history,
        validate_profile=lambda profile: None,
        profile_identity=lambda profile: {
            "label": (f"MovieLens 演示用户 #{profile}" if type(profile) is int else f"网站账号 {profile}")
        },
    )
    with ChatServer(0, WebConfig(origin, "/agent", gateway), providers, db, 1) as server:
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        worker.start()
        try:
            yield server.server_port, model
        finally:
            server.shutdown()
            worker.join()


def request(port, route, *, cookie="", payload=None, origin="http://localhost:8511", extra=None):
    headers = {"Host": origin.split("://")[1], "Origin": origin,
               "Cookie": cookie, "Content-Type": "application/json"}
    headers.update(extra or {})
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=6)
    try:
        conn.request("GET" if payload is None else "POST", route,
                     None if payload is None else json.dumps(payload), headers)
        response = conn.getresponse()
        body = response.read()
        if "application/json" in response.getheader("Content-Type", ""):
            body = json.loads(body)
        return response.status, body, dict(response.getheaders())
    finally:
        conn.close()


def chat(message, revision=0):
    return {"op": "chat", "message": message, "revision": revision, "id": uuid4().hex}


def cookie_from(headers):
    return headers["Set-Cookie"].split(";", 1)[0]


def test_prefix_static_session_and_retry():
    with service() as (port, model):
        status, _, headers = request(port, "/agent")
        assert status == 308 and headers["Location"] == "/agent/"
        assert b"./chat.js" in request(port, "/agent/")[1]
        assert request(port, "/agent/.env")[0] == 404
        assert request(port, "/api/session")[0] == 404
        start = request(port, "/agent/api/session")
        assert start[1]["turns"] == []
        assert start[1]["revision"] == 0 and start[1]["user_id"] == 1
        assert start[1]["identity"] == "MovieLens 演示用户 #1"
        assert start[1]["model"] == "deepseek"
        cookie = cookie_from(start[2])
        assert "Path=/agent/; HttpOnly; SameSite=Strict" in start[2]["Set-Cookie"]
        post = chat("查评分")
        first = request(port, "/agent/api/turn", cookie=cookie, payload=post)
        assert first[0] == 200
        reply = first[1]["turns"][0]["reply"]
        assert reply["items"] == [{"title": "Test Movie", "id": 5, "rating": 4}]
        assert reply["notice"]
        assert request(port, "/agent/api/turn", cookie=cookie, payload=post)[1] == first[1]
        assert model.calls == 2
        assert request(port, "/agent/api/turn", cookie=cookie, payload=chat("你好"))[0] == 409
        assert request(port, "/agent/api/session")[1]["turns"] == []


def test_reply_style_is_validated_and_forwarded():
    with service() as (port, _):
        start = request(port, "/agent/api/session")
        cookie = cookie_from(start[2])
        styled = request(port, "/agent/api/turn", cookie=cookie,
                         payload=chat("查评分") | {"reply_style": "playful"})
        assert styled[0] == 200
        invalid = request(port, "/agent/api/turn", cookie=cookie,
                          payload=chat("继续", 1) | {"reply_style": "invented"})
        assert invalid[0] == 400 and invalid[1]["code"] == "reply_style"


def test_switch_model_preserves_context_and_rejects_removed_ids():
    deepseek, qwen = Model(), Model()
    deepseek.thinking_modes = ("fast", "medium", "high")
    with service(providers={"qwen_cloud": qwen, "deepseek": deepseek}) as (port, _):
        start = request(port, "/agent/api/session")
        models = start[1]["models"]
        assert [(m["id"], m["label"], m["available"]) for m in models] == [
            ("deepseek", "DeepSeek Flash", True), ("qwen_cloud", "千问（云端）", True),
        ]
        assert [mode["id"] for mode in models[0]["thinking_modes"]] == ["fast", "medium", "high"]
        assert not models[1]["thinking_modes"] and models[1]["thinking_note"]
        cookie = cookie_from(start[2])
        path = "/agent/api/turn"
        first = request(port, path, cookie=cookie, payload=chat("我的第一条消息"))
        assert first[0] == 200 and deepseek.calls == 1
        for model in ("unknown", "terra", "agnes", "qwen_4b", "qwen_9b", "offline"):
            assert request(port, path, cookie=cookie, payload=chat("切换", 1) | {"model": model})[0] == 400
        follow_up = chat("继续聊", 1) | {"model": "qwen_cloud"}
        bad_mode = follow_up | {"thinking_mode": "high"}
        assert request(port, path, cookie=cookie, payload=bad_mode)[1]["code"] == "thinking_mode"
        failed = request(port, path, cookie=cookie, payload=chat("模型报错", 1) | {"model": "qwen_cloud"})
        assert failed[0] == 502
        assert request(port, "/agent/api/session", cookie=cookie)[1]["model"] == "deepseek"
        second = request(port, path, cookie=cookie, payload=follow_up)
        assert second[0] == 200 and second[1]["model"] == "qwen_cloud"
        assert len(second[1]["turns"]) == 2 and qwen.calls == 2 and deepseek.calls == 1
        assert "我的第一条消息" in qwen.messages[1]["content"]
        assert request(port, path, cookie=cookie, payload=follow_up)[1] == second[1]
        assert qwen.calls == 2
        back = request(port, path, cookie=cookie, payload=chat("切回", 2) | {"model": "deepseek"})
        assert back[0] == 200 and back[1]["model"] == "deepseek"
        assert len(back[1]["turns"]) == 3 and "继续聊" in deepseek.messages[1]["content"]
        assert request(port, "/agent/api/session")[1]["model"] == "deepseek"


def test_only_qwen_configured():
    with service(providers={"qwen_cloud": Model()}) as (port, _):
        start = request(port, "/agent/api/session")
        assert start[1]["model"] == "qwen_cloud"
        assert [m["available"] for m in start[1]["models"]] == [False, True]
        turn = chat("你好") | {"model": "deepseek"}
        result = request(port, "/agent/api/turn", cookie=cookie_from(start[2]), payload=turn)
        assert result[1]["code"] == "unconfigured"


def test_model_failure_reset_and_origin():
    with service() as (port, _):
        cookie = cookie_from(request(port, "/agent/api/session")[2])
        path = "/agent/api/turn"
        failed = request(port, path, cookie=cookie, payload=chat("模型报错"))
        assert failed[0] == 502 and failed[1]["code"] == "model"
        assert "PRIVATE" not in str(failed[1])
        assert request(port, path, cookie=cookie, payload=chat("你好"), extra={"Origin": "http://elsewhere"})[0] == 403
        assert request(port, path, cookie=cookie, payload=chat("推荐", 0) | {"user_id": 2})[0] == 400
        assert request(port, path, cookie=cookie, payload=chat("查评分"))[0] == 200
        reset = {"op": "reset", "revision": 1, "id": uuid4().hex}
        assert request(port, path, cookie=cookie, payload=reset)[1]["turns"] == []
        reply = request(port, path, cookie=cookie, payload=chat("第二部为什么推荐？", 2))[1]["turns"][0]["reply"]
        assert "请先获取推荐或相似片单" in reply["text"]


def test_busy_session_and_independent_session():
    with service() as (port, model), ThreadPoolExecutor() as executor:
        path = "/agent/api/turn"
        cookie = cookie_from(request(port, "/agent/api/session")[2])
        pending = executor.submit(request, port, path, cookie=cookie, payload=chat("慢请求"))
        try:
            assert model.entered.wait(5)
            assert request(port, path, cookie=cookie, payload=chat("你好"))[1]["code"] == "busy"
            other = cookie_from(request(port, "/agent/api/session")[2])
            assert request(port, path, cookie=other, payload=chat("你好"))[0] == 200
        finally:
            model.release.set()
        assert pending.result()[0] == 200


def test_gateway_protects_assets_and_binds_session_to_actor():
    origin = "https://movie.example.org"
    token = "test_gateway_1234567890_abcdefghijkl"
    with service(origin=origin, gateway=token) as (port, model):
        def get(path, actor=None, cookie=""):
            headers = {"X-Agent-Gateway": token, "X-Agent-Actor": actor} if actor else None
            return request(port, path, cookie=cookie, origin=origin, extra=headers)

        assert get("/agent/chat.js")[0] == 403
        assert get("/agent/chat.js", "member_a")[0] == 200
        _, _, headers = get("/agent/api/session", "member_a")
        assert headers["Set-Cookie"].endswith("; Secure")
        cookie = cookie_from(headers)
        snapshot = get("/agent/api/session", "member_a", cookie)[1]
        assert snapshot["identity"] == "网站账号 member_a" and snapshot["user_id"] is None
        turn = request(port, "/agent/api/turn", cookie=cookie, payload=chat("查评分"),
                       origin=origin,
                       extra={"X-Agent-Gateway": token, "X-Agent-Actor": "member_a"})
        assert turn[0] == 200 and model.profiles[-1] == "member_a"
        assert "Set-Cookie" in get("/agent/api/session", "member_b", cookie)[2]
        assert "Set-Cookie" not in get("/agent/api/session", "member_a", cookie)[2]


def test_cookie_names_are_scoped_to_the_origin_and_prefix():
    root = WebConfig("http://127.0.0.1:8510")
    prefixed = WebConfig("http://127.0.0.1:8510", "/agent")
    alternate = WebConfig("http://127.0.0.1:8511", "/agent")
    assert len({root.cookie_name, prefixed.cookie_name, alternate.cookie_name}) == 3


def test_cancel_before_arrival_or_during_turn_is_scoped_and_rolls_back():
    with service() as (port, model), ThreadPoolExecutor(1) as pool:
        turn = "/agent/api/turn"
        cancel = "/agent/api/cancel"
        def session():
            return cookie_from(request(port, "/agent/api/session")[2])
        mine, other = session(), session()
        def stop(cookie, payload):
            key = {k: payload[k] for k in ("revision", "id")}
            return request(port, cancel, cookie=cookie, payload=key)[1]["accepted"]

        early = chat("这条不应执行")
        assert stop(mine, early)
        assert request(port, turn, cookie=mine, payload=early)[1]["code"] == "cancelled"
        assert model.calls == 0

        slow = chat("慢请求")
        work = pool.submit(request, port, turn, cookie=mine, payload=slow)
        assert model.entered.wait(2)
        assert stop(other, slow)
        assert stop(mine, early)
        assert stop(mine, slow) and stop(mine, slow)
        model.release.set()
        assert work.result(timeout=3)[1]["code"] == "cancelled"
        assert request(port, "/agent/api/session", cookie=mine)[1]["turns"] == []
        new = chat("新的消息")
        assert request(port, turn, cookie=mine, payload=new)[1]["revision"] == 1
        assert not stop(mine, new)
        assert request(port, turn, cookie=other, payload=chat("你好"))[0] == 200


def test_no_keys_use_implicit_offline_catalogue():
    with service(providers={}) as (port, _):
        _, data, headers = request(port, "/agent/api/session")
        assert data["model"] == "offline"
        assert [m["id"] for m in data["models"]] == ["deepseek", "qwen_cloud"]
        assert not any(m["available"] for m in data["models"])
        result = request(port, "/agent/api/turn", cookie=cookie_from(headers), payload=chat("查看我的评分历史"))
        assert result[0] == 200
        assert result[1]["turns"][0]["reply"]["items"][0]["rating"] == 4
