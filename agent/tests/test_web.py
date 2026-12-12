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
def service(*, origin="http://localhost:8511", gateway="", deepseek=None, qwen_cloud=None, agnes=None):
    model = Model()
    providers = {"terra": model}
    if deepseek is not None:
        providers["deepseek"] = deepseek
    if qwen_cloud is not None:
        providers["qwen_cloud"] = qwen_cloud
    if agnes is not None:
        providers["agnes"] = agnes
    def history(profile, **filters):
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
        assert start[1]["model"] == "terra"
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


def test_switch_model_preserves_context_and_rejects_unconfigured_ids():
    deepseek = Model()
    deepseek.thinking_modes = ("fast", "medium", "high")
    qwen_cloud = Model()
    agnes = Model()
    with service(deepseek=deepseek, qwen_cloud=qwen_cloud, agnes=agnes) as (port, terra):
        start = request(port, "/agent/api/session")
        models = start[1]["models"]
        assert [{key: entry[key] for key in ("id", "label", "available")} for entry in models] == [
            {"id": "terra", "label": "gpt6.1terra", "available": True},
            {"id": "deepseek", "label": "deepseek flash", "available": True},
            {"id": "qwen_cloud", "label": "千问（云端）", "available": True},
            {"id": "agnes", "label": "agnes3.0flash", "available": True},
            {"id": "qwen_4b", "label": "Qwen3.5 4B", "available": False},
            {"id": "qwen_9b", "label": "Qwen3.5 9B（推荐）", "available": False},
        ]
        assert not models[0]["thinking_modes"] and models[0]["thinking_note"]
        assert [mode["id"] for mode in models[1]["thinking_modes"]] == ["fast", "medium", "high"]
        cookie = cookie_from(start[2])
        path = "/agent/api/turn"
        first = request(port, path, cookie=cookie, payload=chat("我的第一条消息") | {"model": "terra"})
        assert first[0] == 200 and terra.calls == 1
        assert request(port, path, cookie=cookie, payload=chat("切换", 1) | {"model": "unknown"})[0] == 400
        assert request(port, path, cookie=cookie, payload=chat("切换", 1) | {"model": "qwen_9b"})[1]["code"] == "unconfigured"
        assert request(port, path, cookie=cookie, payload=chat("继续", 1) | {"thinking_mode": "high"})[1]["code"] == "thinking_mode"
        failed = request(port, path, cookie=cookie, payload=chat("模型报错", 1) | {"model": "deepseek"})
        assert failed[0] == 502
        assert request(port, "/agent/api/session", cookie=cookie)[1]["model"] == "terra"
        follow_up = chat("继续聊", 1) | {"model": "deepseek"}
        second = request(port, path, cookie=cookie, payload=follow_up)
        assert second[0] == 200 and second[1]["model"] == "deepseek"
        assert len(second[1]["turns"]) == 2 and deepseek.calls == 2 and terra.calls == 1
        assert "我的第一条消息" in deepseek.messages[1]["content"]
        assert request(port, path, cookie=cookie, payload=follow_up)[1] == second[1]
        assert deepseek.calls == 2
        agnes_turn = request(port, path, cookie=cookie,
                             payload=chat("切到 Agnes 继续", 2) | {"model": "agnes"})
        assert agnes_turn[0] == 200 and agnes_turn[1]["model"] == "agnes"
        assert len(agnes_turn[1]["turns"]) == 3 and agnes.calls == 1
        assert "我的第一条消息" in agnes.messages[1]["content"]
        assert request(port, "/agent/api/session")[1]["model"] == "terra"
        qwen_turn = request(port, path, cookie=cookie,
                            payload=chat("切到千问继续", 3) | {"model": "qwen_cloud"})
        assert qwen_turn[0] == 200 and qwen_turn[1]["model"] == "qwen_cloud"
        assert len(qwen_turn[1]["turns"]) == 4 and qwen_cloud.calls == 1
        assert "我的第一条消息" in qwen_cloud.messages[1]["content"]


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
