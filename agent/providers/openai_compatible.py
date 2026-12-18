"""OpenAI-compatible chat transport used for both configured backends."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, replace
from urllib.parse import urlsplit

from .cancellation import TurnHTTPHandler, TurnHTTPSHandler, current_turn


class ProviderError(RuntimeError):
    pass


class ThinkingBudgetReached(Exception):
    """Ollama has used the interactive reasoning budget without starting its answer."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class Completion:
    content: str
    prompt_tokens: int | None
    completion_tokens: int | None
    elapsed_seconds: float
    first_token_seconds: float | None = None
    last_content_seconds: float | None = None


class OpenAICompatibleProvider:
    def __init__(self, settings, *, reasoning_effort=None, ollama_qwen=False, qwen_cloud=False):
        settings.validate_provider()
        self.settings = settings
        self.reasoning_effort = reasoning_effort
        self.deepseek_flash = (urlsplit(settings.api_base).hostname == "api.deepseek.com"
                               and settings.model in {"deepseek-flash", "deepseek-v4-flash"})
        self.ollama_qwen = ollama_qwen
        self.qwen_cloud = qwen_cloud
        self.thinking_modes = (("fast", "medium", "high") if self.deepseek_flash
                               else ("fast", "thinking") if ollama_qwen else ())
        self.opener = urllib.request.build_opener(NoRedirect(), TurnHTTPHandler(), TurnHTTPSHandler())

    def complete(self, messages, *, temperature=0.0, max_tokens=600, stream=False, on_text=None,
                 thinking_mode=None, on_thinking=None, on_progress=None, json_object=False, _deadline=None):
        control = current_turn.get()
        if control:
            control.check()
        bounded_thinking = self.ollama_qwen and thinking_mode == "thinking"
        stream = stream or on_text is not None or on_thinking is not None or bounded_thinking
        url = self.settings.api_base.rstrip("/")
        if not url.endswith("/chat/completions"):
            url += "/chat/completions"
        body = {"model": self.settings.model, "messages": messages, "temperature": temperature,
                "max_tokens": max_tokens, "stream": stream}
        if self.ollama_qwen and self.settings.model == "qwen3.5:9b" and messages and messages[0]["role"] == "system":
            style = ("给用户的中文回复中，轻松聊电影或推荐时自然用一个贴题的 emoji，例如科幻用 🚀。"
                     "严肃话题可省略；尊重用户的表达偏好。")
            if json_object:
                style += "仅在面向用户的 reply 字段使用，动作和查询参数保持原样。"
            body["messages"] = [{**messages[0], "content": messages[0]["content"] + "\n" + style}, *messages[1:]]
        if json_object:
            body["response_format"] = {"type": "json_object"}
        if self.reasoning_effort is not None:
            body["reasoning_effort"] = self.reasoning_effort
        if self.deepseek_flash:
            effort = {"medium": "high", "high": "max"}.get(thinking_mode)
            body["thinking"] = {"type": "enabled" if effort else "disabled"}
            if effort:
                body["reasoning_effort"] = effort
                body["max_tokens"] += 16384 if effort == "max" else 8192
        elif self.qwen_cloud:
            # Alibaba Cloud Model Studio accepts this extension as a top-level
            # field for direct HTTP Chat Completions requests. The agent uses
            # deterministic tool queries, so non-thinking mode is the safer
            # default for latency, token cost, and predictable JSON output.
            body["enable_thinking"] = False
        elif self.ollama_qwen:
            body["reasoning_effort"] = "high" if thinking_mode == "thinking" else "none"
            if thinking_mode == "thinking":
                body["max_tokens"] = 1536
                body["presence_penalty"] = 1.5
            else:
                body["max_tokens"] = 2048
        live = on_text is not None or on_thinking is not None
        if stream and not live:
            body["stream_options"] = {"include_usage": True}
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream" if stream else "application/json"}
        if self.settings.api_key:
            headers["Authorization"] = f"Bearer {self.settings.api_key}"
        request = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                         headers=headers, method="POST")
        started = time.perf_counter()
        deadline = started + self.settings.request_timeout if _deadline is None else _deadline
        if control and control.trace:
            control.trace(f"模型调用开始 model={self.settings.model} mode={thinking_mode or 'default'} stream={stream}")
        remaining = deadline - started
        if remaining <= 0:
            raise ProviderError("模型请求超过时间限制")
        try:
            with self.opener.open(request, timeout=remaining) as response:
                response_type = getattr(response, "headers", None)
                if stream and (response_type is None or response_type.get_content_type() != "application/json"):
                    return self._stream(response, started, on_text, on_thinking, bounded_thinking, deadline)
                payload = json.loads(response.read(2_000_001))
                choice = payload["choices"][0]
                if choice.get("finish_reason") == "length":
                    if bounded_thinking and not choice["message"].get("content"):
                        raise ThinkingBudgetReached()
                    raise ProviderError("模型返回因输出长度限制截断")
                message = choice["message"]
                self._publish_thinking(message, on_thinking)
                content = message["content"]
                usage = payload.get("usage") or {}
            return self._completion(content, usage, started)
        except ThinkingBudgetReached:
            if control:
                control.check()
            # Leaving the response context closes the thinking stream before the next request.
            if on_progress:
                on_progress("思考已到预算，正在用 Fast 完成回答")
            offset = time.perf_counter() - started
            result = self.complete(messages, temperature=temperature, max_tokens=max_tokens,
                                   stream=stream, on_text=on_text, thinking_mode="fast", json_object=json_object,
                                   on_progress=on_progress, _deadline=deadline)
            first, last = result.first_token_seconds, result.last_content_seconds
            return replace(result, elapsed_seconds=time.perf_counter() - started,
                           first_token_seconds=None if first is None else offset + first,
                           last_content_seconds=None if last is None else offset + last)
        except urllib.error.HTTPError as exc:
            exc.close()
            if live and not bounded_thinking and exc.code in {400, 415, 422, 501}:
                # Some compatible endpoints accept Chat Completions only without streaming.
                return self.complete(messages, temperature=temperature, max_tokens=max_tokens,
                                     thinking_mode=thinking_mode, json_object=json_object, _deadline=deadline)
            hints = {400: "检查模型名和接口参数", 401: "检查 API 密钥", 403: "检查密钥权限", 404: "检查 API 路径和模型名", 429: "检查配额或限速"}
            raise ProviderError(f"模型 API 返回 HTTP {exc.code}。{hints.get(exc.code, '请检查服务状态或终端配置')}。") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if control:
                control.check()
            raise ProviderError(f"无法连接 {self.settings.provider} 模型服务或请求超时。请检查地址、网络和服务进程。") from None
        except (ValueError, KeyError, IndexError, AttributeError, TypeError, RecursionError):
            raise ProviderError("模型 API 的响应格式与 Chat Completions 不兼容") from None
        finally:
            if control:
                control.check()

    @staticmethod
    def _completion(content, usage, started, first=None, last=None):
        if not isinstance(content, str) or not content.strip():
            raise ProviderError("模型没有返回可见文本")
        def token_count(key):
            value = usage.get(key)
            return value if type(value) is int and value >= 0 else None

        return Completion(content.strip(), token_count("prompt_tokens"), token_count("completion_tokens"),
                          time.perf_counter() - started, first, last)

    def _publish_thinking(self, data, callback):
        if callback is None:
            return
        field = "reasoning_content" if self.deepseek_flash else "reasoning" if self.ollama_qwen else "reasoning_summary"
        text = data.get(field)
        if self.ollama_qwen and not text:
            text = data.get("reasoning_content")
        if isinstance(text, str) and text:
            callback(text)

    def _stream(self, response, started, on_text, on_thinking, bounded_thinking, deadline):
        chunks = []
        usage = {}
        first = last = None
        size = 0
        finished = False
        reasoning_chars = 0
        control = current_turn.get()
        trace = control.trace if control else None
        first_reasoning = True
        previous_event = None
        while line := response.readline(2_000_001):
            size += len(line)
            if size > 2_000_000 or time.perf_counter() > deadline:
                raise ProviderError("流式响应超过大小或时长限制")
            if not line.startswith(b"data:"):
                continue
            data = line[5:].strip()
            if data == b"[DONE]":
                finished = True
                break
            elapsed = time.perf_counter() - started
            if trace and previous_event is not None and elapsed - previous_event >= 5:
                trace(f"模型流相邻事件间隔 {elapsed - previous_event:.2f} 秒")
            previous_event = elapsed
            payload = json.loads(data)
            usage = payload.get("usage") or usage
            for choice in payload.get("choices", []):
                delta = choice.get("delta") or {}
                if trace and first_reasoning and (delta.get("reasoning") or delta.get("reasoning_content")):
                    first_reasoning = False
                    trace(f"首段思考到达 {elapsed:.2f} 秒")
                if bounded_thinking and first is None and not delta.get("content"):
                    reasoning_chars += len(delta.get("reasoning") or delta.get("reasoning_content") or "")
                    if (reasoning_chars >= 900 or choice.get("finish_reason") == "length"
                            or (reasoning_chars and time.perf_counter() - started >= min(15, self.settings.request_timeout / 2))):
                        raise ThinkingBudgetReached()
                if choice.get("finish_reason") == "length":
                    raise ProviderError("模型返回因输出长度限制截断")
                if choice.get("finish_reason"):
                    finished = True
                self._publish_thinking(delta, on_thinking)
                content = delta.get("content")
                if isinstance(content, str) and content:
                    last = time.perf_counter() - started
                    if first is None:
                        first = last
                        if trace:
                            trace(f"首段正文到达 {first:.2f} 秒")
                    chunks.append(content)
                    if on_text is not None:
                        on_text(content)
                if choice.get("finish_reason") == "stop" and (on_text is not None or on_thinking is not None):
                    return self._completion("".join(chunks), usage, started, first, last)
        if not finished:
            raise ProviderError("服务未返回完整的 Chat Completions 流式响应")
        return self._completion("".join(chunks), usage, started, first, last)
