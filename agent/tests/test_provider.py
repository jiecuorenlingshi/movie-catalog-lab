import io
import json
from urllib.error import HTTPError

import pytest

from agent.config import Settings
from agent.providers.openai_compatible import OpenAICompatibleProvider, ProviderError


class TransportDouble:
    def __init__(self, body):
        self.body = body
        self.request = None

    def open(self, request, **_):
        self.request = request
        if isinstance(self.body, Exception):
            raise self.body
        return io.BytesIO(self.body)


def provider_for(body):
    provider = OpenAICompatibleProvider(Settings("local", "http://127.0.0.1:12345/v1", model="test-model"))
    provider.opener = TransportDouble(body)
    return provider


def test_endpoint_specific_missing_settings_name_the_correct_environment_variables(monkeypatch):
    for name in ("AGENT_QWEN_CLOUD_API_BASE", "AGENT_QWEN_CLOUD_API_KEY", "AGENT_QWEN_CLOUD_MODEL"):
        monkeypatch.delenv(name, raising=False)
    settings = Settings.from_env("cloud", endpoint="QWEN_CLOUD")

    with pytest.raises(ValueError, match="AGENT_QWEN_CLOUD_API_BASE"):
        settings.validate_provider()


def test_chat_completions_request_and_usage():
    provider = provider_for(b'{"choices":[{"message":{"content":"ok"}}],"usage":{"prompt_tokens":12,"completion_tokens":3}}')
    result = provider.complete([{"role": "user", "content": "hello"}])
    assert result.content == "ok" and result.prompt_tokens == 12 and result.completion_tokens == 3
    request = provider.opener.request
    assert request.full_url.endswith("/v1/chat/completions")
    assert not request.has_header("Authorization")
    assert json.loads(request.data)["model"] == "test-model"


def test_optional_reasoning_effort_is_sent_to_configured_model():
    settings = Settings("local", "http://127.0.0.1:12345/v1", model="qwen3.5:4b")
    provider = OpenAICompatibleProvider(settings, reasoning_effort="none")
    provider.opener = TransportDouble(b'{"choices":[{"message":{"content":"ok"}}]}')
    provider.complete([{"role": "user", "content": "hello"}])
    assert json.loads(provider.opener.request.data)["reasoning_effort"] == "none"


def test_qwen_cloud_disables_thinking_for_predictable_agent_output():
    settings = Settings("cloud", "https://example.invalid/compatible-mode/v1", "secret", "qwen-model")
    provider = OpenAICompatibleProvider(settings, qwen_cloud=True)
    provider.opener = TransportDouble(b'{"choices":[{"message":{"content":"ok"}}]}')

    provider.complete([{"role": "user", "content": "hello"}])

    body = json.loads(provider.opener.request.data)
    assert body["enable_thinking"] is False


@pytest.mark.parametrize(("mode", "effort", "limit"), [
    (None, "none", 2048), ("fast", "none", 2048), ("thinking", "high", 1536),
])
def test_qwen_mode_sets_generation_limit(mode, effort, limit):
    settings = Settings("local", "http://127.0.0.1:12345/v1", model="qwen3.5:4b")
    provider = OpenAICompatibleProvider(settings, ollama_qwen=True)
    provider.opener = TransportDouble(
        b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n' if mode == "thinking"
        else b'{"choices":[{"message":{"content":"ok"}}]}'
    )

    provider.complete([], thinking_mode=mode, max_tokens=800)

    body = json.loads(provider.opener.request.data)
    assert (body["reasoning_effort"], body["max_tokens"]) == (effort, limit)
    assert body.get("presence_penalty") == (1.5 if mode == "thinking" else None)


def test_qwen_excess_thinking_releases_stream_before_fast_reply():
    provider = provider_for(b"")
    provider.ollama_qwen = True
    first = io.BytesIO(b'data: {"choices":[{"delta":{"reasoning":"' + b'x' * 950 + b'"}}]}\n')
    bodies = []
    class TwoResponses:
        def open(self, request, **_):
            bodies.append(json.loads(request.data))
            if len(bodies) == 1:
                return first
            assert first.closed
            return io.BytesIO(b'data: {"choices":[{"delta":{"content":"ok"}}]}\ndata: [DONE]\n')
    provider.opener = TwoResponses()
    progress, output = [], []
    assert provider.complete([], thinking_mode="thinking", on_text=output.append,
                             on_progress=progress.append).content == "ok"
    assert [body["reasoning_effort"] for body in bodies] == ["high", "none"]
    assert len(progress) == 1 and output == ["ok"]


def test_stream_measures_visible_text_and_usage():
    provider = provider_for(b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
                            b'data: {"choices":[{"delta":{"content":"OK"}}]}\n\n'
                            b'data: {"choices":[],"usage":{"completion_tokens":1}}\n\ndata: [DONE]\n')
    result = provider.complete([], stream=True)
    assert result.content == "OK" and result.completion_tokens == 1
    assert 0 <= result.first_token_seconds <= result.last_content_seconds <= result.elapsed_seconds


def test_qwen_stalled_stream_does_not_restart_generation():
    provider = provider_for(b"")
    provider.ollama_qwen = True
    requests = []
    class StalledStream:
        def open(self, request, **_):
            requests.append(json.loads(request.data))
            if len(requests) == 1:
                raise TimeoutError()
            return io.BytesIO(b'{"choices":[{"message":{"content":"ok"}}]}')
    provider.opener = StalledStream()
    events = []
    with pytest.raises(ProviderError):
        provider.complete([], thinking_mode="fast", on_text=lambda _: None, on_progress=events.append)
    assert len(requests) == 1 and requests[0]["stream"]
    assert not events


def test_api_error_does_not_include_server_body():
    provider = provider_for(HTTPError("http://test", 401, "Unauthorized", {}, io.BytesIO(b"private body")))
    with pytest.raises(ProviderError, match="HTTP 401") as error:
        provider.complete([])
    assert "private body" not in str(error.value)


def test_missing_endpoint_stops_before_network():
    with pytest.raises(ValueError, match="AGENT_CLOUD_API_BASE"):
        OpenAICompatibleProvider(Settings("cloud"))


def test_cancel_at_reasoning_budget_blocks_fast_handoff():
    from agent.providers.cancellation import TurnCancelled, TurnControl
    provider = provider_for(b'data: {"choices":[{"delta":{"reasoning":"' + b'x' * 950 + b'"}}]}\n')
    provider.ollama_qwen = True
    control = TurnControl()
    with control.scope(), pytest.raises(TurnCancelled):
        provider.complete([], thinking_mode="thinking", on_progress=lambda _: control.cancel())
    assert json.loads(provider.opener.request.data)["reasoning_effort"] == "high"
